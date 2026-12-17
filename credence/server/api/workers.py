"""Volunteer Worker Leaderboard, Contributor Dossiers & Vector SVG Badges.

Governed by the 1,000-LOC anti-god-file safety rail (~500 LOC soft trigger), inv-dense-workstation-viewport,
and inv-unified-merit-and-attestation.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from sqlmodel import desc, select
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from credence.db import get_async_session
from credence.mesh.worker_badges import generate_worker_profile_badge_svg
from credence.models import Audit, Snapshot, WorkerRecord, public_audit_clause, utc_now

_PUBKEY_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def compute_token_savings(tokens_count: int) -> float:
    """Calculate estimated dollar savings for the network based on tokens donated."""
    # Blended baseline of $0.34 per 1M tokens (Gemini Flash reference)
    return round((tokens_count / 1_000_000.0) * 0.34, 4)


def compute_worker_quality_score(
    total_completed: int,
    bounties_cleared: int,
    grounded_violations: int,
    first_seen: datetime,
    grounding_rejections: int = 0,
    divergence_slashes: int = 0,
) -> float:
    """Compute quality score Q_w (0.10 to 1.00) incorporating grounding accuracy and slashing."""
    now = utc_now()
    if first_seen.tzinfo is None:
        first_seen = first_seen.replace(tzinfo=timezone.utc)
    longevity_days = max(0.1, (now - first_seen).total_seconds() / 86400.0)

    vol_factor = min(1.0, bounties_cleared / 50.0)
    total_attempts = max(1, total_completed + grounding_rejections)
    ground_accuracy = total_completed / total_attempts if total_completed > 0 else 0.0
    rejection_penalty = min(0.60, grounding_rejections * 0.15)
    divergence_penalty = min(0.50, max(0, divergence_slashes) * 0.20)
    long_factor = min(1.0, longevity_days / 14.0)

    base = 0.50 + (0.25 * vol_factor) + (0.15 * ground_accuracy) + (0.10 * long_factor)
    score = base - rejection_penalty - divergence_penalty
    return round(min(1.0, max(0.10, score)), 2)


async def api_workers_leaderboard(request: Request) -> JSONResponse:
    """GET /api/workers/leaderboard: Retrieve ranked list of volunteer compute contributors."""
    params = request.query_params
    search = params.get("search", "").strip().lower()
    family_filter = params.get("family", "").strip().lower()
    try:
        limit = min(100, max(1, int(params.get("limit", 50))))
        offset = max(0, int(params.get("offset", 0)))
    except ValueError:
        return JSONResponse({"error": "Invalid limit or offset query parameter"}, status_code=400)

    async with get_async_session() as session:
        statement = select(WorkerRecord).order_by(
            desc(WorkerRecord.tokens_donated), desc(WorkerRecord.bounties_cleared)
        )
        workers = (await session.exec(statement)).all()

        filtered = []
        for w in workers:
            if search and (search not in w.worker_alias.lower() and search not in w.worker_pubkey.lower()):
                continue
            if family_filter and family_filter != "all" and family_filter not in w.model_family.lower():
                continue

            badges_list = json.loads(w.badges_unlocked_json or "[]")
            q_score = compute_worker_quality_score(
                w.total_completed,
                w.bounties_cleared,
                w.grounded_violations_count,
                w.first_seen,
                w.grounding_rejections_count,
                w.divergence_slashes_count,
            )
            filtered.append(
                {
                    "worker_pubkey": w.worker_pubkey,
                    "worker_alias": w.worker_alias,
                    "model_family": w.model_family,
                    "model_slug": w.model_slug,
                    "total_completed": w.total_completed,
                    "bounties_cleared": w.bounties_cleared,
                    "tokens_donated": w.tokens_donated,
                    "tokens_saved_usd": compute_token_savings(w.tokens_donated),
                    "quality_score": q_score,
                    "grounding_rejections_count": w.grounding_rejections_count,
                    "divergence_slashes_count": w.divergence_slashes_count,
                    "badges_count": len(badges_list),
                    "badges": badges_list,
                    "last_seen": w.last_seen.isoformat(),
                    "first_seen": w.first_seen.isoformat(),
                }
            )

        paginated = filtered[offset : offset + limit]
        return JSONResponse(
            {
                "total_workers": len(filtered),
                "limit": limit,
                "offset": offset,
                "workers": paginated,
            }
        )


async def api_worker_dossier(request: Request) -> JSONResponse:
    """GET /api/worker/{pubkey}: Retrieve complete contributor dossier and audit history."""
    pubkey = request.path_params.get("pubkey", "").strip().lower()
    if not pubkey or not _PUBKEY_HEX_RE.match(pubkey):
        return JSONResponse({"error": "Invalid or missing 64-hex worker pubkey"}, status_code=400)

    async with get_async_session() as session:
        worker = (await session.exec(select(WorkerRecord).where(WorkerRecord.worker_pubkey == pubkey))).first()
        if not worker:
            return JSONResponse({"error": "Worker not found"}, status_code=404)

        badges_list = json.loads(worker.badges_unlocked_json or "[]")
        q_score = compute_worker_quality_score(
            worker.total_completed,
            worker.bounties_cleared,
            worker.grounded_violations_count,
            worker.first_seen,
            worker.grounding_rejections_count,
            worker.divergence_slashes_count,
        )

        audit_stmt = (
            select(Audit)
            .where(
                public_audit_clause(),
                Audit.node_pubkey == worker.worker_pubkey,
                Audit.evaluation_method == "worker_volunteer_mempool",
            )
            .order_by(desc(Audit.audited_at))
            .limit(10)
        )
        audits_raw = (await session.exec(audit_stmt)).all()

        if not audits_raw and worker.bounties_cleared == 0:
            fallback_stmt = (
                select(Audit)
                .where(public_audit_clause(), Audit.node_pubkey == worker.worker_pubkey)
                .order_by(desc(Audit.audited_at))
                .limit(10)
            )
            audits_raw = (await session.exec(fallback_stmt)).all()

        recent_audits = []
        for a in audits_raw:
            snap = (await session.exec(select(Snapshot).where(Snapshot.id == a.snapshot_id))).first()
            recent_audits.append(
                {
                    "url": snap.url if snap else "unknown",
                    "content_sha256": a.content_sha256,
                    "suspicion_score": a.suspicion_score,
                    "classification": a.classification,
                    "audited_at": a.audited_at.isoformat(),
                    "node_signature": a.node_signature,
                }
            )

        return JSONResponse(
            {
                "worker_pubkey": worker.worker_pubkey,
                "worker_alias": worker.worker_alias,
                "model_family": worker.model_family,
                "model_slug": worker.model_slug,
                "total_completed": worker.total_completed,
                "bounties_cleared": worker.bounties_cleared,
                "tokens_donated": worker.tokens_donated,
                "tokens_saved_usd": compute_token_savings(worker.tokens_donated),
                "quality_score": q_score,
                "grounding_rejections_count": worker.grounding_rejections_count,
                "divergence_slashes_count": worker.divergence_slashes_count,
                "badges": badges_list,
                "first_seen": worker.first_seen.isoformat(),
                "last_seen": worker.last_seen.isoformat(),
                "recent_audits": recent_audits,
                "embed_badge_url": f"/api/badge/worker/{worker.worker_pubkey}.svg",
            }
        )


async def api_worker_badge_svg(request: Request) -> Response:
    """GET /api/badge/worker/{pubkey}: Return dynamic vector SVG badge for worker."""
    pubkey = request.path_params.get("pubkey", "").replace(".svg", "").strip().lower()
    if not _PUBKEY_HEX_RE.match(pubkey):
        return JSONResponse({"error": "Invalid 64-hex worker pubkey"}, status_code=400)

    style = request.query_params.get("style", "shield")
    theme = request.query_params.get("theme", "dark")

    async with get_async_session() as session:
        worker = (await session.exec(select(WorkerRecord).where(WorkerRecord.worker_pubkey == pubkey))).first()
        if not worker:
            worker = WorkerRecord(
                worker_pubkey=pubkey,
                worker_alias=f"worker-{pubkey[:8]}",
                total_completed=0,
                bounties_cleared=0,
            )

        svg = generate_worker_profile_badge_svg(worker, style=style, theme=theme)
        return Response(
            content=svg,
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=60, s-maxage=60"},
        )
