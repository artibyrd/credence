"""Sovereign Trust-Anchor Resolution, Anti-Lockout Eligibility & Public Rate Limits for Mempool API.

Cohesive companion module to queue_guards.py / queue.py / queue_persistence.py enforcing:
- Sovereign trust-anchor allowlist (CREDENCE_TRUSTED_WORKER_PUBKEYS, node identity, Genesis key)
- Graduated volunteer anchor criteria (>= 5 concordant finalized evaluations, Q_w >= 0.75, 0 slashes/rejections)
- Anti-lockout claim rescue and bounded unanchored staging per job
- Per-IP sliding-window rate limits for unanchored /api/queue/claim (60/min) and remote anchor (20/min)
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from starlette.requests import Request

from credence.config import settings
from credence.identity import GENESIS_NODE_PUBLIC_KEY_HEX, load_or_create_node_identity
from credence.models import WorkerRecord
from credence.server.middleware.rate_limit import (
    ServerRateLimiter,
    compute_rate_limit_key,
    extract_client_ip,
)

_PUBKEY_HEX_RE = re.compile(r"^[0-9a-f]{64}$")

GRADUATED_ANCHOR_MIN_EVALUATIONS = 5
GRADUATED_ANCHOR_MIN_QUALITY = 0.75
GRADUATED_ANCHOR_MAX_MEAN_DEVIATION = 15.0
UNANCHORED_SEVERE_DEVIATION_SLASH_THRESHOLD = 40.0

PUBLIC_CLAIM_LIMIT_PER_MIN = 60
PUBLIC_ANCHOR_LIMIT_PER_MIN = 20

_CLAIM_RATE_LIMITER = ServerRateLimiter(
    max_requests=PUBLIC_CLAIM_LIMIT_PER_MIN,
    window_seconds=60.0,
    max_clients=1024,
)
_ANCHOR_RATE_LIMITER = ServerRateLimiter(
    max_requests=PUBLIC_ANCHOR_LIMIT_PER_MIN,
    window_seconds=60.0,
    max_clients=1024,
)


def _normalize_pubkey(raw: Any) -> Optional[str]:
    """Return canonical lowercase 64-hex Ed25519 pubkey or None if invalid."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    return cleaned if _PUBKEY_HEX_RE.match(cleaned) else None


def resolve_trusted_worker_pubkeys() -> frozenset[str]:
    """Resolve sovereign trust-anchor Ed25519 pubkeys (allowlist, local node key, Genesis key)."""
    trusted: set[str] = set()

    raw_allowlist = settings.CREDENCE_TRUSTED_WORKER_PUBKEYS or os.getenv("CREDENCE_TRUSTED_WORKER_PUBKEYS", "")
    if isinstance(raw_allowlist, str) and raw_allowlist.strip():
        for token in raw_allowlist.split(","):
            norm = _normalize_pubkey(token)
            if norm:
                trusted.add(norm)

    genesis_norm = _normalize_pubkey(GENESIS_NODE_PUBLIC_KEY_HEX)
    if genesis_norm:
        trusted.add(genesis_norm)

    try:
        node_norm = _normalize_pubkey(load_or_create_node_identity().public_key_hex)
        if node_norm:
            trusted.add(node_norm)
    except Exception:
        pass

    return frozenset(trusted)


def is_graduated_volunteer_anchor(worker_record: Optional[WorkerRecord]) -> bool:
    """Return True iff worker_record meets the concordant veteran volunteer graduation bar."""
    if worker_record is None:
        return False
    if worker_record.consensus_evaluations_count < GRADUATED_ANCHOR_MIN_EVALUATIONS:
        return False
    if worker_record.quality_score < GRADUATED_ANCHOR_MIN_QUALITY:
        return False
    if worker_record.divergence_slashes_count != 0 or worker_record.grounding_rejections_count != 0:
        return False
    mean_dev = abs(float(worker_record.median_deviations_sum)) / max(1, worker_record.consensus_evaluations_count)
    return mean_dev <= GRADUATED_ANCHOR_MAX_MEAN_DEVIATION


def is_trusted_consensus_anchor(
    worker_pubkey: str,
    worker_record: Optional[WorkerRecord] = None,
    *,
    is_operator_submission: bool = False,
    trusted_pubkeys: Optional[frozenset[str]] = None,
) -> bool:
    """Return True iff a worker/submission qualifies as an authoritative mempool trust anchor."""
    if is_operator_submission:
        return True
    norm_pk = _normalize_pubkey(worker_pubkey)
    if not norm_pk:
        return False
    active_trusted = trusted_pubkeys if trusted_pubkeys is not None else resolve_trusted_worker_pubkeys()
    if norm_pk in active_trusted:
        return True
    return is_graduated_volunteer_anchor(worker_record)


def classify_trusted_participants(
    completed_workers: List[str],
    completed_models: List[str],
    staged_by_pubkey: Dict[str, Dict[str, Any]],
    worker_by_pubkey: Dict[str, WorkerRecord],
    trusted_pubkeys: frozenset[str],
) -> Tuple[set[str], set[str]]:
    """Return (trusted_worker_pubkeys, trusted_model_families) among completed job participants."""
    trusted_workers: set[str] = set()
    trusted_models: set[str] = set()
    for idx, pk in enumerate(completed_workers):
        entry = staged_by_pubkey.get(pk)
        entry_is_op = bool(entry.get("is_operator_submission", False)) if entry else False
        if is_trusted_consensus_anchor(
            pk,
            worker_by_pubkey.get(pk),
            is_operator_submission=entry_is_op,
            trusted_pubkeys=trusted_pubkeys,
        ):
            trusted_workers.add(pk)
            family = str(entry.get("model_family") or "") if entry else ""
            if not family and idx < len(completed_models):
                family = str(completed_models[idx])
            if family:
                trusted_models.add(family)
    return trusted_workers, trusted_models


