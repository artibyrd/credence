"""Public-seam unit tests for SQLite query scale bounds, index migrations, and 400 guards (Slice 2)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Tuple

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.config import settings
from credence.db import init_db
from credence.models import (
    MESH_UNVERIFIED_CONTRIBUTOR_METHOD,
    REMOTE_WORKER_ANCHOR_METHOD,
    Audit,
    AuditJob,
    FeedItem,
    PeerMetric,
    Snapshot,
    Violation,
    WorkerRecord,
    utc_now,
)
from credence.server.app import create_server_app

pytestmark = pytest.mark.unit


def _record_select_statements(engine: AsyncEngine) -> List[Tuple[str, Any]]:
    """Attach a listener recording (statement, parameters) for SELECT queries on the sync engine."""
    recorded: List[Tuple[str, Any]] = []

    def _before_cursor_execute(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        stripped = statement.lstrip()
        if stripped.upper().startswith("SELECT"):
            recorded.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", _before_cursor_execute)
    return recorded


async def _assert_all_selects_bounded(
    engine: AsyncEngine,
    recorded: List[Tuple[str, Any]],
    max_rows: int = 50,
) -> None:
    """Execute each recorded SELECT on an async connection to verify no query hydrates full tables."""
    snapshot = list(recorded)
    assert len(snapshot) > 0, "Expected at least one SELECT query to be recorded"
    async with engine.connect() as conn:
        for stmt, params in snapshot:
            res = await conn.exec_driver_sql(stmt, params or ())
            rows = res.fetchall()
            assert len(rows) <= max_rows, f"Unbounded SELECT returned {len(rows)} rows (limit={max_rows}): {stmt}"


@pytest.mark.asyncio
async def test_init_db_adds_indexes_to_preexisting_sqlite_tables(tmp_path: Path) -> None:
    """init_db() must idempotently create performance indexes on pre-existing SQLite tables restored from GCS."""
    db_file = tmp_path / "legacy_pre_v235.db"
    raw = sqlite3.connect(db_file)
    try:
        raw.executescript(
            """
            CREATE TABLE snapshot (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url VARCHAR NOT NULL,
                captured_at DATETIME NOT NULL,
                content_sha256 VARCHAR NOT NULL,
                simhash_64 VARCHAR NOT NULL,
                clean_text_length INTEGER NOT NULL DEFAULT 0,
                word_count INTEGER NOT NULL DEFAULT 0,
                is_satire_cue BOOLEAN NOT NULL DEFAULT 0,
                revision_index INTEGER NOT NULL DEFAULT 1,
                token_drift FLOAT NOT NULL DEFAULT 0.0,
                is_editorial_update BOOLEAN NOT NULL DEFAULT 0
            );
            CREATE TABLE audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_id INTEGER NOT NULL,
                audited_at DATETIME NOT NULL,
                content_sha256 VARCHAR NOT NULL,
                suspicion_score FLOAT NOT NULL DEFAULT 0.0,
                suspicion_density FLOAT NOT NULL DEFAULT 0.0,
                confidence_score FLOAT NOT NULL DEFAULT 1.0,
                classification VARCHAR NOT NULL DEFAULT 'CLEAN',
                violations_added_count INTEGER NOT NULL DEFAULT 0,
                violations_resolved_count INTEGER NOT NULL DEFAULT 0,
                is_satire BOOLEAN NOT NULL DEFAULT 0,
                content_type VARCHAR NOT NULL DEFAULT 'NEWS_ARTICLE',
                taxonomies_used_json VARCHAR NOT NULL DEFAULT '{}',
                quota_preserved BOOLEAN NOT NULL DEFAULT 0,
                evaluation_method VARCHAR NOT NULL DEFAULT 'llm_multi_agent'
            );
            CREATE TABLE feeditem (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_url VARCHAR NOT NULL UNIQUE,
                title VARCHAR NOT NULL DEFAULT '',
                subject_id VARCHAR NOT NULL DEFAULT 'journalism.news',
                discovered_at DATETIME NOT NULL,
                processing_status VARCHAR NOT NULL DEFAULT 'pending',
                tokens_saved INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        raw.commit()
    finally:
        raw.close()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False, future=True)
    try:
        await init_db(engine)
        await init_db(engine)  # Must be idempotent on repeated startup calls
    finally:
        await engine.dispose()

    verify_conn = sqlite3.connect(db_file)
    try:
        feed_indexes = {row[1] for row in verify_conn.execute("PRAGMA index_list('feeditem')").fetchall()}
        audit_indexes = {row[1] for row in verify_conn.execute("PRAGMA index_list('audit')").fetchall()}
        assert "ix_feeditem_discovered_at" in feed_indexes
        assert "ix_feeditem_processing_status" in feed_indexes
        assert "ix_audit_evaluation_method" in audit_indexes

        plan_feed = " ".join(
            str(r)
            for r in verify_conn.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM feeditem WHERE processing_status = 'pending'"
            ).fetchall()
        )
        assert "ix_feeditem_processing_status" in plan_feed

        plan_audit = " ".join(
            str(r)
            for r in verify_conn.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM audit WHERE evaluation_method = 'llm_multi_agent'"
            ).fetchall()
        )
        assert "ix_audit_evaluation_method" in plan_audit
    finally:
        verify_conn.close()


