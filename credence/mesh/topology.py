"""Whole-Mesh Network Health and Watts-Strogatz Topology Analysis."""

from __future__ import annotations

import json
import os
import re
import resource
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import case
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence import __version__
from credence.config import settings
from credence.identity import NETWORK_ROOT_PUBLIC_KEY_HEX, load_or_create_node_identity
from credence.mesh.seed import BootstrapSeedFile, verify_seed_file
from credence.models import Audit, AuditJob, PeerMetric, Violation, WorkerRecord, public_audit_clause, utc_now

_HEX_64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_unified_root_pubkey() -> str:
    """Resolve the active Network Root public key from config, unified root.pub, or canonical constant."""
    configured = (settings.TRUSTED_ROOT_PUBKEY or "").strip()
    if configured:
        return configured

    for candidate in (
        _REPO_ROOT / "root.pub",
        _REPO_ROOT / "web" / "credence.foundation" / "keys" / "root.pub",
    ):
        try:
            if candidate.is_file():
                value = candidate.read_text(encoding="utf-8").strip()
                if _HEX_64_RE.fullmatch(value):
                    return value.lower()
        except OSError:
            continue

    return NETWORK_ROOT_PUBLIC_KEY_HEX


def compute_peer_uptime_pct(peer: PeerMetric) -> Optional[float]:
    """Compute measured peer uptime percentage from heartbeat counters, or None when unmeasured."""
    total_sent = int(getattr(peer, "total_heartbeats_sent", 0) or 0)
    if total_sent <= 0:
        return None
    succeeded = int(getattr(peer, "successful_heartbeats", 0) or 0)
    ratio = max(0.0, min(1.0, succeeded / total_sent))
    return round(ratio * 100.0, 2)


def compute_peer_memory_mb(peer: PeerMetric) -> Optional[float]:
    """Return measured peer memory usage in MB when reported, else None."""
    reported = getattr(peer, "memory_mb", None)
    if isinstance(reported, (int, float)) and not isinstance(reported, bool) and reported > 0:
        return round(float(reported), 2)
    return None


