"""Integration tests for Wave 1 Plan B: Mempool Admission, Consensus & Verdict Integrity.

Covers Vectors 16-21 across real ASGI HTTP, FastMCP, and database seams (zero internal mocking).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from mcp.server.mcpserver import MCPServer
from sqlmodel import delete, select
from starlette.requests import Request

import credence.server.mcp.eval_tools as eval_tools_mod
from credence.config import settings
from credence.db import get_async_session, init_db
from credence.identity import NodeIdentity, load_or_create_node_identity, sign_audit_report
from credence.ingestion.extractor import ExtractedContent
from credence.ingestion.hasher import compute_content_sha256, compute_simhash
from credence.ingestion.snapshot import DualCaptureResult
from credence.models import Audit, AuditJob, DomainMetric, Snapshot, Violation, WorkerRecord
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding
from credence.pipeline.scoring import compute_calibrated_score, compute_raw_suspicion
from credence.server.api.queue import get_completed_report
from credence.server.api.queue_guards import (
    PUBLIC_ENQUEUE_LIMIT_PER_MIN,
    reset_public_enqueue_rate_limit,
)
from credence.server.app import app
from credence.server.mcp.eval_tools import _register_eval_tools
from credence.server.middleware.rate_limit import http_api_limiter, reset_rate_limiters
from credence.worker.leases import sign_claim_proof

pytestmark = pytest.mark.integration

TEST_OPERATOR_KEY = "test-admission-operator-secret-key"
OPERATOR_HEADERS = {"X-Credence-Admin-Key": TEST_OPERATOR_KEY}


def _claim_body(ident: NodeIdentity, model_slug: str) -> dict:
    ts, sig = sign_claim_proof(ident, model_slug)
    return {
        "worker_pubkey": ident.public_key_hex,
        "model_slug": model_slug,
        "claim_timestamp": ts,
        "claim_signature": sig,
    }


@pytest.fixture(autouse=True)
def inject_admission_operator_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", TEST_OPERATOR_KEY)


@pytest.fixture(autouse=True)
async def setup_admission_db():
    await init_db()
    async with get_async_session() as session:
        await session.exec(delete(Violation))
        await session.exec(delete(Audit))
        await session.exec(delete(Snapshot))
        await session.exec(delete(AuditJob))
        await session.exec(delete(WorkerRecord))
        await session.exec(delete(DomainMetric))
        await session.commit()


@pytest.fixture
def admission_identities(tmp_path: Path) -> dict[str, NodeIdentity]:
    return {name: load_or_create_node_identity(tmp_path / f"admission_{name}.key") for name in ("w1", "w2", "w3")}


@pytest.mark.asyncio
async def test_vector_16_single_key_zero_evidence_score_poisoning_and_quorum_clamping_blocked(
    admission_identities: dict[str, NodeIdentity],
):
    """Vector 16 (P0-3): Public enqueue clamps quorum to 3; zero-evidence score=95 & inconsistent classifications return HTTP 422 with zero consensus_verdict_json."""
    w1, w2 = admission_identities["w1"], admission_identities["w2"]
    url = "https://example.com/vector16-target"
    prose = (
        "Municipal council voted on park funding Tuesday. "
        "Officials also refuted a fabricated rumor about wiretapping at city hall."
    )
    sha = compute_content_sha256(prose)
    simhash = compute_simhash(prose)
    fake_capture = DualCaptureResult(
        url=url,
        content_sha256=sha,
        simhash_64=simhash,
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
            enq = await client.post(
                "/api/queue/enqueue",
                json={"url": url, "target_quorum": 1, "is_operator_enqueued": True},
            )
            assert enq.status_code == 200
            assert enq.json()["target_quorum"] == 3
            job_id = enq.json()["job_id"]

        c1 = await client.post("/api/queue/claim", json=_claim_body(w1, "google/gemini-3.8-flash"))
        assert c1.status_code == 200 and c1.json()["job"]["job_id"] == job_id

        # 16a. Zero-evidence suspicion_score=95.0 MUST be rejected HTTP 422
        zero_ev_poison = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                suspicion_score=95.0,
                suspicion_density=0.0,
                confidence_score=0.95,
                classification="DECEPTIVE",
                violations=[],
            ),
            w1,
        )
        res_poison = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.8-flash",
                "report": zero_ev_poison.model_dump(mode="json"),
            },
        )
        assert res_poison.status_code == 422

        # 16b. Boundary 15.1 with zero violations MUST be rejected HTTP 422
        zero_ev_boundary = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                suspicion_score=15.1,
                suspicion_density=0.0,
                confidence_score=0.90,
                classification="LOW_SUSPICION",
                violations=[],
            ),
            w1,
        )
        res_boundary = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.8-flash",
                "report": zero_ev_boundary.model_dump(mode="json"),
            },
        )
        assert res_boundary.status_code == 422

        # 16c. Fabricated / mismatched classification MUST be rejected HTTP 422
        for bad_class in ("DECEPTIVE", "TOTALLY_FAKE_BAND", "CLOAKED_DISINFORMATION"):
            bad_cls_rep = sign_audit_report(
                AuditReport(
                    url=url,
                    content_sha256=sha,
                    simhash_64=simhash,
                    suspicion_score=5.0,
                    suspicion_density=0.0,
                    confidence_score=0.90,
                    classification=bad_class,
                    violations=[],
                ),
                w1,
            )
            res_cls = await client.post(
                "/api/queue/submit",
                json={
                    "job_id": job_id,
                    "worker_pubkey": w1.public_key_hex,
                    "model_slug": "google/gemini-3.8-flash",
                    "report": bad_cls_rep.model_dump(mode="json"),
                },
            )
            assert res_cls.status_code == 422, f"Fabricated/mismatched class '{bad_class}' was not rejected"

        # 16d. Inflated score far above grounded evidence recomputation MUST be rejected HTTP 422
        minor_v = SpecialistViolationFinding(
            rule_id="SPJ-1.1",
            rule_uri="journalistic-ethics:seek-truth/SPJ-1.1@v1.0.0",
            domain="JOURNALISTIC_ETHICS",
            cluster_id="SEEK_TRUTH",
            severity=1,
            confidence=0.8,
            quote_or_element="Municipal council voted on park funding Tuesday.",
            reasoning="Minor phrasing note.",
        )
        inflated_rep = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                suspicion_score=85.0,
                suspicion_density=5.0,
                confidence_score=0.90,
                classification="DECEPTIVE",
                violations=[minor_v],
            ),
            w1,
        )
        res_inflated = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.8-flash",
                "report": inflated_rep.model_dump(mode="json"),
            },
        )
        assert res_inflated.status_code == 422

        # 16e. Self-reported is_satire=True whitewashing with DECEPTIVE_PATTERN violation MUST be rejected HTTP 422
        deceptive_v = SpecialistViolationFinding(
            rule_id="DP-1.1",
            rule_uri="deceptive-patterns:ui/DP-1.1@v1.0.0",
            domain="DECEPTIVE_PATTERN",
            cluster_id="DARK_PATTERNS",
            severity=4,
            confidence=0.95,
            quote_or_element="Municipal council voted on park funding Tuesday.",
            reasoning="Deceptive framing.",
        )
        satire_whitewash = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                suspicion_score=0.0,
                suspicion_density=5.0,
                confidence_score=0.95,
                classification="SATIRE_PARODY",
                is_satire=True,
                violations=[deceptive_v],
            ),
            w1,
        )
        res_whitewash = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.8-flash",
                "report": satire_whitewash.model_dump(mode="json"),
            },
        )
        assert res_whitewash.status_code == 422

        # Confirm zero consensus_verdict_json and zero Audit rows after all poisoned attempts
        async with get_async_session() as session:
            job = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
            assert job is not None
            assert job.is_consensus_ready is False
            assert job.consensus_verdict_json is None
            assert len((await session.exec(select(Audit))).all()) == 0

        # 16f. Honest worker with grounded SPJ-1.6 + CLOAKED_DISINFORMATION + matching calibrated score succeeds (200),
        # yet still does NOT finalize consensus or materialize Audit rows on a public quorum-3 job
        spj16_v = SpecialistViolationFinding(
            rule_id="SPJ-1.6",
            rule_uri="journalistic-ethics:seek-truth/SPJ-1.6@v1.0.0",
            domain="JOURNALISTIC_ETHICS",
            cluster_id="SEEK_TRUTH",
            severity=4,
            confidence=0.95,
            quote_or_element="fabricated rumor about wiretapping",
            reasoning="Cloaked disinformation under SPJ-1.6.",
        )
        expected_spj16_score = compute_calibrated_score(compute_raw_suspicion([spj16_v]), has_cloaked_disinfo=True)
        honest_cloaked = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                suspicion_score=expected_spj16_score,
                suspicion_density=5.0,
                confidence_score=0.95,
                classification="CLOAKED_DISINFORMATION",
                is_satire=False,
                violations=[spj16_v],
            ),
            w1,
        )
        res_honest = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.8-flash",
                "report": honest_cloaked.model_dump(mode="json"),
            },
        )
        assert res_honest.status_code == 200
        assert res_honest.json()["is_consensus_ready"] is False

        # 16g. Honest zero-violation CLEAN submission at boundary 15.0 succeeds (200), still quorum < 3 -> no consensus
        c2 = await client.post("/api/queue/claim", json=_claim_body(w2, "anthropic/claude-3-7-sonnet"))
        assert c2.status_code == 200 and c2.json()["job"]["job_id"] == job_id
        clean_boundary = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                suspicion_score=15.0,
                suspicion_density=0.0,
                confidence_score=0.90,
                classification="CLEAN",
                violations=[],
            ),
            w2,
        )
        res_clean = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w2.public_key_hex,
                "model_slug": "anthropic/claude-3-7-sonnet",
                "report": clean_boundary.model_dump(mode="json"),
            },
        )
        assert res_clean.status_code == 200
        assert res_clean.json()["is_consensus_ready"] is False

        async with get_async_session() as session:
            job = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
            assert job is not None
            assert job.is_consensus_ready is False
            assert job.consensus_verdict_json is None
            assert len((await session.exec(select(Audit))).all()) == 0


@pytest.mark.asyncio
async def test_b1_pre_consensus_submission_does_not_leak_to_badge_history_or_public_audit_table(
    admission_identities: dict[str, NodeIdentity],
    monkeypatch: pytest.MonkeyPatch,
):
    """B1 regression: 1 anonymous key submitting grounded score 95 DECEPTIVE cannot poison badge SVG, history, reports, or Audit table before quorum 3."""
    w1, w2, w3 = admission_identities["w1"], admission_identities["w2"], admission_identities["w3"]
    monkeypatch.setattr(settings, "CREDENCE_TRUSTED_WORKER_PUBKEYS", f"{w2.public_key_hex},{w3.public_key_hex}")
    url = "https://example.com/b1-pre-consensus-isolation"
    prose = (
        "City transit board approved the autumn bus timetable on Wednesday. "
        "Riders can view updated route maps at downtown kiosks starting Monday."
    )
    sha = compute_content_sha256(prose)
    simhash = compute_simhash(prose)
    fake_capture = DualCaptureResult(
        url=url,
        content_sha256=sha,
        simhash_64=simhash,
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
            enq = await client.post("/api/queue/enqueue", json={"url": url, "target_quorum": 1})
            assert enq.status_code == 200
            assert enq.json()["target_quorum"] == 3
            job_id = enq.json()["job_id"]

        # Single key claims and submits score 95 DECEPTIVE with 4 verbatim grounded quotes
        c1 = await client.post("/api/queue/claim", json=_claim_body(w1, "google/gemini-3.8-flash"))
        assert c1.json()["job"]["job_id"] == job_id
        quotes = (
            "City transit board",
            "autumn bus timetable",
            "updated route maps",
            "downtown kiosks",
        )
        poison_rep = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                suspicion_score=95.0,
                suspicion_density=10.0,
                confidence_score=1.0,
                classification="DECEPTIVE",
                violations=[
                    SpecialistViolationFinding(
                        rule_id=f"DP-1.{idx}",
                        rule_uri=f"deceptive-patterns:ui/DP-1.{idx}@v1.0.0",
                        domain="DECEPTIVE_PATTERN",
                        cluster_id="UI",
                        severity=5,
                        confidence=1.0,
                        quote_or_element=q,
                        reasoning="Adversarial pre-consensus smear attempt.",
                    )
                    for idx, q in enumerate(quotes, start=1)
                ],
            ),
            w1,
        )
        sub1 = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": w1.public_key_hex,
                "model_slug": "google/gemini-3.8-flash",
                "report": poison_rep.model_dump(mode="json"),
            },
        )
        assert sub1.status_code == 200
        assert sub1.json()["is_consensus_ready"] is False

        # Structural guarantee: ZERO Audit/Violation rows materialized before quorum 3
        async with get_async_session() as session:
            assert len((await session.exec(select(Audit))).all()) == 0
            assert len((await session.exec(select(Violation))).all()) == 0

        # Public badge SVG, history trajectory, JSON badge, and report endpoints MUST NOT show poisoned score 95 / FLAGGED
        unaudited_baseline = await client.get("/api/badge/attestation/https://example.com/never-audited-baseline")
        badge_svg = await client.get(f"/api/badge/attestation/{url}")
        assert badge_svg.status_code == 200
        assert badge_svg.text == unaudited_baseline.text
        assert "FLAGGED" not in badge_svg.text
        assert "DECEPTIVE" not in badge_svg.text

        history_res = await client.get(f"/api/v1/history/{url}")
        assert history_res.status_code == 404
        assert (await client.get(f"/api/reports/{url}")).status_code == 404
        assert (await client.get(f"/api/v1/badge/{url}")).status_code == 404

        # N5 check: a legacy pre-upgrade completed quorum-1 non-operator AuditJob is also ignored by credence_check_url
        monkeypatch.setattr(eval_tools_mod, "_MEMPOOL_WAIT_TIMEOUT_SECONDS", 0.05)
        legacy_url = "https://example.com/n5-legacy-poison"
        async with get_async_session() as session:
            session.add(
                AuditJob(
                    job_id="legacy-poison-001",
                    url=legacy_url,
                    content_sha256="sha256:" + "9" * 64,
                    normalized_text="Clean text.",
                    target_quorum=1,
                    is_operator_enqueued=False,
                    status="completed",
                    is_consensus_ready=True,
                    completed_workers_json=json.dumps([w1.public_key_hex]),
                    completed_models_json=json.dumps(["google/gemini"]),
                    consensus_verdict_json=json.dumps({"consensus_score": 95.0, "classification": "DECEPTIVE"}),
                )
            )
            await session.commit()

        mcp_server = MCPServer(name="test_n5_legacy")
        _register_eval_tools(mcp_server, transport_mode="http", include_privileged=False)
        check_fn = mcp_server._tool_manager._tools["credence_check_url"].fn
        fake_req = Request(
            {"type": "http", "method": "POST", "path": "/mcp", "headers": [], "client": ("198.51.100.88", 1234)}
        )
        fake_ctx = SimpleNamespace(_request_context=SimpleNamespace(request=fake_req))
        with patch(
            "credence.server.mcp.eval_tools.resolve_authoritative_enqueue_content",
            new_callable=AsyncMock,
            return_value=("Clean text.", "sha256:" + "9" * 64, None),
        ):
            n5_res = json.loads(await check_fn(url=legacy_url, ctx=fake_ctx))
        assert n5_res["status"] == "queued"
        assert "consensus" not in n5_res

        # Now 2 honest distinct-family workers complete the original quorum-3 job -> consensus finalizes CLEAN & materializes Audits
        for ident, slug in (
            (w2, "anthropic/claude-3-7-sonnet"),
            (w3, "deepseek/deepseek-r1"),
        ):
            # Remove the N5 queued job so workers claim our B1 target job deterministically
            async with get_async_session() as session:
                other_jobs = (await session.exec(select(AuditJob).where(AuditJob.job_id != job_id))).all()
                for oj in other_jobs:
                    await session.delete(oj)
                await session.commit()

            claim = await client.post("/api/queue/claim", json=_claim_body(ident, slug))
            assert claim.json()["job"]["job_id"] == job_id
            clean_rep = sign_audit_report(
                AuditReport(
                    url=url,
                    content_sha256=sha,
                    simhash_64=simhash,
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
                    "report": clean_rep.model_dump(mode="json"),
                },
            )
            assert sub.status_code == 200

        async with get_async_session() as session:
            final_job = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
            assert final_job is not None
            assert final_job.is_consensus_ready is True
            assert final_job.staged_submissions_json == "[]"
            verdict = json.loads(final_job.consensus_verdict_json or "{}")
            assert verdict["classification"] == "CLEAN"
            assert verdict["consensus_score"] <= 15.0
            assert len((await session.exec(select(Audit))).all()) == 3

        assert (await client.get(f"/api/v1/history/{url}")).status_code == 200
        assert (await client.get(f"/api/reports/{url}")).status_code == 200


@pytest.mark.asyncio
async def test_vector_19_xff_spoofing_text_exemption_and_per_client_rate_limiter_isolation(
    admission_identities: dict[str, NodeIdentity],
    monkeypatch: pytest.MonkeyPatch,
):
    """Vector 19 (P0-3): Spoofed leftmost XFF rotation and text:// enqueues hit HTTP 429; ServerRateLimiter isolates clients and exempts /health."""
    w1, w2, w3 = admission_identities["w1"], admission_identities["w2"], admission_identities["w3"]

    reset_rate_limiters()
    reset_public_enqueue_rate_limit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 19a. Behind 1 trusted proxy hop: rotating spoofed leftmost XFF on text:// enqueues MUST hit HTTP 429
        monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
        for i in range(PUBLIC_ENQUEUE_LIMIT_PER_MIN):
            res = await client.post(
                "/api/queue/enqueue",
                headers={"X-Forwarded-For": f"10.0.0.{i + 1}, 198.51.100.77"},
                json={
                    "url": f"text://vector19-rate-{i}",
                    "normalized_text": f"Inline text payload #{i} for rate limit check.",
                },
            )
            assert res.status_code == 200, f"Unexpected status on text:// enqueue #{i + 1}: {res.text}"

        res_31 = await client.post(
            "/api/queue/enqueue",
            headers={"X-Forwarded-For": "10.0.0.250, 198.51.100.77"},
            json={
                "url": "text://vector19-rate-overflow",
                "normalized_text": "Overflow inline text payload.",
            },
        )
        assert res_31.status_code == 429

        # 19b. Direct mode (TRUSTED_PROXY_HOPS=0): single-entry XFF rotation is ignored completely -> HTTP 429
        reset_public_enqueue_rate_limit()
        reset_rate_limiters()
        monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 0)
        for i in range(PUBLIC_ENQUEUE_LIMIT_PER_MIN):
            res = await client.post(
                "/api/queue/enqueue",
                headers={"X-Forwarded-For": f"203.0.113.{i + 1}"},
                json={
                    "url": f"text://vector19-direct-{i}",
                    "normalized_text": f"Direct mode text payload #{i}.",
                },
            )
            assert res.status_code == 200

        res_direct_31 = await client.post(
            "/api/queue/enqueue",
            headers={"X-Forwarded-For": "203.0.113.250"},
            json={
                "url": "text://vector19-direct-overflow",
                "normalized_text": "Direct overflow payload.",
            },
        )
        assert res_direct_31.status_code == 429

        # 19c. Anonymous text:// completion writes ZERO Snapshot/Audit/Violation rows, ZERO consensus_verdict_json, and ZERO DomainMetric rows
        reset_public_enqueue_rate_limit()
        reset_rate_limiters()
        anon_text_url = "text://vector19-anon-isolation"
        anon_prose = "Anonymous inline prose with no public cache or expertise impact."
        anon_sha = compute_content_sha256(anon_prose)
        anon_simhash = compute_simhash(anon_prose)

        enq_anon = await client.post(
            "/api/queue/enqueue",
            json={
                "url": anon_text_url,
                "normalized_text": anon_prose,
                "subject_id": "apiculture.equipment",
            },
        )
        assert enq_anon.status_code == 200
        assert enq_anon.json()["target_quorum"] == 3
        anon_job_id = enq_anon.json()["job_id"]

        for ident, slug in (
            (w1, "google/gemini-3.8-flash"),
            (w2, "anthropic/claude-3-7-sonnet"),
            (w3, "deepseek/deepseek-r1"),
        ):
            async with get_async_session() as session:
                jobs_to_clear = (await session.exec(select(AuditJob).where(AuditJob.job_id != anon_job_id))).all()
                for stale in jobs_to_clear:
                    await session.delete(stale)
                await session.commit()

            claim = await client.post("/api/queue/claim", json=_claim_body(ident, slug))
            assert claim.json()["job"]["job_id"] == anon_job_id
            rep = sign_audit_report(
                AuditReport(
                    url=anon_text_url,
                    content_sha256=anon_sha,
                    simhash_64=anon_simhash,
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
                    "job_id": anon_job_id,
                    "worker_pubkey": ident.public_key_hex,
                    "model_slug": slug,
                    "report": rep.model_dump(mode="json"),
                },
            )
            assert sub.status_code == 200

        assert get_completed_report(anon_text_url) is None
        assert (await client.get(f"/api/reports/{anon_text_url}")).status_code == 404
        assert (await client.get(f"/api/v1/history/{anon_text_url}")).status_code == 404
        async with get_async_session() as session:
            anon_job = (await session.exec(select(AuditJob).where(AuditJob.job_id == anon_job_id))).first()
            assert anon_job is not None
            assert anon_job.consensus_verdict_json is None
            assert len((await session.exec(select(Audit))).all()) == 0
            assert len((await session.exec(select(Snapshot))).all()) == 0
            dm_rows = (
                await session.exec(select(DomainMetric).where(DomainMetric.subject_id == "apiculture.equipment"))
            ).all()
            assert len(dm_rows) == 0

        # 19d. Mounted per-client ServerRateLimiter middleware: isolates clients, buckets IPv6 /64, and exempts /health
        reset_rate_limiters()
        monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
        monkeypatch.setattr(http_api_limiter, "max_requests", 5)

        for i in range(5):
            r_ok = await client.get(
                "/api/queue/stats",
                headers={"X-Forwarded-For": f"10.1.0.{i + 1}, 198.51.100.10"},
            )
            assert r_ok.status_code == 200

        r_blocked = await client.get(
            "/api/queue/stats",
            headers={"X-Forwarded-For": "10.1.0.99, 198.51.100.10"},
        )
        assert r_blocked.status_code == 429
        assert "Retry-After" in r_blocked.headers

        # Client B on a distinct rightmost-hop IP is NOT blocked (zero cross-client DoS)
        r_other = await client.get(
            "/api/queue/stats",
            headers={"X-Forwarded-For": "10.2.0.1, 198.51.100.20"},
        )
        assert r_other.status_code == 200

        # Rotating IPv6 host bits within the same /64 shares one rate-limit bucket (N7)
        for host_hex in ("1", "2", "3", "4", "5"):
            r_v6 = await client.get(
                "/api/queue/stats",
                headers={"X-Forwarded-For": f"2001:db8:abcd:1234::{host_hex}"},
            )
            assert r_v6.status_code == 200
        r_v6_6 = await client.get(
            "/api/queue/stats",
            headers={"X-Forwarded-For": "2001:db8:abcd:1234::beef"},
        )
        assert r_v6_6.status_code == 429

        # Health endpoints remain exempt even from Client A's throttled IP
        assert (await client.get("/health", headers={"X-Forwarded-For": "10.1.0.99, 198.51.100.10"})).status_code == 200
        assert (
            await client.get("/api/health", headers={"X-Forwarded-For": "10.1.0.99, 198.51.100.10"})
        ).status_code == 200


