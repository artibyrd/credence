"""REST API Handlers for Credence Domain Reputation & Redemption Appeals."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import col, select
from starlette.responses import JSONResponse

from credence.db import get_async_session, init_db
from credence.feeds.reputation import get_domain_quarantine_list, normalize_domain
from credence.ingestion.security import is_safe_url
from credence.models import AuditJob, DomainReputation
from credence.server.middleware.security import _check_admin_auth

logger = logging.getLogger("credence.server.api")

_APPEALABLE_STATUSES: frozenset[str] = frozenset({"PROBATIONARY_RECOVERY", "QUARANTINED_PROBATION"})


async def api_rankings_domains(request: Any) -> Any:
    """REST API: Query Domain Credence Index (DCI) rankings."""
    from dataclasses import asdict

    from credence.subjects.analytics import get_domain_leaderboard

    cat = request.query_params.get("category", "best")
    try:
        limit = min(int(request.query_params.get("limit", 50)), 100)
    except ValueError:
        limit = 50

    await init_db()
    async with get_async_session() as s:
        ranks = await get_domain_leaderboard(s, category=cat, limit=limit)
        return JSONResponse({"category": cat, "total": len(ranks), "rankings": [asdict(r) for r in ranks]})


async def api_domain_reputation(request: Any) -> Any:
    """REST API: Strictly read-only lookup of domain-level reputation and BuzzFeed Doctrine standing."""
    raw_domain = request.path_params.get("domain", "")
    clean_domain = normalize_domain(raw_domain)
    if not clean_domain:
        return JSONResponse({"error": "Domain required"}, status_code=400)

    await init_db()
    async with get_async_session() as session:
        stmt = select(DomainReputation).where(DomainReputation.domain == clean_domain)
        record = (await session.exec(stmt)).first()
        if record is not None:
            return JSONResponse(record.model_dump(mode="json"))

        return JSONResponse(
            {
                "domain": clean_domain,
                "status": "UNAUDITED",
                "reputation_score": None,
                "audits_count": 0,
                "clean_audits_count": 0,
                "deceptive_audits_count": 0,
                "consecutive_clean_count": 0,
                "consecutive_deceptive_count": 0,
                "is_sentinel": False,
                "polling_backoff_factor": 1.0,
                "distinct_clean_subjects_json": "[]",
                "redemption_progress_pct": 0.0,
                "first_seen_at": None,
                "last_audited_at": None,
                "quarantined_at": None,
                "graduated_at": None,
            }
        )


async def api_domain_quarantine(request: Any) -> Any:
    """REST API: List all currently quarantined or suspicious domains with exponential backoff."""
    await init_db()
    async with get_async_session() as session:
        quarantined = await get_domain_quarantine_list(session)
        return JSONResponse({"total_quarantined": len(quarantined), "quarantined_domains": quarantined})


async def api_domain_appeal(request: Any) -> Any:
    """REST API: Operator-gated BuzzFeed News Doctrine appeal that enqueues a real AuditJob."""
    if not bool(_check_admin_auth(request)):
        return JSONResponse(
            {"error": "Unauthorized: Administrator authentication required to file a domain appeal"},
            status_code=401,
        )

    raw_domain = request.path_params.get("domain", "")
    clean_domain = normalize_domain(raw_domain)
    if not clean_domain:
        return JSONResponse({"error": "Domain required"}, status_code=400)

    body: dict[str, Any] = {}
    try:
        parsed_body = await request.json()
        if isinstance(parsed_body, dict):
            body = parsed_body
    except Exception:
        body = {}

    requested_url = body.get("url")
    if requested_url is not None:
        if not isinstance(requested_url, str) or not requested_url.strip():
            return JSONResponse({"error": "Invalid appeal 'url' field"}, status_code=400)
        appeal_url = requested_url.strip()
        if normalize_domain(appeal_url) != clean_domain:
            return JSONResponse(
                {"error": f"Appeal URL must belong to target domain '{clean_domain}'"},
                status_code=400,
            )
    else:
        appeal_url = f"https://{clean_domain}/"

    if not is_safe_url(appeal_url, allow_local=False):
        return JSONResponse({"error": "Appeal URL blocked by SSRF security policy"}, status_code=400)

    await init_db()
    async with get_async_session() as session:
        stmt = select(DomainReputation).where(DomainReputation.domain == clean_domain)
        record = (await session.exec(stmt)).first()
        if record is None or record.status not in _APPEALABLE_STATUSES:
            return JSONResponse(
                {"error": f"Domain '{clean_domain}' is not currently quarantined and cannot be appealed"},
                status_code=404,
            )

        existing_job = (
            await session.exec(
                select(AuditJob).where(
                    AuditJob.url == appeal_url,
                    col(AuditJob.status).in_(["pending", "claimed"]),
                )
            )
        ).first()

        if existing_job is not None:
            job = existing_job
        else:
            job = AuditJob(
                job_id=str(uuid.uuid4()),
                url=appeal_url,
                content_sha256="",
                normalized_text="",
                priority=1,
                target_quorum=1,
                is_operator_enqueued=True,
                status="pending",
            )
            session.add(job)
            await session.commit()
            await session.refresh(job)

        return JSONResponse(
            {
                "domain": record.domain,
                "status": record.status,
                "reputation_score": record.reputation_score,
                "appeal_status": "ENQUEUED",
                "job_id": job.job_id,
                "appeal_url": job.url,
                "doctrine": "The BuzzFeed News Doctrine (Asymmetric Epistemic Recovery)",
            }
        )
