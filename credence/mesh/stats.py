"""Node & P2P Mesh Telemetry and Scored Pages Analytics Aggregator for Credence.

Provides comprehensive metric aggregation for:
- "My Node at a Glance" First-Person Operator View
- SRE Health, Memory RSS, and Latency Percentiles (ITLP-v1)
- Pages Scored Breakdown across Sources, Categories, and Verdict Bands
- P2P Mesh Dynamics, Bootstrap Seeds, and BitTorrent Compute Savings
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, cast
from urllib.parse import urlparse

import sqlalchemy as sa
from sqlalchemy import case, or_
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence import __version__
from credence.config import settings
from credence.identity import load_or_create_node_identity
from credence.mesh.merit import get_local_node_merit
from credence.mesh.topology import (
    compute_epistemic_consensus_metrics,
    compute_local_memory_mb,
    compute_network_mesh_health,
)
from credence.models import Audit, FeedItem, Snapshot, Violation, public_audit_clause, utc_now
from credence.pipeline.governor import get_token_headroom_status


def _get_trust_band(avg_susp: float) -> str:
    if avg_susp <= 10.0:
        return "Tier A (Pristine)"
    if avg_susp <= 20.0:
        return "Tier B (Reliable)"
    if avg_susp <= 35.0:
        return "Tier C (Monitored)"
    if avg_susp <= 55.0:
        return "Tier D (Watchlist)"
    return "Tier E (Deceptive)"


def _extract_snapshot_domain_and_meta(snap: Optional[Snapshot]) -> tuple[str, str, str]:
    """Derive (domain, title, url) from an optional Snapshot instance."""
    domain = "inline://raw"
    title = "Untitled Article"
    url = "text://inline"
    if snap:
        url = snap.url or "text://inline"
        title = snap.title or snap.site_name or "Untitled Article"
        if snap.url and not snap.url.startswith("text://"):
            try:
                parsed = urlparse(snap.url)
                domain = parsed.netloc or snap.site_name or "unknown"
            except Exception:
                domain = snap.site_name or "unknown"
        elif snap.site_name:
            domain = snap.site_name
    return domain, title, url


def _sql_source_domain_expr(dialect_name: str = "sqlite") -> Any:
    """Build a SQL expression extracting Snapshot URL netloc / site_name / inline://raw bucket."""
    url_col = func.coalesce(col(Snapshot.url), "")
    site_nonempty = func.nullif(col(Snapshot.site_name), "")
    pos_fn = func.strpos if dialect_name == "postgresql" else func.instr

    scheme_pos = pos_fn(url_col, "://")
    after_scheme = func.substr(url_col, scheme_pos + 3)

    slash_pos = pos_fn(after_scheme, "/")
    s1 = case((slash_pos > 0, func.substr(after_scheme, 1, slash_pos - 1)), else_=after_scheme)

    q_pos = pos_fn(s1, "?")
    s2 = case((q_pos > 0, func.substr(s1, 1, q_pos - 1)), else_=s1)

    hash_pos = pos_fn(s2, "#")
    netloc = case((hash_pos > 0, func.substr(s2, 1, hash_pos - 1)), else_=s2)

    is_web_url = (col(Snapshot.id).is_not(None)) & (url_col != "") & (~url_col.like("text://%"))
    return case(
        (
            is_web_url & (scheme_pos > 0),
            func.coalesce(func.nullif(netloc, ""), site_nonempty, "unknown"),
        ),
        (
            is_web_url,
            func.coalesce(site_nonempty, "unknown"),
        ),
        else_=func.coalesce(site_nonempty, "inline://raw"),
    )


