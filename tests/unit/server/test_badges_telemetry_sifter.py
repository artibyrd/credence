"""Public-seam unit tests for fail-closed publisher badges, honest telemetry, and sifter eviction (Slice 3)."""

from __future__ import annotations

import asyncio
import socket
import xml.etree.ElementTree as ET
from datetime import timedelta
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel.ext.asyncio.session import AsyncSession

import credence.db
from credence.feeds.sifter import run_sifting_cycle
from credence.models import (
    MESH_UNVERIFIED_CONTRIBUTOR_METHOD,
    Audit,
    FeedItem,
    FeedSubscription,
    Snapshot,
    Violation,
    utc_now,
)
from credence.server.app import create_server_app

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_empty_db_leaderboard_and_merit_emit_zero_fake_telemetry(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty PeerMetric DB must return [] on /api/leaderboard and honest 0.0 ratios on uninitialized /api/merit."""
    monkeypatch.setattr(credence.db, "_engine", async_engine)
    monkeypatch.setattr(credence.db, "_engine_loop", asyncio.get_running_loop())

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res_lb = await client.get("/api/leaderboard?category=quality&limit=10")
        assert res_lb.status_code == 200
        lb_payload = res_lb.json()
        assert lb_payload["total"] == 0
        assert lb_payload["leaderboard"] == []

        res_merit = await client.get("/api/merit")
        assert res_merit.status_code == 200
        card = res_merit.json()
        assert card["tier"] == "SPROUT"
        assert card["quality_score"] == 0.0
        assert card["uptime_ratio"] == 0.0
        assert card["grounding_ratio"] == 0.0
        assert card["concordance_factor"] == 0.0
        assert card["node_pubkey"] != "00" * 32

        # Cryptographic Ed25519 merit signature must still verify cleanly at 0.0 uninitialized defaults
        res_verify = await client.post("/api/merit/verify", json=card)
        assert res_verify.status_code == 200
        assert res_verify.json()["valid"] is True
        assert res_verify.json()["tampered"] is False


@pytest.mark.asyncio
async def test_publisher_badge_fails_closed_on_unaudited_and_scores_low_dci_outside_top_100(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unaudited publishers must get grey UNAUDITED SVG; deceptive outlets outside top-100 must never get 85% CLEAN."""
    monkeypatch.setattr(credence.db, "_engine", async_engine)
    monkeypatch.setattr(credence.db, "_engine_loop", asyncio.get_running_loop())

    now = utc_now()

    # Seed 104 pristine publishers so the 105th publisher sits outside any top-100 'best' leaderboard window
    for idx in range(104):
        snap_p = Snapshot(
            url=f"https://pristine-{idx:03d}.example/investigative-report",
            title=f"Pristine Investigation {idx}",
            byline="Jane Doe, Senior Correspondent",
            site_name=f"Pristine {idx}",
            content_sha256=f"sha256:pristine_{idx:03d}",
            simhash_64=f"0x1{idx:03x}",
        )
        db_session.add(snap_p)
        await db_session.flush()
        db_session.add(
            Audit(
                snapshot_id=snap_p.id,  # type: ignore[arg-type]
                audited_at=now,
                content_sha256=snap_p.content_sha256,
                suspicion_score=2.0,
                suspicion_density=0.0,
                confidence_score=0.98,
                classification="CLEAN",
                evaluation_method="llm_multi_agent",
            )
        )

    # Seed deceptive publisher #105 under a subdomain URL
    snap_shady = Snapshot(
        url="https://news.shady-105.example/miracle-clickbait",
        title="Shocking Secret Pill",
        byline="",
        site_name="Shady 105",
        content_sha256="sha256:shady_105",
        simhash_64="0xbad1",
    )
    db_session.add(snap_shady)
    await db_session.flush()
    db_session.add(
        Audit(
            snapshot_id=snap_shady.id,  # type: ignore[arg-type]
            audited_at=now,
            content_sha256=snap_shady.content_sha256,
            suspicion_score=92.0,
            suspicion_density=25.0,
            confidence_score=0.95,
            classification="HIGH_DECEPTION",
            evaluation_method="llm_multi_agent",
        )
    )

    # Seed non-authoritative audit for an unaudited domain — must still fail closed to UNAUDITED
    snap_unauth = Snapshot(
        url="https://unverified-spoof.example/fake-clean",
        title="Fake Clean",
        byline="Spoofer",
        content_sha256="sha256:unauth_spoof",
        simhash_64="0x0001",
    )
    db_session.add(snap_unauth)
    await db_session.flush()
    db_session.add(
        Audit(
            snapshot_id=snap_unauth.id,  # type: ignore[arg-type]
            audited_at=now,
            content_sha256=snap_unauth.content_sha256,
            suspicion_score=0.0,
            suspicion_density=0.0,
            classification="CLEAN",
            evaluation_method=MESH_UNVERIFIED_CONTRIBUTOR_METHOD,
        )
    )
    await db_session.commit()

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Completely unknown scam domain -> grey UNAUDITED SVG
        res_unknown = await client.get("/api/badge/publisher/unaudited-fake-scam-9999.example.svg")
        assert res_unknown.status_code == 200
        assert "image/svg+xml" in res_unknown.headers["content-type"]
        ET.fromstring(res_unknown.text)
        assert "unaudited-fake-scam-9999.example" in res_unknown.text
        assert "UNAUDITED" in res_unknown.text
        assert "#475569" in res_unknown.text
        assert "85%" not in res_unknown.text
        assert "CLEAN" not in res_unknown.text

        # 2. Non-authoritative-only domain -> grey UNAUDITED SVG
        res_unauth = await client.get("/api/badge/publisher/unverified-spoof.example.svg")
        assert res_unauth.status_code == 200
        assert "UNAUDITED" in res_unauth.text
        assert "CLEAN" not in res_unauth.text

        # 3. Lookalike suffix domain must NOT inherit pristine-000.example's score
        res_lookalike = await client.get("/api/badge/publisher/evil-pristine-000.example.svg")
        assert res_lookalike.status_code == 200
        assert "UNAUDITED" in res_lookalike.text
        assert "HIGH_INTEGRITY" not in res_lookalike.text

        # 4. Deceptive publisher #105 requested with uppercase + www. subdomain + .svg -> real 26.5% DECEPTIVE
        res_shady = await client.get("/api/badge/publisher/WWW.Shady-105.EXAMPLE.svg")
        assert res_shady.status_code == 200
        ET.fromstring(res_shady.text)
        assert "shady-105.example" in res_shady.text
        assert "26.5%" in res_shady.text
        assert "DECEPTIVE" in res_shady.text
        assert "85%" not in res_shady.text
        assert "CLEAN" not in res_shady.text

        # 5. Genuine pristine publisher -> HIGH_INTEGRITY
        res_pristine = await client.get("/api/badge/publisher/pristine-000.example.svg")
        assert res_pristine.status_code == 200
        ET.fromstring(res_pristine.text)
        assert "pristine-000.example" in res_pristine.text
        assert "99%" in res_pristine.text
        assert "HIGH_INTEGRITY" in res_pristine.text


@pytest.mark.asyncio
async def test_weather_endpoint_emits_zero_fake_science_and_health_and_aggregates_real_subjects(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/weather must never emit fabricated 'Science & Health' (weather - 5.0) and must reflect real subjects."""
    monkeypatch.setattr(credence.db, "_engine", async_engine)
    monkeypatch.setattr(credence.db, "_engine_loop", asyncio.get_running_loop())

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Empty DB -> single honest 'All Audited Web' aggregate with 0 audits, zero fake 'Science & Health'
        res_empty = await client.get("/api/weather")
        assert res_empty.status_code == 200
        w_empty = res_empty.json()
        assert w_empty["total_web_audits"] == 0
        cat_names_empty = [c["category_name"] for c in w_empty["categories"]]
        assert "Science & Health" not in cat_names_empty
        assert cat_names_empty == ["All Audited Web"]
        assert w_empty["categories"][0]["total_audited"] == 0

        # 2. Uncategorized direct audits -> single 'All Audited Web' aggregate with real audit count & score
        now = utc_now()
        s1 = Snapshot(url="https://direct.example/a1", title="Direct 1", content_sha256="sha256:d1", simhash_64="0x1")
        s2 = Snapshot(url="https://direct.example/a2", title="Direct 2", content_sha256="sha256:d2", simhash_64="0x2")
        db_session.add_all([s1, s2])
        await db_session.flush()
        db_session.add_all(
            [
                Audit(
                    snapshot_id=s1.id,  # type: ignore[arg-type]
                    audited_at=now,
                    content_sha256="sha256:d1",
                    suspicion_score=10.0,
                    classification="CLEAN",
                ),
                Audit(
                    snapshot_id=s2.id,  # type: ignore[arg-type]
                    audited_at=now,
                    content_sha256="sha256:d2",
                    suspicion_score=30.0,
                    classification="LOW_SUSPICION",
                ),
            ]
        )
        await db_session.commit()

        res_uncat = await client.get("/api/weather")
        assert res_uncat.status_code == 200
        w_uncat = res_uncat.json()
        assert w_uncat["total_web_audits"] == 2
        assert w_uncat["global_weather_score"] == 80.0
        assert [c["category_name"] for c in w_uncat["categories"]] == ["All Audited Web"]
        assert w_uncat["categories"][0]["total_audited"] == 2
        assert w_uncat["categories"][0]["health_score"] == 80.0

        # 3. Categorized FeedItem + Audit rows -> real observed per-subject counts and scores
        s_news = Snapshot(url="https://wire.example/j1", title="Wire 1", content_sha256="sha256:j1", simhash_64="0x3")
        s_bees = Snapshot(url="https://bees.example/b1", title="Bees 1", content_sha256="sha256:b1", simhash_64="0x4")
        db_session.add_all([s_news, s_bees])
        await db_session.flush()
        db_session.add_all(
            [
                FeedItem(item_url="https://wire.example/j1", title="Wire 1", subject_id="journalism.news"),
                FeedItem(item_url="https://bees.example/b1", title="Bees 1", subject_id="apiculture.equipment"),
                Audit(
                    snapshot_id=s_news.id,  # type: ignore[arg-type]
                    audited_at=now,
                    content_sha256="sha256:j1",
                    suspicion_score=5.0,
                    classification="CLEAN",
                ),
                Audit(
                    snapshot_id=s_bees.id,  # type: ignore[arg-type]
                    audited_at=now,
                    content_sha256="sha256:b1",
                    suspicion_score=65.0,
                    classification="SUSPICIOUS",
                ),
            ]
        )
        await db_session.commit()

        res_cat = await client.get("/api/weather")
        assert res_cat.status_code == 200
        w_cat = res_cat.json()
        assert w_cat["total_web_audits"] == 4
        cat_by_name = {c["category_name"]: c for c in w_cat["categories"]}
        assert "Science & Health" not in cat_by_name
        assert sum(c["total_audited"] for c in w_cat["categories"]) == 4
        # Must include both real observed subjects with their real scores (95.0 and 35.0)
        observed_scores = sorted((c["health_score"], c["total_audited"]) for c in w_cat["categories"])
        assert (35.0, 1) in observed_scores
        assert (95.0, 1) in observed_scores
        assert (80.0, 2) in observed_scores


@pytest.mark.asyncio
async def test_run_sifting_cycle_evicts_compromised_low_fj_feeds_and_preserves_healthy_feeds(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_sifting_cycle must hydrate real AuditReport inputs so feeds with F_j < 0.40 evict to is_active=False."""
    monkeypatch.setattr(credence.db, "_engine", async_engine)
    monkeypatch.setattr(credence.db, "_engine_loop", asyncio.get_running_loop())

    # Stub strictly at OS DNS + third-party httpx transport boundary (zero internal credence mocking)
    def _fake_public_dns(*args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    async def _fake_http_304(self: Any, request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=304, request=request)

    monkeypatch.setattr(socket, "getaddrinfo", _fake_public_dns)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _fake_http_304)

    now = utc_now()

    compromised_sub = FeedSubscription(
        feed_url="https://feeds.compromised-promo.example/rss.xml",
        title="Compromised Promo Feed",
        is_active=True,
    )
    stale_spam_sub = FeedSubscription(
        feed_url="https://stale-spam.example/atom.xml",
        title="Stale Astroturf Feed",
        is_active=True,
    )
    healthy_sub = FeedSubscription(
        feed_url="https://www.healthy-investigations.example/feed.xml",
        title="Healthy Investigations",
        is_active=True,
    )
    db_session.add_all([compromised_sub, stale_spam_sub, healthy_sub])
    await db_session.flush()

    # 1. Compromised feed: high suspicion (95.0) + ungrounded violations + repetitive promo titles -> F_j < 0.25
    for i in range(5):
        snap_c = Snapshot(
            url=f"https://compromised-promo.example/deal-{i}",
            title="Buy MegaToken Promo Discount Deal Today MegaToken Promo",
            content_sha256=f"sha256:comp_{i}",
            simhash_64=f"0xc{i:03x}",
        )
        db_session.add(snap_c)
        await db_session.flush()
        aud_c = Audit(
            snapshot_id=snap_c.id,  # type: ignore[arg-type]
            audited_at=now - timedelta(days=6),
            content_sha256=snap_c.content_sha256,
            suspicion_score=95.0,
            suspicion_density=22.0,
            confidence_score=0.95,
            classification="HIGH_DECEPTION",
            evaluation_method="sifter_rss",
        )
        db_session.add(aud_c)
        await db_session.flush()
        db_session.add(
            Violation(
                audit_id=aud_c.id,  # type: ignore[arg-type]
                rule_id="AST-1.1",
                rule_uri="credence://taxonomy/ast-1.1",
                domain="DECEPTIVE_PATTERNS",
                cluster_id="astroturf",
                severity=5,
                confidence=0.95,
                quote_or_element="   ",  # Ungrounded empty citation -> G_j = 0.0
                reasoning="Commercial takeover spam",
            )
        )

    # 2. Stale astroturf feed WITH grounded quotes: score 96.0, grounded quote (G_j=1.0), repetitive single-token
    #    titles (H_topic=0.0), 10 days stale (T_freshness=0.20) -> F_j = 0.35*0.04 + 0.25*1 + 0.20*0 + 0.20*0.20 = 0.304 < 0.40
    for i in range(5):
        snap_s = Snapshot(
            url=f"https://stale-spam.example/pill-{i}",
            title="MiraclePill MiraclePill MiraclePill MiraclePill",
            content_sha256=f"sha256:stale_{i}",
            simhash_64=f"0xd{i:03x}",
        )
        db_session.add(snap_s)
        await db_session.flush()
        aud_s = Audit(
            snapshot_id=snap_s.id,  # type: ignore[arg-type]
            audited_at=now - timedelta(days=10),
            content_sha256=snap_s.content_sha256,
            suspicion_score=96.0,
            suspicion_density=18.0,
            confidence_score=0.95,
            classification="HIGH_DECEPTION",
            evaluation_method="sifter_rss",
        )
        db_session.add(aud_s)
        await db_session.flush()
        db_session.add(
            Violation(
                audit_id=aud_s.id,  # type: ignore[arg-type]
                rule_id="DEC-1.4",
                rule_uri="credence://taxonomy/dec-1.4",
                domain="DECEPTIVE_PATTERNS",
                cluster_id="advertorial",
                severity=5,
                confidence=0.95,
                quote_or_element="MiraclePill cures everything overnight",
                reasoning="Undisclosed commercial health claim",
            )
        )

    # 3. Healthy investigative feed: low suspicion (4.0), diverse headlines, fresh timestamps -> F_j >= 0.70
    diverse_titles = [
        "Municipal Water Board Releases Annual Aquifer Salinity Report",
        "Astronomers Observe Methane Signature in Exoplanet Transit Spectrum",
        "Federal Appellate Panel Hears Arguments on Cross-Border Warrant Scope",
        "Regional Transit Authority Approves Battery-Electric Bus Procurement",
        "Agricultural Extension Publishes Pollinator Overwintering Field Data",
    ]
    for i, headline in enumerate(diverse_titles):
        snap_h = Snapshot(
            url=f"https://healthy-investigations.example/report-{i}",
            title=headline,
            content_sha256=f"sha256:healthy_{i}",
            simhash_64=f"0xe{i:03x}",
        )
        db_session.add(snap_h)
        await db_session.flush()
        db_session.add(
            Audit(
                snapshot_id=snap_h.id,  # type: ignore[arg-type]
                audited_at=now - timedelta(hours=i),
                content_sha256=snap_h.content_sha256,
                suspicion_score=4.0,
                suspicion_density=0.0,
                confidence_score=0.98,
                classification="CLEAN",
                evaluation_method="sifter_rss",
            )
        )

    # 4. Lookalike suffix domain with awful audits MUST NOT poison healthy_sub
    snap_evil = Snapshot(
        url="https://evil-healthy-investigations.example/scam",
        title="Scam Scam Scam Scam",
        content_sha256="sha256:evil_lookalike",
        simhash_64="0xbad9",
    )
    db_session.add(snap_evil)
    await db_session.flush()
    aud_evil = Audit(
        snapshot_id=snap_evil.id,  # type: ignore[arg-type]
        audited_at=now - timedelta(days=10),
        content_sha256=snap_evil.content_sha256,
        suspicion_score=99.0,
        suspicion_density=30.0,
        classification="HIGH_DECEPTION",
        evaluation_method="sifter_rss",
    )
    db_session.add(aud_evil)
    await db_session.commit()

    summary = await run_sifting_cycle(db_session, auto_audit=False)
    assert summary.total_feeds_polled == 3

    await db_session.refresh(compromised_sub)
    await db_session.refresh(stale_spam_sub)
    await db_session.refresh(healthy_sub)

    assert compromised_sub.is_active is False
    assert stale_spam_sub.is_active is False
    assert healthy_sub.is_active is True
