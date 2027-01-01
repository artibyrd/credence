"""Real-Time Epistemic Feed Sifter Background Daemon for Credence.

Continuously monitors subscribed feeds, calculates dynamic quality scores (F_j),
evicts compromised feeds, executes multi-agent epistemic audits,
and gossips signed attestations across the P2P mesh.
"""

from __future__ import annotations

import asyncio
import signal
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from rich.console import Console
from rich.table import Table
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.config import COST_PROFILES, CostProfile
from credence.db import get_async_session
from credence.feeds.health import compute_feed_quality_score
from credence.feeds.worker import FeedSyncSummary, sync_subscribed_feeds
from credence.ingestion.extractor import extract_root_domain
from credence.mesh.relay import MeshGossipRelay
from credence.models import Audit, FeedItem, FeedSubscription, Snapshot, Violation, public_audit_clause
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding

console = Console()


async def run_sifting_cycle(
    session: AsyncSession,
    cost_profile: CostProfile = CostProfile.BALANCED,
    auto_audit: bool = True,
) -> FeedSyncSummary:
    """Execute one complete sifting and health evaluation cycle."""
    summary = await sync_subscribed_feeds(
        session=session,
        profile_override=COST_PROFILES.get(cost_profile),
        dry_run=not auto_audit,
        evaluate_novel=auto_audit,
    )

    # Dynamic Feed Quality Evaluation & Autonomous Eviction
    stmt = select(FeedSubscription)
    subscriptions = (await session.exec(stmt)).all()

    for sub in subscriptions:
        root_dom = extract_root_domain(sub.feed_url)
        domain_pattern = (
            root_dom
            if root_dom != "unknown-domain"
            else (sub.feed_url.split("/")[2] if len(sub.feed_url.split("/")) > 2 else sub.feed_url)
        )
        stmt_audits = (
            select(Audit, Snapshot)
            .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id))
            .where(public_audit_clause(), col(Snapshot.url).ilike(f"%{domain_pattern}%"))
            .order_by(col(Audit.audited_at).desc(), col(Audit.id).desc())
            .limit(25)
        )
        candidate_rows = list((await session.exec(stmt_audits)).all())
        matched_rows: List[Tuple[Audit, Snapshot]] = []
        for audit_row, snap_row in candidate_rows:
            if root_dom != "unknown-domain" and extract_root_domain(snap_row.url) != root_dom:
                continue
            matched_rows.append((audit_row, snap_row))
            if len(matched_rows) >= 10:
                break

        if matched_rows:
            audit_ids = [a.id for a, _ in matched_rows if a.id is not None]
            viols_by_audit: Dict[int, List[SpecialistViolationFinding]] = {}
            if audit_ids:
                stmt_viols = select(Violation).where(col(Violation.audit_id).in_(audit_ids))
                for v in (await session.exec(stmt_viols)).all():
                    quote_text = v.quote_or_element or ""
                    viols_by_audit.setdefault(v.audit_id, []).append(
                        SpecialistViolationFinding(
                            rule_id=v.rule_id,
                            rule_uri=v.rule_uri,
                            domain=v.domain,
                            cluster_id=v.cluster_id,
                            severity=max(1, min(5, int(v.severity))),
                            confidence=max(0.0, min(1.0, float(v.confidence))),
                            quote_or_element=quote_text,
                            reasoning=v.reasoning or "",
                            line_or_selector=v.line_or_selector,
                            is_grounded=bool(quote_text.strip()),
                        )
                    )

            hydrated_reports: List[AuditReport] = []
            audited_dates: List[datetime] = []
            article_titles: List[str] = []
            for audit_row, snap_row in matched_rows:
                raw_dt = audit_row.audited_at
                norm_dt = (
                    (raw_dt.replace(tzinfo=timezone.utc) if raw_dt.tzinfo is None else raw_dt.astimezone(timezone.utc))
                    if raw_dt is not None
                    else None
                )
                hydrated_reports.append(
                    AuditReport(
                        url=snap_row.url,
                        content_sha256=audit_row.content_sha256,
                        simhash_64=snap_row.simhash_64,
                        audited_at=norm_dt or datetime.now(timezone.utc),
                        suspicion_score=max(0.0, min(100.0, float(audit_row.suspicion_score))),
                        suspicion_density=max(0.0, float(audit_row.suspicion_density)),
                        confidence_score=max(0.0, min(1.0, float(audit_row.confidence_score))),
                        classification=audit_row.classification,
                        is_satire=audit_row.is_satire,
                        content_type=audit_row.content_type,
                        satire_notes=audit_row.satire_notes,
                        violations=viols_by_audit.get(audit_row.id or -1, []),
                    )
                )
                if norm_dt is not None:
                    audited_dates.append(norm_dt)
                if snap_row.title and snap_row.title.strip():
                    article_titles.append(snap_row.title.strip())

            metrics = compute_feed_quality_score(
                hydrated_reports,
                published_dates=audited_dates or None,
                article_texts=article_titles or None,
            )
            if metrics.composite_score_fj < 0.40 and sub.is_active:
                sub.is_active = False
                session.add(sub)
                console.print(
                    f"[bold red]⚠️ Feed Evicted to Quarantine:[/] {sub.title or sub.feed_url} (F_j = {metrics.composite_score_fj:.2f})"
                )

    await session.commit()
    return summary