async def _compute_audit_aggregates(
    session: AsyncSession,
    now: datetime,
    today_start: datetime,
) -> Dict[str, Any]:
    """Execute SQL aggregation queries for audit verdicts, categories, sources, and recent audits."""
    is_satire_expr = or_(col(Audit.is_satire).is_(True), col(Audit.classification) == "SATIRE_PARODY")
    today_cutoff = today_start.astimezone(timezone.utc).replace(tzinfo=None)

    stmt_summary: Any = sa.select(
        func.count(col(Audit.id)),
        func.coalesce(func.sum(col(Audit.suspicion_score)), 0.0),
        func.coalesce(func.sum(case((col(Audit.audited_at) >= today_cutoff, 1), else_=0)), 0),
        func.coalesce(func.sum(case((is_satire_expr, 1), else_=0)), 0),
        func.coalesce(
            func.sum(case(((~is_satire_expr) & (col(Audit.suspicion_score) <= 15.0), 1), else_=0)),
            0,
        ),
        func.coalesce(
            func.sum(
                case(
                    ((~is_satire_expr) & (col(Audit.suspicion_score) > 15.0) & (col(Audit.suspicion_score) <= 40.0), 1),
                    else_=0,
                )
            ),
            0,
        ),
        func.coalesce(
            func.sum(
                case(
                    ((~is_satire_expr) & (col(Audit.suspicion_score) > 40.0) & (col(Audit.suspicion_score) <= 70.0), 1),
                    else_=0,
                )
            ),
            0,
        ),
        func.coalesce(
            func.sum(case(((~is_satire_expr) & (col(Audit.suspicion_score) > 70.0), 1), else_=0)),
            0,
        ),
        func.coalesce(func.sum(case((col(Audit.suspicion_score) <= 10.0, 1), else_=0)), 0),
        func.coalesce(
            func.sum(case(((col(Audit.suspicion_score) > 10.0) & (col(Audit.suspicion_score) <= 25.0), 1), else_=0)),
            0,
        ),
        func.coalesce(
            func.sum(case(((col(Audit.suspicion_score) > 25.0) & (col(Audit.suspicion_score) <= 50.0), 1), else_=0)),
            0,
        ),
        func.coalesce(
            func.sum(case(((col(Audit.suspicion_score) > 50.0) & (col(Audit.suspicion_score) <= 75.0), 1), else_=0)),
            0,
        ),
        func.coalesce(func.sum(case((col(Audit.suspicion_score) > 75.0, 1), else_=0)), 0),
    ).where(public_audit_clause())

    summary_row = (await session.exec(cast(Any, stmt_summary))).one()
    total_audits = int(summary_row[0] or 0)
    total_score = float(summary_row[1] or 0.0)
    today_audits = int(summary_row[2] or 0)
    satire_count = int(summary_row[3] or 0)
    clean_count = int(summary_row[4] or 0)
    low_susp_count = int(summary_row[5] or 0)
    susp_count = int(summary_row[6] or 0)
    high_decep_count = int(summary_row[7] or 0)
    b0_10 = int(summary_row[8] or 0)
    b11_25 = int(summary_row[9] or 0)
    b26_50 = int(summary_row[10] or 0)
    b51_75 = int(summary_row[11] or 0)
    b76_100 = int(summary_row[12] or 0)
    avg_score = round(total_score / max(1, total_audits), 1)

    category_counts: Dict[str, int] = {
        "NEWS_ARTICLE": 0,
        "OPINION": 0,
        "SATIRE_PARODY": 0,
        "ADVERTORIAL": 0,
        "HEALTH_CLAIMS": 0,
        "FINANCIAL_DISCLOSURES": 0,
        "ELECTION_CIVIC": 0,
        "OTHER": 0,
    }
    stmt_cats = (
        select(col(Audit.content_type), func.count(col(Audit.id)))
        .where(public_audit_clause())
        .group_by(col(Audit.content_type))
    )
    for raw_ctype, cat_cnt in (await session.exec(stmt_cats)).all():
        ctype_key = raw_ctype if raw_ctype in category_counts else "OTHER"
        category_counts[ctype_key] += int(cat_cnt or 0)

    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "sqlite"
    dom_expr = _sql_source_domain_expr(dialect_name)
    dom_label = dom_expr.label("src_domain")
    src_cnt_expr = func.count(col(Audit.id))
    stmt_sources: Any = (
        sa.select(
            dom_label,
            src_cnt_expr,
            func.coalesce(func.sum(col(Audit.suspicion_score)), 0.0),
            func.coalesce(func.sum(case((col(Audit.suspicion_score) <= 40.0, 1), else_=0)), 0),
            func.coalesce(func.sum(case((col(Audit.suspicion_score) > 40.0, 1), else_=0)), 0),
        )
        .select_from(Audit)
        .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id), isouter=True)
        .where(public_audit_clause())
        .group_by(dom_label)
        .order_by(src_cnt_expr.desc(), dom_label.asc())
        .limit(50)
    )
    source_rows = list((await session.exec(cast(Any, stmt_sources))).all())
    top_domains = [str(r[0]) for r in source_rows if r[0]]

    viol_by_domain: Dict[str, tuple[int, int]] = {}
    if top_domains:
        dom_v_expr = _sql_source_domain_expr(dialect_name)
        dom_v_label = dom_v_expr.label("src_domain")
        stripped_quote = func.trim(
            func.replace(
                func.replace(
                    func.replace(func.coalesce(col(Violation.quote_or_element), ""), "\n", ""),
                    "\r",
                    "",
                ),
                "\t",
                "",
            )
        )
        stmt_source_viols = (
            select(
                dom_v_label,
                func.count(col(Violation.id)),
                func.coalesce(func.sum(case((func.length(stripped_quote) > 0, 1), else_=0)), 0),
            )
            .select_from(Violation)
            .join(Audit, col(Violation.audit_id) == col(Audit.id))
            .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id), isouter=True)
            .where(public_audit_clause(), dom_v_expr.in_(top_domains))
            .group_by(dom_v_label)
        )
        for v_dom, tot_v, grnd_v in (await session.exec(stmt_source_viols)).all():
            viol_by_domain[str(v_dom)] = (int(tot_v or 0), int(grnd_v or 0))

    sources_breakdown = []
    for d_val, cnt_val, sum_score_val, cln_val, flg_val in source_rows:
        d_str = str(d_val)
        cnt = int(cnt_val or 0)
        avg_s = round(float(sum_score_val or 0.0) / max(1, cnt), 1)
        tot_v, grnd_v = viol_by_domain.get(d_str, (0, 0))
        domain_grounding_rate = round(grnd_v / tot_v, 4) if tot_v > 0 else None
        sources_breakdown.append(
            {
                "domain": d_str,
                "total_audits": cnt,
                "avg_suspicion": avg_s,
                "grounding_rate": domain_grounding_rate,
                "trust_band": _get_trust_band(avg_s),
                "clean_count": int(cln_val or 0),
                "flagged_count": int(flg_val or 0),
            }
        )

    stmt_recent = (
        select(Audit, Snapshot)
        .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id), isouter=True)
        .where(public_audit_clause())
        .order_by(col(Audit.audited_at).desc(), col(Audit.id).desc())
        .limit(10)
    )
    recent_audits_list: List[Dict[str, Any]] = []
    for rec, snap in (await session.exec(stmt_recent)).all():
        domain, title, url = _extract_snapshot_domain_and_meta(snap)
        recent_audits_list.append(
            {
                "id": rec.id,
                "url": url,
                "domain": domain,
                "title": title,
                "suspicion_score": round(rec.suspicion_score, 1),
                "classification": rec.classification,
                "is_satire": rec.is_satire,
                "audited_at": rec.audited_at.isoformat() if rec.audited_at else now.isoformat(),
                "content_sha256": rec.content_sha256,
            }
        )

    viol_cnt_expr = func.count(col(Violation.id))
    stmt_violations = (
        select(
            col(Violation.rule_id),
            col(Violation.domain),
            viol_cnt_expr,
        )
        .join(Audit, col(Violation.audit_id) == col(Audit.id))
        .where(public_audit_clause())
        .group_by(col(Violation.rule_id), col(Violation.domain))
        .order_by(viol_cnt_expr.desc(), col(Violation.rule_id).asc())
        .limit(10)
    )
    viol_rows = list((await session.exec(stmt_violations)).all())
    top_violations = [
        {"rule_id": r_id, "domain": r_domain, "count": int(count or 0)} for r_id, r_domain, count in viol_rows
    ]

    return {
        "total_audits": total_audits,
        "today_audits": today_audits,
        "avg_score": avg_score,
        "verdicts": {
            "clean": clean_count,
            "low_suspicion": low_susp_count,
            "suspicious": susp_count,
            "high_deception": high_decep_count,
            "satire": satire_count,
        },
        "score_histogram": [
            {"bucket": "0-10 (Pristine)", "count": b0_10},
            {"bucket": "11-25 (Clean)", "count": b11_25},
            {"bucket": "26-50 (Low Suspicion)", "count": b26_50},
            {"bucket": "51-75 (Suspicious)", "count": b51_75},
            {"bucket": "76-100 (Deceptive)", "count": b76_100},
        ],
        "category_counts": category_counts,
        "sources_breakdown": sources_breakdown,
        "top_violations": top_violations,
        "recent_audits": recent_audits_list,
    }


