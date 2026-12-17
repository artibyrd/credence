"""Integration & Security Tests for Transport-Agnostic MCP Authorization, Paid-LLM Gating, ADR-0001, and CORS.

Mounts the real `create_server_app()` over `httpx.ASGITransport` and exercises both
Streamable HTTP (`/mcp`) and legacy SSE (`/sse` + `POST /messages/`) end-to-end.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from mcp.server.mcpserver import MCPServer
from sqlmodel import delete, select

from credence.config import COST_PROFILES, CostProfile, settings
from credence.db import get_async_session, init_db
from credence.identity import load_or_create_node_identity, sign_audit_report
from credence.ingestion.hasher import compute_content_sha256, compute_simhash
from credence.models import Audit, AuditJob, DomainReputation, Snapshot, Violation, WorkerRecord, utc_now
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding
from credence.server.api import queue_guards as queue_guards_mod
from credence.server.api.queue_guards import PUBLIC_ENQUEUE_LIMIT_PER_MIN
from credence.server.app import create_server_app
from credence.server.mcp import eval_tools as eval_tools_mod
from credence.server.mcp.admin_tools import _register_admin_tools
from credence.server.mcp.cost_tools import _register_cost_tools_and_resources
from credence.server.mcp.eval_tools import _register_eval_tools
from credence.server.mcp.feed_tools import _register_feed_management_tools, _register_feed_sync_tools
from credence.server.mcp.governance_tools import _register_governance_tools
from credence.server.mcp.mesh_tools import _register_mesh_tools
from credence.server.mcp.server import create_mcp_server

PRIVILEGED_EXCLUDED_HTTP_TOOLS: frozenset[str] = frozenset(
    {
        "credence_add_feed_subscription",
        "credence_admin_backup_db",
        "credence_admin_backup_status",
        "credence_admin_export_attestations",
        "credence_admin_import_attestations",
        "credence_admin_restore_db",
        "credence_admin_trigger_boredom",
        "credence_appeal_domain_quarantine",
        "credence_apply_cost_recommendation",
        "credence_benchmark_standard",
        "credence_discover_feeds",
        "credence_expand_roots",
        "credence_get_seed_nodes",
        "credence_inspect_feed_health",
        "credence_remove_feed_subscription",
        "credence_run_heuristics_benchmark",
        "credence_set_budget",
        "credence_set_feed_sentinel_mode",
        "credence_submit_mesh_attestation",
        "credence_submit_mesh_batch",
        "credence_sync_feeds",
        "credence_trigger_boredom_cycle",
        "credence_trigger_emergency_brake",
        "credence_validate_standard",
    }
)

EXPECTED_PUBLIC_HTTP_TOOLS: frozenset[str] = frozenset(
    {
        "credence_browse_audits",
        "credence_check_url",
        "credence_compare_models",
        "credence_evaluate_text",
        "credence_generate_badge",
        "credence_get_audit",
        "credence_get_bounties",
        "credence_get_consensus",
        "credence_get_domain_rankings",
        "credence_get_epistemic_weather",
        "credence_get_health_status",
        "credence_get_leaderboard",
        "credence_get_mesh_network_health",
        "credence_get_mesh_stats",
        "credence_get_node_merit",
        "credence_get_publisher_analytics",
        "credence_get_quota_status",
        "credence_get_revision_history",
        "credence_get_rfc",
        "credence_get_taxonomy_analytics",
        "credence_list_rfcs",
        "credence_verify_and_anchor",
        "credence_verify_attestation",
    }
)


@pytest.fixture(autouse=True)
async def _clean_mcp_auth_db(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate database rows, disable background disk exports, and enforce fail-closed security defaults."""
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "mcp-integration-operator-key-999")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.setattr("credence.germinate.export_catalog_to_disk", AsyncMock(return_value=None))
    monkeypatch.setattr("credence.germinate.germinate_node", AsyncMock(return_value=None))
    monkeypatch.setattr("credence.storage.backup.create_database_backup_async", AsyncMock(return_value=None))
    monkeypatch.setattr("credence.storage.backup.restore_latest_cloud_backup", AsyncMock(return_value=False))
    monkeypatch.setattr(queue_guards_mod, "_ENQUEUE_RATE_BUCKETS", {})
    await init_db()
    async with get_async_session() as session:
        await session.exec(delete(AuditJob))  # type: ignore[call-overload]
        await session.exec(delete(Violation))  # type: ignore[call-overload]
        await session.exec(delete(Audit))  # type: ignore[call-overload]
        await session.exec(delete(Snapshot))  # type: ignore[call-overload]
        await session.exec(delete(WorkerRecord))  # type: ignore[call-overload]
        await session.exec(delete(DomainReputation))  # type: ignore[call-overload]
        await session.commit()


