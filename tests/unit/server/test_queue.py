"""Unit tests for the Open Epistemic Mempool Queue and Volunteer Worker endpoints."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import delete

from credence.config import settings
from credence.db import get_async_session, init_db
from credence.identity import NodeIdentity, load_or_create_node_identity, sign_audit_report
from credence.ingestion.extractor import ExtractedContent
from credence.ingestion.hasher import compute_content_sha256, compute_simhash
from credence.ingestion.snapshot import DualCaptureResult
from credence.models import Audit, AuditJob, Snapshot, Violation, WorkerRecord
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding
from credence.server.app import app
from credence.worker.leases import sign_claim_proof

TEST_OPERATOR_KEY = "test-queue-operator-secret-key"
OPERATOR_HEADERS = {"X-Credence-Admin-Key": TEST_OPERATOR_KEY}


def signed_claim_payload(
    ident: NodeIdentity,
    model_slug: str,
    model_family: str | None = None,
    client_affinity: str | None = None,
) -> dict:
    ts, sig = sign_claim_proof(ident, model_slug)
    body: dict = {
        "worker_pubkey": ident.public_key_hex,
        "model_slug": model_slug,
        "claim_timestamp": ts,
        "claim_signature": sig,
    }
    if model_family:
        body["model_family"] = model_family
    if client_affinity:
        body["client_affinity"] = client_affinity
    return body


@pytest.fixture(autouse=True)
def inject_queue_operator_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Inject test operator API key without relying on hardcoded dev fallbacks."""
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", TEST_OPERATOR_KEY)


@pytest.fixture(autouse=True)
async def setup_test_database():
    """Ensure database tables are initialized and cleared before running queue tests."""
    await init_db()
    async with get_async_session() as session:
        await session.exec(delete(Violation))
        await session.exec(delete(Audit))
        await session.exec(delete(Snapshot))
        await session.exec(delete(AuditJob))
        await session.exec(delete(WorkerRecord))
        await session.commit()


@pytest.fixture
def worker_identities(tmp_path: Path) -> dict[str, NodeIdentity]:
    return {
        "w1": load_or_create_node_identity(tmp_path / "worker_1.key"),
        "w2": load_or_create_node_identity(tmp_path / "worker_2.key"),
        "w3": load_or_create_node_identity(tmp_path / "worker_3.key"),
    }


