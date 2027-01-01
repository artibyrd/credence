"""Red Team Suite: Epistemic, Auth & Cryptographic Attacks against Mesh Ingestion Gate.

Tests public ASGI seams (POST /api/mesh/submit, /api/mesh/submit-attestation, /api/mesh/submit-batch)
plus CLI/MCP operator credential forwarding and public_audit_clause() defense-in-depth.
"""

from __future__ import annotations

import json
import socket
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from mcp.server.mcpserver import MCPServer
from sqlmodel import select
from starlette.requests import Request

from credence.config import settings
from credence.db import get_async_session, init_db
from credence.identity import load_or_create_node_identity, sign_audit_report
from credence.ingestion import security as ingestion_security
from credence.models import (
    MESH_UNVERIFIED_CONTRIBUTOR_METHOD,
    NON_AUTHORITATIVE_AUDIT_METHODS,
    REMOTE_WORKER_ANCHOR_METHOD,
    Audit,
    Snapshot,
    public_audit_clause,
)
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding
from credence.server.app import create_server_app
from credence.server.mcp.mesh_tools import _register_mesh_tools

OPERATOR_SECRET = "mesh-redteam-operator-key-2026"
AUTH_HEADERS = {"Authorization": f"Bearer {OPERATOR_SECRET}"}