def _parse_mcp_response(resp_text: str, content_type: str) -> dict[str, Any]:
    """Parse either JSON or SSE-framed JSON-RPC response from Streamable HTTP /mcp."""
    if "application/json" in content_type:
        return dict(json.loads(resp_text))
    for line in resp_text.splitlines():
        if line.startswith("data:"):
            payload = line.removeprefix("data:").strip()
            if payload:
                return dict(json.loads(payload))
    raise AssertionError(f"Unable to parse MCP response: {resp_text!r}")


async def _mcp_http_init(client: AsyncClient) -> dict[str, str]:
    """Initialize a Streamable HTTP /mcp session and return session headers."""
    base_headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    init_resp = await client.post(
        "/mcp",
        headers=base_headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-mcp-http", "version": "1.0"},
            },
        },
    )
    assert init_resp.status_code == 200
    sess_headers = {**base_headers, "mcp-session-id": init_resp.headers["mcp-session-id"]}
    await client.post(
        "/mcp",
        headers=sess_headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
    )
    return sess_headers


async def _mcp_http_rpc(
    client: AsyncClient,
    sess_headers: dict[str, str],
    rpc_id: int,
    method: str,
    params: dict[str, Any],
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers = {**sess_headers, **(extra_headers or {})}
    resp = await client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params},
    )
    assert resp.status_code == 200
    return _parse_mcp_response(resp.text, resp.headers.get("content-type", ""))


