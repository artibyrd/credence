"""Security Guardrails, Authoritative Enqueue Capture & Consensus Helpers for Mempool API.

Extracted from queue.py to keep modules cohesive under the 1,000-LOC safety rail with strict DAG imports.
Enforces:
- Ed25519 proof-of-possession on /api/queue/claim (5-minute replay window)
- Strict worker_pubkey hex and worker_alias sanitization
- XSS and dangerous URI rejection in violation fields
- SSRF-safe, rate-limited, 10 MB-capped coordinator-side enqueue fetching
- Real BayesianConsensusAggregator with Galileo Rule override
"""

from __future__ import annotations

import re
import time
from collections import deque
from datetime import timedelta
from typing import Any, Deque, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ed25519
from sqlmodel import desc, select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.requests import Request

from credence.identity import canonical_json_bytes
from credence.ingestion.extractor import extract_clean_content
from credence.ingestion.hasher import compute_content_sha256
from credence.ingestion.security import MAX_INGESTION_PAYLOAD_BYTES, is_safe_url
from credence.ingestion.snapshot import capture_webpage_fastpath
from credence.mesh.consensus import BayesianConsensusAggregator
from credence.models import AuditJob, Snapshot, utc_now
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding
from credence.pipeline.scoring import classify_verdict
from credence.server.api.queue_trust import (  # noqa: F401
    PUBLIC_ANCHOR_LIMIT_PER_MIN,
    PUBLIC_CLAIM_LIMIT_PER_MIN,
    check_public_anchor_rate_limit,
    check_public_claim_rate_limit,
    is_graduated_volunteer_anchor,
    is_trusted_consensus_anchor,
    reset_public_anchor_rate_limit,
    reset_public_claim_rate_limit,
    resolve_trusted_worker_pubkeys,
)
from credence.server.middleware.rate_limit import compute_rate_limit_key, extract_client_ip
from credence.server.middleware.security import get_auth_identity
from credence.storage.base import get_blob_storage
from credence.worker.leases import build_claim_proof_payload, resolve_model_family

MODEL_SLUG_REGEX = re.compile(r"^(?!.*\.\.)[a-zA-Z0-9_\-\.\/]{1,64}(?::[a-zA-Z0-9_\-\.]{1,32})?$")
PUBKEY_HEX_REGEX = re.compile(r"^[0-9a-f]{64}$")
AFFINITY_REGEX = re.compile(r"^[a-zA-Z0-9_\-\.:]{1,64}$")
ALIAS_UNSAFE_RE = re.compile(r"[^a-zA-Z0-9 _.\-]")
HTML_TAG_RE = re.compile(r"<[^>]*>")
XSS_PAYLOAD_RE = re.compile(
    r"<[^>]*>|(?:on[a-z]{2,20}\s*=)|(?:javascript:|vbscript:|data\s*:\s*text/html)",
    re.IGNORECASE,
)

CLAIM_PROOF_WINDOW_SECONDS = 300
MAX_TARGET_QUORUM = 7
MAX_TOKENS_DONATED_PER_SUBMIT = 200_000
PUBLIC_ENQUEUE_LIMIT_PER_MIN = 30
PUBLIC_MIN_MODEL_FAMILIES = 2
PUBLIC_MIN_QUORUM = 3
_ENQUEUE_RATE_BUCKETS: Dict[str, Deque[float]] = {}


def validate_submit_model_binding(
    matched_lease: Dict[str, Any],
    model_slug: str,
    model_family: str,
    evaluation_model: Optional[str],
) -> Optional[str]:
    """Ensure submitted model_slug and signed report.evaluation_model match the claimed lease."""
    lease_slug = str(matched_lease.get("model_slug") or "").strip()
    if not lease_slug or lease_slug != model_slug:
        return "Submitted model_slug does not match claimed lease model_slug"
    lease_family = str(matched_lease.get("model_family") or "").strip()
    if lease_family and lease_family != model_family:
        return "Submitted model_family does not match claimed lease model_family"
    if evaluation_model is not None:
        clean_eval = str(evaluation_model).strip()
        if not clean_eval or not MODEL_SLUG_REGEX.match(clean_eval) or ".." in clean_eval:
            return "Invalid report evaluation_model format"
        if resolve_model_family(clean_eval) != model_family:
            return "Signed report evaluation_model family does not match claimed lease model family"
    return None