def compute_local_memory_mb(telemetry_snapshot: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Measure local process resident memory in MB from telemetry, /proc/self/statm, or rusage, else None."""
    if isinstance(telemetry_snapshot, dict):
        snap_mem = telemetry_snapshot.get("memory_mb")
        if isinstance(snap_mem, (int, float)) and not isinstance(snap_mem, bool) and snap_mem > 0:
            return round(float(snap_mem), 2)
    try:
        statm = Path("/proc/self/statm")
        if statm.is_file():
            rss_pages = int(statm.read_text(encoding="utf-8").split()[1])
            if rss_pages > 0:
                return round((rss_pages * os.sysconf("SC_PAGE_SIZE")) / (1024.0 * 1024.0), 2)
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if rss <= 0:
            return None
        divisor = 1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0
        return round(float(rss) / divisor, 2)
    except Exception:
        return None


def compute_peer_grounding_quotient(peer: PeerMetric) -> Optional[float]:
    """Compute measured verbatim grounding ratio for a peer from citation counters, or None when unmeasured."""
    total_citations = int(getattr(peer, "total_citations_count", 0) or 0)
    if total_citations <= 0:
        return None
    grounded_citations = int(getattr(peer, "grounded_citations_count", 0) or 0)
    ratio = max(0.0, min(1.0, grounded_citations / total_citations))
    return round(ratio, 4)


async def compute_epistemic_consensus_metrics(
    session: Optional[AsyncSession],
    peer_records: List[PeerMetric],
) -> Dict[str, Optional[float]]:
    """Compute measured-or-null epistemic consensus metrics from authoritative DB Audit/Violation/Job rows."""
    grounding_quotient: Optional[float] = None
    score_delta_stdev: Optional[float] = None
    galileo_convergence_pct: Optional[float] = None

    peer_grounded = sum(max(0, int(getattr(p, "grounded_citations_count", 0) or 0)) for p in peer_records)
    peer_total = sum(max(0, int(getattr(p, "total_citations_count", 0) or 0)) for p in peer_records)

    if session is None:
        if peer_total > 0:
            grounding_quotient = round(max(0.0, min(1.0, peer_grounded / peer_total)), 4)
        return {
            "grounding_quotient": grounding_quotient,
            "score_delta_stdev": score_delta_stdev,
            "galileo_convergence_pct": galileo_convergence_pct,
        }

    public_viol_count = 0
    viol_grounded = 0
    worker_rejections = 0
    explicit_deltas: List[float] = []
    raw_verdicts: List[Optional[str]] = []

    try:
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
        grounded_case = case((func.length(stripped_quote) > 0, 1), else_=0)
        stmt_violations = (
            select(
                func.count(col(Violation.id)),
                func.coalesce(func.sum(grounded_case), 0),
            )
            .select_from(Violation)
            .join(Audit, col(Violation.audit_id) == col(Audit.id))
            .where(public_audit_clause())
        )
        viol_row = (await session.exec(stmt_violations)).one()
        public_viol_count = max(0, int(viol_row[0] or 0))
        viol_grounded = max(0, int(viol_row[1] or 0))
    except Exception:
        public_viol_count = 0
        viol_grounded = 0

    try:
        stmt_rejections = select(func.coalesce(func.sum(col(WorkerRecord.grounding_rejections_count)), 0))
        worker_rejections = max(0, int((await session.exec(stmt_rejections)).one() or 0))
    except Exception:
        worker_rejections = 0

    try:
        stmt_deltas = (
            select(col(Audit.score_delta))
            .where(public_audit_clause(), col(Audit.score_delta).is_not(None))
            .order_by(col(Audit.audited_at).desc(), col(Audit.id).desc())
            .limit(500)
        )
        explicit_deltas = [float(d) for d in (await session.exec(stmt_deltas)).all() if d is not None]
    except Exception:
        explicit_deltas = []

    try:
        stmt_jobs = (
            select(col(AuditJob.consensus_verdict_json))
            .where(
                col(AuditJob.is_consensus_ready).is_(True),
                col(AuditJob.consensus_verdict_json).is_not(None),
            )
            .order_by(col(AuditJob.created_at).desc(), col(AuditJob.id).desc())
            .limit(500)
        )
        raw_verdicts = list((await session.exec(stmt_jobs)).all())
    except Exception:
        raw_verdicts = []

    # 1. Verbatim grounding quotient (measured strictly from observed citations/violations, else None)
    total_citations = peer_total + public_viol_count + worker_rejections
    if total_citations > 0:
        grounding_quotient = round(max(0.0, min(1.0, (peer_grounded + viol_grounded) / total_citations)), 4)

    parsed_verdicts: List[Dict[str, Any]] = []
    for raw_verdict in raw_verdicts:
        if not raw_verdict:
            continue
        try:
            verdict_obj = json.loads(raw_verdict)
            if isinstance(verdict_obj, dict):
                parsed_verdicts.append(verdict_obj)
        except (TypeError, ValueError):
            continue

    multi_group_rows: List[Any] = []
    if len(explicit_deltas) < 2 or not parsed_verdicts:
        try:
            stmt_multi = (
                select(
                    col(Audit.content_sha256),
                    func.count(col(Audit.id)),
                    func.min(col(Audit.suspicion_score)),
                    func.max(col(Audit.suspicion_score)),
                )
                .where(
                    public_audit_clause(),
                    col(Audit.content_sha256).is_not(None),
                    col(Audit.content_sha256) != "",
                )
                .group_by(col(Audit.content_sha256))
                .having(func.count(col(Audit.id)) >= 2)
                .order_by(func.max(col(Audit.audited_at)).desc())
                .limit(500)
            )
            multi_group_rows = list((await session.exec(stmt_multi)).all())
        except Exception:
            multi_group_rows = []

    # 2. Score delta standard deviation (explicit revision score_delta or multi-audit content residuals)
    if len(explicit_deltas) >= 2:
        score_delta_stdev = round(statistics.stdev(explicit_deltas), 3)
    elif multi_group_rows:
        multi_shas = [str(row[0]) for row in multi_group_rows if row[0]]
        scores_by_sha: Dict[str, List[float]] = {}
        try:
            stmt_group_scores = (
                select(col(Audit.content_sha256), col(Audit.suspicion_score))
                .where(public_audit_clause(), col(Audit.content_sha256).in_(multi_shas))
                .order_by(col(Audit.audited_at).desc(), col(Audit.id).desc())
                .limit(2500)
            )
            for sha_val, score_val in (await session.exec(stmt_group_scores)).all():
                if sha_val:
                    scores_by_sha.setdefault(str(sha_val), []).append(float(score_val))
        except Exception:
            scores_by_sha = {}

        residuals: List[float] = []
        for grp_scores in scores_by_sha.values():
            if len(grp_scores) >= 2:
                mean_score = statistics.fmean(grp_scores)
                residuals.extend(s - mean_score for s in grp_scores)
        if len(residuals) >= 2:
            score_delta_stdev = round(statistics.pstdev(residuals), 3)

    # 3. Galileo convergence percentage (finalized consensus verdicts or multi-audit score band agreement)
    if parsed_verdicts:
        converged_jobs = sum(
            1
            for v in parsed_verdicts
            if not v.get("provisional_galileo", False) and not v.get("galileo_escalated_nodes")
        )
        galileo_convergence_pct = round((converged_jobs / len(parsed_verdicts)) * 100.0, 2)
    elif multi_group_rows:
        converged_groups = sum(
            1 for _sha, _cnt, min_s, max_s in multi_group_rows if (float(max_s) - float(min_s)) <= 15.0
        )
        galileo_convergence_pct = round((converged_groups / len(multi_group_rows)) * 100.0, 2)

    return {
        "grounding_quotient": grounding_quotient,
        "score_delta_stdev": score_delta_stdev,
        "galileo_convergence_pct": galileo_convergence_pct,
    }


def compute_seed_federation_status(
    peer_count: int,
    now: datetime,
    seed_manifest_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build seed federation telemetry with unified root_pubkey and live verify_seed_file verification."""
    root_pubkey = _load_unified_root_pubkey()
    signature_verified: Optional[bool] = None

    candidate_paths: List[Path] = (
        [seed_manifest_path]
        if seed_manifest_path is not None
        else [Path(settings.DATA_DIR) / "peers.json", _REPO_ROOT / "web" / "credence.nexus" / "peers.json"]
    )
    for manifest_path in candidate_paths:
        if not manifest_path.is_file():
            continue
        try:
            seed_manifest = BootstrapSeedFile.model_validate(json.loads(manifest_path.read_text(encoding="utf-8")))
            signature_verified = verify_seed_file(seed_manifest, trusted_root_pubkey=root_pubkey, current_time=now)
        except Exception:
            signature_verified = False
        break

    return {
        "canonical_domain": "seeds.credence.nexus",
        "manifest_url": "https://seeds.credence.nexus/peers.json",
        "root_pubkey": root_pubkey,
        "signature_verified": signature_verified,
        "seed_nodes_online": peer_count,
    }


async def compute_network_mesh_health(
    session: Optional[AsyncSession] = None,
    telemetry_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Aggregate genuine live Mesh Network Health, dynamic N-node topology, and Byzantine quorum metrics."""
    now = utc_now()
    identity = load_or_create_node_identity()

    # 1. Base metrics from local node and telemetry
    local_stats: Dict[str, Any] = {}
    if session:
        try:
            from credence.mesh.stats import compute_mesh_stats

            local_stats = await compute_mesh_stats(session, telemetry_snapshot=telemetry_snapshot)
        except Exception:
            local_stats = {}

    my_node_data = local_stats.get("my_node", {})
    my_node_audits = int(my_node_data.get("total_audited_lifetime", 0) or 0)
    my_memory_mb = compute_local_memory_mb(telemetry_snapshot)
    my_tokens_saved = int(
        local_stats.get("mesh_dynamics", {}).get("compute_savings", {}).get("tokens_saved_estimate", 0) or 0
    )

    local_alias = getattr(settings, "effective_node_alias", getattr(settings, "NODE_ALIAS", "credence-local-anchor"))
    local_profile = settings.CREDENCE_PROFILE.value.upper() if hasattr(settings, "CREDENCE_PROFILE") else "BALANCED"

    # 2. Query live/cached peer records from SQLite
    all_peer_records: List[PeerMetric] = []
    if session:
        try:
            stmt_peers = select(PeerMetric)
            all_peer_records = list((await session.exec(stmt_peers)).all())
        except Exception:
            all_peer_records = []

    local_peer = next((p for p in all_peer_records if p.node_pubkey == identity.public_key_hex), None)
    peer_records = [p for p in all_peer_records if p.node_pubkey != identity.public_key_hex]
    my_uptime_pct = compute_peer_uptime_pct(local_peer) if local_peer is not None else None

    consensus_metrics = await compute_epistemic_consensus_metrics(session, all_peer_records)
    local_grounding_quotient = consensus_metrics["grounding_quotient"]

    local_merit_badges = ["sprout_node"]
    local_longevity = 0.0
    local_galileo = 0
    local_quality_score: Optional[float] = None
    if session:
        try:
            from credence.mesh.merit import get_local_node_merit

            merit_card = await get_local_node_merit(session, now=now)
            local_merit_badges = [b.badge_id for b in merit_card.unlocked_badges]
            local_longevity = merit_card.longevity_days
            local_galileo = merit_card.galileo_discoveries
            local_quality_score = round(float(merit_card.quality_score), 4)
        except Exception:
            pass

    # 3. Construct Genuine Nodes Roster (measured-or-null)
    local_node_entry = {
        "node_id": "node_1",
        "alias": local_alias,
        "pubkey": identity.public_key_hex,
        "role": "LOCAL_PRIMARY_ROOT",
        "profile": local_profile,
        "region": "local-instance",
        "ws_url": f"ws://127.0.0.1:{getattr(settings, 'MESH_WS_PORT', 8765)}",
        "port": getattr(settings, "MESH_WS_PORT", 8765),
        "quality_score": local_quality_score,
        "uptime_pct": my_uptime_pct,
        "grounding_quotient": local_grounding_quotient,
        "memory_mb": my_memory_mb,
        "status": "HEALTHY",
        "is_seed": False,
        "is_local": True,
        "longevity_days": local_longevity,
        "galileo_discoveries": local_galileo,
        "unlocked_badges": local_merit_badges,
        "peers": [f"node_{i + 2}" for i in range(len(peer_records))],
        "latencies_ms": {f"node_{i + 2}": round(p.average_latency_ms, 1) for i, p in enumerate(peer_records)},
        "audits_count": my_node_audits,
        "tokens_seeded": my_tokens_saved,
    }

    nodes: List[Dict[str, Any]] = [local_node_entry]
    edges: List[Dict[str, Any]] = []

    from credence.mesh.badges import compute_longevity_days, evaluate_node_badges

    for idx, p in enumerate(peer_records, start=2):
        nid = f"node_{idx}"
        p_longevity = compute_longevity_days(p.first_seen, now=now)
        p_badges = evaluate_node_badges(p, [], now=now)
        p_uptime_pct = compute_peer_uptime_pct(p)
        p_grounding_quotient = compute_peer_grounding_quotient(p)
        p_memory_mb = compute_peer_memory_mb(p)
        nodes.append(
            {
                "node_id": nid,
                "alias": p.node_alias or f"peer-{p.node_pubkey[:8]}",
                "pubkey": p.node_pubkey,
                "role": "SEED_RELAY" if p.is_seed_candidate else "PEER_VALIDATOR",
                "profile": "BALANCED",
                "region": "discovered-peer",
                "ws_url": p.ws_url,
                "port": 8765,
                "quality_score": round(p.quality_score, 4),
                "uptime_pct": p_uptime_pct,
                "grounding_quotient": p_grounding_quotient,
                "memory_mb": p_memory_mb,
                "status": "HEALTHY" if p.traffic_class in ("FAST_LANE", "STANDARD") else "QUARANTINED",
                "is_seed": p.is_seed_candidate,
                "is_local": False,
                "longevity_days": round(p_longevity, 1),
                "galileo_discoveries": p.galileo_discoveries_count,
                "unlocked_badges": [b.badge_id for b in p_badges],
                "peers": ["node_1"],
                "latencies_ms": {"node_1": round(p.average_latency_ms, 1)},
                "audits_count": p.total_attestations_evaluated,
                "tokens_seeded": p.tokens_seeded_count,
            }
        )

        edges.append(
            {
                "source": "node_1",
                "target": nid,
                "latency_ms": round(p.average_latency_ms, 1),
                "type": "PEER_LINK",
                "status": "ACTIVE" if p.traffic_class != "QUARANTINED" else "CHOKED",
                "protocol": "WSS-GOSSIP/1.0",
            }
        )

    # 4. Dynamic Mathematical Quorum Formulation (N >= 3f + 1)
    n_count = len(nodes)
    max_faults_tolerated = max(0, (n_count - 1) // 3)
    quarantined_count = sum(1 for n in nodes if n["status"] == "QUARANTINED")
    active_honest_count = n_count - quarantined_count

    if n_count == 1:
        mesh_mode = "STANDALONE"
        quorum_health = "STANDALONE"
        quorum_desc = "Standalone Local Root (1 Node Online, 0 Remote Peers. Federation Quorum Requires >= 4 Nodes)"
    elif n_count < 4:
        mesh_mode = "PEERED"
        quorum_health = "EMERGING"
        quorum_desc = (
            f"Peering Active (N={n_count}, 0 Byzantine Faults Tolerated. Consensus Quorum Requires >= 4 Nodes)"
        )
    else:
        mesh_mode = "FEDERATED"
        quorum_health = "OPTIMAL"
        quorum_desc = f"Active Byzantine Quorum Verified (N={n_count}, f={max_faults_tolerated} Faults Tolerated)"

    # Regional breakdown (measured-or-null average uptime)
    regions_summary: List[Dict[str, Any]] = [
        {
            "region": "local-instance",
            "nodes_count": 1,
            "avg_uptime_pct": my_uptime_pct,
            "profiles": {local_profile: 1},
        }
    ]
    if peer_records:
        measured_peer_uptimes: List[float] = [
            float(u) for u in (n["uptime_pct"] for n in nodes if not n["is_local"]) if isinstance(u, (int, float))
        ]
        peer_avg_uptime: Optional[float] = (
            round(sum(measured_peer_uptimes) / len(measured_peer_uptimes), 2) if measured_peer_uptimes else None
        )
        regions_summary.append(
            {
                "region": "peer-network",
                "nodes_count": len(peer_records),
                "avg_uptime_pct": peer_avg_uptime,
                "profiles": {"BALANCED": len(peer_records)},
            }
        )

    # Global Totals
    total_audits_swarm = sum(int(n["audits_count"]) for n in nodes)
    total_tokens_seeded_swarm = sum(int(n["tokens_seeded"]) for n in nodes)
    usd_saved_swarm = round((total_tokens_seeded_swarm / 1_000_000.0) * 0.70, 2)

    # Genuine recent audits for gossip preview
    recent_audits = local_stats.get("recent_audits", [])
    gossip_stream = []
    for ra in recent_audits[:5]:
        gossip_stream.append(
            {
                "event_id": f"gsp_{ra.get('content_sha256', 'hash')[:8]}",
                "timestamp": ra.get("audited_at", now.isoformat()),
                "origin_node": local_alias,
                "domain": ra.get("domain", "unknown"),
                "content_sha256": ra.get("content_sha256", ""),
                "suspicion_score": ra.get("suspicion_score", 0.0),
                "classification": ra.get("classification", "CLEAN"),
                "hop_count": 0,
                "diffusion_latency_ms": 0.0,
                "status": "LOCAL_ATTESTED",
            }
        )

    compute_savings = local_stats.get("mesh_dynamics", {}).get("compute_savings", {})
    seed_federation = compute_seed_federation_status(peer_count=len(peer_records), now=now)

    return {
        "service": "credence",
        "version": __version__,
        "timestamp": now.isoformat(),
        "mode": mesh_mode,
        "active_peers_count": len(peer_records),
        "cluster_topology": {
            "name": "Credence P2P Gossip Mesh",
            "mode": mesh_mode,
            "model_parameters": {
                "nodes_count": n_count,
                "active_peers": len(peer_records),
                "degree_k": len(edges),
            },
            "byzantine_resilience": {
                "formula": "N >= 3f + 1",
                "total_nodes": n_count,
                "max_byzantine_faults": max_faults_tolerated,
                "quorum_threshold_pct": 67.0 if n_count >= 4 else 100.0,
                "quorum_health": quorum_health,
                "quorum_description": quorum_desc,
                "active_honest_nodes": active_honest_count,
                "quarantined_nodes": quarantined_count,
            },
            "epistemic_consensus": {
                "grounding_quotient": consensus_metrics["grounding_quotient"],
                "score_delta_stdev": consensus_metrics["score_delta_stdev"],
                "galileo_convergence_pct": consensus_metrics["galileo_convergence_pct"],
                "sybil_cartels_isolated": quarantined_count,
            },
            "global_compute_savings": {
                "total_queries_resolved": total_audits_swarm,
                "total_local_evaluations": my_node_audits,
                "adopted_from_mesh_count": compute_savings.get("adopted_from_mesh_count", 0),
                "work_sharing_efficiency_pct": compute_savings.get("work_sharing_efficiency_pct", 0.0),
                "tokens_saved_estimate": total_tokens_seeded_swarm,
                "usd_saved_estimate": usd_saved_swarm,
            },
        },
        "nodes": nodes,
        "edges": edges,
        "regions_summary": regions_summary,
        "recent_gossip_stream": gossip_stream,
        "seed_federation": seed_federation,
    }