@pytest.mark.integration
@pytest.mark.asyncio
async def test_mcp_http_and_sse_expose_only_public_allowlist() -> None:
    """P0-1: Both /mcp and /sse expose strictly the public allowlist and reject every privileged tool."""
    app = create_server_app(enable_sifter=False, enable_boredom=False)

    # 1. Streamable HTTP (/mcp)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            sess = await _mcp_http_init(client)
            listed = await _mcp_http_rpc(client, sess, 2, "tools/list", {})
            http_tool_names = {t["name"] for t in listed["result"]["tools"]}

            assert http_tool_names == EXPECTED_PUBLIC_HTTP_TOOLS
            assert http_tool_names.isdisjoint(PRIVILEGED_EXCLUDED_HTTP_TOOLS)

            # Invoking privileged tools over unauth /mcp must fail (absent/unknown tool error)
            for idx, forbidden in enumerate(sorted(PRIVILEGED_EXCLUDED_HTTP_TOOLS), start=10):
                call_res = await _mcp_http_rpc(
                    client,
                    sess,
                    idx,
                    "tools/call",
                    {"name": forbidden, "arguments": {}},
                )
                is_error = "error" in call_res or bool(call_res.get("result", {}).get("isError"))
                assert is_error, f"Privileged tool {forbidden} unexpectedly succeeded over unauth /mcp: {call_res}"

            # Resource hygiene: credence://node/identity must NOT leak key_path
            id_res = await _mcp_http_rpc(client, sess, 200, "resources/read", {"uri": "credence://node/identity"})
            id_data = json.loads(id_res["result"]["contents"][0]["text"])
            assert "public_key_hex" in id_data
            assert "key_path" not in id_data

            # Resource hygiene: credence://mesh/stats must NOT leak local database_path
            stats_res = await _mcp_http_rpc(client, sess, 201, "resources/read", {"uri": "credence://mesh/stats"})
            stats_data = json.loads(stats_res["result"]["contents"][0]["text"])
            assert "database_path" not in stats_data.get("storage_gravity", {})

            # Resource hygiene: reading credence://domain/{domain}/reputation must NOT insert DB rows
            rep_res = await _mcp_http_rpc(
                client, sess, 202, "resources/read", {"uri": "credence://domain/no-write-probe.example/reputation"}
            )
            rep_data = json.loads(rep_res["result"]["contents"][0]["text"])
            assert rep_data["domain"] == "no-write-probe.example"
            async with get_async_session() as s:
                rows = (
                    await s.exec(select(DomainReputation).where(DomainReputation.domain == "no-write-probe.example"))
                ).all()
                assert rows == []

    # 2. Legacy SSE (/sse + POST /messages/) on the same create_server_app()
    sse_chunks: asyncio.Queue[bytes] = asyncio.Queue()
    sse_disconnect = asyncio.Event()
    sse_scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/sse",
        "raw_path": b"/sse",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), (b"accept", b"text/event-stream")],
        "client": ("198.51.100.30", 51234),
        "server": ("testserver", 80),
    }

    async def _sse_receive() -> dict[str, Any]:
        await sse_disconnect.wait()
        return {"type": "http.disconnect"}

    async def _sse_send(message: MutableMapping[str, Any]) -> None:
        if message.get("type") == "http.response.body":
            body = message.get("body", b"")
            if body:
                await sse_chunks.put(body)

    sse_task = asyncio.create_task(app(sse_scope, _sse_receive, _sse_send))
    buffer = ""
    event_name = ""
    post_endpoint = ""
    sse_rpc: dict[int, dict[str, Any]] = {}

    async def _pump_until(cond) -> None:
        nonlocal buffer, event_name, post_endpoint
        while not cond():
            chunk = await asyncio.wait_for(sse_chunks.get(), timeout=5.0)
            buffer += chunk.decode("utf-8")
            while "\n" in buffer:
                raw_line, buffer = buffer.split("\n", 1)
                line = raw_line.rstrip("\r")
                if line.startswith("event:"):
                    event_name = line.removeprefix("event:").strip()
                elif line.startswith("data:"):
                    data = line.removeprefix("data:").strip()
                    if event_name == "endpoint":
                        post_endpoint = data
                    elif event_name == "message":
                        msg = json.loads(data)
                        if "id" in msg:
                            sse_rpc[int(msg["id"])] = msg

    try:
        await _pump_until(lambda: bool(post_endpoint))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            await client.post(
                post_endpoint,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest-sse", "version": "1.0"},
                    },
                },
            )
            await _pump_until(lambda: 1 in sse_rpc)
            await client.post(
                post_endpoint, json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
            )
            await client.post(post_endpoint, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            await client.post(
                post_endpoint,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "credence_admin_backup_db", "arguments": {}},
                },
            )
            await _pump_until(lambda: 2 in sse_rpc and 3 in sse_rpc)
    finally:
        sse_disconnect.set()
        sse_task.cancel()
        try:
            await sse_task
        except asyncio.CancelledError:
            pass

    sse_tool_names = {t["name"] for t in sse_rpc[2]["result"]["tools"]}
    assert sse_tool_names == EXPECTED_PUBLIC_HTTP_TOOLS
    assert sse_tool_names.isdisjoint(PRIVILEGED_EXCLUDED_HTTP_TOOLS)
    assert "error" in sse_rpc[3] or bool(sse_rpc[3].get("result", {}).get("isError"))