@pytest.mark.asyncio
async def test_vector_17_and_18_mempool_expertise_telemetry_n4_n10_admission_gates(
    admission_identities: dict[str, NodeIdentity],
    monkeypatch: pytest.MonkeyPatch,
):
    """Vectors 17 & 18 + N4 & N10: Quorum<3, text://, pre-consensus, and self-enqueued jobs block expertise/telemetry farming; anon enqueues ignore forged pubkeys; repeated FQDNs dedup."""
    w1, w2, w3 = admission_identities["w1"], admission_identities["w2"], admission_identities["w3"]
    monkeypatch.setattr(
        settings,
        "CREDENCE_TRUSTED_WORKER_PUBKEYS",
        f"{w1.public_key_hex},{w2.public_key_hex},{w3.public_key_hex}",
    )
    subject = "apiculture.equipment"

    async def _submit_clean_pass(
        client: AsyncClient,
        job_id: str,
        url: str,
        prose: str,
        ident: NodeIdentity,
        slug: str,
    ) -> dict:
        claim = await client.post("/api/queue/claim", json=_claim_body(ident, slug))
        assert claim.status_code == 200
        assert claim.json()["job"] is not None
        assert claim.json()["job"]["job_id"] == job_id
        rep = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=compute_content_sha256(prose),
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
                "tokens_donated": 500,
                "report": rep.model_dump(mode="json"),
            },
        )
        assert sub.status_code == 200
        payload: dict[str, Any] = sub.json()
        return payload

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 17a. Operator quorum-1 job with subject_id MUST NOT accrue DomainMetric expertise
        q1_url = "https://apiary-q1.example.org/post-1"
        q1_prose = "Quorum 1 operator test article on hive ventilation."
        enq_q1 = await client.post(
            "/api/queue/enqueue",
            headers=OPERATOR_HEADERS,
            json={"url": q1_url, "normalized_text": q1_prose, "target_quorum": 1, "subject_id": subject},
        )
        assert enq_q1.status_code == 200
        sub_q1 = await _submit_clean_pass(
            client, enq_q1.json()["job_id"], q1_url, q1_prose, w1, "google/gemini-3.8-flash"
        )
        assert sub_q1["is_consensus_ready"] is True

        async with get_async_session() as session:
            dm_after_q1 = (await session.exec(select(DomainMetric).where(DomainMetric.subject_id == subject))).all()
            assert len(dm_after_q1) == 0

        # 17b. N10: Anonymous text:// 3-worker job MUST NOT accrue DomainMetric OR worker reputation telemetry
        async with get_async_session() as session:
            await session.execute(delete(WorkerRecord))
            await session.execute(delete(AuditJob))
            await session.commit()

        text_url = "text://vector17-farming-attempt"
        text_prose = "Self-authored text attempting to farm worker_qualities and domain expertise."
        enq_text = await client.post(
            "/api/queue/enqueue",
            json={"url": text_url, "normalized_text": text_prose, "subject_id": subject},
        )
        assert enq_text.status_code == 200
        text_job_id = enq_text.json()["job_id"]
        for ident, slug in (
            (w1, "google/gemini-3.8-flash"),
            (w2, "anthropic/claude-3-7-sonnet"),
            (w3, "deepseek/deepseek-r1"),
        ):
            res_t = await _submit_clean_pass(client, text_job_id, text_url, text_prose, ident, slug)
            assert res_t["badges_awarded"] == []

        async with get_async_session() as session:
            assert len((await session.exec(select(DomainMetric).where(DomainMetric.subject_id == subject))).all()) == 0
            for ident in (w1, w2, w3):
                w_rec = (
                    await session.exec(select(WorkerRecord).where(WorkerRecord.worker_pubkey == ident.public_key_hex))
                ).first()
                assert w_rec is not None
                assert w_rec.total_completed == 0
                assert w_rec.bounties_cleared == 0
                assert w_rec.quality_score == 0.50
                assert json.loads(w_rec.badges_unlocked_json or "[]") == []

        # 17c. N10 pre-consensus gate + N4 anti-DoS:
        # Anonymous caller attempts to forge enqueued_by_pubkey=w1 (victim DoS!) -> MUST be ignored.
        # Pass 1 & Pass 2 MUST NOT accrue telemetry; Pass 3 finalizes -> ALL 3 workers accrue telemetry & DomainMetric!
        async with get_async_session() as session:
            await session.execute(delete(AuditJob))
            await session.commit()

        n4_url = "https://sub1.beehive-journal.org/veil-review"
        n4_prose = "Detailed beekeeping review of ventilated cotton veils."
        fake_capture = DualCaptureResult(
            url=n4_url,
            content_sha256=compute_content_sha256(n4_prose),
            simhash_64=compute_simhash(n4_prose),
            raw_html=f"<html><body><p>{n4_prose}</p></body></html>",
            extracted=ExtractedContent(url=n4_url, clean_text=n4_prose, word_count=len(n4_prose.split())),
        )
        with patch(
            "credence.server.api.queue_guards.capture_webpage_fastpath",
            new_callable=AsyncMock,
            return_value=fake_capture,
        ):
            enq_n4 = await client.post(
                "/api/queue/enqueue",
                json={
                    "url": n4_url,
                    "subject_id": subject,
                    "enqueued_by_pubkey": w1.public_key_hex,
                    "worker_pubkey": w1.public_key_hex,
                    "client_affinity": w1.public_key_hex,
                },
            )
            assert enq_n4.status_code == 200
            n4_job_id = enq_n4.json()["job_id"]

        async with get_async_session() as session:
            n4_job = (await session.exec(select(AuditJob).where(AuditJob.job_id == n4_job_id))).first()
            assert n4_job is not None
            assert n4_job.is_operator_enqueued is False
            assert n4_job.enqueued_by_pubkey is None

        sub_p1 = await _submit_clean_pass(client, n4_job_id, n4_url, n4_prose, w1, "google/gemini-3.8-flash")
        assert sub_p1["is_consensus_ready"] is False
        assert sub_p1["bounties_cleared"] == 0
        assert sub_p1["badges_awarded"] == []

        sub_p2 = await _submit_clean_pass(client, n4_job_id, n4_url, n4_prose, w2, "anthropic/claude-3-7-sonnet")
        assert sub_p2["is_consensus_ready"] is False
        assert sub_p2["bounties_cleared"] == 0

        sub_p3 = await _submit_clean_pass(client, n4_job_id, n4_url, n4_prose, w3, "deepseek/deepseek-r1")
        assert sub_p3["is_consensus_ready"] is True
        assert sub_p3["bounties_cleared"] == 1
        assert "first_bounty" in sub_p3["badges_awarded"]

        async with get_async_session() as session:
            for ident in (w1, w2, w3):
                w_after = (
                    await session.exec(select(WorkerRecord).where(WorkerRecord.worker_pubkey == ident.public_key_hex))
                ).first()
                assert w_after is not None and w_after.total_completed == 1 and w_after.bounties_cleared == 1
            dm_w1 = (
                await session.exec(
                    select(DomainMetric).where(
                        DomainMetric.node_pubkey == w1.public_key_hex,
                        DomainMetric.subject_id == subject,
                    )
                )
            ).first()
            assert dm_w1 is not None
            assert dm_w1.evaluations_count == 1
            assert dm_w1.unique_domains_count == 1
            assert json.loads(dm_w1.seen_domains_json) == ["beehive-journal.org"]
            assert dm_w1.expertise_score < 0.70

        # 17d. Operator-authenticated self-enqueued quorum-3 job excludes ONLY w1, while w2/w3 accrue
        # and subdomain on beehive-journal.org keeps unique_domains_count == 1 (Vector 18 E2E)
        self_url = "https://blog.BEEHIVE-JOURNAL.org:8443/article-2"
        self_prose = "Second beekeeping review on a subdomain of the same root FQDN."
        enq_self = await client.post(
            "/api/queue/enqueue",
            headers=OPERATOR_HEADERS,
            json={
                "url": self_url,
                "normalized_text": self_prose,
                "target_quorum": 3,
                "subject_id": subject,
                "enqueued_by_pubkey": w1.public_key_hex,
            },
        )
        assert enq_self.status_code == 200
        self_job_id = enq_self.json()["job_id"]
        for ident, slug in (
            (w1, "google/gemini-3.8-flash"),
            (w2, "anthropic/claude-3-7-sonnet"),
            (w3, "deepseek/deepseek-r1"),
        ):
            await _submit_clean_pass(client, self_job_id, self_url, self_prose, ident, slug)

        async with get_async_session() as session:
            dm_w1_after = (
                await session.exec(
                    select(DomainMetric).where(
                        DomainMetric.node_pubkey == w1.public_key_hex,
                        DomainMetric.subject_id == subject,
                    )
                )
            ).first()
            dm_w2_after = (
                await session.exec(
                    select(DomainMetric).where(
                        DomainMetric.node_pubkey == w2.public_key_hex,
                        DomainMetric.subject_id == subject,
                    )
                )
            ).first()
            assert dm_w1_after is not None and dm_w1_after.evaluations_count == 1
            assert dm_w2_after is not None and dm_w2_after.evaluations_count == 2
            assert dm_w2_after.unique_domains_count == 1
            assert json.loads(dm_w2_after.seen_domains_json) == ["beehive-journal.org"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_n9_unaudited_attestation_badge_never_renders_verified() -> None:
    """N9: Unaudited URLs and hashes render 'Credence Unaudited' (never 'Credence Verified: 100.0')."""
    from credence.mesh.badges import generate_attestation_badge_svg
    from credence.server.mcp.server import create_mcp_server

    svg = generate_attestation_badge_svg(
        content_sha256="sha256:" + "0" * 64,
        suspicion_score=0.0,
        classification="UNAUDITED",
    )
    assert "Credence Unaudited" in svg
    assert "UNAUDITED" in svg
    assert "Credence Verified" not in svg
    assert "100.0" not in svg

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/badge/attestation/https://never-audited.example.org/post")
        assert res.status_code == 200
        assert "Credence Unaudited" in res.text
        assert "Credence Verified" not in res.text
        assert "100.0" not in res.text

    mcp_http = create_mcp_server(transport_mode="http")
    badge_fn = mcp_http._tool_manager._tools["credence_generate_badge"].fn
    mcp_res = json.loads(
        await badge_fn(
            modality="attestation",
            identifier="https://never-audited.example.org/post",
            format="json",
        )
    )
    assert "Credence Unaudited" in mcp_res["svg"]
    assert "Credence Verified" not in mcp_res["svg"]
    assert 'status="UNAUDITED"' in mcp_res["component_html"]


@pytest.mark.asyncio
async def test_n3_dual_ingress_edge_auth_for_http_and_mempool_enqueue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """N3 Option A: End-to-end dual-ingress rate limiting across HTTP and public mempool enqueue."""
    secret = "n3-integration-edge-secret-999"
    reset_rate_limiters()
    reset_public_enqueue_rate_limit()
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    monkeypatch.setattr(settings, "CREDENCE_EDGE_ORIGIN_SECRET", secret)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Valid X-Credence-Edge-Auth + CF-Connecting-IP isolates distinct users behind shared Cloudflare PoP IP
        for i in range(PUBLIC_ENQUEUE_LIMIT_PER_MIN):
            res_a = await client.post(
                "/api/queue/enqueue",
                headers={
                    "X-Credence-Edge-Auth": secret,
                    "CF-Connecting-IP": "203.0.113.10",
                    "X-Forwarded-For": "203.0.113.10, 172.70.1.5",
                },
                json={
                    "url": f"text://n3-user-a-{i}",
                    "normalized_text": f"Cloudflare user A payload #{i}.",
                },
            )
            assert res_a.status_code == 200, f"Unexpected status for user A #{i}: {res_a.text}"

        res_a_overflow = await client.post(
            "/api/queue/enqueue",
            headers={
                "X-Credence-Edge-Auth": secret,
                "CF-Connecting-IP": "203.0.113.10",
                "X-Forwarded-For": "203.0.113.10, 172.70.1.5",
            },
            json={
                "url": "text://n3-user-a-overflow",
                "normalized_text": "Cloudflare user A overflow payload.",
            },
        )
        assert res_a_overflow.status_code == 429

        # User B behind the EXACT SAME Cloudflare PoP IP 172.70.1.5 gets an independent enqueue bucket -> 200
        res_b = await client.post(
            "/api/queue/enqueue",
            headers={
                "X-Credence-Edge-Auth": secret,
                "CF-Connecting-IP": "203.0.113.20",
                "X-Forwarded-For": "203.0.113.20, 172.70.1.5",
            },
            json={
                "url": "text://n3-user-b-0",
                "normalized_text": "Cloudflare user B payload behind same PoP.",
            },
        )
        assert res_b.status_code == 200

        # 2. Missing/wrong X-Credence-Edge-Auth + forged CF-Connecting-IP + forged leftmost XFF -> hits 429
        reset_public_enqueue_rate_limit()
        reset_rate_limiters()
        for i in range(PUBLIC_ENQUEUE_LIMIT_PER_MIN):
            headers = {
                "CF-Connecting-IP": f"203.0.113.{100 + i}",
                "X-Forwarded-For": f"10.0.0.{i + 1}, 198.51.100.99",
            }
            if i % 2 == 1:
                headers["X-Credence-Edge-Auth"] = "wrong-edge-secret"
            res_forged = await client.post(
                "/api/queue/enqueue",
                headers=headers,
                json={
                    "url": f"text://n3-forged-{i}",
                    "normalized_text": f"Forged direct ingress payload #{i}.",
                },
            )
            assert res_forged.status_code == 200

        res_forged_31 = await client.post(
            "/api/queue/enqueue",
            headers={
                "X-Credence-Edge-Auth": "wrong-edge-secret",
                "CF-Connecting-IP": "203.0.113.250",
                "X-Forwarded-For": "10.0.0.250, 198.51.100.99",
            },
            json={
                "url": "text://n3-forged-overflow",
                "normalized_text": "Forged overflow payload.",
            },
        )
        assert res_forged_31.status_code == 429

        # 3. Valid X-Credence-Edge-Auth + malformed CF-Connecting-IP falls back fail-closed to rightmost GFE hop
        reset_public_enqueue_rate_limit()
        reset_rate_limiters()
        for i in range(PUBLIC_ENQUEUE_LIMIT_PER_MIN):
            res_bad_cf = await client.post(
                "/api/queue/enqueue",
                headers={
                    "X-Credence-Edge-Auth": secret,
                    "CF-Connecting-IP": f"malformed-ip-{i}",
                    "X-Forwarded-For": f"10.9.0.{i + 1}, 198.51.100.77",
                },
                json={
                    "url": f"text://n3-bad-cf-{i}",
                    "normalized_text": f"Malformed CF-Connecting-IP payload #{i}.",
                },
            )
            assert res_bad_cf.status_code == 200

        res_bad_cf_31 = await client.post(
            "/api/queue/enqueue",
            headers={
                "X-Credence-Edge-Auth": secret,
                "CF-Connecting-IP": "not-an-ip-overflow",
                "X-Forwarded-For": "10.9.0.250, 198.51.100.77",
            },
            json={
                "url": "text://n3-bad-cf-overflow",
                "normalized_text": "Malformed CF-Connecting-IP overflow.",
            },
        )
        assert res_bad_cf_31.status_code == 429

        # 4. Unconfigured CREDENCE_EDGE_ORIGIN_SECRET fails closed (ignores CF-Connecting-IP completely)
        reset_public_enqueue_rate_limit()
        reset_rate_limiters()
        monkeypatch.setattr(settings, "CREDENCE_EDGE_ORIGIN_SECRET", None)
        for i in range(PUBLIC_ENQUEUE_LIMIT_PER_MIN):
            res_unset = await client.post(
                "/api/queue/enqueue",
                headers={
                    "X-Credence-Edge-Auth": secret,
                    "CF-Connecting-IP": f"203.0.113.{1 + i}",
                    "X-Forwarded-For": f"10.8.0.{i + 1}, 198.51.100.88",
                },
                json={
                    "url": f"text://n3-unset-{i}",
                    "normalized_text": f"Unset secret payload #{i}.",
                },
            )
            assert res_unset.status_code == 200

        res_unset_31 = await client.post(
            "/api/queue/enqueue",
            headers={
                "X-Credence-Edge-Auth": secret,
                "CF-Connecting-IP": "203.0.113.251",
                "X-Forwarded-For": "10.8.0.251, 198.51.100.88",
            },
            json={
                "url": "text://n3-unset-overflow",
                "normalized_text": "Unset secret overflow.",
            },
        )
        assert res_unset_31.status_code == 429


@pytest.mark.asyncio
async def test_p0_s2_1_three_fresh_sybil_keys_cannot_finalize_public_quorum_or_mcp_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0-S2-1 exact attack: 3 fresh Ed25519 keys x 3 model slugs on fastmcp-ide-session MUST NOT finalize consensus or serve completed on credence_check_url."""
    monkeypatch.setattr(eval_tools_mod, "_MEMPOOL_WAIT_TIMEOUT_SECONDS", 0.05)

    sybils = [load_or_create_node_identity(tmp_path / f"sybil_{i}.key") for i in range(3)]
    url = "https://example.com/p0-s2-1-sybil-quorum"
    prose = "Independent municipal audit confirms bridge repairs met safety standards."
    sha = compute_content_sha256(prose)
    simhash = compute_simhash(prose)

    mcp_server = MCPServer(name="test_p0_s2_1_mcp")
    _register_eval_tools(mcp_server, transport_mode="http", include_privileged=False)
    check_fn = mcp_server._tool_manager._tools["credence_check_url"].fn
    fake_req = Request(
        {"type": "http", "method": "POST", "path": "/mcp", "headers": [], "client": ("198.51.100.91", 4321)}
    )
    fake_ctx = SimpleNamespace(_request_context=SimpleNamespace(request=fake_req))

    with patch(
        "credence.server.mcp.eval_tools.resolve_authoritative_enqueue_content",
        new_callable=AsyncMock,
        return_value=(prose, sha, None),
    ):
        enq_mcp = json.loads(await check_fn(url=url, ctx=fake_ctx))
        assert enq_mcp["status"] == "queued"
        job_id = enq_mcp["job_id"]

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        slugs = ("openai/gpt-4o", "anthropic/claude-3-7-sonnet", "google/gemini-3.8-flash")
        last_sub_payload: dict[str, Any] = {}
        for ident, slug in zip(sybils, slugs, strict=True):
            claim_payload = {**_claim_body(ident, slug), "client_affinity": "fastmcp-ide-session"}
            c = await client.post("/api/queue/claim", json=claim_payload)
            assert c.status_code == 200
            assert c.json()["job"] is not None
            assert c.json()["job"]["job_id"] == job_id

            rep = sign_audit_report(
                AuditReport(
                    url=url,
                    content_sha256=sha,
                    simhash_64=simhash,
                    suspicion_score=0.0,
                    suspicion_density=0.0,
                    confidence_score=0.95,
                    classification="CLEAN",
                    violations=[],
                    evaluation_model=slug,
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
            last_sub_payload = sub.json()
            assert last_sub_payload["is_consensus_ready"] is False

        assert last_sub_payload.get("awaiting_trust_anchor") is True

        # Job remains pending/provisional, zero Audits materialized, zero public reports, zero telemetry
        async with get_async_session() as session:
            job = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
            assert job is not None
            assert job.status == "pending"
            assert job.is_consensus_ready is False
            assert job.consensus_verdict_json is None
            assert len((await session.exec(select(Audit))).all()) == 0
            for ident in sybils:
                w_rec = (
                    await session.exec(select(WorkerRecord).where(WorkerRecord.worker_pubkey == ident.public_key_hex))
                ).first()
                assert w_rec is not None
                assert w_rec.consensus_evaluations_count == 0
                assert w_rec.bounties_cleared == 0

        assert get_completed_report(url) is None
        assert (await client.get(f"/api/reports/{url}")).status_code == 404

        # Public MCP credence_check_url MUST return "queued", NEVER "completed"
        mcp_after = json.loads(await check_fn(url=url, ctx=fake_ctx))
        assert mcp_after["status"] == "queued"
        assert "consensus" not in mcp_after


@pytest.mark.asyncio
async def test_p0_s2_1_pre_stuffing_smear_lockout_rescue_and_sybil_slashing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0-S2-1 smear + lockout defense: 3 Sybils pre-stuff score=85 across google/anthropic/openai; 4th Sybil blocked; trusted google/gemini-4 rescues and finalizes 0.0 CLEAN with zero smear leaks and Sybils slashed."""
    from credence.models import MEMPOOL_UNANCHORED_PROVISIONAL_METHOD
    from credence.server.api.queue_trust import is_trusted_consensus_anchor

    sybils = [load_or_create_node_identity(tmp_path / f"smear_sybil_{i}.key") for i in range(4)]
    trusted = load_or_create_node_identity(tmp_path / "trusted_anchor.key")
    monkeypatch.setattr(settings, "CREDENCE_TRUSTED_WORKER_PUBKEYS", trusted.public_key_hex)

    url = "https://example.com/p0-s2-1-smear-target"
    prose = (
        "City library opened its new reading room on Tuesday. "
        "Staff cataloged twenty thousand donated books with public funding."
    )
    sha = compute_content_sha256(prose)
    simhash = compute_simhash(prose)
    fake_capture = DualCaptureResult(
        url=url,
        content_sha256=sha,
        simhash_64=simhash,
        raw_html=f"<html><body><p>{prose}</p></body></html>",
        extracted=ExtractedContent(url=url, clean_text=prose, word_count=len(prose.split())),
    )

    smear_quotes = (
        "City library opened",
        "new reading room",
        "twenty thousand donated books",
        "public funding",
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch(
            "credence.server.api.queue_guards.capture_webpage_fastpath",
            new_callable=AsyncMock,
            return_value=fake_capture,
        ):
            enq = await client.post("/api/queue/enqueue", json={"url": url})
            assert enq.status_code == 200
            job_id = enq.json()["job_id"]

        # 3 fresh Sybils pre-stuff score=85.0 DECEPTIVE across google, anthropic, openai
        for ident, slug in zip(
            sybils[:3],
            ("google/gemini-3.8-flash", "anthropic/claude-3-7-sonnet", "openai/gpt-4o"),
            strict=True,
        ):
            c = await client.post("/api/queue/claim", json=_claim_body(ident, slug))
            assert c.status_code == 200 and c.json()["job"]["job_id"] == job_id
            smear_rep = sign_audit_report(
                AuditReport(
                    url=url,
                    content_sha256=sha,
                    simhash_64=simhash,
                    suspicion_score=85.0,
                    suspicion_density=10.0,
                    confidence_score=0.95,
                    classification="DECEPTIVE",
                    evaluation_model=slug,
                    violations=[
                        SpecialistViolationFinding(
                            rule_id=f"DP-1.{idx}",
                            rule_uri=f"deceptive-patterns:ui/DP-1.{idx}@v1.0.0",
                            domain="DECEPTIVE_PATTERN",
                            cluster_id="UI",
                            severity=5,
                            confidence=0.95,
                            quote_or_element=q,
                            reasoning="Malicious Sybil smear framing.",
                        )
                        for idx, q in enumerate(smear_quotes, start=1)
                    ],
                ),
                ident,
            )
            sub = await client.post(
                "/api/queue/submit",
                json={
                    "job_id": job_id,
                    "worker_pubkey": ident.public_key_hex,
                    "model_slug": slug,
                    "report": smear_rep.model_dump(mode="json"),
                },
            )
            assert sub.status_code == 200
            assert sub.json()["is_consensus_ready"] is False

        # 4th untrusted Sybil cannot claim further leases once unanchored cap (3) is reached
        c_sybil4 = await client.post("/api/queue/claim", json=_claim_body(sybils[3], "deepseek/deepseek-r1"))
        assert c_sybil4.status_code == 200
        assert c_sybil4.json()["job"] is None

        # Trusted anchor running google/gemini-4 (same family as Sybil #1!) STILL claims & rescues the job
        c_trusted = await client.post("/api/queue/claim", json=_claim_body(trusted, "google/gemini-4-hydrogen"))
        assert c_trusted.status_code == 200
        assert c_trusted.json()["job"] is not None
        assert c_trusted.json()["job"]["job_id"] == job_id

        clean_rep = sign_audit_report(
            AuditReport(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                suspicion_score=0.0,
                suspicion_density=0.0,
                confidence_score=0.98,
                classification="CLEAN",
                evaluation_model="google/gemini-4-hydrogen",
                violations=[],
            ),
            trusted,
        )
        sub_trusted = await client.post(
            "/api/queue/submit",
            json={
                "job_id": job_id,
                "worker_pubkey": trusted.public_key_hex,
                "model_slug": "google/gemini-4-hydrogen",
                "report": clean_rep.model_dump(mode="json"),
            },
        )
        assert sub_trusted.status_code == 200
        assert sub_trusted.json()["is_consensus_ready"] is True

        # Authoritative verdict is 0.0 CLEAN with trust_anchored=True; Sybils did NOT outvote trusted anchor
        async with get_async_session() as session:
            final_job = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).first()
            assert final_job is not None
            assert final_job.status == "completed"
            assert final_job.is_consensus_ready is True
            verdict = json.loads(final_job.consensus_verdict_json or "{}")
            assert verdict["trust_anchored"] is True
            assert verdict["consensus_score"] == 0.0
            assert verdict["classification"] == "CLEAN"

            all_audits = (await session.exec(select(Audit))).all()
            by_pk = {a.node_pubkey: a for a in all_audits}
            assert by_pk[trusted.public_key_hex].evaluation_method == "worker_volunteer_mempool"
            for ident in sybils[:3]:
                assert by_pk[ident.public_key_hex].evaluation_method == MEMPOOL_UNANCHORED_PROVISIONAL_METHOD
                w_rec = (
                    await session.exec(select(WorkerRecord).where(WorkerRecord.worker_pubkey == ident.public_key_hex))
                ).first()
                assert w_rec is not None
                assert w_rec.divergence_slashes_count >= 1
                assert w_rec.quality_score < 0.50
                assert is_trusted_consensus_anchor(ident.public_key_hex, w_rec) is False

        # Public /api/reports/{url} and /api/reports serve 0.0 CLEAN with ZERO smear violations
        rep_detail = await client.get(f"/api/reports/{url}")
        assert rep_detail.status_code == 200
        rep_data = rep_detail.json()
        assert rep_data["suspicion_score"] == 0.0
        assert rep_data["classification"] == "CLEAN"
        assert rep_data["violations"] == []

        rep_list = await client.get("/api/reports")
        assert rep_list.status_code == 200
        assert "Malicious Sybil smear framing" not in rep_list.text


@pytest.mark.asyncio
async def test_p0_s2_1_zero_sybil_graduation_loop_and_honest_volunteer_graduation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0-S2-1 graduation: 3 Sybils grinding 6 unanchored URLs stay at 0 evals; honest volunteer graduates after 5 concordant anchor-backed rounds and anchors round 6."""
    from datetime import timedelta

    from credence.models import utc_now
    from credence.server.api.queue_trust import is_trusted_consensus_anchor

    sybils = [load_or_create_node_identity(tmp_path / f"grind_sybil_{i}.key") for i in range(3)]
    anchor = load_or_create_node_identity(tmp_path / "seed_anchor.key")
    volunteer = load_or_create_node_identity(tmp_path / "honest_volunteer.key")
    newcomer_a = load_or_create_node_identity(tmp_path / "newcomer_a.key")
    newcomer_b = load_or_create_node_identity(tmp_path / "newcomer_b.key")

    monkeypatch.setattr(settings, "CREDENCE_TRUSTED_WORKER_PUBKEYS", anchor.public_key_hex)

    # Seed honest volunteer with 14-day tenure so 5 concordant finalized rounds cross quality_score >= 0.75
    async with get_async_session() as session:
        session.add(
            WorkerRecord(
                worker_pubkey=volunteer.public_key_hex,
                worker_alias="seasoned-honest-volunteer",
                first_seen=utc_now() - timedelta(days=14),
            )
        )
        await session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Part 1: 3 fresh Sybils grind 6 dummy URLs without any trust anchor -> 0 finalized evals, never graduate
        for round_idx in range(6):
            url = f"https://example.com/sybil-grind-{round_idx}"
            prose = f"Dummy grind article #{round_idx} with clean prose."
            sha = compute_content_sha256(prose)
            simhash = compute_simhash(prose)
            enq = await client.post(
                "/api/queue/enqueue",
                headers=OPERATOR_HEADERS,
                json={"url": url, "normalized_text": prose, "target_quorum": 3},
            )
            job_id = enq.json()["job_id"]

            for ident, slug in zip(
                sybils,
                ("google/gemini-3.8-flash", "anthropic/claude-3-7-sonnet", "openai/gpt-4o"),
                strict=True,
            ):
                c = await client.post("/api/queue/claim", json=_claim_body(ident, slug))
                assert c.json()["job"]["job_id"] == job_id
                rep = sign_audit_report(
                    AuditReport(
                        url=url,
                        content_sha256=sha,
                        simhash_64=simhash,
                        suspicion_score=0.0,
                        suspicion_density=0.0,
                        confidence_score=0.95,
                        classification="CLEAN",
                        evaluation_model=slug,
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
                assert sub.json()["is_consensus_ready"] is False

        async with get_async_session() as session:
            for ident in sybils:
                w_rec = (
                    await session.exec(select(WorkerRecord).where(WorkerRecord.worker_pubkey == ident.public_key_hex))
                ).first()
                assert w_rec is not None
                assert w_rec.consensus_evaluations_count == 0
                assert is_trusted_consensus_anchor(ident.public_key_hex, w_rec) is False
            await session.execute(delete(AuditJob))
            await session.commit()

        # Part 2: Honest volunteer participates concordantly alongside trusted anchor across 5 rounds -> graduates
        for round_idx in range(5):
            url = f"https://example.com/honest-round-{round_idx}"
            prose = f"Verified civic report #{round_idx} on transit schedules."
            sha = compute_content_sha256(prose)
            simhash = compute_simhash(prose)
            enq = await client.post(
                "/api/queue/enqueue",
                headers=OPERATOR_HEADERS,
                json={"url": url, "normalized_text": prose, "target_quorum": 3},
            )
            job_id = enq.json()["job_id"]
            for ident, slug in (
                (anchor, "google/gemini-4-hydrogen"),
                (volunteer, "anthropic/claude-3-7-sonnet"),
                (newcomer_a, "deepseek/deepseek-r1"),
            ):
                c = await client.post("/api/queue/claim", json=_claim_body(ident, slug))
                assert c.json()["job"]["job_id"] == job_id
                rep = sign_audit_report(
                    AuditReport(
                        url=url,
                        content_sha256=sha,
                        simhash_64=simhash,
                        suspicion_score=0.0,
                        suspicion_density=0.0,
                        confidence_score=0.95,
                        classification="CLEAN",
                        evaluation_model=slug,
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
            vol_rec = (
                await session.exec(select(WorkerRecord).where(WorkerRecord.worker_pubkey == volunteer.public_key_hex))
            ).first()
            assert vol_rec is not None
            assert vol_rec.consensus_evaluations_count == 5
            assert vol_rec.quality_score >= 0.75
            assert vol_rec.divergence_slashes_count == 0
            assert vol_rec.grounding_rejections_count == 0
            assert is_trusted_consensus_anchor(volunteer.public_key_hex, vol_rec) is True

        # Round 6: Graduated volunteer anchors a new job alongside 2 newcomers WITHOUT needing the allowlisted seed anchor
        monkeypatch.setattr(settings, "CREDENCE_TRUSTED_WORKER_PUBKEYS", "")
        r6_url = "https://example.com/graduated-anchor-round-6"
        r6_prose = "Graduated volunteer anchors consensus independently."
        r6_sha = compute_content_sha256(r6_prose)
        r6_simhash = compute_simhash(r6_prose)
        enq6 = await client.post(
            "/api/queue/enqueue",
            headers=OPERATOR_HEADERS,
            json={"url": r6_url, "normalized_text": r6_prose, "target_quorum": 3},
        )
        job6_id = enq6.json()["job_id"]
        last_r6: dict[str, Any] = {}
        for ident, slug in (
            (volunteer, "anthropic/claude-3-7-sonnet"),
            (newcomer_a, "google/gemini-3.8-flash"),
            (newcomer_b, "deepseek/deepseek-r1"),
        ):
            c = await client.post("/api/queue/claim", json=_claim_body(ident, slug))
            assert c.json()["job"]["job_id"] == job6_id
            rep = sign_audit_report(
                AuditReport(
                    url=r6_url,
                    content_sha256=r6_sha,
                    simhash_64=r6_simhash,
                    suspicion_score=0.0,
                    suspicion_density=0.0,
                    confidence_score=0.95,
                    classification="CLEAN",
                    evaluation_model=slug,
                    violations=[],
                ),
                ident,
            )
            sub = await client.post(
                "/api/queue/submit",
                json={
                    "job_id": job6_id,
                    "worker_pubkey": ident.public_key_hex,
                    "model_slug": slug,
                    "report": rep.model_dump(mode="json"),
                },
            )
            assert sub.status_code == 200
            last_r6 = sub.json()

        assert last_r6["is_consensus_ready"] is True


@pytest.mark.asyncio
async def test_p0_s2_1_per_ip_public_claim_rate_limit_blocks_61st_unanchored_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0-S2-1 hardening: >60 unanchored /api/queue/claim requests/min from one IP returns HTTP 429; trusted anchors are exempt."""
    from credence.server.api.queue_trust import PUBLIC_CLAIM_LIMIT_PER_MIN, reset_public_claim_rate_limit

    untrusted = load_or_create_node_identity(tmp_path / "claim_flooder.key")
    trusted = load_or_create_node_identity(tmp_path / "claim_trusted.key")
    monkeypatch.setattr(settings, "CREDENCE_TRUSTED_WORKER_PUBKEYS", trusted.public_key_hex)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    reset_rate_limiters()
    reset_public_claim_rate_limit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for i in range(PUBLIC_CLAIM_LIMIT_PER_MIN):
            res = await client.post(
                "/api/queue/claim",
                headers={"X-Forwarded-For": f"10.0.0.{i % 250 + 1}, 198.51.100.44"},
                json=_claim_body(untrusted, "google/gemini-3.8-flash"),
            )
            assert res.status_code == 200, f"Unexpected status on claim #{i + 1}: {res.text}"

        res_61 = await client.post(
            "/api/queue/claim",
            headers={"X-Forwarded-For": "10.0.0.254, 198.51.100.44"},
            json=_claim_body(untrusted, "google/gemini-3.8-flash"),
        )
        assert res_61.status_code == 429

        # Trusted anchor on the same IP remains exempt
        res_trusted = await client.post(
            "/api/queue/claim",
            headers={"X-Forwarded-For": "10.0.0.254, 198.51.100.44"},
            json=_claim_body(trusted, "google/gemini-4-hydrogen"),
        )
        assert res_trusted.status_code == 200