async def get_sifter_status(session: AsyncSession) -> dict:
    """Get sifter telemetry metrics from SQLite database."""
    from sqlmodel import func

    stmt_subs = select(func.count(col(FeedSubscription.id))).where(FeedSubscription.is_active == True)  # noqa: E712
    active_subs = (await session.exec(stmt_subs)).first() or 0

    stmt_sentinels = select(func.count(col(FeedSubscription.id))).where(
        FeedSubscription.is_sentinel == True,  # noqa: E712
        FeedSubscription.is_active == True,  # noqa: E712
    )
    active_sentinels = (await session.exec(stmt_sentinels)).first() or 0

    stmt_items = select(func.count(col(FeedItem.id)))
    total_items = (await session.exec(stmt_items)).first() or 0

    stmt_audited = select(func.count(col(FeedItem.id))).where(FeedItem.processing_status == "audited")
    audited_items = (await session.exec(stmt_audited)).first() or 0

    stmt_pending = select(func.count(col(FeedItem.id))).where(FeedItem.processing_status == "pending")
    pending_items = (await session.exec(stmt_pending)).first() or 0

    stmt_last_audit = select(Audit).where(public_audit_clause()).order_by(col(Audit.audited_at).desc()).limit(1)
    last_audit = (await session.exec(stmt_last_audit)).first()

    return {
        "status": "online",
        "active_feed_subscriptions": active_subs,
        "active_sentinel_sources": active_sentinels,
        "total_feed_items_discovered": total_items,
        "total_feed_items_audited": audited_items,
        "pending_feed_items": pending_items,
        "last_audited_at": last_audit.audited_at.isoformat() if last_audit else None,
    }


class SifterDaemon:
    """Long-running async background daemon for real-time feed sifting."""

    def __init__(
        self,
        poll_interval_seconds: int = 300,
        cost_profile: CostProfile = CostProfile.BALANCED,
        auto_audit: bool = True,
        mesh_relay: Optional[MeshGossipRelay] = None,
    ):
        self.poll_interval = poll_interval_seconds
        self.cost_profile = cost_profile
        self.auto_audit = auto_audit
        self.mesh_relay = mesh_relay
        self._running = False
        self._shutdown_event = asyncio.Event()

    async def start(self, once: bool = False) -> None:
        """Start the background sifting loop (or execute single cycle if once=True)."""
        self._running = True
        console.print(
            f"[bold cyan]Starting Credence Feed Sifter Daemon[/] "
            f"(Interval: {self.poll_interval}s, Profile: {self.cost_profile.value}, Auto-Audit: {self.auto_audit}, Once: {once})"
        )

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._handle_signal)
            except (NotImplementedError, RuntimeError, ValueError):
                pass  # Windows, sub-threads, or restricted loops

        try:
            while self._running and not self._shutdown_event.is_set():
                async with get_async_session() as session:
                    summary = await run_sifting_cycle(
                        session=session,
                        cost_profile=self.cost_profile,
                        auto_audit=self.auto_audit,
                    )
                    self._render_cycle_summary(summary)
                if once:
                    break
                try:
                    await asyncio.wait_for(self._shutdown_event.wait(), timeout=self.poll_interval)
                except asyncio.TimeoutError:
                    pass  # Normal loop trigger
        finally:
            console.print("[yellow]Feed Sifter Daemon stopped cleanly.[/yellow]")

    def stop(self) -> None:
        """Signal daemon to terminate cleanly."""
        self._running = False
        self._shutdown_event.set()

    def _handle_signal(self) -> None:
        console.print("\n[bold red]Shutdown signal received. Stopping sifter...[/]")
        self.stop()

    def _render_cycle_summary(self, summary: FeedSyncSummary) -> None:
        table = Table(title="Sifter Ingestion Summary", show_header=True, header_style="bold cyan")
        table.add_column("Feeds Polled", justify="right")
        table.add_column("Unmodified (304)", justify="right")
        table.add_column("New Discovered", justify="right")
        table.add_column("Mesh Adopted (0 tokens)", justify="right", style="green")
        table.add_column("Evaluated Locally", justify="right")
        table.add_column("Tokens Saved", justify="right", style="yellow")

        table.add_row(
            str(summary.total_feeds_polled),
            str(summary.feeds_unmodified_304),
            str(summary.new_items_discovered),
            str(summary.items_adopted_from_mesh),
            str(summary.items_evaluated_locally),
            f"{summary.tokens_saved_total:,}",
        )
        console.print(table)
