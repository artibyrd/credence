"""REST API Handlers for Credence Server."""

import logging
from typing import Any

from starlette.responses import HTMLResponse, JSONResponse, Response

from credence.db import get_async_session, init_db
from credence.server.middleware.security import (
    _check_admin_auth,
    _check_cron_or_admin_auth,
    get_auth_identity,
)
from credence.server.middleware.telemetry import global_telemetry

logger = logging.getLogger("credence.server.api")


async def api_root_index(request: Any) -> Any:
    """REST API: Root index endpoint providing service discovery for browsers and API consumers."""
    from credence import __version__

    accept_header = request.headers.get("accept", "") if hasattr(request, "headers") else ""
    host = request.headers.get("host", "localhost:8000") if hasattr(request, "headers") else "localhost:8000"
    scheme = "https" if ("credence.run" in host or "run.app" in host) else "http"
    base_url = f"{scheme}://{host}"

    if "text/html" in accept_header:
        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>Credence Node & FastMCP Server</title>
  <style>
    :root {{ --bg: #090d16; --card: #111827; --border: #1e293b; --text: #f8fafc; --text-muted: #94a3b8; --cyan: #38bdf8; --green: #4ade80; }}
    body {{ background: var(--bg); color: var(--text); font-family: ui-sans-serif, system-ui, -apple-system, sans-serif; margin: 0; padding: 2rem; display: flex; justify-content: center; }}
    .container {{ max-width: 720px; width: 100%; }}
    .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 1.5rem; margin-bottom: 1.5rem; }}
    h1 {{ font-size: 1.4rem; color: #fff; margin: 0 0 0.5rem; display: flex; align-items: center; gap: 0.5rem; }}
    .badge {{ background: rgba(74, 222, 128, 0.15); color: var(--green); border: 1px solid rgba(74, 222, 128, 0.3); border-radius: 9999px; padding: 0.2rem 0.6rem; font-size: 0.75rem; font-weight: bold; }}
    code {{ background: #0b1120; padding: 0.2rem 0.4rem; border-radius: 4px; font-family: ui-monospace, monospace; font-size: 0.85rem; color: var(--cyan); }}
    ul {{ padding-left: 1.25rem; color: var(--text-muted); line-height: 1.7; font-size: 0.9rem; }}
    a {{ color: var(--cyan); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
  </style>
</head>
<body>
  <div class="container">
    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.75rem;">
        <h1>🛡️ Credence Node Server</h1>
        <span class="badge">● ONLINE &bull; v{__version__}</span>
      </div>
      <p style="color:var(--text-muted); font-size:0.9rem; margin-top:0;">
        FastMCP 2.0 Evaluation Engine &amp; REST Microservice.
      </p>
      <hr style="border:0; border-top:1px solid var(--border); margin:1rem 0;">
      <h3 style="font-size:0.95rem; color:#fff; margin-bottom:0.5rem;">⚡ Core Backend Protocols</h3>
      <ul>
        <li><b>FastMCP 2.0 (SSE)</b>: <code>/sse</code> (AI tool evaluation stream)</li>
        <li><b>Node Health (ITLP-v1)</b>: <a href="/health"><code>/health</code></a> | <a href="/api/health"><code>/api/health</code></a></li>
        <li><b>Mesh Telemetry</b>: <a href="/api/mesh/stats"><code>/api/mesh/stats</code></a> | <a href="/api/mesh/status"><code>/api/mesh/status</code></a></li>
        <li><b>Audit Reports</b>: <a href="/api/reports"><code>/api/reports</code></a></li>
        <li><b>Auth Config</b>: <a href="/api/auth/config"><code>/api/auth/config</code></a></li>
      </ul>
    </div>

    <div class="card">
      <h3 style="font-size:0.95rem; color:#fff; margin-top:0;">🌐 Web Workstations</h3>
      <ul>
        <li><a href="https://credence.run" target="_blank">Home Landing Hub (credence.run)</a></li>
        <li><a href="https://credence.report" target="_blank">Reports &amp; Forensics Lab (credence.report)</a></li>
        <li><a href="https://credence.nexus" target="_blank">Mesh NOC &amp; Admin Command Deck (credence.nexus)</a></li>
        <li><a href="https://credence.foundation" target="_blank">Constitutional Vault &amp; Key Custody (credence.foundation)</a></li>
        <li><a href="https://docs.credence.run" target="_blank">Documentation Portal (docs.credence.run)</a></li>
      </ul>
    </div>
  </div>
</body>
</html>"""
        return HTMLResponse(html_content)

    return JSONResponse(
        {
            "service": "credence-server",
            "status": "healthy",
            "version": __version__,
            "fastmcp_sse_endpoint": "/sse",
            "endpoints": {
                "health": "/health",
                "api_health": "/api/health",
                "mesh_stats": "/api/mesh/stats",
                "mesh_status": "/api/mesh/status",
                "mesh_network_health": "/api/mesh/network-health",
                "reports": "/api/reports",
                "config_profile": "/api/config/profile",
                "auth_config": "/api/auth/config",
                "auth_verify": "/api/auth/verify",
                "leaderboard": "/api/leaderboard",
            },
            "web_surfaces": {
                "base_url": base_url,
                "production": "https://credence.run",
            },
        }
    )


async def api_get_mesh_status(request: Any) -> Any:
    """REST API: Get live P2P mesh status, Peer Hunger mode, target degree, and connected peers."""
    from sqlalchemy import or_
    from sqlmodel import col, func, select

    from credence.config import settings
    from credence.identity import load_or_create_node_identity
    from credence.mesh.hardware_guard import compute_max_mesh_peers
    from credence.models import PeerMetric

    identity = load_or_create_node_identity()
    max_peers, target_degree, hunger_mode = compute_max_mesh_peers()

    seed_urls = (
        [s.strip() for s in settings.PEER_SEEDS.split(",") if s.strip()] if getattr(settings, "PEER_SEEDS", "") else []
    )

    await init_db()
    async with get_async_session() as session:
        stmt_peers = select(func.count(col(PeerMetric.id))).where(
            or_(
                col(PeerMetric.traffic_class).in_(["FAST_LANE", "STANDARD"]),
                col(PeerMetric.successful_heartbeats) > 0,
            )
        )
        connected_peers_count = int((await session.exec(stmt_peers)).one() or 0)

    return JSONResponse(
        {
            "status": "online",
            "node_pubkey": identity.public_key_hex if identity else "uninitialized",
            "peer_hunger": hunger_mode.upper(),
            "target_peer_degree": target_degree,
            "dynamic_max_peers": max_peers,
            "connected_peers_count": connected_peers_count,
            "profile": settings.CREDENCE_PROFILE.value if hasattr(settings, "CREDENCE_PROFILE") else "balanced",
            "seeds_count": len(seed_urls),
        }
    )


async def api_set_operational_profile(request: Any) -> Any:
    """REST API: Dynamically update operational profile and Peer Hunger setting."""
    from credence.config import CostProfile, settings
    from credence.mesh.hardware_guard import compute_max_mesh_peers

    if not bool(_check_admin_auth(request)):
        return JSONResponse(
            {"error": "Unauthorized: Administrator authentication required to update operational profile"},
            status_code=401,
        )

    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    target_prof = data.get("profile") or data.get("peer_hunger")
    if not target_prof:
        return JSONResponse({"error": "Missing 'profile' or 'peer_hunger' field"}, status_code=400)

    hunger_to_prof = {
        "lean": CostProfile.ECONOMY,
        "active": CostProfile.BALANCED,
        "voracious": CostProfile.ULTRA,
    }

    target_lower = str(target_prof).lower()
    if target_lower in hunger_to_prof:
        new_prof = hunger_to_prof[target_lower]
    else:
        try:
            new_prof = CostProfile(target_lower)
        except ValueError:
            return JSONResponse(
                {
                    "error": f"Unknown profile/hunger '{target_prof}'. Valid: economy, balanced, ultra, lean, active, voracious"
                },
                status_code=400,
            )

    settings.CREDENCE_PROFILE = new_prof
    max_peers, target_degree, hunger_mode = compute_max_mesh_peers(profile=new_prof)

    return JSONResponse(
        {
            "status": "updated",
            "active_profile": new_prof.value,
            "peer_hunger": hunger_mode.upper(),
            "target_peer_degree": target_degree,
            "dynamic_max_peers": max_peers,
        }
    )


async def api_favicon(request: Any) -> Any:
    """REST API: Clean favicon handler to prevent 404 noise."""
    return Response(status_code=204, media_type="image/x-icon")


async def api_health(request: Any) -> Any:
    """REST API: Health check endpoint with Interface Telemetry Loopback (ITLP-v1)."""

    from credence import __version__

    telemetry_data = global_telemetry.get_snapshot()
    return JSONResponse(
        {
            "status": telemetry_data["status"],
            "service": "credence",
            "version": __version__,
            "telemetry": telemetry_data,
        }
    )


async def api_auth_config(request: Any) -> Any:
    """REST API: Retrieve public auth configuration and enabled SSO providers."""
    from credence.config import settings

    has_google = bool(settings.CREDENCE_OAUTH_GOOGLE_CLIENT_ID)
    has_github = bool(settings.CREDENCE_OAUTH_GITHUB_CLIENT_ID)
    has_admin_key = bool((settings.CREDENCE_ADMIN_API_KEY or "").strip())

    return JSONResponse(
        {
            "oauth_google_enabled": has_google,
            "oauth_google_client_id": settings.CREDENCE_OAUTH_GOOGLE_CLIENT_ID or "",
            "oauth_github_enabled": has_github,
            "oauth_github_client_id": settings.CREDENCE_OAUTH_GITHUB_CLIENT_ID or "",
            "api_key_auth_enabled": has_admin_key,
            "environment": settings.ENV,
        }
    )


async def api_auth_verify(request: Any) -> Any:
    """REST API: Verify operator credentials and return session status."""
    auth_info = get_auth_identity(request)
    if auth_info.get("authenticated", False):
        return JSONResponse(
            {
                "status": "authenticated",
                "authenticated": True,
                "role": auth_info.get("role", "OPERATOR"),
                "identity": auth_info.get("identity", "admin"),
                "method": auth_info.get("method", "API_KEY"),
            }
        )
    return JSONResponse(
        {
            "status": "unauthorized",
            "authenticated": False,
            "error": "Valid Administrator Bearer token or OAuth session required",
        },
        status_code=401,
    )


async def api_germinate(request: Any) -> Any:
    """REST API: Trigger rapid node germination and Miracle-Gro burst (Admin Gated)."""
    if not bool(_check_admin_auth(request)):
        return JSONResponse(
            {"error": "Unauthorized: Administrator authentication required to trigger germination"},
            status_code=401,
        )

    from credence.config import CostProfile
    from credence.germinate import germinate_node

    body = {}
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
    if not isinstance(body, dict):
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    raw_burst = body.get("burst", request.query_params.get("burst", 3))
    if isinstance(raw_burst, bool):
        return JSONResponse({"error": "Invalid 'burst': expected integer"}, status_code=400)
    try:
        burst = int(raw_burst)
    except (TypeError, ValueError):
        return JSONResponse({"error": "Invalid 'burst': expected integer"}, status_code=400)
    if burst < 0:
        return JSONResponse({"error": "Invalid 'burst': must be >= 0"}, status_code=400)

    sync_mesh = bool(body.get("sync_mesh", request.query_params.get("sync_mesh", True)))
    raw_profile = body.get("profile", request.query_params.get("profile", None))
    profile: str | None = None
    if raw_profile is not None and raw_profile != "":
        if not isinstance(raw_profile, str):
            return JSONResponse({"error": "Invalid 'profile': expected string"}, status_code=400)
        try:
            profile = CostProfile(raw_profile.strip().lower()).value
        except ValueError:
            valid = ", ".join(p.value for p in CostProfile)
            return JSONResponse({"error": f"Unknown profile '{raw_profile}'. Valid: {valid}"}, status_code=400)

    await init_db()
    async with get_async_session() as session:
        summary = await germinate_node(
            session=session,
            burst_items=burst,
            sync_mesh=sync_mesh,
            profile_override=profile,
            verbose=True,
        )
        return JSONResponse(summary.model_dump(mode="json"))


async def api_cron_boredom(request: Any) -> Any:
    """REST API: Cloud Scheduler autonomous periodic heartbeat execution with adaptive excitement."""
    if not bool(_check_cron_or_admin_auth(request)):
        return JSONResponse(
            {"error": "Unauthorized: Verified Cloud Scheduler OIDC token or Administrator credentials required"},
            status_code=401,
        )

    from sqlmodel import col, func, select

    from credence.db import get_async_session, init_db
    from credence.feeds.boredom import compute_curiosity_excitement, run_boredom_cycle
    from credence.feeds.sifter import run_sifting_cycle
    from credence.models import Audit, public_audit_clause
    from credence.pipeline.governor import get_token_headroom_status

    await init_db()
    async with get_async_session() as s:
        # 1. Check current volume and headroom
        stmt_a = select(func.count(col(Audit.id))).where(public_audit_clause())
        total_audits = (await s.exec(stmt_a)).first() or 0
        headroom = await get_token_headroom_status(s)

        stmt_latest = select(Audit).where(public_audit_clause()).order_by(col(Audit.audited_at).desc()).limit(1)
        latest_audit = (await s.exec(stmt_latest)).first()
        last_time = latest_audit.audited_at if latest_audit else None

        # 2. Compute dynamic excitement decision
        decision = compute_curiosity_excitement(
            total_audits=total_audits,
            daily_headroom_pct=headroom.daily_headroom_pct,
            last_audit_time=last_time,
        )

        if not decision.should_audit:
            return JSONResponse(
                {
                    "status": "skipped",
                    "mode": decision.mode,
                    "excitement_score": decision.excitement_score,
                    "reason": decision.reason,
                    "total_audits": total_audits,
                    "headroom_pct": headroom.daily_headroom_pct,
                },
                status_code=200,
            )

        # 3. Run feed sifting pass to ensure queue is fresh
        sifter_summary = await run_sifting_cycle(session=s, auto_audit=False)

        # 4. Run excitement-weighted boredom cycle
        boredom_summary = await run_boredom_cycle(
            session=s,
            audit_burst=decision.audit_burst,
            expand_roots_enabled=(decision.expand_roots_appetite > 0),
        )

        # Auto-export database backup snapshot
        try:
            from credence.storage.backup import create_database_backup_async

            await create_database_backup_async(upload_cloud=True)
        except Exception as be:
            logger.debug("api_cron_boredom backup exception: %s", be)

        return JSONResponse(
            {
                "status": "completed",
                "mode": decision.mode,
                "excitement_score": decision.excitement_score,
                "reason": decision.reason,
                "audits_executed": boredom_summary.pending_items_audited,
                "mesh_adopted": boredom_summary.mesh_attestations_adopted,
                "new_feeds_discovered": sifter_summary.new_items_discovered,
                "total_audits_after": total_audits + boredom_summary.pending_items_audited,
                "headroom_daily_pct": boredom_summary.headroom_daily_pct,
            }
        )


async def api_node_stats(request: Any) -> Any:
    """REST API: Retrieve comprehensive aggregate node performance, processing volume, throughput, and storage gravity telemetry."""
    from datetime import datetime, timezone

    from sqlmodel import col, func, select

    from credence.config import settings
    from credence.db import get_async_session, init_db
    from credence.feeds.boredom import compute_curiosity_excitement
    from credence.mesh.stats import compute_mesh_stats
    from credence.mesh.topology import compute_epistemic_consensus_metrics
    from credence.models import Audit, Snapshot, public_audit_clause
    from credence.pipeline.governor import get_token_headroom_status
    from credence.storage.backup import get_backup_status

    await init_db()

    telemetry = global_telemetry.get_snapshot()
    backup_status = get_backup_status()

    total_audits = 0
    total_snapshots = 0
    audits_today = 0
    avg_suspicion = 0.0

    now = datetime.now(timezone.utc)
    today_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)

    async with get_async_session() as s:
        try:
            total_audits = (await s.exec(select(func.count(col(Audit.id))).where(public_audit_clause()))).one() or 0
            total_snapshots = (await s.exec(select(func.count(col(Snapshot.id))))).one() or 0
            audits_today = (
                await s.exec(
                    select(func.count(col(Audit.id))).where(public_audit_clause(), col(Audit.audited_at) >= today_start)
                )
            ).one() or 0
            res_avg = (await s.exec(select(func.avg(col(Audit.suspicion_score))).where(public_audit_clause()))).one()
            avg_suspicion = round(float(res_avg), 3) if res_avg is not None else 0.0
        except Exception as e:
            logger.warning("Error fetching aggregate db stats: %s", e)

        # Headroom & Excitement evaluation
        headroom = await get_token_headroom_status(s)
        stmt_latest = select(Audit).where(public_audit_clause()).order_by(col(Audit.audited_at).desc()).limit(1)
        latest_audit = (await s.exec(stmt_latest)).first()
        last_time = latest_audit.audited_at if latest_audit else None
        decision = compute_curiosity_excitement(
            total_audits=total_audits,
            daily_headroom_pct=headroom.daily_headroom_pct,
            last_audit_time=last_time,
        )
        mesh_stats = await compute_mesh_stats(s, telemetry_snapshot=telemetry)
        consensus_metrics = await compute_epistemic_consensus_metrics(s, [])

    compute_savings = mesh_stats.get("mesh_dynamics", {}).get("compute_savings", {})
    tokens_saved = int(compute_savings.get("tokens_saved_estimate", 0))
    usd_avoided = float(compute_savings.get("usd_saved_estimate", 0.0))
    efficiency_pct = float(compute_savings.get("work_sharing_efficiency_pct", 0.0))
    grounding_quotient = consensus_metrics.get("grounding_quotient")

    # Database disk footprint
    db_path = settings.DB_PATH
    db_size_bytes = db_path.stat().st_size if db_path.exists() else 0
    db_size_mb = round(db_size_bytes / (1024 * 1024), 2)

    # Honest measured latency & observed throughput (zero hardcoded profile capacity floors)
    raw_p50 = telemetry.get("latencies_ms", {}).get("p50")
    req_total = int(telemetry.get("request_counts", {}).get("total", 0) or 0)
    eval_duration_ms: float | None = (
        round(float(raw_p50), 1)
        if (
            req_total > 0
            and isinstance(raw_p50, (int, float))
            and not isinstance(raw_p50, bool)
            and float(raw_p50) > 0.0
        )
        else None
    )

    uptime_seconds = float(telemetry.get("uptime_seconds", 0))
    if uptime_seconds >= 60.0 and audits_today > 0:
        eval_rate_per_min = round(float(audits_today) / (uptime_seconds / 60.0), 1)
    else:
        eval_rate_per_min = 0.0

    return JSONResponse(
        {
            "status": telemetry.get("status", "healthy"),
            "uptime_seconds": telemetry.get("uptime_seconds", 0),
            "memory_mb": telemetry.get("memory_mb", 0.0),
            "latencies_ms": telemetry.get("latencies_ms", {"p50": 0.0, "p95": 0.0}),
            "request_counts": telemetry.get("request_counts", {}),
            "article_processing": {
                "total_audits": total_audits,
                "total_snapshots": total_snapshots,
                "audits_today": audits_today,
                "avg_suspicion_score": avg_suspicion,
                "grounding_quotient": grounding_quotient,
                "avg_eval_duration_ms": eval_duration_ms,
                "evaluations_per_minute": eval_rate_per_min,
            },
            "storage_gravity": {
                "database_path": str(db_path),
                "database_size_bytes": db_size_bytes,
                "database_size_mb": db_size_mb,
                "storage_engine": f"{settings.STORAGE_BACKEND.upper()} (WAL) + Gzip Level 9",
                "retained_backups_count": backup_status.get("total_backups", 0),
                "latest_backup_available": backup_status.get("latest_backup_available", False),
                "latest_backup_mtime": backup_status.get("latest_backup_mtime"),
                "latest_backup_size_bytes": backup_status.get("latest_backup_size_bytes", 0),
                "manifest": backup_status.get("manifest", {}),
            },
            "boredom_engine": {
                "state": decision.mode,
                "excitement_mode": decision.mode,
                "excitement_score": decision.excitement_score,
                "burst_size": decision.audit_burst,
                "cadence_desc": "10m Heartbeat (Adaptive E)",
                "ratio": 0.60,
                "dual_soil_split": "60% Clean / 40% Adv",
                "token_headroom_preserved": "30% Safety Floor Active",
                "reason": decision.reason,
            },
            "work_sharing_savings": {
                "tokens_saved": tokens_saved,
                "usd_avoided": usd_avoided,
                "efficiency_pct": efficiency_pct,
            },
        }
    )