def compute_effective_quorum(job: AuditJob) -> int:
    """Compute minimum distinct-worker pass count required before a job can finalize."""
    raw = max(1, int(job.target_quorum))
    if job.is_operator_enqueued:
        return raw
    return max(PUBLIC_MIN_QUORUM, raw)


def has_met_consensus_quorum(
    job: AuditJob,
    completed_workers: List[str],
    completed_models: List[str],
) -> bool:
    """Return True iff the job satisfies both its worker count and model-family diversity floor."""
    distinct_workers = len(set(completed_workers))
    distinct_families = len(set(completed_models))
    effective_quorum = compute_effective_quorum(job)
    if job.is_operator_enqueued:
        return distinct_workers >= effective_quorum and distinct_families >= effective_quorum
    return distinct_workers >= effective_quorum and distinct_families >= PUBLIC_MIN_MODEL_FAMILIES


def is_authenticated_operator(request: Request) -> bool:
    """Return True only when request carries explicit operator credentials (never loopback bypass)."""
    info = get_auth_identity(request)
    return bool(
        info.get("authenticated", False)
        and info.get("role") == "OPERATOR"
        and info.get("method") in ("API_KEY", "CLOUDFLARE_ACCESS")
    )


def validate_worker_pubkey(pubkey: Any) -> bool:
    """Validate that worker_pubkey is a canonical 64-character lowercase hex Ed25519 key."""
    return isinstance(pubkey, str) and bool(PUBKEY_HEX_REGEX.match(pubkey.strip().lower()))


def sanitize_worker_alias(alias: Optional[str], pubkey: str) -> str:
    """Strip HTML tags and unsafe characters from worker_alias, bounding to 40 chars."""
    fallback = f"worker-{pubkey[:8]}"
    if not alias or not isinstance(alias, str):
        return fallback
    stripped = HTML_TAG_RE.sub("", alias)
    cleaned = ALIAS_UNSAFE_RE.sub("", stripped)
    collapsed = re.sub(r"\s+", " ", cleaned).strip()[:40]
    return collapsed or fallback


def validate_violation_safety(violations: List[Any]) -> Optional[str]:
    """Reject empty quotes, HTML tags, event handlers, or dangerous URI schemes in violations."""
    for v in violations:
        quote = (getattr(v, "quote_or_element", "") or "").strip()
        reasoning = getattr(v, "reasoning", "") or ""
        selector = getattr(v, "line_or_selector", "") or ""
        if not quote:
            return "Empty quote_or_element is forbidden under G=1.00 grounding"
        if XSS_PAYLOAD_RE.search(quote):
            return "XSS or unsafe markup payload detected in violation quote"
        if XSS_PAYLOAD_RE.search(reasoning):
            return "XSS or unsafe markup payload detected in violation reasoning"
        if selector and XSS_PAYLOAD_RE.search(selector):
            return "XSS or unsafe markup payload detected in line_or_selector"
    return None


def verify_claim_proof(
    worker_pubkey: str,
    model_slug: str,
    claim_timestamp: Any,
    claim_signature: Any,
) -> Optional[str]:
    """Verify Ed25519 proof-of-possession signature over canonical claim request within 5-minute window."""
    if claim_timestamp is None or not claim_signature or not isinstance(claim_signature, str):
        return "Missing Ed25519 claim_timestamp or claim_signature proof-of-possession"
    try:
        ts = int(claim_timestamp)
    except (TypeError, ValueError):
        return "Invalid claim_timestamp format"

    now_ts = int(utc_now().timestamp())
    if abs(now_ts - ts) > CLAIM_PROOF_WINDOW_SECONDS:
        return "Claim proof timestamp outside permitted 300-second window"

    try:
        pubkey_bytes = bytes.fromhex(worker_pubkey.lower())
        sig_bytes = bytes.fromhex(claim_signature.strip())
        public_key = ed25519.Ed25519PublicKey.from_public_bytes(pubkey_bytes)
        payload = build_claim_proof_payload(worker_pubkey.lower(), model_slug, ts)
        public_key.verify(sig_bytes, canonical_json_bytes(payload))
        return None
    except (ValueError, InvalidSignature):
        return "Invalid Ed25519 claim proof-of-possession signature"


def reset_public_enqueue_rate_limit() -> None:
    """Clear all per-IP public enqueue sliding-window buckets (for hermetic test isolation)."""
    _ENQUEUE_RATE_BUCKETS.clear()