@pytest.mark.integration
@pytest.mark.asyncio
async def test_stdio_retains_full_operator_surface_and_handlers_enforce_require_operator() -> None:
    """P0-1 defense-in-depth: stdio exposes operator tools, and direct HTTP invocation fails closed via require_operator."""
    stdio_server = create_mcp_server(transport_mode="stdio")
    stdio_tools = {t.name for t in await stdio_server.list_tools()}
    assert PRIVILEGED_EXCLUDED_HTTP_TOOLS.issubset(stdio_tools)
    assert EXPECTED_PUBLIC_HTTP_TOOLS.issubset(stdio_tools)

    # Register every privileged module directly with transport_mode="http" and invoke unauthenticated
    probe_server = MCPServer(name="direct-seam-probe")
    _register_admin_tools(probe_server, transport_mode="http")
    _register_cost_tools_and_resources(probe_server, transport_mode="http", include_privileged=True)
    _register_feed_sync_tools(probe_server, transport_mode="http")
    _register_feed_management_tools(probe_server, transport_mode="http")
    _register_mesh_tools(probe_server, transport_mode="http")
    _register_governance_tools(probe_server, transport_mode="http", include_privileged=True)
    _register_eval_tools(probe_server, transport_mode="http", include_privileged=True)

    direct_calls: list[tuple[str, dict[str, Any]]] = [
        ("credence_admin_backup_db", {"upload_cloud": False}),
        ("credence_admin_restore_db", {"source_path": "/tmp/fake.db.gz"}),
        ("credence_admin_export_attestations", {}),
        ("credence_admin_import_attestations", {"source_path": "/tmp/fake.json"}),
        ("credence_admin_trigger_boredom", {"burst": 1}),
        ("credence_admin_backup_status", {}),
        ("credence_set_budget", {"daily_budget_usd": 50.0}),
        ("credence_trigger_emergency_brake", {"reason": "unauth-test"}),
        ("credence_apply_cost_recommendation", {"target_profile": "ultra"}),
        ("credence_sync_feeds", {"dry_run": True}),
        ("credence_add_feed_subscription", {"feed_url": "https://example.com/rss"}),
        ("credence_remove_feed_subscription", {"feed_url": "https://example.com/rss"}),
        ("credence_set_feed_sentinel_mode", {"target": "https://example.com/rss"}),
        ("credence_discover_feeds", {"target_url": "https://example.com"}),
        ("credence_inspect_feed_health", {"feed_url": "https://example.com/rss"}),
        ("credence_expand_roots", {"dry_run": True}),
        ("credence_trigger_boredom_cycle", {"audit_burst": 1}),
        ("credence_appeal_domain_quarantine", {"domain": "example.com"}),
        ("credence_get_seed_nodes", {"seed_url": "https://example.com/peers.json"}),
        ("credence_submit_mesh_attestation", {"report_json": "{}", "node_url": "http://169.254.169.254"}),
        ("credence_submit_mesh_batch", {"batch_json": "[]", "node_url": "http://169.254.169.254"}),
        ("credence_run_heuristics_benchmark", {"corpus_path": "/etc/passwd"}),
        ("credence_validate_standard", {"yaml_content": "catalog_id: test"}),
        ("credence_benchmark_standard", {"yaml_content": "catalog_id: test"}),
    ]

    for tool_name, kwargs in direct_calls:
        tool = probe_server._tool_manager.get_tool(tool_name)
        assert tool is not None, f"Expected {tool_name} registered on probe_server"
        raw = await tool.fn(**kwargs)
        parsed = json.loads(raw)
        assert parsed.get("status") == "unauthorized", f"Direct HTTP call to {tool_name} was NOT blocked: {parsed}"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_mcp_http_check_url_is_strictly_cache_or_enqueue_for_anonymous_callers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-1: Unauth HTTP credence_check_url never calls audit_url or honors ULTRA profile; returns queued."""
    if hasattr(eval_tools_mod, "_MEMPOOL_WAIT_TIMEOUT_SECONDS"):
        monkeypatch.setattr(eval_tools_mod, "_MEMPOOL_WAIT_TIMEOUT_SECONDS", 0.05)

    target_url = "https://example.com/unauth-mempool-article"
    prose = "Local reporters confirmed the budget passed unanimously on Tuesday evening."
    sha = compute_content_sha256(prose)
    fake_operator_report = AuditReport(
        url=target_url,
        content_sha256=sha,
        simhash_64=compute_simhash(prose),
        suspicion_score=5.0,
        suspicion_density=0.0,
        confidence_score=0.9,
        classification="CLEAN",
    )

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    with (
        patch(
            "credence.server.mcp.eval_tools.resolve_authoritative_enqueue_content",
            new_callable=AsyncMock,
            return_value=(prose, sha, None),
        ),
        patch(
            "credence.pipeline.evaluator.audit_url",
            new_callable=AsyncMock,
            return_value=fake_operator_report,
        ) as mock_audit_url,
    ):
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                sess = await _mcp_http_init(client)

                # 1. Anonymous caller with NO active workers and profile="ultra", force=True -> queued, 0 audit_url calls
                res_no_workers = await _mcp_http_rpc(
                    client,
                    sess,
                    10,
                    "tools/call",
                    {
                        "name": "credence_check_url",
                        "arguments": {"url": target_url, "force": True, "profile": "ultra"},
                    },
                )
                body_no_workers = json.loads(res_no_workers["result"]["content"][0]["text"])
                assert body_no_workers["status"] == "queued"
                assert body_no_workers.get("job_id")
                assert mock_audit_url.await_count == 0

                # 2. Anonymous caller WITH an active worker present -> adaptive wait times out -> queued, 0 audit_url calls
                async with get_async_session() as s:
                    s.add(
                        WorkerRecord(
                            worker_pubkey="a" * 64,
                            worker_alias="offline-simulated-worker",
                            last_seen=utc_now(),
                        )
                    )
                    await s.commit()

                res_timeout = await _mcp_http_rpc(
                    client,
                    sess,
                    11,
                    "tools/call",
                    {
                        "name": "credence_check_url",
                        "arguments": {"url": "https://example.com/unauth-timeout-article", "profile": "ultra"},
                    },
                )
                body_timeout = json.loads(res_timeout["result"]["content"][0]["text"])
                assert body_timeout["status"] == "queued"
                assert body_timeout.get("job_id")
                assert mock_audit_url.await_count == 0

                # 3. Authenticated operator CAN invoke audit_url with requested profile
                res_op = await _mcp_http_rpc(
                    client,
                    sess,
                    12,
                    "tools/call",
                    {
                        "name": "credence_check_url",
                        "arguments": {"url": target_url, "force": True, "profile": "balanced"},
                    },
                    extra_headers={"Authorization": "Bearer mcp-integration-operator-key-999"},
                )
                body_op = json.loads(res_op["result"]["content"][0]["text"])
                assert body_op["classification"] == "CLEAN"
                assert mock_audit_url.await_count == 1
                assert mock_audit_url.await_args is not None
                assert mock_audit_url.await_args.kwargs["profile_override"] == COST_PROFILES[CostProfile.BALANCED]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_mcp_http_evaluate_text_unsigned_offline_for_anonymous_and_signed_for_operator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-1 & ADR-0001: Unauth HTTP credence_evaluate_text runs offline heuristics unsigned (zero LLM, zero DB write)."""
    fake_provider = MagicMock()
    fake_provider.model_name = "gemini-4-neon"
    fake_provider.has_credentials.return_value = True
    fake_provider.generate = AsyncMock(side_effect=AssertionError("Anonymous HTTP must NEVER call LLM provider"))

    raw_text = (
        "Either you are 100% on our side, or you are an enemy of the people! "
        "Those ignorant cowards hate working families."
    )

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    with patch("credence.pipeline.evaluator.get_llm_provider", return_value=fake_provider):
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                sess = await _mcp_http_init(client)

                # 1. Anonymous HTTP call requesting profile="ultra" -> unsigned offline heuristics, zero LLM, zero DB writes
                res_anon = await _mcp_http_rpc(
                    client,
                    sess,
                    20,
                    "tools/call",
                    {
                        "name": "credence_evaluate_text",
                        "arguments": {"text": raw_text, "title": "Anon Snippet", "profile": "ultra"},
                    },
                )
                anon_data = json.loads(res_anon["result"]["content"][0]["text"])
                assert anon_data["suspicion_score"] > 0.0
                assert anon_data["node_signature"] is None
                assert anon_data["node_pubkey"] is None
                assert anon_data["quota_preserved"] is True
                assert anon_data["evaluation_method"].startswith("offline_structural_heuristic")
                assert fake_provider.generate.await_count == 0

                async with get_async_session() as s:
                    assert (await s.exec(select(Audit))).all() == []
                    assert (await s.exec(select(Snapshot))).all() == []

                # 2. Authenticated operator HTTP call -> signed with coordinator node key & persisted
                res_op = await _mcp_http_rpc(
                    client,
                    sess,
                    21,
                    "tools/call",
                    {
                        "name": "credence_evaluate_text",
                        "arguments": {"text": raw_text, "title": "Operator Snippet", "profile": "offline"},
                    },
                    extra_headers={"Authorization": "Bearer mcp-integration-operator-key-999"},
                )
                op_data = json.loads(res_op["result"]["content"][0]["text"])
                assert op_data["node_signature"] is not None
                assert op_data["node_pubkey"] is not None
                async with get_async_session() as s:
                    assert len((await s.exec(select(Audit))).all()) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_mcp_http_verify_and_anchor_enforces_adr_0001_trust_boundary(tmp_path: Path) -> None:
    """ADR-0001: Remote unauth MCP requires caller worker signature over server Snapshot; operator can sign locally."""
    url = "https://example.com/adr0001-verified-article"
    source = "The spokesperson claimed the municipal water supply was replaced with liquid gold."
    sha = compute_content_sha256(source)
    simhash = compute_simhash(source)
    violations_in = [
        {
            "rule_id": "SPJ-1.1",
            "rule_uri": "general:SPJ-1.1@v1.0.0",
            "domain": "GENERAL",
            "cluster_id": "GENERAL",
            "quote_or_element": "replaced with liquid gold",
            "severity": 4,
            "confidence": 0.95,
            "reasoning": "Extraordinary claim without verification.",
        }
    ]

    async with get_async_session() as s:
        s.add(
            Snapshot(
                url=url,
                content_sha256=sha,
                simhash_64=simhash,
                clean_text_length=len(source),
                word_count=len(source.split()),
            )
        )
        await s.commit()

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            sess = await _mcp_http_init(client)

            # 1. Anonymous unsigned call -> rejected (no coordinator signing oracle)
            res_unsigned = await _mcp_http_rpc(
                client,
                sess,
                30,
                "tools/call",
                {
                    "name": "credence_verify_and_anchor",
                    "arguments": {
                        "url": url,
                        "normalized_text": source,
                        "suspicion_score": 27.1,
                        "classification": "LOW_SUSPICION",
                        "violations": violations_in,
                    },
                },
            )
            unsigned_body = json.loads(res_unsigned["result"]["content"][0]["text"])
            assert unsigned_body["status"] == "rejected"
            assert "coordinator sovereign key signing is disabled" in unsigned_body["error"]

            # 2. Anonymous call with caller Ed25519 signature -> anchored under caller's pubkey
            caller_ident = load_or_create_node_identity(tmp_path / "caller_worker.key")
            density = round((1 / len(source.split())) * 1000, 2)
            signed_rep = sign_audit_report(
                AuditReport(
                    url=url,
                    content_sha256=sha,
                    simhash_64=simhash,
                    suspicion_score=27.1,
                    suspicion_density=density,
                    confidence_score=0.95,
                    classification="LOW_SUSPICION",
                    is_satire=False,
                    content_type="NEWS_ARTICLE",
                    violations=[SpecialistViolationFinding.model_validate(violations_in[0])],
                    evaluation_method="fastmcp_in_chat_verified",
                    evaluation_model="anthropic/claude-3-7-sonnet",
                ),
                caller_ident,
            )
            res_caller = await _mcp_http_rpc(
                client,
                sess,
                31,
                "tools/call",
                {
                    "name": "credence_verify_and_anchor",
                    "arguments": {
                        "url": url,
                        "normalized_text": source,
                        "suspicion_score": 27.1,
                        "classification": "LOW_SUSPICION",
                        "violations": violations_in,
                        "model_name": "anthropic/claude-3-7-sonnet",
                        "worker_pubkey": signed_rep.node_pubkey,
                        "worker_signature": signed_rep.node_signature,
                        "audited_at": signed_rep.audited_at.isoformat(),
                    },
                },
            )
            caller_body = json.loads(res_caller["result"]["content"][0]["text"])
            assert caller_body["status"] == "anchored"
            assert caller_body["node_pubkey"] == caller_ident.public_key_hex

            # 3. Authenticated operator call without worker_pubkey -> signed with coordinator sovereign key
            coord_ident = load_or_create_node_identity()
            res_op = await _mcp_http_rpc(
                client,
                sess,
                32,
                "tools/call",
                {
                    "name": "credence_verify_and_anchor",
                    "arguments": {
                        "url": url,
                        "normalized_text": source,
                        "suspicion_score": 27.1,
                        "classification": "LOW_SUSPICION",
                        "violations": violations_in,
                    },
                },
                extra_headers={"Authorization": "Bearer mcp-integration-operator-key-999"},
            )
            op_body = json.loads(res_op["result"]["content"][0]["text"])
            assert op_body["status"] == "anchored"
            assert op_body["node_pubkey"] == coord_ident.public_key_hex