def is_job_claimable_by_worker(
    *,
    is_consensus_ready: bool,
    worker_pubkey: str,
    model_family: str,
    caller_is_trusted: bool,
    effective_quorum: int,
    quorum_met: bool,
    leases: List[Dict[str, Any]],
    completed_workers: List[str],
    completed_models: List[str],
    staged_by_pubkey: Dict[str, Dict[str, Any]],
    worker_by_pubkey: Dict[str, WorkerRecord],
    trusted_pubkeys: frozenset[str],
) -> bool:
    """Evaluate claim eligibility with anti-lockout trust-anchor rescue and bounded unanchored staging."""
    if is_consensus_ready:
        return False
    if worker_pubkey in completed_workers:
        return False
    if any(entry.get("worker_pubkey") == worker_pubkey for entry in leases):
        return False

    trusted_completed_workers, trusted_completed_models = classify_trusted_participants(
        completed_workers=completed_workers,
        completed_models=completed_models,
        staged_by_pubkey=staged_by_pubkey,
        worker_by_pubkey=worker_by_pubkey,
        trusted_pubkeys=trusted_pubkeys,
    )
    has_trusted_anchor_submitted = bool(trusted_completed_workers)
    trusted_lease_models = {
        str(entry.get("model_family") or "")
        for entry in leases
        if entry.get("worker_pubkey")
        and is_trusted_consensus_anchor(
            str(entry["worker_pubkey"]),
            worker_by_pubkey.get(str(entry["worker_pubkey"])),
            trusted_pubkeys=trusted_pubkeys,
        )
    }

    if caller_is_trusted:
        if not has_trusted_anchor_submitted:
            # Anti-lockout rescue: Sybils cannot block a trusted anchor by pre-filling quorum or family slots
            return model_family not in trusted_completed_models and model_family not in trusted_lease_models
        if quorum_met or model_family in completed_models:
            return False
        return not any(entry.get("model_family") == model_family for entry in leases)

    # Unanchored newcomer: bound staged + leased unanchored slots per job to effective_quorum
    unanchored_completed = len(set(completed_workers) - trusted_completed_workers)
    unanchored_leased = sum(
        1
        for entry in leases
        if entry.get("worker_pubkey")
        and not is_trusted_consensus_anchor(
            str(entry["worker_pubkey"]),
            worker_by_pubkey.get(str(entry["worker_pubkey"])),
            trusted_pubkeys=trusted_pubkeys,
        )
    )
    if unanchored_completed + unanchored_leased >= effective_quorum:
        return False
    if quorum_met or model_family in completed_models:
        return False
    return not any(entry.get("model_family") == model_family for entry in leases)


def has_submit_family_conflict(
    *,
    worker_pubkey: str,
    model_family: str,
    caller_is_trusted: bool,
    completed_workers: List[str],
    completed_models: List[str],
    staged_by_pubkey: Dict[str, Dict[str, Any]],
    worker_by_pubkey: Dict[str, WorkerRecord],
    trusted_pubkeys: frozenset[str],
) -> bool:
    """Return True iff submitting worker_pubkey/model_family violates duplicate-pass rules."""
    if worker_pubkey in completed_workers:
        return True
    if model_family not in completed_models:
        return False
    if not caller_is_trusted:
        return True
    _, trusted_completed_models = classify_trusted_participants(
        completed_workers=completed_workers,
        completed_models=completed_models,
        staged_by_pubkey=staged_by_pubkey,
        worker_by_pubkey=worker_by_pubkey,
        trusted_pubkeys=trusted_pubkeys,
    )
    return model_family in trusted_completed_models


def reset_public_claim_rate_limit() -> None:
    """Clear all per-IP public claim sliding-window buckets (for hermetic test isolation)."""
    _CLAIM_RATE_LIMITER.reset()


def check_public_claim_rate_limit(request: Request) -> bool:
    """Enforce per-IP sliding-window claim rate limit (60/min) for unanchored workers."""
    client_key = compute_rate_limit_key(extract_client_ip(request))
    allowed, _ = _CLAIM_RATE_LIMITER.check_and_record(client_id=client_key)
    return allowed


def reset_public_anchor_rate_limit() -> None:
    """Clear all per-IP public verify_and_anchor sliding-window buckets (for hermetic test isolation)."""
    _ANCHOR_RATE_LIMITER.reset()


def check_public_anchor_rate_limit(request: Optional[Any]) -> bool:
    """Enforce per-IP sliding-window anchor rate limit (20/min) for unauthenticated remote MCP callers."""
    client_ip = extract_client_ip(request) if request is not None else "unknown"
    client_key = compute_rate_limit_key(client_ip)
    allowed, _ = _ANCHOR_RATE_LIMITER.check_and_record(client_id=client_key)
    return allowed
