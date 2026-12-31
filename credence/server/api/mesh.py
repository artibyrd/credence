"""REST API Handlers for Credence Mesh Telemetry & Operator Attestation Ingestion."""

from __future__ import annotations

import json
import logging
import re
from datetime import timedelta, timezone
from typing import Any
from urllib.parse import unquote, urlparse

from sqlmodel import col, select
from starlette.responses import JSONResponse

from credence.db import get_async_session, init_db
from credence.identity import verify_audit_signature
from credence.ingestion.security import is_safe_url
from credence.models import NON_AUTHORITATIVE_AUDIT_METHODS, Audit, Snapshot, Violation, utc_now
from credence.pipeline.schemas import AuditReport
from credence.pipeline.scoring import validate_score_and_classification_consistency
from credence.server.api.queue_guards import validate_violation_safety
from credence.server.middleware.security import _check_admin_auth
from credence.server.middleware.telemetry import global_telemetry

logger = logging.getLogger("credence.server.api")

MAX_MESH_BATCH_SIZE = 50
MAX_FUTURE_ATTESTATION_SKEW = timedelta(minutes=5)
MAX_PAST_ATTESTATION_AGE = timedelta(days=365)

_MESH_SUBMIT_UNAUTH_ERROR = (
    "Unauthorized: Direct mesh attestation submission requires operator authentication. "
    "Volunteer and anonymous contributors must use the quorum-enforced Open Epistemic Mempool "
    "(/api/queue/claim -> /api/queue/submit)."
)

_CANONICAL_EVALUATION_METHODS: frozenset[str] = frozenset(
    {
        "fastmcp_in_chat_verified",
        "llm_multi_agent",
        "mesh_contributed",
        "offline_structural_heuristic",
        "worker_volunteer_mempool",
    }
)
_LLM_MULTI_AGENT_METHOD_RE = re.compile(r"^llm_multi_agent_[a-zA-Z0-9._:/-]{1,64}$")
_HEURISTIC_VERSIONED_METHOD_RE = re.compile(r"^offline_structural_heuristic@v[0-9]+\.[0-9]+\.[0-9]+$")


def _is_canonical_evaluation_method(method: str | None) -> bool:
    """Return True iff evaluation_method is an allowlisted canonical authoritative method."""
    if not method or not isinstance(method, str):
        return False
    cleaned = method.strip()
    if not cleaned or ".." in cleaned or cleaned in NON_AUTHORITATIVE_AUDIT_METHODS:
        return False
    if cleaned in _CANONICAL_EVALUATION_METHODS:
        return True
    if _LLM_MULTI_AGENT_METHOD_RE.fullmatch(cleaned) is not None:
        return True
    if _HEURISTIC_VERSIONED_METHOD_RE.fullmatch(cleaned) is not None:
        return True
    return False


async def api_mesh_stats(request: Any) -> Any:
    """REST API: Retrieve comprehensive Node & P2P Mesh health, SRE vitals, and scored pages analytics."""
    from credence.mesh.stats import compute_mesh_stats

    await init_db()
    snapshot = global_telemetry.get_snapshot()
    async with get_async_session() as s:
        stats = await compute_mesh_stats(s, telemetry_snapshot=snapshot)
        return JSONResponse(stats)


async def api_mesh_network_health(request: Any) -> Any:
    """REST API: Retrieve Whole-Mesh Network Health, 13-node Watts-Strogatz topology, and Byzantine quorum metrics."""
    from credence.mesh.stats import compute_network_mesh_health

    await init_db()
    async with get_async_session() as s:
        health = await compute_network_mesh_health(s)
        return JSONResponse(health)