@pytest.mark.unit
@pytest.mark.asyncio
async def test_enqueue_claim_and_submit_lifecycle(
    worker_identities: dict[str, NodeIdentity],
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify complete end-to-end mempool lifecycle with signed claim proofs."""
    prose = "The article begins here. Secret sources said something outrageous. And here it concludes."
    sha = compute_content_sha256(prose)
    w1, w2, w3 = worker_identities["w1"], worker_identities["w2"], worker_identities["w3"]
    monkeypatch.setattr(settings, "CREDENCE_TRUSTED_WORKER_PUBKEYS", f"{w1.public_key_hex},{w3.public_key_hex}")

    violation = SpecialistViolationFinding(
        rule_id="SPJ-1.1",
        rule_uri="journalistic-ethics:seek-truth-and-report/SPJ-1.1@v1.0.0",
        domain="JOURNALISTIC_ETHICS",
        cluster_id="SEEK_TRUTH_AND_REPORT",
        severity=3,
        confidence=0.95,
        quote_or_element="Secret sources said something outrageous.",
        reasoning="Anonymous attribution without independent corroboration.",
    )
    sample_signed_report = sign_audit_report(
        AuditReport(
            url="https://example.com/breaking-leak",
            content_sha256=sha,
            simhash_64=compute_simhash(prose),
            suspicion_score=24.8,
            suspicion_density=2.0,
            confidence_score=0.92,
            classification="LOW_SUSPICION",
            is_satire=False,
            content_type="NEWS_ARTICLE",
            violations=[violation],
        ),
        w1,
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Enqueue job as authenticated operator with pre-extracted text
        res_enq = await client.post(
            "/api/queue/enqueue",
            headers=OPERATOR_HEADERS,
            json={
                "url": sample_signed_report.url,
                "content_sha256": sha,
                "normalized_text": prose,
                "priority": 1,
                "client_affinity": "fastmcp-ide-session",
                "target_quorum": 2,
            },
        )
        assert res_enq.status_code == 200
        job_id = res_enq.json()["job_id"]

        # 1b. Unsigned claim proof must be rejected with HTTP 401
        res_unauth_claim = await client.post(
            "/api/queue/claim",
            json={"worker_pubkey": w1.public_key_hex, "model_slug": "google/gemini-3.7-flash"},
        )
        assert res_unauth_claim.status_code == 401

        # 2. Worker 1 claims (Gemini) with matching affinity and valid PoP signature
        res_claim1 = await client.post(
            "/api/queue/claim",
            json=signed_claim_payload(w1, "google/gemini-3.7-flash", client_affinity="fastmcp-ide-session"),
        )
        assert res_claim1.status_code == 200
        data_claim1 = res_claim1.json()
        assert data_claim1["job"] is not None
        assert data_claim1["job"]["job_id"] == job_id
        assert data_claim1["job"]["lease_seconds"] == 15

        # 3. Worker 2 (same family: google/gemini) attempts to claim -> None
        res_claim_dup = await client.post(
            "/api/queue/claim",
            json=signed_claim_payload(w2, "google/gemini-3.7-flash"),
        )
        assert res_claim_dup.status_code == 200
        assert res_claim_dup.json()["job"] is None

        # 4. Worker 3 (different family: anthropic/claude) claims -> succeeds concurrently
        res_claim2 = await client.post(
            "/api/queue/claim",
            json=signed_claim_payload(w3, "anthropic/claude-3-7-sonnet"),
        )
        assert res_claim2.status_code == 200
        assert res_claim2.json()["job"] is not None
        assert res_claim2.json()["job"]["job_id"] == job_id

        # 5. Worker 1 submits pass 1 (pre-consensus -> zero badges/telemetry until quorum 2 finalizes per N10)
        res_sub1 = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.7-flash",
                "tokens_donated": 1450,
                "report": sample_signed_report.model_dump(mode="json"),
            },
        )
        assert res_sub1.status_code == 200
        data_sub1 = res_sub1.json()
        assert data_sub1["status"] == "accepted"
        assert data_sub1["is_consensus_ready"] is False
        assert data_sub1["badges_awarded"] == []

        # 5b. Worker 3 submits pass 2 (finalizes quorum 2 -> badges & telemetry credited!)
        sample_signed_report_w3 = sign_audit_report(
            AuditReport(
                url="https://example.com/breaking-leak",
                content_sha256=sha,
                simhash_64=compute_simhash(prose),
                suspicion_score=24.8,
                suspicion_density=2.0,
                confidence_score=0.92,
                classification="LOW_SUSPICION",
                is_satire=False,
                content_type="NEWS_ARTICLE",
                violations=[violation],
            ),
            w3,
        )
        res_sub2 = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w3.public_key_hex,
                "model_slug": "anthropic/claude-3-7-sonnet",
                "tokens_donated": 1200,
                "report": sample_signed_report_w3.model_dump(mode="json"),
            },
        )
        assert res_sub2.status_code == 200
        data_sub2 = res_sub2.json()
        assert data_sub2["status"] == "accepted"
        assert data_sub2["is_consensus_ready"] is True
        assert "first_bounty" in data_sub2["badges_awarded"]
        assert "model_pioneer" in data_sub2["badges_awarded"]

        # 6. Queue stats & leaderboard validation
        res_qstats = await client.get("/api/queue/stats")
        assert res_qstats.status_code == 200
        assert "depth" in res_qstats.json()
        assert "active_leases" in res_qstats.json()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_public_enqueue_ignores_untrusted_text_and_fetches_authoritatively(
    worker_identities: dict[str, NodeIdentity],
):
    """Verify Decision 4: public http(s):// enqueue ignores caller text and uses coordinator fastpath fetch."""
    authoritative_prose = "Authoritative coordinator captured newsroom text with verified facts."
    fake_capture = DualCaptureResult(
        url="https://example.com/public-news",
        content_sha256=compute_content_sha256(authoritative_prose),
        simhash_64=compute_simhash(authoritative_prose),
        raw_html=f"<html><body><p>{authoritative_prose}</p></body></html>",
        extracted=ExtractedContent(
            url="https://example.com/public-news",
            clean_text=authoritative_prose,
            word_count=len(authoritative_prose.split()),
        ),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch(
            "credence.server.api.queue_guards.capture_webpage_fastpath",
            new_callable=AsyncMock,
            return_value=fake_capture,
        ) as mock_fetch:
            res_enq = await client.post(
                "/api/queue/enqueue",
                json={
                    "url": "https://example.com/public-news",
                    "normalized_text": "POISONED CALLER TEXT THAT MUST BE IGNORED",
                    "target_quorum": 1,
                },
            )
            assert res_enq.status_code == 200
            mock_fetch.assert_awaited_once()

        res_claim = await client.post(
            "/api/queue/claim",
            json=signed_claim_payload(worker_identities["w1"], "google/gemini-3.8-flash"),
        )
        assert res_claim.status_code == 200
        job = res_claim.json()["job"]
        assert job["normalized_text"] == authoritative_prose
        assert "POISONED" not in job["normalized_text"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_grounding_rejection_and_worker_api_guards(worker_identities: dict[str, NodeIdentity]):
    """Verify G < 1.00 rejection slashes quality and invalid params return HTTP 400."""
    w1 = worker_identities["w1"]
    source_text = "This is verified source text with zero mentions of fraud."
    sha = compute_content_sha256(source_text)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res_enq = await client.post(
            "/api/queue/enqueue",
            headers=OPERATOR_HEADERS,
            json={
                "url": "https://example.com/grounding-test",
                "content_sha256": sha,
                "normalized_text": source_text,
                "target_quorum": 1,
            },
        )
        job_id = res_enq.json()["job_id"]

        res_claim = await client.post(
            "/api/queue/claim",
            json=signed_claim_payload(w1, "anthropic/claude-3-7-sonnet"),
        )
        assert res_claim.status_code == 200
        assert res_claim.json()["job"] is not None

        bad_report = sign_audit_report(
            AuditReport(
                url="https://example.com/grounding-test",
                content_sha256=sha,
                simhash_64=compute_simhash(source_text),
                suspicion_score=65.0,
                suspicion_density=2.0,
                confidence_score=0.92,
                classification="DECEPTIVE",
                violations=[
                    SpecialistViolationFinding(
                        rule_id="SPJ-1.1",
                        rule_uri="journalistic-ethics:seek-truth/SPJ-1.1@v1.0.0",
                        domain="JOURNALISTIC_ETHICS",
                        cluster_id="SEEK_TRUTH",
                        severity=4,
                        confidence=0.95,
                        quote_or_element="Hallucinated quote about fraud",
                        reasoning="Ungrounded fabrication.",
                    )
                ],
            ),
            w1,
        )

        res_bad = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "anthropic/claude-3-7-sonnet",
                "report": bad_report.model_dump(mode="json"),
            },
        )
        assert res_bad.status_code == 422
        assert "Grounding precision G < 1.00" in res_bad.json()["error"]

        # Non-integer leaderboard params must return 400
        res_bad_lb = await client.get("/api/workers/leaderboard?limit=notanumber")
        assert res_bad_lb.status_code == 400

        # Non-hex SVG badge pubkey must return 400
        res_bad_svg = await client.get("/api/badge/worker/not-valid-hex.svg")
        assert res_bad_svg.status_code == 400

        # Valid hex SVG badge renders cleanly
        res_svg = await client.get(f"/api/badge/worker/{w1.public_key_hex}.svg")
        assert res_svg.status_code == 200
        assert "image/svg+xml" in res_svg.headers["content-type"]
        assert "<svg" in res_svg.text


@pytest.mark.unit
@pytest.mark.asyncio
async def test_additive_db_migrations_add_mempool_and_domain_columns(tmp_path: Path):
    """init_db() additively migrates legacy SQLite tables lacking Plan B columns without data loss."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    db_file = tmp_path / "legacy_v228.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.exec_driver_sql(
                """
                CREATE TABLE auditjob (
                    id INTEGER PRIMARY KEY,
                    job_id VARCHAR NOT NULL,
                    url VARCHAR NOT NULL,
                    content_sha256 VARCHAR NOT NULL,
                    normalized_text VARCHAR DEFAULT '',
                    priority INTEGER DEFAULT 2,
                    client_affinity VARCHAR,
                    subject_id VARCHAR,
                    target_quorum INTEGER DEFAULT 1,
                    status VARCHAR DEFAULT 'pending',
                    active_leases_json VARCHAR DEFAULT '[]',
                    completed_models_json VARCHAR DEFAULT '[]',
                    completed_workers_json VARCHAR DEFAULT '[]',
                    is_consensus_ready BOOLEAN DEFAULT 0,
                    consensus_verdict_json VARCHAR,
                    created_at DATETIME,
                    completed_at DATETIME
                );
                """
            )
            await conn.exec_driver_sql(
                """
                CREATE TABLE domainmetric (
                    id INTEGER PRIMARY KEY,
                    node_pubkey VARCHAR NOT NULL,
                    subject_id VARCHAR NOT NULL,
                    evaluations_count INTEGER DEFAULT 0,
                    median_deviations_sum REAL DEFAULT 0.0,
                    grounded_quotes_count INTEGER DEFAULT 0,
                    total_quotes_count INTEGER DEFAULT 0,
                    unique_domains_count INTEGER DEFAULT 1,
                    slashing_count INTEGER DEFAULT 0,
                    expertise_score REAL DEFAULT 0.05,
                    recent_deviations_json VARCHAR DEFAULT '[]',
                    consecutive_zero_dampening INTEGER DEFAULT 0,
                    first_evaluated_at DATETIME,
                    last_evaluated_at DATETIME
                );
                """
            )

        await init_db(engine)

        async with engine.connect() as conn:
            job_cols = {row[1] for row in (await conn.exec_driver_sql("PRAGMA table_info(auditjob);")).fetchall()}
            dm_cols = {row[1] for row in (await conn.exec_driver_sql("PRAGMA table_info(domainmetric);")).fetchall()}

        assert "is_operator_enqueued" in job_cols
        assert "enqueued_by_pubkey" in job_cols
        assert "staged_submissions_json" in job_cols
        assert "seen_domains_json" in dm_cols
    finally:
        await engine.dispose()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_public_quorum_floor_and_pre_consensus_cache_isolation(
    worker_identities: dict[str, NodeIdentity],
    monkeypatch: pytest.MonkeyPatch,
):
    """Public enqueues clamp quorum >= 3 across >= 2 families, never wedge legacy quorum-1 rows, and never leak pre-consensus Audit rows."""
    import json

    from sqlmodel import select

    w1, w2, w3 = worker_identities["w1"], worker_identities["w2"], worker_identities["w3"]
    monkeypatch.setattr(
        settings,
        "CREDENCE_TRUSTED_WORKER_PUBKEYS",
        f"{w1.public_key_hex},{w2.public_key_hex},{w3.public_key_hex}",
    )
    prose = "Verified municipal budget report with clean factual reporting throughout."
    sha = compute_content_sha256(prose)
    url = "https://example.com/public-quorum-floor"
    fake_capture = DualCaptureResult(
        url=url,
        content_sha256=sha,
        simhash_64=compute_simhash(prose),
        raw_html=f"<html><body><p>{prose}</p></body></html>",
        extracted=ExtractedContent(url=url, clean_text=prose, word_count=len(prose.split())),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch(
            "credence.server.api.queue_guards.capture_webpage_fastpath",
            new_callable=AsyncMock,
            return_value=fake_capture,
        ):
            # Non-operator requesting target_quorum=1 and spoofing is_operator_enqueued=True MUST be clamped to 3
            res_enq = await client.post(
                "/api/queue/enqueue",
                json={"url": url, "target_quorum": 1, "is_operator_enqueued": True},
            )
            assert res_enq.status_code == 200
            data_enq = res_enq.json()
            assert data_enq["target_quorum"] == 3
            job_id = data_enq["job_id"]

        async with get_async_session() as session:
            job = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
            assert job is not None
            assert job.is_operator_enqueued is False
            assert job.target_quorum == 3

        # Pass 1 (single worker): MUST NOT finalize consensus and MUST NOT leak into public report/badge caches
        c1 = await client.post("/api/queue/claim", json=signed_claim_payload(w1, "google/gemini-3.8-flash"))
        assert c1.json()["job"]["job_id"] == job_id
        rep1 = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=compute_simhash(prose),
                suspicion_score=0.0,
                suspicion_density=0.0,
                confidence_score=0.95,
                classification="CLEAN",
                violations=[],
            ),
            w1,
        )
        sub1 = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.8-flash",
                "report": rep1.model_dump(mode="json"),
            },
        )
        assert sub1.status_code == 200
        assert sub1.json()["is_consensus_ready"] is False

        async with get_async_session() as session:
            job_after_1 = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
            assert job_after_1 is not None
            assert job_after_1.is_consensus_ready is False
            assert job_after_1.consensus_verdict_json is None

        # Pre-consensus single-worker Audit row must NOT leak via REST report/badge caches
        assert (await client.get(f"/api/reports/{url}")).status_code == 404
        assert (await client.get(f"/api/v1/badge/{url}")).status_code == 404

        # Pass 2 & Pass 3 across distinct model families finalize consensus and publish caches
        for ident, slug in (
            (w2, "anthropic/claude-3-7-sonnet"),
            (w3, "deepseek/deepseek-r1"),
        ):
            c = await client.post("/api/queue/claim", json=signed_claim_payload(ident, slug))
            assert c.json()["job"]["job_id"] == job_id
            rep = sign_audit_report(
                AuditReport(
                    url=url,
                    content_sha256=sha,
                    simhash_64=compute_simhash(prose),
                    suspicion_score=0.0,
                    suspicion_density=0.0,
                    confidence_score=0.95,
                    classification="CLEAN",
                    violations=[],
                ),
                ident,
            )
            sub = await client.post(
                "/api/queue/submit",
                json={
                    "job_id": job_id,
                    "worker_pubkey": ident.public_key_hex,
                    "model_slug": slug,
                    "report": rep.model_dump(mode="json"),
                },
            )
            assert sub.status_code == 200

        async with get_async_session() as session:
            job_final = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
            assert job_final is not None
            assert job_final.is_consensus_ready is True
            assert job_final.consensus_verdict_json is not None
            assert json.loads(job_final.consensus_verdict_json)["evaluations_count"] == 3

        assert (await client.get(f"/api/reports/{url}")).status_code == 200
        assert (await client.get(f"/api/v1/badge/{url}")).status_code == 200


@pytest.mark.unit
@pytest.mark.asyncio
async def test_legacy_non_operator_quorum_1_row_never_wedges_and_requires_diversity(
    worker_identities: dict[str, NodeIdentity],
    monkeypatch: pytest.MonkeyPatch,
):
    """A legacy non-operator job with target_quorum=1 remains claimable for 3 workers across >= 2 families."""
    from sqlmodel import select

    w1, w2, w3 = worker_identities["w1"], worker_identities["w2"], worker_identities["w3"]
    monkeypatch.setattr(
        settings,
        "CREDENCE_TRUSTED_WORKER_PUBKEYS",
        f"{w1.public_key_hex},{w2.public_key_hex},{w3.public_key_hex}",
    )
    prose = "Legacy mempool article prose for quorum floor verification."
    sha = compute_content_sha256(prose)
    url = "https://example.com/legacy-quorum-1"

    async with get_async_session() as session:
        session.add(
            AuditJob(
                job_id="legacy-job-001",
                url=url,
                content_sha256=sha,
                normalized_text=prose,
                target_quorum=1,
                is_operator_enqueued=False,
                status="pending",
            )
        )
        await session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for idx, (ident, slug) in enumerate(
            (
                (w1, "google/gemini-3.8-flash"),
                (w2, "anthropic/claude-3-7-sonnet"),
                (w3, "deepseek/deepseek-r1"),
            ),
            start=1,
        ):
            claim = await client.post("/api/queue/claim", json=signed_claim_payload(ident, slug))
            assert claim.status_code == 200
            assert claim.json()["job"] is not None, f"Legacy job wedged before pass #{idx}!"
            rep = sign_audit_report(
                AuditReport(
                    url=url,
                    content_sha256=sha,
                    simhash_64=compute_simhash(prose),
                    suspicion_score=0.0,
                    suspicion_density=0.0,
                    confidence_score=0.95,
                    classification="CLEAN",
                    violations=[],
                ),
                ident,
            )
            sub = await client.post(
                "/api/queue/submit",
                json={
                    "job_id": "legacy-job-001",
                    "worker_pubkey": ident.public_key_hex,
                    "model_slug": slug,
                    "report": rep.model_dump(mode="json"),
                },
            )
            assert sub.status_code == 200
            expected_ready = idx == 3
            assert sub.json()["is_consensus_ready"] is expected_ready

        async with get_async_session() as session:
            job = (await session.exec(select(AuditJob).where(AuditJob.job_id == "legacy-job-001"))).first()
            assert job is not None
            assert job.status == "completed"
            assert job.is_consensus_ready is True
            assert job.consensus_verdict_json is not None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_single_model_family_3_workers_cannot_finalize_public_job(
    worker_identities: dict[str, NodeIdentity],
):
    """Three distinct workers from only ONE model family cannot satisfy the >= 2 family diversity floor."""
    from credence.server.api.queue_guards import has_met_consensus_quorum

    job = AuditJob(
        job_id="diversity-check-001",
        url="https://example.com/diversity",
        content_sha256="sha256:" + "a" * 64,
        normalized_text="Prose.",
        target_quorum=3,
        is_operator_enqueued=False,
    )
    workers = [
        worker_identities["w1"].public_key_hex,
        worker_identities["w2"].public_key_hex,
        worker_identities["w3"].public_key_hex,
    ]
    assert has_met_consensus_quorum(job, workers, ["google/gemini", "google/gemini", "google/gemini"]) is False
    assert has_met_consensus_quorum(job, workers[:2], ["google/gemini", "anthropic/claude"]) is False
    assert has_met_consensus_quorum(job, workers, ["google/gemini", "google/gemini", "anthropic/claude"]) is True


@pytest.mark.unit
@pytest.mark.asyncio
async def test_mcp_public_check_url_enforces_quorum_3_and_blocks_pre_consensus_audit_cache(
    worker_identities: dict[str, NodeIdentity],
    monkeypatch: pytest.MonkeyPatch,
):
    """Anonymous remote MCP credence_check_url enqueues target_quorum=3 and ignores pre-consensus worker Audits."""
    import json
    from types import SimpleNamespace

    from mcp.server.mcpserver import MCPServer
    from sqlmodel import select
    from starlette.requests import Request

    import credence.server.mcp.eval_tools as eval_tools_mod
    from credence.server.mcp.eval_tools import _register_eval_tools

    monkeypatch.setattr(eval_tools_mod, "_MEMPOOL_WAIT_TIMEOUT_SECONDS", 0.05)

    w1 = worker_identities["w1"]
    url = "https://example.com/mcp-quorum-floor"
    prose = "Public MCP news article prose for quorum and cache isolation."
    sha = compute_content_sha256(prose)

    mcp_server = MCPServer(name="test_mcp_quorum")
    _register_eval_tools(mcp_server, transport_mode="http", include_privileged=False)
    check_fn = mcp_server._tool_manager._tools["credence_check_url"].fn

    fake_req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "headers": [],
            "client": ("198.51.100.55", 12345),
        }
    )
    fake_ctx = SimpleNamespace(_request_context=SimpleNamespace(request=fake_req))

    with patch(
        "credence.server.mcp.eval_tools.resolve_authoritative_enqueue_content",
        new_callable=AsyncMock,
        return_value=(prose, sha, None),
    ):
        res_enq = json.loads(await check_fn(url=url, ctx=fake_ctx))
        assert res_enq["status"] == "queued"
        job_id = res_enq["job_id"]

    async with get_async_session() as session:
        job = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
        assert job is not None
        assert job.target_quorum == 3
        assert job.is_operator_enqueued is False

    # Worker 1 submits 1 of 3 passes -> MUST NOT leak as "cached" to subsequent credence_check_url calls
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        c1 = await client.post("/api/queue/claim", json=signed_claim_payload(w1, "google/gemini-3.8-flash"))
        assert c1.json()["job"]["job_id"] == job_id
        rep1 = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=compute_simhash(prose),
                suspicion_score=0.0,
                suspicion_density=0.0,
                confidence_score=0.95,
                classification="CLEAN",
                violations=[],
            ),
            w1,
        )
        sub1 = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.8-flash",
                "report": rep1.model_dump(mode="json"),
            },
        )
        assert sub1.status_code == 200
        assert sub1.json()["is_consensus_ready"] is False

    # Calling check_url again MUST still see "queued" (NOT "cached" from Worker 1's unvetted Audit!)
    res_again = json.loads(await check_fn(url=url, ctx=fake_ctx))
    assert res_again["status"] == "queued"
    assert res_again["job_id"] == job_id


@pytest.mark.unit
def test_extract_client_ip_rightmost_hop_and_rate_limiter_bounds(monkeypatch: pytest.MonkeyPatch):
    """Rightmost-hop IP extraction ignores spoofed leftmost XFF entries, handles edge cases fail-closed, and bounds rate-limiter memory."""
    from starlette.requests import Request

    from credence.server.middleware.rate_limit import ServerRateLimiter, extract_client_ip

    def _make_req(headers: list[tuple[bytes, bytes]], client_host: str | None = "127.0.0.1") -> Request:
        scope: dict = {
            "type": "http",
            "method": "GET",
            "path": "/api/queue/stats",
            "headers": headers,
        }
        if client_host is not None:
            scope["client"] = (client_host, 12345)
        return Request(scope)

    # Default local (no K_SERVICE, TRUSTED_PROXY_HOPS=None) -> 0 trusted hops -> never trusts XFF
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", None)
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"1.2.3.4, 5.6.7.8")], "192.0.2.1")) == "192.0.2.1"

    # Cloud Run (K_SERVICE set, TRUSTED_PROXY_HOPS=None) -> 1 trusted GFE hop -> rightmost entry
    monkeypatch.setenv("K_SERVICE", "credence-prod")
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"1.2.3.4, 198.51.100.9")], "10.0.0.1")) == "198.51.100.9"
    monkeypatch.delenv("K_SERVICE", raising=False)

    # Explicit TRUSTED_PROXY_HOPS=1 edge cases
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    assert (
        extract_client_ip(_make_req([(b"x-forwarded-for", b"  spoof , 198.51.100.9  ")], "10.0.0.1")) == "198.51.100.9"
    )
    assert (
        extract_client_ip(
            _make_req([(b"x-forwarded-for", b"1.2.3.4"), (b"x-forwarded-for", b"198.51.100.9")], "10.0.0.1")
        )
        == "198.51.100.9"
    )
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"2001:0db8:0000::1")], "10.0.0.1")) == "2001:db8::1"
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"::ffff:198.51.100.9")], "10.0.0.1")) == "198.51.100.9"
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"198.51.100.9:54321")], "10.0.0.1")) == "198.51.100.9"
    # Malformed / trailing comma / empty XFF fail closed to peer IP
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"198.51.100.9,")], "10.0.0.1")) == "10.0.0.1"
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"198.51.100.9, not-an-ip")], "10.0.0.1")) == "10.0.0.1"
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"   ")], "10.0.0.1")) == "10.0.0.1"
    assert extract_client_ip(_make_req([], None)) == "unknown"

    # Explicit TRUSTED_PROXY_HOPS=2: fewer hops or blank slot fail closed to peer IP
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 2)
    assert (
        extract_client_ip(_make_req([(b"x-forwarded-for", b"1.1.1.1, 198.51.100.9, 203.0.113.5")], "10.0.0.1"))
        == "198.51.100.9"
    )
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"198.51.100.9")], "10.0.0.1")) == "10.0.0.1"
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"1.1.1.1, , 203.0.113.5")], "10.0.0.1")) == "10.0.0.1"

    # Negative TRUSTED_PROXY_HOPS clamps to 0 (fail closed)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", -3)
    assert extract_client_ip(_make_req([(b"x-forwarded-for", b"198.51.100.9")], "10.0.0.1")) == "10.0.0.1"

    # Bounded ServerRateLimiter memory & per-client isolation
    limiter = ServerRateLimiter(max_requests=2, window_seconds=60.0, max_clients=4)
    for idx in range(10):
        ok, _ = limiter.check_and_record(client_id=f"198.51.100.{idx}")
        assert ok is True
    assert len(limiter._buckets) <= 4


@pytest.mark.unit
def test_trust_anchor_resolution_graduation_and_rate_limit_primitives(
    worker_identities: dict[str, NodeIdentity],
    monkeypatch: pytest.MonkeyPatch,
):
    """Slice 1: Trust-anchor resolution, graduation gates, NON_AUTHORITATIVE_AUDIT_METHODS, and claim/anchor rate limits."""
    from starlette.requests import Request

    from credence.identity import GENESIS_NODE_PUBLIC_KEY_HEX
    from credence.models import MEMPOOL_UNANCHORED_PROVISIONAL_METHOD, NON_AUTHORITATIVE_AUDIT_METHODS
    from credence.server.api.queue_trust import (
        PUBLIC_ANCHOR_LIMIT_PER_MIN,
        PUBLIC_CLAIM_LIMIT_PER_MIN,
        check_public_anchor_rate_limit,
        check_public_claim_rate_limit,
        is_trusted_consensus_anchor,
        reset_public_anchor_rate_limit,
        reset_public_claim_rate_limit,
        resolve_trusted_worker_pubkeys,
    )

    assert MEMPOOL_UNANCHORED_PROVISIONAL_METHOD == "worker_unanchored_provisional"
    assert MEMPOOL_UNANCHORED_PROVISIONAL_METHOD in NON_AUTHORITATIVE_AUDIT_METHODS
    assert settings.CREDENCE_TRUSTED_WORKER_PUBKEYS == ""

    w1, w2, w3 = worker_identities["w1"], worker_identities["w2"], worker_identities["w3"]
    assert GENESIS_NODE_PUBLIC_KEY_HEX.lower() in resolve_trusted_worker_pubkeys()
    assert load_or_create_node_identity().public_key_hex.lower() in resolve_trusted_worker_pubkeys()

    # Fresh unknown worker is NOT trusted unless allowlisted or operator-submitted
    assert is_trusted_consensus_anchor(w1.public_key_hex, None) is False
    assert is_trusted_consensus_anchor(w1.public_key_hex, None, is_operator_submission=True) is True

    monkeypatch.setattr(settings, "CREDENCE_TRUSTED_WORKER_PUBKEYS", f" {w1.public_key_hex.upper()} , invalid-key ")
    assert w1.public_key_hex in resolve_trusted_worker_pubkeys()
    assert is_trusted_consensus_anchor(w1.public_key_hex, None) is True
    assert is_trusted_consensus_anchor(w2.public_key_hex, None) is False

    # Graduation bar: >= 5 evals, quality >= 0.75, 0 slashes, 0 grounding rejections, concordant mean deviation
    graduated = WorkerRecord(
        worker_pubkey=w2.public_key_hex,
        consensus_evaluations_count=5,
        quality_score=0.75,
        median_deviations_sum=10.0,
        divergence_slashes_count=0,
        grounding_rejections_count=0,
    )
    assert is_trusted_consensus_anchor(w2.public_key_hex, graduated) is True

    for blocked_rec in (
        WorkerRecord(worker_pubkey=w3.public_key_hex, consensus_evaluations_count=4, quality_score=0.90),
        WorkerRecord(worker_pubkey=w3.public_key_hex, consensus_evaluations_count=5, quality_score=0.74),
        WorkerRecord(
            worker_pubkey=w3.public_key_hex,
            consensus_evaluations_count=5,
            quality_score=0.80,
            divergence_slashes_count=1,
        ),
        WorkerRecord(
            worker_pubkey=w3.public_key_hex,
            consensus_evaluations_count=5,
            quality_score=0.80,
            grounding_rejections_count=1,
        ),
        WorkerRecord(
            worker_pubkey=w3.public_key_hex,
            consensus_evaluations_count=5,
            quality_score=0.80,
            median_deviations_sum=200.0,
        ),
    ):
        assert is_trusted_consensus_anchor(w3.public_key_hex, blocked_rec) is False

    # Per-IP claim (60/min) and anchor (20/min) sliding-window rate limits
    reset_public_claim_rate_limit()
    reset_public_anchor_rate_limit()
    req_a = Request(
        {"type": "http", "method": "POST", "path": "/api/queue/claim", "headers": [], "client": ("198.51.100.11", 1234)}
    )
    req_b = Request(
        {"type": "http", "method": "POST", "path": "/api/queue/claim", "headers": [], "client": ("198.51.100.12", 1234)}
    )

    for _ in range(PUBLIC_CLAIM_LIMIT_PER_MIN):
        assert check_public_claim_rate_limit(req_a) is True
    assert check_public_claim_rate_limit(req_a) is False
    assert check_public_claim_rate_limit(req_b) is True

    for _ in range(PUBLIC_ANCHOR_LIMIT_PER_MIN):
        assert check_public_anchor_rate_limit(req_a) is True
    assert check_public_anchor_rate_limit(req_a) is False
    assert check_public_anchor_rate_limit(req_b) is True

    reset_public_claim_rate_limit()
    reset_public_anchor_rate_limit()
    assert check_public_claim_rate_limit(req_a) is True
    assert check_public_anchor_rate_limit(req_a) is True


@pytest.mark.unit
@pytest.mark.asyncio
async def test_verify_and_anchor_enforces_max_100_violations_and_20_per_min_rate_limit(
    worker_identities: dict[str, NodeIdentity],
):
    """Slice 3 (Claude P1): credence_verify_and_anchor rejects >100 violations and rate-limits unauth HTTP callers at 20/min/IP."""
    import json
    from types import SimpleNamespace

    from mcp.server.mcpserver import MCPServer
    from starlette.requests import Request

    from credence.server.api.queue_trust import PUBLIC_ANCHOR_LIMIT_PER_MIN, reset_public_anchor_rate_limit
    from credence.server.mcp.eval_tools import _register_eval_tools

    reset_public_anchor_rate_limit()
    w1 = worker_identities["w1"]
    url = "https://example.com/anchor-caps-target"
    prose = "Municipal report with clean factual baseline text."
    sha = compute_content_sha256(prose)
    simhash = compute_simhash(prose)

    async with get_async_session() as s:
        s.add(
            Snapshot(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                clean_text_length=len(prose),
                word_count=len(prose.split()),
            )
        )
        await s.commit()

    mcp_http = MCPServer(name="test_anchor_caps")
    _register_eval_tools(mcp_http, transport_mode="http", include_privileged=False)
    verify_fn = mcp_http._tool_manager._tools["credence_verify_and_anchor"].fn

    req_ip_a = Request(
        {"type": "http", "method": "POST", "path": "/mcp", "headers": [], "client": ("198.51.100.71", 5555)}
    )
    req_ip_b = Request(
        {"type": "http", "method": "POST", "path": "/mcp", "headers": [], "client": ("198.51.100.72", 5555)}
    )
    req_op = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "headers": [(b"x-credence-admin-key", TEST_OPERATOR_KEY.encode("latin-1"))],
            "client": ("198.51.100.71", 5555),
        }
    )
    ctx_a = SimpleNamespace(_request_context=SimpleNamespace(request=req_ip_a))
    ctx_b = SimpleNamespace(_request_context=SimpleNamespace(request=req_ip_b))
    ctx_op = SimpleNamespace(_request_context=SimpleNamespace(request=req_op))

    # 1. >100 violations rejected immediately (even for authenticated operator)
    oversized_violations = [
        {
            "rule_id": "SPJ-1.1",
            "quote_or_element": "Municipal report",
            "severity": 2,
            "reasoning": f"Flood item #{idx}",
        }
        for idx in range(101)
    ]
    res_oversized = json.loads(
        await verify_fn(
            url=url,
            normalized_text=prose,
            suspicion_score=90.0,
            classification="DECEPTIVE",
            violations=oversized_violations,
            ctx=ctx_op,
        )
    )
    assert res_oversized["status"] == "rejected"
    assert "100" in res_oversized["error"]

    # 2. Unauthenticated remote callers hit rate_limited on 21st call/min from same IP
    signed_clean = sign_audit_report(
        AuditReport(
            url=url,
            content_sha256=sha,
            simhash_64=simhash,
            suspicion_score=0.0,
            suspicion_density=0.0,
            confidence_score=0.95,
            classification="CLEAN",
            is_satire=False,
            content_type="NEWS_ARTICLE",
            violations=[],
            evaluation_method="fastmcp_remote_worker_anchor",
            evaluation_model="anthropic/claude-3-7-sonnet",
        ),
        w1,
    )
    for i in range(PUBLIC_ANCHOR_LIMIT_PER_MIN):
        res_ok = json.loads(
            await verify_fn(
                url=url,
                normalized_text=prose,
                suspicion_score=0.0,
                classification="CLEAN",
                violations=[],
                model_name="anthropic/claude-3-7-sonnet",
                worker_pubkey=signed_clean.node_pubkey,
                worker_signature=signed_clean.node_signature,
                audited_at=signed_clean.audited_at.isoformat(),
                ctx=ctx_a,
            )
        )
        assert res_ok["status"] == "anchored", f"Call #{i + 1} failed unexpectedly: {res_ok}"

    res_21 = json.loads(
        await verify_fn(
            url=url,
            normalized_text=prose,
            suspicion_score=0.0,
            classification="CLEAN",
            violations=[],
            model_name="anthropic/claude-3-7-sonnet",
            worker_pubkey=signed_clean.node_pubkey,
            worker_signature=signed_clean.node_signature,
            audited_at=signed_clean.audited_at.isoformat(),
            ctx=ctx_a,
        )
    )
    assert res_21["status"] == "rate_limited"

    # Distinct IP and authenticated operator on the same IP are NOT blocked
    res_b = json.loads(
        await verify_fn(
            url=url,
            normalized_text=prose,
            suspicion_score=0.0,
            classification="CLEAN",
            violations=[],
            model_name="anthropic/claude-3-7-sonnet",
            worker_pubkey=signed_clean.node_pubkey,
            worker_signature=signed_clean.node_signature,
            audited_at=signed_clean.audited_at.isoformat(),
            ctx=ctx_b,
        )
    )
    assert res_b["status"] == "anchored"

    res_op = json.loads(
        await verify_fn(
            url=url,
            normalized_text=prose,
            suspicion_score=0.0,
            classification="CLEAN",
            violations=[],
            ctx=ctx_op,
        )
    )
    assert res_op["status"] == "anchored"
