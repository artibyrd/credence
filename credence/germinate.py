"""Autonomous Node Germination & Miracle-Gro Ignition Engine for Credence.

Provides a zero-friction, single-call lifecycle to ignite fresh Credence nodes:
1. Epistemic Genesis: Generates / loads local Ed25519 node identity.
2. Peer Mesh Inoculation: Imports and verifies signed peer attestations (0 tokens).
3. Soil Preparation: Sows 24 preset categorized feed subscriptions across 4 tiers.
4. Miracle-Gro Sifting Burst: Audits the top novel articles immediately.
5. Web Catalog Sync: Exports reports.json for instant Zero-Build Web UI hydration.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.feeds.worker import bootstrap_preset_feeds, compute_feed_affinity, sync_single_feed
from credence.identity import (
    GENESIS_NODE_PUBLIC_KEY_HEX,
    load_or_create_node_identity,
    verify_attestation_dict,
    verify_attestation_pack_bundle,
)
from credence.models import (
    NON_AUTHORITATIVE_AUDIT_METHODS,
    Audit,
    FeedItem,
    FeedSubscription,
    Snapshot,
    Violation,
    public_audit_clause,
)
from credence.pipeline.evaluator import audit_url
from credence.pipeline.governor import get_token_headroom_status
from credence.storage.backup.packs import (
    build_signed_attestation_from_db,
    export_attestation_pack,
    persist_verified_attestation,
)

logger = logging.getLogger("credence.germinate")


class GerminationSummary(BaseModel):
    """Structured telemetry output summarizing a completed germination lifecycle."""

    status: str = Field(default="germinated", description="Germination status")
    identity_pubkey: str = Field(..., description="Node Ed25519 public key")
    peer_attestations_adopted: int = Field(default=0, description="Attestations adopted from mesh (0 tokens)")
    rejected_invalid_signatures: int = Field(
        default=0, description="Mesh attestations rejected due to invalid or missing Ed25519 signatures"
    )
    tokens_saved_mesh: int = Field(default=0, description="Estimated LLM tokens saved via mesh adoption")
    feeds_sowed: int = Field(default=0, description="Syndicated feed subscriptions initialized")
    novel_items_audited: int = Field(default=0, description="Novel articles evaluated during germination burst")
    total_reports_ready: int = Field(default=0, description="Total audit reports available in local database")
    duration_seconds: float = Field(default=0.0, description="Total duration of germination in seconds")
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(),
        description="Germination completion timestamp",
    )


def _resolve_default_genesis_seed_path() -> Path:
    """Return canonical path to the bundled Genesis attestations seed pack."""
    pkg_seed = Path(__file__).resolve().parent / "seeds" / "genesis_attestations.json"
    if pkg_seed.exists():
        return pkg_seed
    return Path(__file__).resolve().parent.parent / "web" / "credence.nexus" / "genesis_attestations.json"


async def _inoculate_single_attestation(session: AsyncSession, item: Dict[str, Any]) -> bool:
    """Verify Ed25519 signature and inoculate a single attestation, preserving its signed audited_at."""
    report, _sp, err = verify_attestation_dict(item)
    if report is None:
        logger.warning("Rejected mesh attestation during germination inoculation: %s", err)
        return False
    if report.evaluation_method in NON_AUTHORITATIVE_AUDIT_METHODS:
        logger.warning("Rejected non-authoritative mesh attestation (%s)", report.evaluation_method)
        return False

    outcome = await persist_verified_attestation(session, item, report, create_feed_item=True)
    return outcome in ("adopted", "superseded")


async def inoculate_from_mesh_seeds_with_stats(
    session: AsyncSession,
    pack_path: Optional[Path] = None,
    trusted_pubkeys: Optional[set[str] | frozenset[str]] = None,
) -> Dict[str, int]:
    """Verify bundle + per-item Ed25519 signatures and inoculate Genesis seed attestations.

    When germinating from the default bundled Genesis seeds (`pack_path is None`), pins both
    `bundle_signature` and every item's `node_pubkey` to `GENESIS_NODE_PUBLIC_KEY_HEX` unless
    explicit `trusted_pubkeys` are provided.
    """
    using_default_genesis = pack_path is None
    resolved_path = _resolve_default_genesis_seed_path() if using_default_genesis else pack_path

    if trusted_pubkeys is not None:
        effective_trusted: Optional[set[str]] = {k.lower() for k in trusted_pubkeys}
        require_bundle_sig = using_default_genesis
    elif using_default_genesis:
        effective_trusted = {GENESIS_NODE_PUBLIC_KEY_HEX.lower()}
        require_bundle_sig = True
    else:
        effective_trusted = None
        require_bundle_sig = False

    stats = {
        "adopted_count": 0,
        "superseded_untrusted": 0,
        "conflicts": 0,
        "skipped_existing": 0,
        "rejected_invalid_signatures": 0,
    }
    if resolved_path is None or not resolved_path.exists():
        logger.warning("Genesis attestations pack not found at %s; skipping mesh inoculation", resolved_path)
        return stats

    try:
        data = json.loads(resolved_path.read_text(encoding="utf-8"))
    except Exception as e:
        logger.error("Failed to parse genesis attestations pack: %s", e)
        return stats

    if not isinstance(data, dict) or not isinstance(data.get("attestations"), list):
        logger.warning("Malformed genesis attestations pack at %s", resolved_path)
        return stats

    attestations: List[Dict[str, Any]] = data["attestations"]
    bundle_ok, bundle_err = verify_attestation_pack_bundle(
        data,
        trusted_pubkeys=effective_trusted,
        require_bundle_signature=require_bundle_sig,
    )
    if not bundle_ok:
        logger.warning("Rejected genesis attestations pack %s: %s", resolved_path, bundle_err)
        stats["rejected_invalid_signatures"] = len(attestations)
        return stats

    for item in attestations:
        try:
            report, _sp, err = verify_attestation_dict(item)
            if report is None or report.evaluation_method in NON_AUTHORITATIVE_AUDIT_METHODS:
                stats["rejected_invalid_signatures"] += 1
                reason = err if report is None else f"non-authoritative method ({report.evaluation_method})"
                logger.warning("Rejected seed attestation: %s", reason)
                continue
            if effective_trusted is not None and (report.node_pubkey or "").lower() not in effective_trusted:
                stats["rejected_invalid_signatures"] += 1
                logger.warning("Rejected seed attestation from unpinned signer %s", report.node_pubkey)
                continue

            outcome = await persist_verified_attestation(
                session,
                item,
                report,
                create_feed_item=True,
                trusted_pubkeys=effective_trusted,
            )
            if outcome == "adopted":
                stats["adopted_count"] += 1
            elif outcome == "superseded":
                stats["adopted_count"] += 1
                stats["superseded_untrusted"] += 1
            elif outcome == "conflict":
                stats["conflicts"] += 1
                stats["skipped_existing"] += 1
            else:
                stats["skipped_existing"] += 1
        except Exception as e:
            await session.rollback()
            logger.debug("Concurrent germination inoculation collision handled: %s", e)

    return stats


async def inoculate_from_mesh_seeds(
    session: AsyncSession,
    pack_path: Optional[Path] = None,
    trusted_pubkeys: Optional[set[str] | frozenset[str]] = None,
) -> int:
    """Inoculate local database with cryptographically verified Genesis seeds at $0.00 token cost."""
    stats = await inoculate_from_mesh_seeds_with_stats(
        session,
        pack_path=pack_path,
        trusted_pubkeys=trusted_pubkeys,
    )
    return stats["adopted_count"]


async def _process_pending_burst_item(
    session: AsyncSession,
    item: FeedItem,
    profile_override: Any,
    relay: Optional[Any],
) -> bool:
    """Evaluate or adopt a single pending feed item during germination burst."""
    stmt_check = (
        select(Audit, Snapshot)
        .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id))
        .where(public_audit_clause(), Snapshot.url == item.item_url)
    )
    if (await session.exec(stmt_check)).first():
        item.processing_status = "mesh_adopted"
        session.add(item)
        await session.commit()
        return False

    headroom = await get_token_headroom_status(session, profile_override=profile_override)
    if headroom.circuit_breaker_tripped:
        logger.warning("Governor headroom reached during germination burst; stopping early")
        return False

    try:
        report = await audit_url(item.item_url, profile_override=profile_override)
        item.processing_status = "audited"
        session.add(item)
        await session.commit()
        logger.info("Germination burst audited: %s (score: %.1f)", item.item_url, report.suspicion_score)

        if relay is not None and hasattr(relay, "broadcast_attestation"):
            try:
                await relay.broadcast_attestation(report)
            except Exception as be:
                logger.debug("Failed to broadcast germination report to mesh: %s", be)
        return True
    except Exception as e:
        logger.warning("Germination burst audit failed for %s: %s", item.item_url, e)
        item.processing_status = "error"
        session.add(item)
        await session.commit()
        return False


async def run_germination_sifting_burst(
    session: AsyncSession,
    burst_limit: int = 3,
    profile_override: Any = None,
    node_pubkey: Optional[str] = None,
    relay: Optional[Any] = None,
) -> int:
    """Execute a rapid initial sifting burst over active Tier-1 feed subscriptions."""
    stmt = select(FeedSubscription).where(FeedSubscription.is_active == True)  # noqa: E712
    subscriptions = list((await session.exec(stmt)).all())
    if not subscriptions:
        return 0

    if node_pubkey:
        subscriptions.sort(key=lambda s: compute_feed_affinity(node_pubkey, s.feed_url), reverse=True)

    sem = asyncio.Semaphore(5)

    async def _safe_sync_sub(sub_to_sync: FeedSubscription) -> None:
        async with sem:
            try:
                await sync_single_feed(session=session, subscription=sub_to_sync, evaluate_novel=False, dry_run=False)
            except Exception as e:
                logger.debug("Feed sync non-fatal warning for %s: %s", sub_to_sync.feed_url, e)

    await asyncio.gather(*[_safe_sync_sub(s) for s in subscriptions])

    audited_count = 0
    for sub in subscriptions:
        if audited_count >= burst_limit:
            break

        stmt_pending = (
            select(FeedItem)
            .where(FeedItem.feed_id == sub.id, FeedItem.processing_status == "pending")
            .limit(burst_limit - audited_count)
        )
        pending_items = list((await session.exec(stmt_pending)).all())

        for item in pending_items:
            if audited_count >= burst_limit:
                break
            if await _process_pending_burst_item(session, item, profile_override, relay):
                audited_count += 1

    return audited_count


SYNTHETIC_FIXTURE_PATTERNS = (
    "example.com",
    "deceptive-news.fake",
    "text://",
    "file://",
)


DEFAULT_WEB_REPORT_DIR: Path = Path(__file__).resolve().parent.parent / "web" / "credence.report"


async def export_catalog_to_disk(
    session: AsyncSession,
    output_dir: Optional[Path] = None,
    exclude_fixtures: bool = True,
) -> Path:
    """Export local database reports to static reports.json and genesis_attestations.json with reproducible signable_payloads."""
    if output_dir is None:
        output_dir = DEFAULT_WEB_REPORT_DIR

    output_dir.mkdir(parents=True, exist_ok=True)
    out_file = output_dir / "reports.json"
    identity = load_or_create_node_identity()

    stmt = (
        select(Audit, Snapshot)
        .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id), isouter=True)
        .where(public_audit_clause())
        .order_by(col(Audit.audited_at).desc())
    )
    results = list((await session.exec(stmt)).all())

    catalog_items = []
    seen_urls: set[str] = set()

    for audit, snap in results:
        snap_url = (snap.url if snap and snap.url else "").strip()
        if exclude_fixtures and any(pattern in snap_url for pattern in SYNTHETIC_FIXTURE_PATTERNS):
            continue

        if snap_url and snap_url in seen_urls:
            continue
        if snap_url:
            seen_urls.add(snap_url)

        stmt_v = select(Violation).where(Violation.audit_id == audit.id)
        violations = list((await session.exec(stmt_v)).all())
        built = build_signed_attestation_from_db(audit, snap, violations, identity)
        if built is None:
            continue
        report, signable_payload = built

        cat = (
            "satire"
            if report.is_satire
            else (
                "best" if report.suspicion_score <= 15.0 else ("worst" if report.suspicion_score >= 60.0 else "recent")
            )
        )

        catalog_items.append(
            {
                **signable_payload,
                "id": snap_url or audit.content_sha256,
                "title": snap.title if snap and snap.title else (audit.content_sha256[:24] + "..."),
                "byline": snap.byline if snap and snap.byline else "",
                "category": cat,
                "article_text": "",
                "violations_count": len(signable_payload["violations"]),
                "signable_payload": copy.deepcopy(signable_payload),
                "node_pubkey": report.node_pubkey,
                "node_signature": report.node_signature,
            }
        )

    payload = {
        "status": "ready",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_reports": len(catalog_items),
        "reports": catalog_items,
    }
    out_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    try:
        nexus_seeds = output_dir.parent / "credence.nexus" / "genesis_attestations.json"
        await export_attestation_pack(session=session, output_path=nexus_seeds)
    except Exception as ee:
        logger.debug("Signed attestation pack export note: %s", ee)

    return out_file


async def germinate_node(
    session: AsyncSession,
    burst_items: int = 3,
    sync_mesh: bool = True,
    profile_override: Any = None,
    verbose: bool = True,
    relay: Optional[Any] = None,
    output_dir: Optional[Path] = None,
) -> GerminationSummary:
    """Execute complete autonomous germination lifecycle for a Credence node (Genesis or Incremental)."""
    t_start = time.perf_counter()
    from sqlmodel import func

    stmt_total_audits_init = select(func.count(col(Audit.id))).where(public_audit_clause())
    initial_audits = (await session.exec(stmt_total_audits_init)).first() or 0
    is_incremental = initial_audits > 0

    identity = load_or_create_node_identity()
    if verbose:
        mode_label = "INCREMENTAL" if is_incremental else "FULL GENESIS"
        logger.info(
            "🔑 Step 1/5: Epistemic Genesis (%s) loaded (pubkey: %s...)", mode_label, identity.public_key_hex[:16]
        )

    if sync_mesh:
        inoc_stats = await inoculate_from_mesh_seeds_with_stats(session)
        adopted_count = inoc_stats["adopted_count"]
        rejected_count = inoc_stats["rejected_invalid_signatures"]
    else:
        adopted_count = 0
        rejected_count = 0

    if verbose and sync_mesh:
        logger.info(
            "💧 Step 2/5: Inoculated %d peer attestations from Genesis mesh (%d rejected, 0 tokens)",
            adopted_count,
            rejected_count,
        )

    sowed_count = await bootstrap_preset_feeds(session)
    if verbose:
        logger.info("🌱 Step 3/5: Sowed %d preset feed subscriptions across 4 tiers", sowed_count)

    novel_audited = 0
    if burst_items > 0:
        novel_audited = await run_germination_sifting_burst(
            session=session,
            burst_limit=burst_items,
            profile_override=profile_override,
            node_pubkey=identity.public_key_hex,
            relay=relay,
        )
        if verbose:
            logger.info("⚡ Step 4/5: Miracle-Gro burst evaluated %d novel articles", novel_audited)

    await export_catalog_to_disk(session, output_dir=output_dir)
    if verbose:
        logger.info("📦 Step 5/5: Exported static web catalogs (reports.json and genesis_attestations.json)")

    total_reports = (await session.exec(select(func.count(col(Audit.id))).where(public_audit_clause()))).first() or 0
    total_feeds = (await session.exec(select(func.count(col(FeedSubscription.id))))).first() or 0
    duration = time.perf_counter() - t_start

    return GerminationSummary(
        status="incremental_ready" if is_incremental else "germinated",
        identity_pubkey=identity.public_key_hex,
        peer_attestations_adopted=adopted_count,
        rejected_invalid_signatures=rejected_count,
        tokens_saved_mesh=adopted_count * 2500,
        feeds_sowed=total_feeds,
        novel_items_audited=novel_audited,
        total_reports_ready=total_reports,
        duration_seconds=round(duration, 3),
    )