async def _adopt_mesh_attestation_payload(data: Any) -> JSONResponse:
    """Validate and adopt a single signed AuditReport payload after operator auth has been verified."""
    try:
        report = AuditReport.model_validate(data)
    except Exception as e:
        return JSONResponse({"error": f"Invalid audit report payload: {e}"}, status_code=400)

    # Invariant 1: SSRF & Untrusted Ingestion Boundary Defense
    if not is_safe_url(report.url):
        logger.warning("SSRF rejection on mesh gate: %s", report.url)
        return JSONResponse({"error": "SSRF violation: target URL blocked by node policy"}, status_code=422)

    # Invariant 2: RFC 8785 Canonical JSON & Ed25519 Signature Verification
    if not report.node_pubkey or not report.node_signature:
        return JSONResponse(
            {"error": "Cryptographic violation: attestation missing Ed25519 signature or node_pubkey"},
            status_code=422,
        )

    if not verify_audit_signature(report):
        logger.warning("Invalid Ed25519 signature on submission for %s from %s...", report.url, report.node_pubkey[:16])
        return JSONResponse(
            {"error": "Cryptographic violation: signature mismatch over RFC 8785 canonical bytes"},
            status_code=422,
        )

    # Invariant 3: Verbatim Grounding & XSS / Unsafe Markup Defense
    xss_err = validate_violation_safety(report.violations)
    if xss_err:
        return JSONResponse({"error": f"Security violation: {xss_err}"}, status_code=422)

    # Invariant 4: Epistemic Score & Classification Consistency
    score_err = validate_score_and_classification_consistency(
        violations=report.violations,
        suspicion_score=report.suspicion_score,
        classification=report.classification,
        is_satire=report.is_satire,
    )
    if score_err:
        return JSONResponse({"error": f"Epistemic consistency violation: {score_err}"}, status_code=422)

    # Invariant 5: Temporal Skew Bounds (±5 min future, 365 days past)
    now = utc_now()
    audited_at = report.audited_at
    if audited_at.tzinfo is None:
        audited_at = audited_at.replace(tzinfo=timezone.utc)
    else:
        audited_at = audited_at.astimezone(timezone.utc)

    if audited_at > now + MAX_FUTURE_ATTESTATION_SKEW:
        return JSONResponse(
            {"error": "Timestamp violation: audited_at cannot be more than 5 minutes in the future"},
            status_code=422,
        )
    if audited_at < now - MAX_PAST_ATTESTATION_AGE:
        return JSONResponse(
            {"error": "Timestamp violation: audited_at is outside the allowed 365-day historical window"},
            status_code=422,
        )

    # Invariant 6: Canonical Evaluation Method Allowlisting
    eval_method = (report.evaluation_method or "").strip()
    if not _is_canonical_evaluation_method(eval_method):
        return JSONResponse(
            {
                "error": f"Evaluation method violation: unsupported or non-authoritative evaluation_method '{eval_method}'"
            },
            status_code=422,
        )

    # Inoculate into SQLite database
    async with get_async_session() as session:
        stmt = select(Snapshot).where(col(Snapshot.url) == report.url).order_by(col(Snapshot.captured_at).desc())
        existing_snap = (await session.exec(stmt)).first()

        if existing_snap and existing_snap.id is not None:
            snap_id = existing_snap.id
        else:
            clean_title = getattr(report, "title", None)
            if not clean_title or clean_title.startswith("Mesh Submission:") or clean_title.startswith("http"):
                try:
                    slug_part = (
                        clean_title.replace("Mesh Submission:", "").strip() if clean_title else ""
                    ) or report.url
                    slug = urlparse(slug_part).path.rstrip("/").split("/")[-1]
                    if "." in slug:
                        slug = slug.rsplit(".", 1)[0]
                    if slug and len(slug) > 2:
                        clean_title = unquote(slug).replace("-", " ").replace("_", " ").strip().title()
                    else:
                        clean_title = f"Article from {urlparse(report.url).netloc}"
                except Exception:
                    clean_title = "Audited Article"

            new_snap = Snapshot(
                url=report.url,
                site_name=urlparse(report.url).netloc or "mesh-contributed",
                content_sha256=report.content_sha256,
                simhash_64=report.simhash_64,
                title=clean_title,
                word_count=len(report.violations) * 50,
            )
            session.add(new_snap)
            await session.commit()
            await session.refresh(new_snap)
            if new_snap.id is None:
                return JSONResponse({"error": "Failed to persist snapshot record"}, status_code=500)
            snap_id = new_snap.id

        audit_record = Audit(
            snapshot_id=snap_id,
            audited_at=audited_at,
            content_sha256=report.content_sha256,
            suspicion_score=report.suspicion_score,
            suspicion_density=report.suspicion_density,
            confidence_score=report.confidence_score,
            classification=report.classification,
            is_satire=report.is_satire,
            content_type=report.content_type or "NEWS_ARTICLE",
            satire_notes=report.satire_notes,
            node_pubkey=report.node_pubkey,
            node_signature=report.node_signature,
            taxonomies_used_json=json.dumps(report.taxonomies_used),
            quota_preserved=report.quota_preserved,
            evaluation_method=eval_method,
            evaluation_model=report.evaluation_model,
        )
        session.add(audit_record)
        await session.commit()
        await session.refresh(audit_record)
        if audit_record.id is None:
            return JSONResponse({"error": "Failed to persist audit record"}, status_code=500)

        for v in report.violations:
            vr = Violation(
                audit_id=audit_record.id,
                rule_id=v.rule_id,
                rule_uri=v.rule_uri,
                domain=v.domain,
                cluster_id=v.cluster_id,
                severity=v.severity,
                confidence=v.confidence,
                quote_or_element=v.quote_or_element,
                reasoning=v.reasoning,
                line_or_selector=v.line_or_selector,
            )
            session.add(vr)
        await session.commit()

    logger.info(
        "Adopted mesh attestation for %s (Score: %s pts, Pubkey: %s...)",
        report.url,
        report.suspicion_score,
        report.node_pubkey[:16],
    )
    return JSONResponse(
        {
            "status": "adopted",
            "url": report.url,
            "content_sha256": report.content_sha256,
            "suspicion_score": report.suspicion_score,
            "node_pubkey": report.node_pubkey,
        },
        status_code=200,
    )