def check_public_enqueue_rate_limit(request: Request) -> bool:
    """Enforce per-client sliding-window rate limit with rightmost-hop IP extraction, IPv6 /64 bucketing, and LRU eviction."""
    client_key = compute_rate_limit_key(extract_client_ip(request))
    now = time.monotonic()

    if len(_ENQUEUE_RATE_BUCKETS) >= 1024 and client_key not in _ENQUEUE_RATE_BUCKETS:
        stale_ips = [ip for ip, dq in _ENQUEUE_RATE_BUCKETS.items() if not dq or now - dq[-1] > 60.0]
        for ip in stale_ips:
            _ENQUEUE_RATE_BUCKETS.pop(ip, None)
        while len(_ENQUEUE_RATE_BUCKETS) >= 1024:
            _ENQUEUE_RATE_BUCKETS.pop(next(iter(_ENQUEUE_RATE_BUCKETS)), None)

    bucket = _ENQUEUE_RATE_BUCKETS.pop(client_key, None)
    if bucket is None:
        bucket = deque()
    _ENQUEUE_RATE_BUCKETS[client_key] = bucket

    while bucket and now - bucket[0] > 60.0:
        bucket.popleft()
    if len(bucket) >= PUBLIC_ENQUEUE_LIMIT_PER_MIN:
        return False
    bucket.append(now)
    return True