@pytest.fixture
async def configured_mesh_operator(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[str, None]:
    """Configure fail-closed production operator auth and isolated SQLite DB for mesh submission tests."""
    from credence.db import close_db

    db_path = tmp_path / "mesh_redteam.db"
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", OPERATOR_SECRET)
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.setattr(settings, "DB_PATH", db_path)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    await close_db()
    await init_db()
    yield OPERATOR_SECRET
    await close_db()


def _make_valid_signed_report(
    url: str = "https://legit-news.org/article-1",
    *,
    audited_at: datetime | None = None,
    suspicion_score: float = 0.0,
    classification: str = "CLEAN",
    violations: list[SpecialistViolationFinding] | None = None,
    evaluation_method: str = "llm_multi_agent_gemini-4-hydrogen",
) -> AuditReport:
    identity = load_or_create_node_identity()
    report = AuditReport(
        url=url,
        content_sha256="sha256:1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff",
        simhash_64="0x1234567890abcdef",
        audited_at=audited_at or datetime.now(timezone.utc),
        suspicion_score=suspicion_score,
        suspicion_density=1.2 if violations else 0.0,
        confidence_score=0.95,
        classification=classification,
        violations=violations or [],
        taxonomies_used={"spj_ethics": "hash_spj"},
        evaluation_method=evaluation_method,
    )
    return sign_audit_report(report, identity)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_redteam_vector0_anonymous_mesh_submit_endpoints_rejected_401(
    configured_mesh_operator: str,
) -> None:
    """P0-NEW-1: Anonymous POST to /api/mesh/submit* fails closed with 401 pointing to mempool."""
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    report_dict = _make_valid_signed_report().model_dump(mode="json")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        for path, payload in (
            ("/api/mesh/submit", report_dict),
            ("/api/mesh/submit-attestation", report_dict),
            ("/api/mesh/submit-batch", {"attestations": [report_dict]}),
        ):
            resp = await client.post(path, json=payload)
            assert resp.status_code == 401, f"{path} must reject anonymous caller with 401"
            err_msg = resp.json().get("error", "")
            assert "/api/queue/claim" in err_msg
            assert "/api/queue/submit" in err_msg


@pytest.mark.unit
@pytest.mark.asyncio
async def test_redteam_vectors_1_2_3_crypto_and_ssrf_still_enforced_for_operators(
    configured_mesh_operator: str,
) -> None:
    """Vectors 1-3 & 5: Even authenticated operators cannot bypass Ed25519 signature or SSRF checks."""
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # Vector 1: Unsigned payload
        unsigned = _make_valid_signed_report().model_dump(mode="json")
        unsigned["node_signature"] = None
        resp_u = await client.post("/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=unsigned)
        assert resp_u.status_code == 422
        assert "Cryptographic violation" in resp_u.json()["error"]

        # Vector 2: Tampered payload after signing
        tampered = _make_valid_signed_report().model_dump(mode="json")
        tampered["suspicion_score"] = 10.0
        resp_t = await client.post("/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=tampered)
        assert resp_t.status_code == 422
        assert "signature mismatch" in resp_t.json()["error"]

        # Vector 3: Forged pubkey
        forged = _make_valid_signed_report().model_dump(mode="json")
        forged["node_pubkey"] = "00" * 32
        resp_f = await client.post("/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=forged)
        assert resp_f.status_code == 422
        assert "signature mismatch" in resp_f.json()["error"]

        # Vector 5: SSRF metadata probe
        ssrf_report = _make_valid_signed_report(url="http://169.254.169.254/computeMetadata/v1/")
        resp_s = await client.post(
            "/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=ssrf_report.model_dump(mode="json")
        )
        assert resp_s.status_code == 422
        assert "SSRF violation" in resp_s.json()["error"]


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_quote,bad_reasoning",
    [
        ("<script>alert('xss')</script>", "Script injection"),
        ("<img src=x onerror=alert(1)>", "Event handler XSS"),
        ("Normal quote", "javascript:alert(1)"),
        ("   ", "Empty quote violates G=1.00"),
    ],
)
async def test_redteam_vector4_violation_xss_and_empty_quotes_rejected(
    configured_mesh_operator: str,
    bad_quote: str,
    bad_reasoning: str,
) -> None:
    """Vector 4: validate_violation_safety rejects script tags, event handlers, javascript: URIs, and empty quotes."""
    violation = SpecialistViolationFinding(
        rule_id="SPJ-1.1",
        rule_uri="journalistic-ethics:spj/SPJ-1.1@v1.0.0",
        domain="JOURNALISTIC_ETHICS",
        cluster_id="SEEK_TRUTH_AND_REPORT",
        severity=3,
        confidence=0.9,
        quote_or_element=bad_quote,
        reasoning=bad_reasoning,
        is_grounded=True,
    )
    signed = _make_valid_signed_report(
        url="https://example.com/xss-article",
        suspicion_score=23.7,
        classification="LOW_SUSPICION",
        violations=[violation],
    )
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        resp = await client.post(
            "/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=signed.model_dump(mode="json")
        )
        assert resp.status_code == 422
        assert "violation" in resp.json()["error"].lower()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_redteam_vector6_score_consistency_and_timestamp_skew_and_method_allowlist(
    configured_mesh_operator: str,
) -> None:
    """P0-NEW-1: Reject inconsistent score/band, >5m future or >365d past audited_at, and non-canonical methods."""
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    now = datetime.now(timezone.utc)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # Score inconsistency: 85.0 DECEPTIVE with zero violations
        bad_score = _make_valid_signed_report(
            url="https://example.org/inconsistent-score",
            suspicion_score=85.0,
            classification="DECEPTIVE",
            violations=[],
        )
        r_score = await client.post(
            "/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=bad_score.model_dump(mode="json")
        )
        assert r_score.status_code == 422

        # Classification mismatch: score 0.0 labelled DECEPTIVE
        bad_cls = _make_valid_signed_report(
            url="https://example.org/inconsistent-cls",
            suspicion_score=0.0,
            classification="DECEPTIVE",
            violations=[],
        )
        r_cls = await client.post(
            "/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=bad_cls.model_dump(mode="json")
        )
        assert r_cls.status_code == 422

        # Future skew (>5 min)
        future_rep = _make_valid_signed_report(
            url="https://example.org/future-skew",
            audited_at=now + timedelta(minutes=10),
        )
        r_future = await client.post(
            "/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=future_rep.model_dump(mode="json")
        )
        assert r_future.status_code == 422

        # Past skew (>365 days)
        stale_rep = _make_valid_signed_report(
            url="https://example.org/past-skew",
            audited_at=now - timedelta(days=366),
        )
        r_past = await client.post(
            "/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=stale_rep.model_dump(mode="json")
        )
        assert r_past.status_code == 422

        # Non-authoritative & arbitrary evaluation_method values rejected
        for bad_method in (
            MESH_UNVERIFIED_CONTRIBUTOR_METHOD,
            REMOTE_WORKER_ANCHOR_METHOD,
            "arbitrary_spoofed_method",
            "llm_multi_agent_../../etc/passwd",
        ):
            bad_m_rep = _make_valid_signed_report(
                url=f"https://example.org/bad-method-{abs(hash(bad_method))}",
                evaluation_method=bad_method,
            )
            r_method = await client.post(
                "/api/mesh/submit-attestation", headers=AUTH_HEADERS, json=bad_m_rep.model_dump(mode="json")
            )
            assert r_method.status_code == 422, f"Expected 422 for evaluation_method={bad_method!r}"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_redteam_vector7_batch_cap_50_and_authenticated_batch_adoption(
    configured_mesh_operator: str,
) -> None:
    """P0-NEW-1: Batch endpoint caps payloads at MAX_MESH_BATCH_SIZE=50 and adopts valid operator batches."""
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    sample = _make_valid_signed_report(url="https://civic-tribune.org/batch-item-1").model_dump(mode="json")
    sample2 = _make_valid_signed_report(url="https://civic-tribune.org/batch-item-2").model_dump(mode="json")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # 51 items rejected with 400 (or 413)
        oversized = await client.post(
            "/api/mesh/submit-batch",
            headers=AUTH_HEADERS,
            json={"attestations": [sample] * 51},
        )
        assert oversized.status_code in (400, 413)
        assert "50" in oversized.json()["error"]

        # Valid 2-item batch succeeds with 200
        ok = await client.post(
            "/api/mesh/submit-batch",
            headers=AUTH_HEADERS,
            json={"attestations": [sample, sample2]},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["total"] == 2
        assert body["accepted"] == 2
        assert body["rejected"] == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_legitimate_operator_mesh_submission_accepted(
    configured_mesh_operator: str,
) -> None:
    """Valid signed attestation from authenticated operator is accepted with HTTP 200."""
    report = _make_valid_signed_report(url="https://civic-tribune.org/budget-hearing-2026")
    app = create_server_app(enable_sifter=False, enable_boredom=False)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        resp = await client.post(
            "/api/mesh/submit-attestation",
            headers=AUTH_HEADERS,
            json=report.model_dump(mode="json"),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "adopted"
        assert data["url"] == "https://civic-tribune.org/budget-hearing-2026"
        assert data["node_pubkey"] == report.node_pubkey


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cli_and_mcp_mesh_submit_forward_admin_bearer_and_drop_tenant_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI & MCP mesh submitters forward Authorization: Bearer key; CLI rejects empty feed without hardcoded tenant."""
    from credence.cli.commands.mesh import run_mesh_audit_feed_command, run_mesh_submit_command

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", OPERATOR_SECRET)
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)

    # 1. CLI audit-feed must NOT default empty target to hardcoded tenant feed (and never invoke network fetch)
    import credence.feeds.parser as feed_parser_mod

    async def _forbid_fetch(_url: str) -> Any:
        raise AssertionError("fetch_and_parse_feed must not be called for empty target")

    monkeypatch.setattr(feed_parser_mod, "fetch_and_parse_feed", _forbid_fetch)
    exit_empty = await run_mesh_audit_feed_command(feed_or_domain="", limit=1)
    assert exit_empty == 1

    # 2. CLI submit sends Authorization: Bearer <CREDENCE_ADMIN_API_KEY>
    report_file = tmp_path / "report.json"
    report_file.write_text(json.dumps(_make_valid_signed_report().model_dump(mode="json")), encoding="utf-8")

    cli_captured: list[httpx.Request] = []

    def _cli_handler(req: httpx.Request) -> httpx.Response:
        cli_captured.append(req)
        return httpx.Response(200, json={"status": "adopted"})

    real_async_client = httpx.AsyncClient
    with monkeypatch.context() as mp:
        mp.setattr(
            httpx,
            "AsyncClient",
            lambda *a, **kw: real_async_client(*a, transport=httpx.MockTransport(_cli_handler), **kw),
        )
        rc = await run_mesh_submit_command(str(report_file), node="https://peer.example")

    assert rc == 0
    assert len(cli_captured) == 1
    assert cli_captured[0].headers.get("authorization") == f"Bearer {OPERATOR_SECRET}"

    # 3. MCP credence_submit_mesh_attestation forwards Authorization: Bearer <CREDENCE_ADMIN_API_KEY>
    mcp_captured: list[httpx.Request] = []

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))],
    )
    real_safe_factory = ingestion_security.create_safe_async_client

    def _safe_mock_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        def _handler(req: httpx.Request) -> httpx.Response:
            mcp_captured.append(req)
            return httpx.Response(200, json={"status": "adopted"}, headers={"Content-Type": "application/json"})

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_safe_factory(*args, **kwargs)

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _safe_mock_factory)

    server = MCPServer("test-mesh-auth-fwd")
    _register_mesh_tools(server, transport_mode="http")
    submit_fn = server._tool_manager._tools["credence_submit_mesh_attestation"].fn

    http_req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "headers": [(b"authorization", f"Bearer {OPERATOR_SECRET}".encode("latin-1"))],
            "client": ("203.0.113.10", 50000),
        }
    )

    class _FakeCtx:
        class _ReqCtx:
            request = http_req

        _request_context = _ReqCtx()

    raw_out = await submit_fn(
        report_json=json.dumps({"ok": True}),
        node_url="https://peer.example",
        ctx=_FakeCtx(),
    )
    parsed_out = json.loads(raw_out)
    assert parsed_out["status_code"] == 200
    assert len(mcp_captured) == 1
    assert mcp_captured[0].headers.get("authorization") == f"Bearer {OPERATOR_SECRET}"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_public_audit_clause_excludes_mesh_unverified_contributor(
    configured_mesh_operator: str,
) -> None:
    """Defense-in-depth: MESH_UNVERIFIED_CONTRIBUTOR_METHOD is excluded by public_audit_clause()."""
    assert MESH_UNVERIFIED_CONTRIBUTOR_METHOD in NON_AUTHORITATIVE_AUDIT_METHODS
    await init_db()
    async with get_async_session() as session:
        snap = Snapshot(
            url="https://example.org/unverified-mesh-row",
            content_sha256="sha256:" + "d" * 64,
            simhash_64="0xdddd",
        )
        session.add(snap)
        await session.commit()
        await session.refresh(snap)
        assert snap.id is not None

        unverified = Audit(
            snapshot_id=snap.id,
            content_sha256=snap.content_sha256,
            suspicion_score=99.0,
            classification="DECEPTIVE",
            evaluation_method=MESH_UNVERIFIED_CONTRIBUTOR_METHOD,
        )
        authoritative = Audit(
            snapshot_id=snap.id,
            content_sha256=snap.content_sha256,
            suspicion_score=5.0,
            classification="CLEAN",
            evaluation_method="llm_multi_agent_gemini-4-hydrogen",
        )
        session.add(unverified)
        session.add(authoritative)
        await session.commit()

        public_rows = (await session.exec(select(Audit).where(public_audit_clause()))).all()
        methods = [r.evaluation_method for r in public_rows]
        assert MESH_UNVERIFIED_CONTRIBUTOR_METHOD not in methods
        assert "llm_multi_agent_gemini-4-hydrogen" in methods