@pytest.mark.asyncio
async def test_audits_endpoints_reject_malformed_query_params_with_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed int limit or unknown CostProfile query params in audits.py must return HTTP 400 (never 500)."""
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "test_scale_admin_secret_key")
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for bad_limit in ("not-an-int", "12.5", ""):
            res_rep = await client.get("/api/reports", params={"limit": bad_limit})
            assert res_rep.status_code == 400
            assert "limit" in res_rep.json().get("error", "").lower()

        res_aud = await client.post(
            "/api/audit?profile=nonexistent_tier",
            headers={"Authorization": "Bearer test_scale_admin_secret_key"},
            json={"url": "https://example.org/story"},
        )
        assert res_aud.status_code == 400
        assert "profile" in res_aud.json().get("error", "").lower()


@pytest.mark.asyncio
async def test_api_reports_bounded_sql_deduplication_on_multi_hundred_row_db(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/reports?limit=7 must deduplicate URLs in SQL and fetch <= 50 rows on a 260-audit corpus."""
    import asyncio

    import credence.db

    monkeypatch.setattr(credence.db, "_engine", async_engine)
    monkeypatch.setattr(credence.db, "_engine_loop", asyncio.get_running_loop())
    base_time = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)

    # Seed 220 distinct URLs + 30 repeated re-audits of the newest sentinel URL + 15 non-authoritative rows
    sentinel_snap = Snapshot(
        url="https://sentinel-wire.example/breaking-lead",
        title="Breaking Lead Story",
        site_name="Sentinel Wire",
        content_sha256="sha256:sentinel_rev_latest",
        simhash_64="0x9999",
    )
    db_session.add(sentinel_snap)
    await db_session.flush()

    for rev in range(30):
        db_session.add(
            Audit(
                snapshot_id=sentinel_snap.id,  # type: ignore[arg-type]
                audited_at=base_time + timedelta(minutes=500 + rev),
                content_sha256=f"sha256:sentinel_rev_{rev:02d}",
                suspicion_score=round(10.0 + (rev % 5), 1),
                suspicion_density=0.5,
                confidence_score=0.95,
                classification="CLEAN",
                evaluation_method="sifter_rss",
            )
        )

    for idx in range(220):
        domain = "target-outlet.example" if idx % 2 == 0 else "other-wire.example"
        snap = Snapshot(
            url=f"https://{domain}/article-{idx:03d}",
            title=f"Investigative Report {idx:03d}",
            site_name=domain,
            content_sha256=f"sha256:art_{idx:03d}",
            simhash_64=f"0x{idx:04x}",
        )
        db_session.add(snap)
        await db_session.flush()
        db_session.add(
            Audit(
                snapshot_id=snap.id,  # type: ignore[arg-type]
                audited_at=base_time + timedelta(minutes=idx),
                content_sha256=snap.content_sha256,
                suspicion_score=float(idx % 60),
                suspicion_density=1.0,
                confidence_score=0.90,
                classification="CLEAN" if (idx % 60) <= 15 else "SUSPICIOUS",
                evaluation_method="llm_multi_agent",
            )
        )

    # Non-authoritative audits with even newer timestamps must NEVER appear in public /api/reports
    for idx, bad_method in enumerate((REMOTE_WORKER_ANCHOR_METHOD, MESH_UNVERIFIED_CONTRIBUTOR_METHOD)):
        unauth_snap = Snapshot(
            url=f"https://poisoned.example/unauth-{idx}",
            title=f"Poisoned {idx}",
            content_sha256=f"sha256:unauth_{idx}",
            simhash_64="0xdead",
        )
        db_session.add(unauth_snap)
        await db_session.flush()
        db_session.add(
            Audit(
                snapshot_id=unauth_snap.id,  # type: ignore[arg-type]
                audited_at=base_time + timedelta(minutes=999 + idx),
                content_sha256=unauth_snap.content_sha256,
                suspicion_score=0.0,
                classification="CLEAN",
                evaluation_method=bad_method,
            )
        )

    await db_session.commit()

    recorded = _record_select_statements(async_engine)
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        recorded.clear()
        res = await client.get("/api/reports?limit=7")
        assert res.status_code == 200
        payload = res.json()
        assert payload["count"] == 7
        assert len(payload["reports"]) == 7

        urls = [r["url"] for r in payload["reports"]]
        # 1st item must be the latest revision (rev 29) of sentinel_snap, deduplicated across all 30 revisions
        assert urls[0] == "https://sentinel-wire.example/breaking-lead"
        assert payload["reports"][0]["content_sha256"] == "sha256:sentinel_rev_29"
        # Next 6 items must be the 6 newest distinct articles (idx 219 down to 214)
        assert urls[1:] == [
            f"https://{'target-outlet.example' if i % 2 == 0 else 'other-wire.example'}/article-{i:03d}"
            for i in range(219, 213, -1)
        ]
        assert len(set(urls)) == 7
        assert all("poisoned.example" not in u for u in urls)

        await _assert_all_selects_bounded(async_engine, recorded, max_rows=25)

        # Domain-filtered query must also remain bounded and exact
        recorded.clear()
        res_dom = await client.get("/api/reports?limit=5&domain=target-outlet.example")
        assert res_dom.status_code == 200
        dom_reports = res_dom.json()["reports"]
        assert len(dom_reports) == 5
        assert [r["url"] for r in dom_reports] == [
            f"https://target-outlet.example/article-{i:03d}" for i in (218, 216, 214, 212, 210)
        ]
        await _assert_all_selects_bounded(async_engine, recorded, max_rows=25)