def validate_enqueue_payload(
    body: Dict[str, Any],
    *,
    is_operator: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate enqueue payload URL safety (SSRF), byte cap, priority, quorum floor, and affinity."""
    raw_url = body.get("url")
    if not raw_url or not isinstance(raw_url, str):
        return None, "Missing required 'url' field"
    url = raw_url.strip()
    if not is_safe_url(url, allow_local=False):
        return None, "Target URL rejected by SSRF and private-network security policy"

    normalized_text = body.get("normalized_text") or ""
    if not isinstance(normalized_text, str):
        return None, "normalized_text must be a string"
    if len(normalized_text.encode("utf-8")) > MAX_INGESTION_PAYLOAD_BYTES:
        return None, f"normalized_text exceeds maximum allowed payload size ({MAX_INGESTION_PAYLOAD_BYTES} bytes)"

    raw_priority = body.get("priority", 2)
    raw_quorum = body.get("target_quorum")
    if isinstance(raw_priority, bool) or isinstance(raw_quorum, bool):
        return None, "Invalid priority or target_quorum integer"
    try:
        priority = max(1, min(3, int(raw_priority)))
        parsed_quorum = PUBLIC_MIN_QUORUM if raw_quorum is None else int(raw_quorum)
    except (TypeError, ValueError):
        return None, "Invalid priority or target_quorum integer"

    min_quorum = 1 if is_operator else PUBLIC_MIN_QUORUM
    target_quorum = max(min_quorum, min(MAX_TARGET_QUORUM, parsed_quorum))

    affinity = body.get("client_affinity")
    if affinity is not None:
        if not isinstance(affinity, str) or not AFFINITY_REGEX.match(affinity.strip()):
            return None, "Invalid client_affinity format"
        affinity = affinity.strip()

    # N4: Only bind enqueued_by_pubkey for authenticated operators (never trust unverified anonymous assertions)
    enqueued_by_pubkey: Optional[str] = None
    if is_operator:
        raw_enq_pubkey = (
            body.get("enqueued_by_pubkey") if body.get("enqueued_by_pubkey") is not None else body.get("worker_pubkey")
        )
        if raw_enq_pubkey is not None and str(raw_enq_pubkey).strip() != "":
            if not validate_worker_pubkey(raw_enq_pubkey):
                return None, "Invalid enqueued_by_pubkey format"
            enqueued_by_pubkey = str(raw_enq_pubkey).strip().lower()
        elif affinity and validate_worker_pubkey(affinity):
            enqueued_by_pubkey = affinity.lower()

    raw_subject = body.get("subject_id") if body.get("subject_id") is not None else body.get("subject_tag")
    subject_id: Optional[str] = None
    if raw_subject is not None:
        if not isinstance(raw_subject, str) or not AFFINITY_REGEX.match(raw_subject.strip()):
            return None, "Invalid subject_id format"
        subject_id = raw_subject.strip().lower()

    content_sha256 = str(body.get("content_sha256") or "").strip()
    return {
        "url": url,
        "normalized_text": normalized_text,
        "content_sha256": content_sha256,
        "priority": priority,
        "target_quorum": target_quorum,
        "client_affinity": affinity,
        "enqueued_by_pubkey": enqueued_by_pubkey,
        "subject_id": subject_id,
        "force": bool(body.get("force", False)) if is_operator else False,
    }, None


async def resolve_authoritative_enqueue_content(
    session: AsyncSession,
    url: str,
    caller_text: str,
    caller_sha256: str,
    is_operator: bool,
) -> Tuple[str, str, Optional[str]]:
    """Resolve authoritative normalized_text and content_sha256 for an enqueued job.

    - text:// inline jobs: require non-empty caller_text and compute canonical SHA-256.
    - Authenticated operators: may supply pre-extracted normalized_text for http(s):// URLs.
    - Public unauthenticated http(s):// callers: ignore untrusted caller_text and reuse a fresh
      server Snapshot or perform an SSRF-safe, 10 MB-capped Trafilatura fastpath HTTP fetch.
    """
    if url.lower().startswith("text://"):
        if not caller_text.strip():
            return "", "", "Inline text:// jobs require non-empty normalized_text"
        return caller_text, compute_content_sha256(caller_text), None

    if is_operator and caller_text.strip():
        resolved_sha = caller_sha256 or compute_content_sha256(caller_text)
        return caller_text, resolved_sha, None

    # Public http(s):// enqueue: reuse fresh coordinator Snapshot blob if available
    cutoff = utc_now() - timedelta(hours=24)
    snap_stmt = select(Snapshot).where(Snapshot.url == url).order_by(desc(Snapshot.captured_at)).limit(1)
    existing_snap = (await session.exec(snap_stmt)).first()
    if existing_snap and existing_snap.dom_file_path:
        snap_time = existing_snap.captured_at
        if snap_time.tzinfo is None:
            snap_time = snap_time.replace(tzinfo=utc_now().tzinfo)
        if snap_time >= cutoff:
            try:
                blob = await get_blob_storage().get_blob(existing_snap.dom_file_path)
                if blob:
                    extracted = extract_clean_content(blob.decode("utf-8", errors="replace"), url=url)
                    if extracted.clean_text.strip():
                        return extracted.clean_text, existing_snap.content_sha256, None
            except Exception:
                pass

    # Reuse recent coordinator-captured AuditJob text for the same URL if present
    job_stmt = select(AuditJob).where(AuditJob.url == url).order_by(desc(AuditJob.created_at)).limit(1)
    prev_job = (await session.exec(job_stmt)).first()
    if prev_job and prev_job.normalized_text.strip() and prev_job.content_sha256:
        job_time = prev_job.created_at
        if job_time.tzinfo is None:
            job_time = job_time.replace(tzinfo=utc_now().tzinfo)
        if job_time >= cutoff:
            return prev_job.normalized_text, prev_job.content_sha256, None

    # Perform SSRF-safe, 10 MB-capped fastpath HTTP fetch (no Playwright on enqueue)
    try:
        capture = await capture_webpage_fastpath(url, save_artifacts=True, allow_playwright_fallback=False)
    except Exception as exc:
        return "", "", f"Coordinator authoritative fetch failed for target URL: {exc}"

    snap_exists = (
        await session.exec(select(Snapshot).where(Snapshot.content_sha256 == capture.content_sha256))
    ).first()
    if not snap_exists:
        session.add(
            Snapshot(
                url=capture.url,
                content_sha256=capture.content_sha256,
                simhash_64=capture.simhash_64,
                dom_file_path=capture.dom_file_path,
                clean_text_length=len(capture.extracted.clean_text),
                word_count=capture.extracted.word_count,
                title=capture.extracted.title,
                byline=capture.extracted.byline,
                site_name=capture.extracted.site_name,
                is_satire_cue=capture.extracted.is_satire_cue,
            )
        )
    return capture.extracted.clean_text, capture.content_sha256, None


def compute_consensus_verdict(
    audits: List[Dict[str, Any]],
    worker_qualities: Optional[Dict[str, float]] = None,
    peer_recent_deviations: Optional[Dict[str, List[float]]] = None,
    subject_id: Optional[str] = None,
    subject_expertise_map: Optional[Dict[str, float]] = None,
    peer_baseline_deviations: Optional[Dict[str, Optional[float]]] = None,
    peer_eval_counts: Optional[Dict[str, int]] = None,
    peer_unique_domains: Optional[Dict[str, int]] = None,
    peer_days_active: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Compute quality-weighted Bayesian consensus verdict with acceleration-dampened Galileo Rule."""
    if not audits:
        return {
            "consensus_score": 0.0,
            "median_score": 0.0,
            "classification": "CLEAN",
            "consensus_verdict": "CLEAN",
            "verdict_class": "CLEAN",
            "evaluations_count": 0,
            "galileo_override": False,
            "galileo_escalated_nodes": [],
            "provisional_galileo": False,
            "violations_count": 0,
            "agreement_pct": 100.0,
            "outlier_nodes": [],
        }

    reports: List[AuditReport] = []
    grounded_violations: List[Dict[str, Any]] = []
    scores: List[float] = []

    for idx, audit in enumerate(audits):
        score = max(0.0, min(100.0, float(audit.get("suspicion_score", 0.0))))
        scores.append(score)
        pubkey = str(audit.get("node_pubkey") or f"worker-{idx}")
        is_satire = bool(audit.get("is_satire", False))
        findings: List[SpecialistViolationFinding] = []
        for raw_v in audit.get("violations", []):
            quote = str(raw_v.get("quote_or_element") or raw_v.get("quote") or "").strip()
            if not quote:
                continue
            is_grounded = bool(raw_v.get("is_grounded", True))
            if is_grounded:
                grounded_violations.append(raw_v)
            findings.append(
                SpecialistViolationFinding(
                    rule_id=str(raw_v.get("rule_id") or "SPJ-1.1"),
                    rule_uri=str(raw_v.get("rule_uri") or "journalistic-ethics:general/SPJ-1.1@v1.0.0"),
                    domain=str(raw_v.get("domain") or "JOURNALISTIC_ETHICS"),
                    cluster_id=str(raw_v.get("cluster_id") or "GENERAL"),
                    severity=max(1, min(5, int(raw_v.get("severity", 3)))),
                    confidence=float(raw_v.get("confidence", 0.9)),
                    quote_or_element=quote,
                    reasoning=str(raw_v.get("reasoning") or "Verified verbatim finding."),
                    is_grounded=is_grounded,
                )
            )
        band = classify_verdict(score, is_satire=is_satire)
        reports.append(
            AuditReport(
                url=str(audit.get("url") or "https://consensus.local/item"),
                content_sha256=str(audit.get("content_sha256") or "sha256:consensus"),
                simhash_64=str(audit.get("simhash_64") or "0x0"),
                suspicion_score=score,
                suspicion_density=float(audit.get("suspicion_density", len(findings))),
                confidence_score=float(audit.get("confidence_score", 0.9)),
                classification=str(audit.get("classification") or band),
                is_satire=is_satire,
                violations=findings,
                node_pubkey=pubkey,
            )
        )

    aggregator = BayesianConsensusAggregator()
    verdict = aggregator.compute_consensus(
        reports,
        node_reputations=worker_qualities or {},
        subject_id=subject_id,
        subject_expertise_map=subject_expertise_map,
        peer_recent_deviations=peer_recent_deviations,
        peer_baseline_deviations=peer_baseline_deviations,
        peer_eval_counts=peer_eval_counts,
        peer_unique_domains=peer_unique_domains,
        peer_days_active=peer_days_active,
    )
    sorted_scores = sorted(scores)
    mid = len(sorted_scores) // 2
    raw_median = (
        sorted_scores[mid] if len(sorted_scores) % 2 != 0 else (sorted_scores[mid - 1] + sorted_scores[mid]) / 2.0
    )

    final_score = verdict.consensus_score if verdict else raw_median
    galileo_override = verdict.galileo_override if verdict else False
    is_satire_consensus = verdict.is_satire_consensus if verdict else False
    classification = classify_verdict(final_score, is_satire=is_satire_consensus)
    return {
        "consensus_score": round(final_score, 1),
        "median_score": round(raw_median, 1),
        "classification": classification,
        "consensus_verdict": classification,
        "verdict_class": classification,
        "evaluations_count": len(audits),
        "galileo_override": galileo_override,
        "galileo_escalated_nodes": verdict.galileo_escalated_nodes if verdict else [],
        "provisional_galileo": False,
        "violations_count": len(grounded_violations),
        "agreement_pct": verdict.agreement_pct if verdict else 100.0,
        "outlier_nodes": verdict.outlier_nodes if verdict else [],
    }