@pytest.mark.integration
@pytest.mark.asyncio
async def test_cors_never_combines_wildcard_origins_with_allow_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Slice 2 CORS hardening: never echo arbitrary Origin with Access-Control-Allow-Credentials: true."""
    # 1. Default (no CREDENCE_CORS_ALLOW_ORIGINS): wildcard public reads with allow_credentials=False
    monkeypatch.delenv("CREDENCE_CORS_ALLOW_ORIGINS", raising=False)
    app_default = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app_default), base_url="http://testserver") as client:
        resp_get = await client.get("/api/health", headers={"Origin": "https://evil.example"})
        assert resp_get.status_code == 200
        assert resp_get.headers.get("access-control-allow-origin") == "*"
        assert resp_get.headers.get("access-control-allow-credentials") != "true"

        resp_opt = await client.options(
            "/api/reports",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert resp_opt.headers.get("access-control-allow-credentials") != "true"
        assert resp_opt.headers.get("access-control-allow-origin") != "https://evil.example"

    # 2. Explicit non-wildcard CREDENCE_CORS_ALLOW_ORIGINS enables credentials ONLY for listed origins
    monkeypatch.setenv("CREDENCE_CORS_ALLOW_ORIGINS", "https://trusted-ops.example, https://app.example")
    app_explicit = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app_explicit), base_url="http://testserver") as client:
        resp_trusted = await client.get("/api/health", headers={"Origin": "https://trusted-ops.example"})
        assert resp_trusted.headers.get("access-control-allow-origin") == "https://trusted-ops.example"
        assert resp_trusted.headers.get("access-control-allow-credentials") == "true"

        resp_untrusted = await client.get("/api/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in resp_untrusted.headers

    # 3. Wildcard mixed into CREDENCE_CORS_ALLOW_ORIGINS still forces allow_credentials=False
    monkeypatch.setenv("CREDENCE_CORS_ALLOW_ORIGINS", "*,https://trusted-ops.example")
    app_mixed = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app_mixed), base_url="http://testserver") as client:
        resp_mixed = await client.get("/api/health", headers={"Origin": "https://evil.example"})
        assert resp_mixed.headers.get("access-control-allow-origin") == "*"
        assert resp_mixed.headers.get("access-control-allow-credentials") != "true"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_mcp_http_check_url_enforces_public_enqueue_rate_limit_and_fail_closed_ctx() -> None:
    """B4: Anonymous MCP HTTP check_url enforces shared public enqueue rate limit (30/min/IP) and fails closed without request."""
    prose = "Verified civic reporting about municipal infrastructure upgrades."
    sha = compute_content_sha256(prose)
    fake_op_report = AuditReport(
        url="https://example.com/operator-bypass",
        content_sha256=sha,
        simhash_64=compute_simhash(prose),
        suspicion_score=3.0,
        suspicion_density=0.0,
        confidence_score=0.95,
        classification="CLEAN",
    )

    with (
        patch(
            "credence.server.mcp.eval_tools.resolve_authoritative_enqueue_content",
            new_callable=AsyncMock,
            return_value=(prose, sha, None),
        ) as mock_resolve,
        patch(
            "credence.pipeline.evaluator.audit_url",
            new_callable=AsyncMock,
            return_value=fake_op_report,
        ) as mock_audit_url,
    ):
        # 1. Direct non-stdio invocation with no HTTP request attached (ctx=None) must fail closed without fetching/enqueuing
        probe_server = MCPServer(name="check-url-no-ctx")
        _register_eval_tools(probe_server, transport_mode="http", include_privileged=False)
        check_tool = probe_server._tool_manager.get_tool("credence_check_url")
        assert check_tool is not None
        no_ctx_res = json.loads(await check_tool.fn(url="https://example.com/no-ctx-probe"))
        assert no_ctx_res["status"] == "rejected"
        assert mock_resolve.await_count == 0

        # 2. Over real /mcp ASGI: 30 distinct anonymous calls succeed (queued), 31st returns rate_limited without fetching
        app = create_server_app(enable_sifter=False, enable_boredom=False)
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                sess = await _mcp_http_init(client)

                for i in range(PUBLIC_ENQUEUE_LIMIT_PER_MIN):
                    res = await _mcp_http_rpc(
                        client,
                        sess,
                        100 + i,
                        "tools/call",
                        {
                            "name": "credence_check_url",
                            "arguments": {"url": f"https://example.com/rate-limit-item-{i}"},
                        },
                    )
                    body = json.loads(res["result"]["content"][0]["text"])
                    assert body["status"] == "queued", f"Expected queued on call #{i + 1}, got {body}"

                assert mock_resolve.await_count == PUBLIC_ENQUEUE_LIMIT_PER_MIN

                # 31st distinct anonymous call must be rate-limited BEFORE resolve/fetch or DB insert
                res_31 = await _mcp_http_rpc(
                    client,
                    sess,
                    200,
                    "tools/call",
                    {
                        "name": "credence_check_url",
                        "arguments": {"url": "https://example.com/rate-limit-item-overflow"},
                    },
                )
                body_31 = json.loads(res_31["result"]["content"][0]["text"])
                assert body_31["status"] == "rate_limited"
                assert mock_resolve.await_count == PUBLIC_ENQUEUE_LIMIT_PER_MIN

                async with get_async_session() as s:
                    jobs = (await s.exec(select(AuditJob))).all()
                    assert len(jobs) == PUBLIC_ENQUEUE_LIMIT_PER_MIN

                # Existing pending URL deduplicates without consuming another fetch/insert even while rate-limited
                res_dup = await _mcp_http_rpc(
                    client,
                    sess,
                    201,
                    "tools/call",
                    {
                        "name": "credence_check_url",
                        "arguments": {"url": "https://example.com/rate-limit-item-0"},
                    },
                )
                assert json.loads(res_dup["result"]["content"][0]["text"])["status"] == "queued"
                assert mock_resolve.await_count == PUBLIC_ENQUEUE_LIMIT_PER_MIN

                # Authenticated operator on the same IP/session is NOT blocked by public enqueue rate limit
                res_op = await _mcp_http_rpc(
                    client,
                    sess,
                    202,
                    "tools/call",
                    {
                        "name": "credence_check_url",
                        "arguments": {"url": "https://example.com/operator-bypass"},
                    },
                    extra_headers={"Authorization": "Bearer mcp-integration-operator-key-999"},
                )
                assert json.loads(res_op["result"]["content"][0]["text"])["classification"] == "CLEAN"
                assert mock_audit_url.await_count == 1