async def _compute_mesh_dynamics(session: AsyncSession, total_audits: int) -> Dict[str, Any]:
    """Compute P2P mesh network topology, Peer Hunger, and BitTorrent compute savings."""
    positive_tokens = case((col(FeedItem.tokens_saved) > 0, col(FeedItem.tokens_saved)), else_=0)
    stmt_adopted = select(
        func.count(col(FeedItem.id)),
        func.coalesce(func.sum(positive_tokens), 0),
    ).where(
        or_(
            col(FeedItem.processing_status) == "mesh_adopted",
            col(FeedItem.adopted_from_node).is_not(None),
        )
    )
    adopted_row = (await session.exec(stmt_adopted)).one()
    adopted_from_mesh = int(adopted_row[0] or 0)

    total_queries_resolved = total_audits + adopted_from_mesh
    tokens_saved_estimate = int(adopted_row[1] or 0)
    usd_saved_estimate = round((tokens_saved_estimate / 1_000_000.0) * 0.70, 2)

    work_sharing_efficiency = (
        round((adopted_from_mesh / max(1, total_queries_resolved)) * 100.0, 1) if adopted_from_mesh > 0 else 0.0
    )

    seed_urls = (
        [s.strip() for s in settings.PEER_SEEDS.split(",") if s.strip()] if getattr(settings, "PEER_SEEDS", "") else []
    )
    from credence.models import PeerMetric

    stmt_peers = select(func.count(col(PeerMetric.id))).where(
        or_(
            col(PeerMetric.traffic_class).in_(["FAST_LANE", "STANDARD"]),
            col(PeerMetric.successful_heartbeats) > 0,
        )
    )
    connected_peers_count = int((await session.exec(stmt_peers)).one() or 0)

    from credence.mesh.hardware_guard import compute_max_mesh_peers

    dynamic_max, target_degree, hunger_mode = compute_max_mesh_peers()

    n_count = 1 + connected_peers_count
    max_faults = max(0, (n_count - 1) // 3)
    safety_margin = (
        f"3f+1 Verified (N={n_count}, f={max_faults})" if n_count >= 4 else f"Standalone Local (N={n_count}, f=0)"
    )

    return {
        "connected_peers_count": connected_peers_count,
        "peer_hunger": hunger_mode.upper(),
        "target_peer_degree": target_degree,
        "dynamic_max_peers": dynamic_max,
        "seeds_status": {
            "canonical_domain": "seeds.credence.nexus",
            "is_reachable": len(seed_urls) > 0,
            "seed_nodes_count": len(seed_urls),
        },
        "rendezvous_partition_affinity": 1.0 if connected_peers_count > 0 else 0.0,
        "compute_savings": {
            "total_queries_resolved": total_queries_resolved,
            "local_evaluations_count": total_audits,
            "adopted_from_mesh_count": adopted_from_mesh,
            "work_sharing_efficiency_pct": work_sharing_efficiency,
            "tokens_saved_estimate": tokens_saved_estimate,
            "usd_saved_estimate": usd_saved_estimate,
        },
        "byzantine_safety_margin": safety_margin,
    }


def _compute_storage_gravity() -> Dict[str, Any]:
    """Compute local database and backup storage gravity telemetry."""
    from credence.storage.backup import get_backup_status

    backup_status = get_backup_status()
    db_path = settings.DB_PATH
    db_size_bytes = db_path.stat().st_size if db_path.exists() else 0
    db_size_mb = round(db_size_bytes / (1024 * 1024), 2)

    return {
        "database_path": str(db_path),
        "database_size_bytes": db_size_bytes,
        "database_size_mb": db_size_mb,
        "storage_engine": f"{settings.STORAGE_BACKEND.upper()} (WAL) + Gzip Level 9",
        "retained_backups_count": backup_status.get("total_backups", 0),
        "latest_backup_available": backup_status.get("latest_backup_available", False),
        "latest_backup_mtime": backup_status.get("latest_backup_mtime"),
        "manifest": backup_status.get("manifest", {}),
    }


async def compute_mesh_stats(
    session: AsyncSession,
    telemetry_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Aggregate complete Node, Mesh, and Scored Pages statistics from SQLite and in-memory telemetry."""
    now = utc_now()
    today_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)

    # 1. Identity & Merit
    identity = load_or_create_node_identity()
    node_id = f"node_{identity.public_key_hex[:8]}" if identity else "node_unknown"
    node_pubkey = identity.public_key_hex if identity else "uninitialized"

    local_merit = await get_local_node_merit(session)
    merit_score = round(local_merit.quality_score * 100.0, 1) if local_merit else 100.0
    merit_tier = local_merit.tier if local_merit else "Tier-1 Verified Node"

    headroom = await get_token_headroom_status(session)
    token_status = headroom.model_dump(mode="json") if hasattr(headroom, "model_dump") else {}

    # 2. Subsystem Aggregates
    audit_data = await _compute_audit_aggregates(session, now, today_start)
    mesh_data = await _compute_mesh_dynamics(session, audit_data["total_audits"])
    consensus_metrics = await compute_epistemic_consensus_metrics(session, [])
    avg_grounding_quotient = consensus_metrics["grounding_quotient"]
    storage_data = _compute_storage_gravity()

    # 3. SRE Metrics
    sre = telemetry_snapshot or {}
    uptime_sec = int(sre.get("uptime_seconds", 0) or 0)
    days = uptime_sec // 86400
    hours = (uptime_sec % 86400) // 3600
    minutes = (uptime_sec % 3600) // 60
    uptime_human = f"{days}d {hours}h {minutes}m" if days > 0 else f"{hours}h {minutes}m"

    memory_mb = compute_local_memory_mb(telemetry_snapshot)
    memory_limit_mb = 850.0
    memory_percent = round((memory_mb / memory_limit_mb) * 100.0, 1) if memory_mb is not None else None

    verdicts = audit_data["verdicts"]

    return {
        "service": "credence",
        "version": __version__,
        "timestamp": now.isoformat(),
        "my_node": {
            "node_id": node_id,
            "node_pubkey": node_pubkey,
            "status": sre.get("status", "healthy"),
            "active_profile": settings.CREDENCE_PROFILE.value if hasattr(settings, "CREDENCE_PROFILE") else "balanced",
            "uptime_seconds": uptime_sec,
            "uptime_human": uptime_human,
            "memory_mb": memory_mb,
            "memory_limit_mb": memory_limit_mb,
            "memory_percent": memory_percent,
            "total_audited_lifetime": audit_data["total_audits"],
            "total_audited_today": audit_data["today_audits"],
            "avg_suspicion_score": audit_data["avg_score"],
            "avg_grounding_quotient": avg_grounding_quotient,
            "verdicts_breakdown": verdicts,
            "merit": {
                "score": merit_score,
                "tier": merit_tier,
            },
            "token_headroom": {
                "daily_spend_usd": token_status.get("daily_spend_usd", 0.0),
                "remaining_quota": token_status.get("remaining_daily_tokens", 500000),
                "circuit_breaker": token_status.get("circuit_breaker_mode", "NORMAL"),
            },
        },
        "sre_telemetry": {
            "status": sre.get("status", "healthy"),
            "requests_total": sre.get("request_counts", {}).get("total", 0),
            "requests_2xx": sre.get("request_counts", {}).get("2xx", 0),
            "requests_3xx": sre.get("request_counts", {}).get("3xx", 0),
            "requests_4xx": sre.get("request_counts", {}).get("4xx", 0),
            "requests_5xx": sre.get("request_counts", {}).get("5xx", 0),
            "latencies_ms": {
                "p50": sre.get("latencies_ms", {}).get("p50", 0.0),
                "p95": sre.get("latencies_ms", {}).get("p95", 0.0),
                "p99": sre.get("latencies_ms", {}).get("p95", 0.0),
            },
            "active_alerts": sre.get("active_alerts", []),
            "recent_errors": sre.get("recent_errors", []),
        },
        "mesh_dynamics": mesh_data,
        "sources_breakdown": audit_data["sources_breakdown"],
        "categories_breakdown": audit_data["category_counts"],
        "verdict_distribution": {
            "CLEAN": verdicts["clean"],
            "LOW_SUSPICION": verdicts["low_suspicion"],
            "SUSPICIOUS": verdicts["suspicious"],
            "HIGH_DECEPTION": verdicts["high_deception"],
            "SATIRE_PARODY": verdicts["satire"],
        },
        "score_histogram": audit_data["score_histogram"],
        "top_violations": audit_data["top_violations"],
        "recent_audits": audit_data["recent_audits"],
        "storage_gravity": storage_data,
        "boredom_engine": {
            "state": "IDLE",
            "ratio": 0.60,
            "dual_soil_split": "60% Pristine / 40% Adversarial",
            "token_headroom_preserved": "30% Safety Floor Active",
        },
    }


__all__ = ["compute_mesh_stats", "compute_network_mesh_health"]