@pytest.mark.asyncio
async def test_merit_and_leaderboard_use_bounded_sql_count_on_feeditems(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/leaderboard and GET /api/merit must count FeedItems in SQL without hydrating 250 ORM rows."""
    import asyncio

    import credence.db
    from credence.identity import load_or_create_node_identity

    monkeypatch.setattr(credence.db, "_engine", async_engine)
    monkeypatch.setattr(credence.db, "_engine_loop", asyncio.get_running_loop())

    now = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
    local_pubkey = load_or_create_node_identity().public_key_hex

    for idx in range(250):
        db_session.add(
            FeedItem(
                item_url=f"https://feed-wire.example/item-{idx:03d}",
                title=f"Syndicated Wire Item {idx:03d}",
                subject_id="journalism.news",
                discovered_at=now - timedelta(minutes=idx),
                processing_status="evaluated",
            )
        )

    db_session.add_all(
        [
            PeerMetric(
                node_pubkey=local_pubkey,
                node_alias="local-anchor",
                ws_url="ws://127.0.0.1:8765",
                first_seen=now - timedelta(days=5),
                last_seen=now,
                total_heartbeats_sent=20,
                successful_heartbeats=20,
                total_attestations_evaluated=12,
                grounded_citations_count=12,
                total_citations_count=12,
                quality_score=0.88,
                traffic_class="FAST_LANE",
            ),
            PeerMetric(
                node_pubkey="cd" * 32,
                node_alias="remote-validator",
                ws_url="ws://127.0.0.1:8766",
                first_seen=now - timedelta(days=3),
                last_seen=now,
                total_heartbeats_sent=10,
                successful_heartbeats=9,
                total_attestations_evaluated=5,
                grounded_citations_count=5,
                total_citations_count=5,
                quality_score=0.72,
                traffic_class="STANDARD",
            ),
        ]
    )
    await db_session.commit()

    recorded = _record_select_statements(async_engine)
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        recorded.clear()
        res_lb = await client.get("/api/leaderboard?category=quality&limit=10")
        assert res_lb.status_code == 200
        lb_data = res_lb.json()
        assert lb_data["total"] == 2
        assert lb_data["leaderboard"][0]["node_pubkey"] == local_pubkey
        # 12 attestations + 250 feed items = 262 >= 100 -> sifter_pioneer unlocked (sprout + first_attestation + sifter_pioneer = 3)
        assert lb_data["leaderboard"][0]["badges_count"] >= 3
        await _assert_all_selects_bounded(async_engine, recorded, max_rows=25)

        recorded.clear()
        res_merit = await client.get("/api/merit")
        assert res_merit.status_code == 200
        merit_data = res_merit.json()
        assert merit_data["node_pubkey"] == local_pubkey
        badge_ids = {b["badge_id"] for b in merit_data["unlocked_badges"]}
        assert "sifter_pioneer" in badge_ids
        await _assert_all_selects_bounded(async_engine, recorded, max_rows=25)


@pytest.mark.asyncio
async def test_mesh_stats_and_health_use_bounded_sql_aggregates_and_exclude_non_authoritative(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/mesh/stats and GET /api/mesh/health must aggregate in SQL (<=50 rows/query) with exact math parity."""
    import asyncio
    import json

    import credence.db

    monkeypatch.setattr(credence.db, "_engine", async_engine)
    monkeypatch.setattr(credence.db, "_engine_loop", asyncio.get_running_loop())

    now = utc_now()
    three_days_ago = now - timedelta(days=3)

    # 1. Seed 210 distinct-hash public audits across known outlets, categories, and timestamps
    #    - 100 clean (score 5.0, NEWS_ARTICLE, 10 today + 90 past)
    #    - 40 low_suspicion (score 25.0, OPINION, past)
    #    - 30 suspicious (score 50.0, HEALTH_CLAIMS, past)
    #    - 20 high_deception (score 80.0, ADVERTORIAL, past)
    #    - 20 satire (score 8.0, is_satire=True, SATIRE_PARODY, past)
    seeded_public_audits: List[Audit] = []
    specs = [
        (100, "https://reuters.com/world", "Reuters", 5.0, "CLEAN", False, "NEWS_ARTICLE", 10),
        (40, "https://propublica.org/series", "ProPublica", 25.0, "LOW_SUSPICION", False, "OPINION", 0),
        (30, "https://health-blog.example/post", "Health Blog", 50.0, "SUSPICIOUS", False, "HEALTH_CLAIMS", 0),
        (20, "https://shady-outlet.fake/ad", "Shady Outlet", 80.0, "HIGH_DECEPTION", False, "UNMAPPED_CUSTOM", 0),
        (20, "https://theonion.com/humor", "The Onion", 8.0, "SATIRE_PARODY", True, "SATIRE_PARODY", 0),
    ]
    seq = 0
    for count, base_url, site, score, cls_name, is_sat, ctype, today_n in specs:
        for i in range(count):
            seq += 1
            is_inline = base_url.startswith("https://health-blog") and i == 0
            snap = Snapshot(
                url="text://inline" if is_inline else f"{base_url}/story-{seq:03d}",
                title=f"Story {seq:03d}",
                site_name="" if is_inline else site,
                content_sha256=f"sha256:unique_pub_{seq:03d}",
                simhash_64=f"0x{seq:04x}",
            )
            db_session.add(snap)
            await db_session.flush()
            ts = (now - timedelta(seconds=i)) if i < today_n else (three_days_ago - timedelta(minutes=seq))
            aud = Audit(
                snapshot_id=snap.id,  # type: ignore[arg-type]
                audited_at=ts,
                content_sha256=snap.content_sha256,
                suspicion_score=score,
                suspicion_density=1.0,
                confidence_score=0.95,
                classification=cls_name,
                is_satire=is_sat,
                content_type=ctype,
                evaluation_method="llm_multi_agent",
            )
            db_session.add(aud)
            await db_session.flush()
            seeded_public_audits.append(aud)

    # 2. Seed 4 additional public audits forming 2 multi-audit content_sha256 groups (total public audits = 214):
    #    - Group A (converged: scores 10.0 & 20.0 -> diff 10 <= 15, residuals -5, +5)
    #    - Group B (diverged:  scores 10.0 & 50.0 -> diff 40 > 15,  residuals -20, +20)
    multi_specs = [
        ("sha256:consensus_converged", 10.0),
        ("sha256:consensus_converged", 20.0),
        ("sha256:consensus_diverged", 10.0),
        ("sha256:consensus_diverged", 50.0),
    ]
    for m_idx, (m_sha, m_score) in enumerate(multi_specs):
        snap_m = Snapshot(
            url=f"https://reuters.com/consensus/item-{m_idx}",
            title=f"Consensus Item {m_idx}",
            site_name="Reuters",
            content_sha256=m_sha,
            simhash_64="0xabcd",
        )
        db_session.add(snap_m)
        await db_session.flush()
        aud_m = Audit(
            snapshot_id=snap_m.id,  # type: ignore[arg-type]
            audited_at=three_days_ago - timedelta(hours=10 + m_idx),
            content_sha256=m_sha,
            suspicion_score=m_score,
            classification="CLEAN" if m_score <= 15.0 else "LOW_SUSPICION",
            content_type="NEWS_ARTICLE",
            evaluation_method="llm_multi_agent",
        )
        db_session.add(aud_m)
        await db_session.flush()
        seeded_public_audits.append(aud_m)

    # 3. Seed 220 public Violations (200 grounded, 20 whitespace-only ungrounded) + 5 worker rejections
    for v_idx in range(220):
        target_aud = seeded_public_audits[v_idx % len(seeded_public_audits)]
        quote = f"Grounded verbatim excerpt {v_idx}" if v_idx < 200 else "   \n\t  "
        db_session.add(
            Violation(
                audit_id=target_aud.id,  # type: ignore[arg-type]
                rule_id="SPJ-1.1" if v_idx < 150 else "FALLACY-2.2",
                rule_uri="credence://taxonomy/spj-1.1",
                domain="JOURNALISTIC_ETHICS",
                cluster_id="accuracy",
                severity=3,
                confidence=0.9,
                quote_or_element=quote,
                reasoning="Test reasoning",
            )
        )
    db_session.add(
        WorkerRecord(
            worker_pubkey="ef" * 32,
            worker_alias="volunteer-1",
            grounding_rejections_count=5,
        )
    )

    # 4. Seed 30 non-authoritative audits + 200 poisoned violations that MUST be excluded everywhere
    for p_idx in range(30):
        p_snap = Snapshot(
            url=f"https://poisoned-anchor.fake/p-{p_idx}",
            title="Poison",
            content_sha256=f"sha256:poison_{p_idx}",
            simhash_64="0x0000",
        )
        db_session.add(p_snap)
        await db_session.flush()
        p_aud = Audit(
            snapshot_id=p_snap.id,  # type: ignore[arg-type]
            audited_at=now,
            content_sha256=p_snap.content_sha256,
            suspicion_score=99.0,
            classification="HIGH_DECEPTION",
            evaluation_method=(REMOTE_WORKER_ANCHOR_METHOD if p_idx % 2 == 0 else MESH_UNVERIFIED_CONTRIBUTOR_METHOD),
        )
        db_session.add(p_aud)
        await db_session.flush()
        for _ in range(7):
            db_session.add(
                Violation(
                    audit_id=p_aud.id,  # type: ignore[arg-type]
                    rule_id="POISON-9.9",
                    rule_uri="credence://poison",
                    domain="POISON_DOMAIN",
                    cluster_id="poison",
                    severity=5,
                    confidence=1.0,
                    quote_or_element="",
                    reasoning="Poisoned unverified submission",
                )
            )

    # 5. Seed 230 FeedItems (30 mesh_adopted @ 1000 tokens + 10 adopted_from_node @ 500 tokens + 190 pending)
    for f_idx in range(230):
        if f_idx < 30:
            status_val, adopted_node, saved = "mesh_adopted", "11" * 32, 1000
        elif f_idx < 40:
            status_val, adopted_node, saved = "evaluated", "22" * 32, 500
        else:
            status_val, adopted_node, saved = "pending", None, 0
        db_session.add(
            FeedItem(
                item_url=f"https://wire-feed.example/f-{f_idx:03d}",
                title=f"Feed Item {f_idx:03d}",
                subject_id="journalism.news",
                discovered_at=now - timedelta(minutes=f_idx),
                processing_status=status_val,
                adopted_from_node=adopted_node,
                tokens_saved=saved,
            )
        )

    await db_session.commit()

    recorded = _record_select_statements(async_engine)
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        recorded.clear()
        res_stats = await client.get("/api/mesh/stats")
        assert res_stats.status_code == 200
        s_data = res_stats.json()

        assert s_data["my_node"]["total_audited_lifetime"] == 214
        assert s_data["my_node"]["total_audited_today"] == 10
        # Total score = 100*5 + 40*25 + 30*50 + 20*80 + 20*8 + (10+20+10+50) = 500+1000+1500+1600+160+90 = 4850
        # 4850 / 214 = 22.6635... -> 22.7
        assert s_data["my_node"]["avg_suspicion_score"] == 22.7
        # Grounding: 200 grounded / (220 public violations + 5 worker rejections) = 200 / 225 = 0.8889
        assert s_data["my_node"]["avg_grounding_quotient"] == 0.8889

        assert s_data["verdict_distribution"] == {
            "CLEAN": 102,  # 100 + two 10.0 consensus items
            "LOW_SUSPICION": 41,  # 40 + one 20.0 consensus item
            "SUSPICIOUS": 31,  # 30 + one 50.0 consensus item
            "HIGH_DECEPTION": 20,
            "SATIRE_PARODY": 20,
        }
        hist_counts = {b["bucket"]: b["count"] for b in s_data["score_histogram"]}
        assert hist_counts == {
            "0-10 (Pristine)": 122,  # 100 (5.0) + 20 satire (8.0) + two 10.0 consensus items
            "11-25 (Clean)": 41,  # 40 (25.0) + one 20.0 consensus item
            "26-50 (Low Suspicion)": 31,  # 30 (50.0) + one 50.0 consensus item
            "51-75 (Suspicious)": 0,
            "76-100 (Deceptive)": 20,  # 20 (80.0)
        }
        assert s_data["categories_breakdown"]["NEWS_ARTICLE"] == 104
        assert s_data["categories_breakdown"]["OPINION"] == 40
        assert s_data["categories_breakdown"]["HEALTH_CLAIMS"] == 30
        assert s_data["categories_breakdown"]["SATIRE_PARODY"] == 20
        assert s_data["categories_breakdown"]["OTHER"] == 20

        # Top violations MUST exclude the 210 non-authoritative POISON-9.9 rows!
        top_rule_ids = {v["rule_id"]: v["count"] for v in s_data["top_violations"]}
        assert "POISON-9.9" not in top_rule_ids
        assert top_rule_ids == {"SPJ-1.1": 150, "FALLACY-2.2": 70}

        # Sources breakdown must include parsed netlocs and inline://raw without poisoned-anchor.fake
        sources_by_dom = {src["domain"]: src for src in s_data["sources_breakdown"]}
        assert "poisoned-anchor.fake" not in sources_by_dom
        assert sources_by_dom["reuters.com"]["total_audits"] == 104
        assert sources_by_dom["propublica.org"]["total_audits"] == 40
        assert sources_by_dom["health-blog.example"]["total_audits"] == 29
        assert sources_by_dom["inline://raw"]["total_audits"] == 1
        assert sources_by_dom["shady-outlet.fake"]["total_audits"] == 20

        # Recent audits strictly bounded to 10 and strictly authoritative
        assert len(s_data["recent_audits"]) == 10
        assert all("poisoned-anchor.fake" not in r["url"] for r in s_data["recent_audits"])

        # Mesh dynamics compute savings aggregated in SQL
        savings = s_data["mesh_dynamics"]["compute_savings"]
        assert savings["adopted_from_mesh_count"] == 40
        assert savings["tokens_saved_estimate"] == 35000
        assert savings["total_queries_resolved"] == 254

        await _assert_all_selects_bounded(async_engine, recorded, max_rows=50)

        # Now verify /api/mesh/health bounded consensus metrics
        recorded.clear()
        res_health = await client.get("/api/mesh/health")
        assert res_health.status_code == 200
        h_data = res_health.json()
        epi = h_data["cluster_topology"]["epistemic_consensus"]
        assert epi["grounding_quotient"] == 0.8889
        # Residuals [-5, +5, -20, +20] -> pstdev = sqrt(850 / 4) = 14.577
        assert epi["score_delta_stdev"] == 14.577
        # 1 converged group out of 2 multi-audit groups -> 50.0%
        assert epi["galileo_convergence_pct"] == 50.0
        await _assert_all_selects_bounded(async_engine, recorded, max_rows=50)

        # Verify explicit score_delta + finalized AuditJob consensus_verdict_json branches also stay bounded
        db_session.add_all(
            [
                AuditJob(
                    job_id="job-conv-1",
                    url="https://reuters.com/j1",
                    content_sha256="sha256:j1",
                    normalized_text="A" * 5000,
                    is_consensus_ready=True,
                    consensus_verdict_json=json.dumps({"provisional_galileo": False, "galileo_escalated_nodes": []}),
                ),
                AuditJob(
                    job_id="job-conv-2",
                    url="https://reuters.com/j2",
                    content_sha256="sha256:j2",
                    normalized_text="B" * 5000,
                    is_consensus_ready=True,
                    consensus_verdict_json=json.dumps({"provisional_galileo": False, "galileo_escalated_nodes": []}),
                ),
                AuditJob(
                    job_id="job-galileo-3",
                    url="https://reuters.com/j3",
                    content_sha256="sha256:j3",
                    normalized_text="C" * 5000,
                    is_consensus_ready=True,
                    consensus_verdict_json=json.dumps({"provisional_galileo": True, "galileo_escalated_nodes": ["n1"]}),
                ),
            ]
        )
        seeded_public_audits[0].score_delta = -4.0
        seeded_public_audits[1].score_delta = 6.0
        db_session.add_all([seeded_public_audits[0], seeded_public_audits[1]])
        await db_session.commit()

        recorded.clear()
        res_health_explicit = await client.get("/api/mesh/health")
        assert res_health_explicit.status_code == 200
        epi_explicit = res_health_explicit.json()["cluster_topology"]["epistemic_consensus"]
        # stdev([-4.0, 6.0]) = sqrt(50) = 7.071
        assert epi_explicit["score_delta_stdev"] == 7.071
        # 2 of 3 consensus jobs converged -> 66.67%
        assert epi_explicit["galileo_convergence_pct"] == 66.67
        await _assert_all_selects_bounded(async_engine, recorded, max_rows=50)
