"""REST API Handlers for Credence Server."""

from __future__ import annotations

import logging
import math
from typing import Any

from sqlmodel import col, func, select
from starlette.responses import JSONResponse

from credence.config import CostProfile
from credence.db import get_async_session, init_db
from credence.models import FeedItem, FeedSubscription
from credence.server.middleware.security import _check_admin_auth

logger = logging.getLogger("credence.server.api")


def _parse_int_param(
    raw: Any,
    name: str,
    *,
    default: int,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Parse an integer request parameter strictly (rejecting booleans and non-numeric values)."""
    if raw is None or raw == "":
        val = default
    elif isinstance(raw, bool):
        raise ValueError(f"Invalid '{name}': expected integer, got boolean")
    else:
        try:
            val = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid '{name}': expected integer") from exc
    if min_value is not None and val < min_value:
        raise ValueError(f"Invalid '{name}': must be >= {min_value}")
    if max_value is not None:
        val = min(val, max_value)
    return val


def _parse_float_param(
    raw: Any,
    name: str,
    *,
    default: float,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    """Parse a finite floating-point request parameter strictly."""
    if raw is None or raw == "":
        val = default
    elif isinstance(raw, bool):
        raise ValueError(f"Invalid '{name}': expected float, got boolean")
    else:
        try:
            val = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid '{name}': expected number") from exc
    if not math.isfinite(val):
        raise ValueError(f"Invalid '{name}': must be a finite number")
    if min_value is not None and val < min_value:
        raise ValueError(f"Invalid '{name}': must be >= {min_value}")
    if max_value is not None and val > max_value:
        raise ValueError(f"Invalid '{name}': must be <= {max_value}")
    return val


def _parse_optional_cost_profile(raw: Any) -> CostProfile | None:
    """Parse an optional CostProfile enum value strictly."""
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ValueError("Invalid 'profile': expected profile name string")
    try:
        return CostProfile(raw.strip().lower())
    except ValueError as exc:
        valid = ", ".join(p.value for p in CostProfile)
        raise ValueError(f"Invalid 'profile' '{raw}'. Valid profiles: {valid}") from exc


async def api_sifter_status(request: Any) -> Any:
    """REST API: Get current sifter daemon status and telemetry."""

    from credence.feeds.sifter import get_sifter_status

    await init_db()
    async with get_async_session() as session:
        status = await get_sifter_status(session)
        return JSONResponse(status)
    return JSONResponse({"status": "unavailable"}, status_code=500)


async def api_sifter_cycle(request: Any) -> Any:
    """REST API: Trigger an immediate sifting cycle (Admin Gated)."""
    if not bool(_check_admin_auth(request)):
        return JSONResponse(
            {"error": "Unauthorized: Administrator authentication required to trigger sifter cycle"},
            status_code=401,
        )

    from credence.feeds.sifter import run_sifting_cycle

    await init_db()
    async with get_async_session() as session:
        summary = await run_sifting_cycle(session)
        return JSONResponse(
            {
                "status": "completed",
                "summary": {
                    "total_feeds_polled": summary.total_feeds_polled,
                    "feeds_unmodified_304": summary.feeds_unmodified_304,
                    "new_items_discovered": summary.new_items_discovered,
                    "items_adopted_from_mesh": summary.items_adopted_from_mesh,
                    "items_evaluated_locally": summary.items_evaluated_locally,
                    "tokens_saved_total": summary.tokens_saved_total,
                },
            }
        )
    return JSONResponse({"error": "Database session unavailable"}, status_code=500)


async def api_feeds_stream(request: Any) -> Any:
    """REST API: Stream recent feed items."""
    try:
        limit = _parse_int_param(request.query_params.get("limit"), "limit", default=30, min_value=1, max_value=100)
    except ValueError as err:
        return JSONResponse({"error": str(err)}, status_code=400)
    await init_db()
    async with get_async_session() as session:
        stmt = (
            select(FeedItem, FeedSubscription)
            .join(FeedSubscription, col(FeedItem.feed_id) == col(FeedSubscription.id), isouter=True)
            .order_by(col(FeedItem.discovered_at).desc())
            .limit(limit)
        )
        results = (await session.exec(stmt)).all()
        items = []
        for item, sub in results:
            items.append(
                {
                    "id": item.id,
                    "url": item.item_url,
                    "title": item.title,
                    "feed_title": sub.title if sub else "",
                    "feed_url": sub.feed_url if sub else "",
                    "subject": item.subject_id,
                    "processing_status": item.processing_status,
                    "is_sentinel": bool(sub.is_sentinel if sub else False),
                    "published_at": item.published_at.isoformat() if item.published_at else None,
                    "discovered_at": item.discovered_at.isoformat() if item.discovered_at else None,
                }
            )
        return JSONResponse({"items": items, "count": len(items)})
    return JSONResponse({"items": [], "count": 0})


async def api_roots_expand(request: Any) -> Any:
    """REST API: Trigger autonomous root expansion from cited domains (Admin Gated)."""
    if not bool(_check_admin_auth(request)):
        return JSONResponse(
            {"error": "Unauthorized: Administrator authentication required to expand roots"},
            status_code=401,
        )

    from dataclasses import asdict

    from credence.feeds.roots import expand_roots

    body = {}
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
    if not isinstance(body, dict):
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
    try:
        max_sources = _parse_int_param(
            body.get("max_sources", request.query_params.get("max_sources")),
            "max_sources",
            default=5,
            min_value=1,
            max_value=50,
        )
    except ValueError as err:
        return JSONResponse({"error": str(err)}, status_code=400)
    dry_run = bool(body.get("dry_run", request.query_params.get("dry_run", False)))

    await init_db()
    async with get_async_session() as s:
        summary = await expand_roots(s, max_new_sources=max_sources, dry_run=dry_run)
        return JSONResponse(asdict(summary))
    return JSONResponse({"error": "Database session unavailable"}, status_code=500)


async def api_roots_tree(request: Any) -> Any:
    """REST API: Retrieve hierarchical root and subscription tree."""

    from credence.feeds.roots import get_root_tree

    await init_db()
    async with get_async_session() as s:
        tree = await get_root_tree(s)
        return JSONResponse(tree)
    return JSONResponse({"active_roots": [], "total_active_roots": 0})


async def api_roots_candidates(request: Any) -> Any:
    """REST API: Retrieve candidate domains cited by audited articles."""
    from dataclasses import asdict

    from credence.feeds.roots import extract_root_candidates

    try:
        limit = _parse_int_param(request.query_params.get("limit"), "limit", default=20, min_value=1, max_value=50)
    except ValueError as err:
        return JSONResponse({"error": str(err)}, status_code=400)
    await init_db()
    async with get_async_session() as s:
        cands = await extract_root_candidates(s, limit=limit)
        return JSONResponse({"total": len(cands), "candidates": [asdict(c) for c in cands]})
    return JSONResponse({"total": 0, "candidates": []})


async def api_boredom_cycle(request: Any) -> Any:
    """REST API: Trigger an immediate opportunistic boredom cycle (Admin Gated)."""
    if not bool(_check_admin_auth(request)):
        return JSONResponse(
            {"error": "Unauthorized: Administrator authentication required to trigger boredom cycle"},
            status_code=401,
        )

    from dataclasses import asdict

    from credence.feeds.boredom import run_boredom_cycle

    body = {}
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
    if not isinstance(body, dict):
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
    try:
        burst = _parse_int_param(
            body.get("burst", request.query_params.get("burst")),
            "burst",
            default=3,
            min_value=0,
            max_value=50,
        )
        ratio = _parse_float_param(
            body.get("ratio", body.get("boredom_ratio", request.query_params.get("ratio"))),
            "ratio",
            default=0.60,
            min_value=0.0,
            max_value=1.0,
        )
        _parse_optional_cost_profile(body.get("profile", request.query_params.get("profile")))
    except ValueError as err:
        return JSONResponse({"error": str(err)}, status_code=400)
    expand_roots_enabled = bool(body.get("expand_roots", request.query_params.get("expand_roots", True)))

    await init_db()
    async with get_async_session() as s:
        summary = await run_boredom_cycle(
            s,
            audit_burst=burst,
            boredom_ratio=ratio,
            expand_roots_enabled=expand_roots_enabled,
        )
        res = asdict(summary)
        res["timestamp"] = summary.timestamp.isoformat()
        return JSONResponse(res)
    return JSONResponse({"error": "Database session unavailable"}, status_code=500)


async def api_boredom_status(request: Any) -> Any:
    """REST API: Get real-time boredom engine and token headroom telemetry."""
    from sqlmodel import col, select
    from starlette.responses import JSONResponse

    from credence.pipeline.governor import get_token_headroom_status

    await init_db()
    async with get_async_session() as s:
        headroom = await get_token_headroom_status(s)
        stmt_pending = select(func.count(col(FeedItem.id))).where(FeedItem.processing_status == "pending")
        pending_count = (await s.exec(stmt_pending)).first() or 0
        stmt_audited = select(func.count(col(FeedItem.id))).where(FeedItem.processing_status == "audited")
        audited_count = (await s.exec(stmt_audited)).first() or 0
        stmt_adopted = select(func.count(col(FeedItem.id))).where(FeedItem.processing_status == "mesh_adopted")
        adopted_count = (await s.exec(stmt_adopted)).first() or 0
        stmt_roots = select(func.count(col(FeedSubscription.id))).where(col(FeedSubscription.is_active).is_(True))
        roots_count = (await s.exec(stmt_roots)).first() or 0

        return JSONResponse(
            {
                "status": "idle" if pending_count == 0 else "opportunistic_ready",
                "token_headroom": {
                    "daily_pct": headroom.daily_headroom_pct,
                    "hourly_pct": headroom.hourly_headroom_pct,
                    "daily_spend_usd": headroom.daily_spend_usd,
                    "circuit_breaker_tripped": headroom.circuit_breaker_tripped,
                },
                "queue": {
                    "pending_items": pending_count,
                    "audited_items": audited_count,
                    "mesh_adopted_items": adopted_count,
                    "active_roots_count": roots_count,
                },
                "boredom_trigger_eligible": (
                    not headroom.circuit_breaker_tripped and headroom.daily_headroom_pct >= 30.0
                ),
            }
        )
    return JSONResponse({"status": "unavailable"}, status_code=500)


async def api_feeds_sentinels(request: Any) -> Any:
    """REST API: Retrieve all active Sentinel sources."""
    from credence.feeds.sentinel import list_sentinel_sources

    await init_db()
    async with get_async_session() as session:
        sentinels = await list_sentinel_sources(session)
        return JSONResponse({"sentinels": sentinels, "count": len(sentinels)})


async def api_feeds_sentinel_toggle(request: Any) -> Any:
    """REST API: Enable or disable Sentinel Mode on a target feed (Admin Gated)."""
    if not bool(_check_admin_auth(request)):
        return JSONResponse(
            {"error": "Unauthorized: Administrator authentication required to configure Sentinel Mode"},
            status_code=401,
        )

    from credence.feeds.sentinel import set_feed_sentinel_mode

    try:
        if request.method == "POST":
            data = await request.json()
        else:
            data = request.query_params

        target = data.get("target") or data.get("feed_url")
        if not target:
            return JSONResponse({"error": "Missing required 'target' or 'feed_url' parameter"}, status_code=400)

        enabled = data.get("enabled", True)
        if isinstance(enabled, str):
            enabled = enabled.lower() in ("true", "1", "yes")

        interval = _parse_int_param(data.get("interval_seconds"), "interval_seconds", default=300, min_value=60)

        await init_db()
        async with get_async_session() as session:
            result = await set_feed_sentinel_mode(
                session=session,
                target=target,
                enabled=enabled,
                interval_seconds=interval,
            )
            return JSONResponse(result)
    except ValueError as err:
        return JSONResponse({"error": str(err)}, status_code=400)
    except Exception as err:
        logger.error(f"Error toggling Sentinel Mode: {err}")
        return JSONResponse({"error": f"Internal error: {err}"}, status_code=500)