async def api_mesh_submit_attestation(request: Any) -> Any:
    """Operator-Gated REST Ingestion Gate: Verify and adopt a signed AuditReport into SQLite."""
    if not bool(_check_admin_auth(request)):
        return JSONResponse({"error": _MESH_SUBMIT_UNAUTH_ERROR}, status_code=401)

    await init_db()
    try:
        data = await request.json()
    except Exception as e:
        return JSONResponse({"error": f"Invalid audit report payload: {e}"}, status_code=400)

    return await _adopt_mesh_attestation_payload(data)


async def api_mesh_submit_batch(request: Any) -> Any:
    """Operator-Gated REST Batch Ingestion Gate: Adopt up to MAX_MESH_BATCH_SIZE signed AuditReports."""
    if not bool(_check_admin_auth(request)):
        return JSONResponse({"error": _MESH_SUBMIT_UNAUTH_ERROR}, status_code=401)

    await init_db()

    try:
        body = await request.json()
        if isinstance(body, dict):
            raw_items = body.get("attestations") if "attestations" in body else body.get("reports")
            items = [body] if raw_items is None else raw_items
        elif isinstance(body, list):
            items = body
        else:
            return JSONResponse({"error": "Invalid batch payload format"}, status_code=400)
    except Exception as e:
        return JSONResponse({"error": f"Failed to parse JSON body: {e}"}, status_code=400)

    if not isinstance(items, list):
        return JSONResponse({"error": "Batch attestations must be a JSON list"}, status_code=400)

    if len(items) > MAX_MESH_BATCH_SIZE:
        return JSONResponse(
            {"error": f"Batch size {len(items)} exceeds maximum allowed limit ({MAX_MESH_BATCH_SIZE})"},
            status_code=400,
        )

    accepted = 0
    rejected = 0
    errors: list[dict[str, Any]] = []

    for idx, item in enumerate(items):
        resp = await _adopt_mesh_attestation_payload(item)
        if resp.status_code == 200:
            accepted += 1
        else:
            rejected += 1
            try:
                err_data = json.loads(bytes(resp.body).decode("utf-8"))
            except Exception:
                err_data = {"error": "Unknown error"}
            item_url = item.get("url") if isinstance(item, dict) else None
            errors.append({"index": idx, "url": item_url, "error": err_data.get("error")})

    return JSONResponse(
        {
            "total": len(items),
            "accepted": accepted,
            "rejected": rejected,
            "errors": errors,
        },
        status_code=200 if rejected == 0 else 207,
    )
