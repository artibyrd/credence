"""Shift-Left Governance Gates for Production Telemetry & Invariant Reality.

Enforces:
- inv-production-telemetry-boundary: Zero mock data, synthetic generators, hardcoded telemetry literals, or fake fallbacks.
- inv-canonical-json-ed25519: True WebCrypto and RFC 8785 Ed25519 verification.
- inv-verbatim-grounding: Zero hallucinated quotes or synthetic score algorithms.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import List

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from credence import __version__
from credence.config import settings
from credence.identity import (
    NETWORK_ROOT_PUBLIC_KEY_HEX,
    load_or_create_node_identity,
)
from credence.mesh.seed import SeedNodeEntry, generate_seed_file
from credence.mesh.stats import _compute_mesh_dynamics
from credence.mesh.topology import (
    compute_epistemic_consensus_metrics,
    compute_network_mesh_health,
    compute_seed_federation_status,
)
from credence.models import (
    REMOTE_WORKER_ANCHOR_METHOD,
    Audit,
    PeerMetric,
    Snapshot,
    Violation,
    utc_now,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_TELEMETRY_DIRS = (
    REPO_ROOT / "credence" / "server",
    REPO_ROOT / "credence" / "mesh",
)

GUARDED_TELEMETRY_KEYS: frozenset[str] = frozenset(
    {
        "avg_grounding_quotient",
        "avg_uptime_pct",
        "efficiency_pct",
        "galileo_convergence_pct",
        "grounding_quotient",
        "grounding_rate",
        "memory_mb",
        "score_delta_stdev",
        "signature_verified",
        "tokens_saved",
        "tokens_saved_estimate",
        "uptime_pct",
        "usd_avoided",
        "usd_saved_estimate",
        "work_sharing_efficiency_pct",
    }
)

_TOKEN_COUNT_KEYS: frozenset[str] = frozenset({"tokens_saved", "tokens_saved_estimate"})


def _extract_forbidden_telemetry_literals(key: str, node: ast.AST) -> list[str]:
    """Return descriptions of fabricated non-zero numeric or True boolean literals for a telemetry key."""
    if isinstance(node, ast.Constant):
        val = node.value
        if val is None:
            return []
        if isinstance(val, bool):
            if val is True:
                return ["True"]
            return []
        if isinstance(val, (int, float)):
            if val != 0:
                return [repr(val)]
            return []
        return []

    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        if isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)):
            if not isinstance(node.operand.value, bool) and node.operand.value != 0:
                sign = "-" if isinstance(node.op, ast.USub) else "+"
                return [f"{sign}{node.operand.value!r}"]
        return []

    if isinstance(node, ast.IfExp):
        return _extract_forbidden_telemetry_literals(key, node.body) + _extract_forbidden_telemetry_literals(
            key, node.orelse
        )

    if isinstance(node, ast.BoolOp):
        hits: list[str] = []
        for val_node in node.values:
            hits.extend(_extract_forbidden_telemetry_literals(key, val_node))
        return hits

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult) and key in _TOKEN_COUNT_KEYS:
        for side in (node.left, node.right):
            if (
                isinstance(side, ast.Constant)
                and isinstance(side.value, (int, float))
                and not isinstance(side.value, bool)
                and side.value > 1
            ):
                return [f"* {side.value!r}"]

    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and len(node.args) >= 2
    ):
        return _extract_forbidden_telemetry_literals(key, node.args[1])

    return []


def _extract_target_telemetry_key(target: ast.AST) -> str | None:
    """Return guarded telemetry key name if an assignment target binds a Name, Attribute, or Subscript."""
    if isinstance(target, ast.Name) and target.id in GUARDED_TELEMETRY_KEYS:
        return target.id
    if isinstance(target, ast.Attribute) and target.attr in GUARDED_TELEMETRY_KEYS:
        return target.attr
    if (
        isinstance(target, ast.Subscript)
        and isinstance(target.slice, ast.Constant)
        and isinstance(target.slice.value, str)
        and target.slice.value in GUARDED_TELEMETRY_KEYS
    ):
        return target.slice.value
    return None


def _find_hardcoded_telemetry_literals(source: str, filename: str) -> list[str]:
    """Scan Python source AST for hardcoded numeric/boolean telemetry literals assigned to guarded keys."""
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key_node, val_node in zip(node.keys, node.values, strict=True):
                if (
                    isinstance(key_node, ast.Constant)
                    and isinstance(key_node.value, str)
                    and key_node.value in GUARDED_TELEMETRY_KEYS
                    and val_node is not None
                ):
                    hits = _extract_forbidden_telemetry_literals(key_node.value, val_node)
                    for hit in hits:
                        violations.append(
                            f"{filename}:L{val_node.lineno} key '{key_node.value}' hardcoded literal {hit}"
                        )

        elif isinstance(node, ast.Assign):
            for target in node.targets:
                key_name = _extract_target_telemetry_key(target)
                if key_name is not None:
                    hits = _extract_forbidden_telemetry_literals(key_name, node.value)
                    for hit in hits:
                        violations.append(f"{filename}:L{node.lineno} target '{key_name}' hardcoded literal {hit}")

        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            key_name = _extract_target_telemetry_key(node.target)
            if key_name is not None:
                hits = _extract_forbidden_telemetry_literals(key_name, node.value)
                for hit in hits:
                    violations.append(f"{filename}:L{node.lineno} ann-target '{key_name}' hardcoded literal {hit}")

        elif isinstance(node, ast.Call):
            fn_name = ""
            if isinstance(node.func, ast.Name):
                fn_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                fn_name = node.func.attr
            if fn_name == "Field":
                continue
            for kw in node.keywords:
                if kw.arg in GUARDED_TELEMETRY_KEYS:
                    hits = _extract_forbidden_telemetry_literals(kw.arg, kw.value)
                    for hit in hits:
                        violations.append(f"{filename}:L{kw.lineno} kwarg '{kw.arg}' hardcoded literal {hit}")

    return violations


@pytest.fixture
def web_dir() -> Path:
    """Return path to web presentation directory."""
    return REPO_ROOT / "web"


def _page_js_files(web_dir: Path, prefix: str = "") -> List[Path]:
    pages_dir = web_dir / "assets" / "pages"
    if not pages_dir.is_dir():
        return []
    pattern = f"{prefix}*.js" if prefix else "*.js"
    return sorted(pages_dir.glob(pattern))


@pytest.mark.governance
@pytest.mark.unit
def test_zero_hardcoded_telemetry_literals_in_backend() -> None:
    """AST gate: reject fabricated non-zero numeric or literal True telemetry values in server/ and mesh/."""
    violations: list[str] = []
    for base_dir in BACKEND_TELEMETRY_DIRS:
        if not base_dir.is_dir():
            continue
        for py_file in sorted(base_dir.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            rel = str(py_file.relative_to(REPO_ROOT))
            violations.extend(_find_hardcoded_telemetry_literals(py_file.read_text(encoding="utf-8"), rel))

    assert not violations, (
        "Violation of inv-production-telemetry-boundary: Hardcoded telemetry literals detected in backend:\n"
        + "\n".join(f"  - {v}" for v in violations)
    )


@pytest.mark.governance
@pytest.mark.unit
def test_telemetry_ast_gate_rejects_fabricated_literals_and_allows_zero_floors() -> None:
    """Verify the backend telemetry AST gate catches fabricated literals across dict/assign/annassign/attr and allows zero floors."""
    bad_sample = """
def build(p, n_count, sre, item, adopted):
    memory_mb = sre.get("memory_mb", 128.0)
    uptime_pct: float = 99.5
    item.tokens_saved = 1450
    tokens_saved_estimate = adopted * 4200
    return {
        "uptime_pct": 99.9 if p else 95.0,
        "memory_mb": 110.0,
        "grounding_quotient": 1.00,
        "avg_grounding_quotient": 1.00,
        "score_delta_stdev": 0.0 if n_count == 1 else 2.8,
        "galileo_convergence_pct": 100.0,
        "tokens_saved": 21000,
        "usd_saved_estimate": 0.42,
        "work_sharing_efficiency_pct": 92.3,
        "efficiency_pct": 92.3,
        "signature_verified": True,
    }
"""
    hits = _find_hardcoded_telemetry_literals(bad_sample, "<bad>")
    for key in (
        "uptime_pct",
        "memory_mb",
        "grounding_quotient",
        "avg_grounding_quotient",
        "score_delta_stdev",
        "galileo_convergence_pct",
        "tokens_saved",
        "tokens_saved_estimate",
        "usd_saved_estimate",
        "work_sharing_efficiency_pct",
        "efficiency_pct",
        "signature_verified",
    ):
        assert any(f"'{key}'" in h for h in hits), f"Expected AST gate to flag fabricated literal for '{key}'"
    assert any("target 'memory_mb'" in h for h in hits)
    assert any("ann-target 'uptime_pct'" in h for h in hits)
    assert any("target 'tokens_saved'" in h for h in hits)
    assert any("target 'tokens_saved_estimate'" in h for h in hits)

    good_sample = """
def build(uptime, mem, gq, stdev, galileo, verified, savings):
    memory_mb = 0.0
    signature_verified: bool | None = None
    tokens_saved_estimate = sum(savings)
    return {
        "uptime_pct": uptime,
        "memory_mb": mem,
        "grounding_quotient": None,
        "avg_grounding_quotient": gq,
        "score_delta_stdev": stdev,
        "galileo_convergence_pct": galileo,
        "tokens_saved": 0,
        "tokens_saved_estimate": tokens_saved_estimate,
        "usd_saved_estimate": 0.0,
        "work_sharing_efficiency_pct": 0.0,
        "efficiency_pct": 0.0,
        "signature_verified": False,
        "nested": {"signature_verified": verified, "usd_avoided": savings.get("usd", 0.0)},
    }
"""
    assert _find_hardcoded_telemetry_literals(good_sample, "<good>") == []


@pytest.mark.governance
def test_zero_synthetic_generators_in_web_workstations(web_dir: Path) -> None:
    """Assert no synthetic domain generators or zero-padded bitwise hash algorithms exist in operator workstations."""
    banned_patterns = [
        re.compile(r"function\s+synthesizeDomainAudit"),
        re.compile(r"synthesizeDomainAudit\s*\("),
        re.compile(r"Math\.abs\(hashNum\)\.toString\(16\)\.padStart\(64,\s*['\"]0['\"]\);?"),
        re.compile(r"sha:\s*['\"][a-f0-9]{8}0{40,}[a-f0-9]*['\"]"),
        re.compile(r"sha256:[a-f0-9]{8}0{40,}[a-f0-9]*"),
    ]

    target_files: List[Path] = [
        web_dir / "credence.report" / "index.html",
        web_dir / "credence.report" / "viewer.html",
        web_dir / "credence.report" / "history.html",
        web_dir / "credence.nexus" / "index.html",
        web_dir / "admin.credence.run" / "index.html",
        web_dir / "credence.foundation" / "index.html",
        *_page_js_files(web_dir),
    ]

    for file_path in target_files:
        if not file_path.exists():
            continue
        content = file_path.read_text(encoding="utf-8")
        for pat in banned_patterns:
            match = pat.search(content)
            assert match is None, (
                f"Violation of inv-production-telemetry-boundary: Banned synthetic pattern '{pat.pattern}' "
                f"detected in operator surface: {file_path.relative_to(web_dir.parent)}\n"
                f"Matched snippet: {match.group(0) if match else ''}"
            )


def _strip_js_comments(source: str) -> str:
    """Strip JS block comments and standalone line comments without touching string URLs."""
    without_blocks = re.sub(r"/\*[\s\S]*?\*/", "", source)
    return re.sub(r"(?m)^\s*//.*$", "", without_blocks)


@pytest.mark.governance
def test_zero_fake_webcrypto_verification_flows(web_dir: Path) -> None:
    """Assert that client-side verification functions execute real WebCrypto across HTML and extracted page JS."""
    report_files = [
        p for p in [web_dir / "credence.report" / "index.html", *_page_js_files(web_dir, "report-")] if p.exists()
    ]
    if report_files:
        combined_report = "\n".join(_strip_js_comments(p.read_text(encoding="utf-8")) for p in report_files)
        assert "verifyAuditReport(" in combined_report, (
            "credence.report surface (index.html + assets/pages/report-*.js) must invoke authentic verifyAuditReport("
        )
        for p in report_files:
            assert "CAS Verification Passed" not in _strip_js_comments(p.read_text(encoding="utf-8")), (
                f"{p.relative_to(web_dir.parent)} must never claim 'CAS Verification Passed' without real verification"
            )

    viewer_files = [
        p for p in [web_dir / "credence.report" / "viewer.html", *_page_js_files(web_dir, "viewer-")] if p.exists()
    ]
    for p in viewer_files:
        assert "CAS Verification Passed" not in _strip_js_comments(p.read_text(encoding="utf-8")), (
            f"{p.relative_to(web_dir.parent)} must never claim 'CAS Verification Passed' without real verification"
        )

    nexus_files = [
        p for p in [web_dir / "credence.nexus" / "index.html", *_page_js_files(web_dir, "nexus-")] if p.exists()
    ]
    for p in nexus_files:
        assert "consensus_rounds ?? 25" not in _strip_js_comments(p.read_text(encoding="utf-8")), (
            f"Quorum Custodian in {p.relative_to(web_dir.parent)} must not default consensus_rounds to 25"
        )


@pytest.mark.governance
def test_zero_fake_success_on_network_catch(web_dir: Path) -> None:
    """Assert catch blocks on admin and foundation surfaces do not simulate success."""
    admin_files = [
        p for p in [web_dir / "admin.credence.run" / "index.html", *_page_js_files(web_dir, "admin-")] if p.exists()
    ]
    for p in admin_files:
        content = p.read_text(encoding="utf-8")
        assert "saved locally" not in content.lower(), (
            "Catch blocks must not display fake 'saved locally' success toasts on backend failure"
        )
        assert "tripped locally" not in content.lower(), (
            "Catch blocks must not display fake 'tripped locally' success toasts on backend failure"
        )

    foundation_files = [
        p
        for p in [web_dir / "credence.foundation" / "index.html", *_page_js_files(web_dir, "foundation-")]
        if p.exists()
    ]
    for p in foundation_files:
        assert "G=1.00 (Simulated)" not in p.read_text(encoding="utf-8"), (
            "Benchmark candidate failure must not emit fake '(Simulated)' passing gauntlet banners"
        )


@pytest.mark.asyncio
@pytest.mark.governance
async def test_backend_standalone_telemetry_zero_floors(db_session: AsyncSession) -> None:
    """Assert backend telemetry reports true 0.0% compute savings and 0 peers when unpeered."""
    dynamics = await _compute_mesh_dynamics(db_session, total_audits=0)

    savings = dynamics.get("compute_savings", {})
    assert savings.get("work_sharing_efficiency_pct") == 0.0, "Fresh standalone node must report 0.0% efficiency"
    assert savings.get("tokens_saved_estimate") == 0, "Fresh standalone node must report 0 tokens saved"
    assert savings.get("adopted_from_mesh_count") == 0, "Fresh standalone node must have 0 adopted items"
    assert dynamics.get("connected_peers_count") == 0, "Fresh standalone node with empty DB must report 0 peers"


@pytest.mark.asyncio
@pytest.mark.governance
@pytest.mark.unit
async def test_api_node_stats_standalone_zero_work_sharing_and_null_grounding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Assert GET /api/node/stats returns genuine zero work_sharing_savings and null grounding on fresh DB."""
    from credence.db import get_async_session, get_engine, init_db
    from credence.models import FeedItem
    from credence.server.app import create_server_app

    db_path = tmp_path / "standalone_node_stats.db"
    monkeypatch.setattr(settings, "DB_PATH", db_path)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setattr(settings, "CREDENCE_BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    engine = get_engine(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        res = await client.get("/api/node/stats")
        assert res.status_code == 200
        payload = res.json()

        assert payload["work_sharing_savings"] == {
            "tokens_saved": 0,
            "usd_avoided": 0.0,
            "efficiency_pct": 0.0,
        }
        assert payload["article_processing"]["grounding_quotient"] is None

        # Seed 1 mesh-adopted FeedItem + 1 clean public Audit (0 citations) -> grounding_quotient MUST stay None (B2)
        async with get_async_session() as session:
            snap = Snapshot(
                url="https://example.org/node-stats-live",
                content_sha256="sha256:" + "a" * 64,
                simhash_64="0xaaaa",
            )
            session.add(snap)
            await session.commit()
            await session.refresh(snap)
            assert snap.id is not None

            audit = Audit(
                snapshot_id=snap.id,
                content_sha256=snap.content_sha256,
                suspicion_score=5.0,
                classification="CLEAN",
            )
            session.add(audit)
            session.add(
                FeedItem(
                    item_url="https://example.org/adopted-item",
                    processing_status="mesh_adopted",
                    adopted_from_node="peer-node-1",
                    tokens_saved=5000,
                )
            )
            await session.commit()
            await session.refresh(audit)
            assert audit.id is not None

        res_live = await client.get("/api/node/stats")
        assert res_live.status_code == 200
        live_payload = res_live.json()
        assert live_payload["work_sharing_savings"]["tokens_saved"] == 5000
        assert live_payload["work_sharing_savings"]["efficiency_pct"] == 50.0
        assert live_payload["article_processing"]["grounding_quotient"] is None

        # Once an actual grounded citation Violation is recorded, grounding_quotient reflects measured ratio (1.0)
        async with get_async_session() as session:
            session.add(
                Violation(
                    audit_id=audit.id,
                    rule_id="SPJ-1.1",
                    rule_uri="journalistic-ethics:seek-truth/SPJ-1.1@v1.0.0",
                    domain="JOURNALISTIC_ETHICS",
                    cluster_id="SEEK_TRUTH",
                    severity=2,
                    confidence=0.9,
                    quote_or_element="exact observed citation quote",
                    reasoning="Measured grounding observation",
                )
            )
            await session.commit()

        res_grounded = await client.get("/api/node/stats")
        assert res_grounded.status_code == 200
        assert res_grounded.json()["article_processing"]["grounding_quotient"] == 1.0


@pytest.mark.asyncio
@pytest.mark.governance
@pytest.mark.unit
async def test_mesh_stats_measured_or_null_grounding_and_zero_fallback_tokens(
    db_session: AsyncSession,
) -> None:
    """M1: compute_mesh_stats reports None for unmeasured grounding and never fabricates * 4200 saved tokens."""
    from credence.mesh.stats import compute_mesh_stats
    from credence.models import FeedItem

    empty_stats = await compute_mesh_stats(db_session)
    assert empty_stats["version"] == __version__
    assert empty_stats["my_node"]["avg_grounding_quotient"] is None
    assert empty_stats["mesh_dynamics"]["compute_savings"]["tokens_saved_estimate"] == 0

    snap = Snapshot(
        url="https://example.org/clean-no-citations",
        content_sha256="sha256:" + "c" * 64,
        simhash_64="0xcccc",
    )
    db_session.add(snap)
    await db_session.commit()
    await db_session.refresh(snap)
    assert snap.id is not None

    db_session.add(
        Audit(
            snapshot_id=snap.id,
            content_sha256=snap.content_sha256,
            suspicion_score=3.0,
            classification="CLEAN",
        )
    )
    db_session.add(
        FeedItem(
            item_url="https://example.org/adopted-unmeasured-tokens",
            processing_status="mesh_adopted",
            adopted_from_node="peer-node-2",
            tokens_saved=0,
        )
    )
    await db_session.commit()

    stats_after = await compute_mesh_stats(db_session)
    assert stats_after["my_node"]["avg_grounding_quotient"] is None
    assert stats_after["sources_breakdown"][0]["grounding_rate"] is None
    assert stats_after["mesh_dynamics"]["compute_savings"]["tokens_saved_estimate"] == 0


@pytest.mark.asyncio
@pytest.mark.governance
@pytest.mark.unit
async def test_topology_measured_or_null_telemetry_and_seed_verification(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify topology.py reports None when unmeasured, real values from DB/heartbeats, and real seed verification."""
    now = utc_now()

    # 1. Standalone (session=None): unmeasured metrics must be None, version == __version__, unified root_pubkey
    standalone = await compute_network_mesh_health(None)
    assert standalone["version"] == __version__
    assert standalone["version"] != "1.22.0"
    assert standalone["nodes"][0]["uptime_pct"] is None
    assert standalone["nodes"][0]["grounding_quotient"] is None
    ec_standalone = standalone["cluster_topology"]["epistemic_consensus"]
    assert ec_standalone["grounding_quotient"] is None
    assert ec_standalone["score_delta_stdev"] is None
    assert ec_standalone["galileo_convergence_pct"] is None
    assert standalone["seed_federation"]["root_pubkey"] == NETWORK_ROOT_PUBLIC_KEY_HEX
    assert not standalone["seed_federation"]["root_pubkey"].startswith("8bfe")

    # 2. Seed verification status: genuine verify_seed_file behavior (valid -> True, tampered -> False, missing -> None)
    test_id = load_or_create_node_identity(tmp_path / "seed_root.key")
    monkeypatch.setattr(settings, "TRUSTED_ROOT_PUBKEY", test_id.public_key_hex)
    valid_seed = generate_seed_file(
        [
            SeedNodeEntry(
                node_pubkey=test_id.public_key_hex,
                node_alias="seed-alpha",
                ws_url="wss://seed-alpha.example:8765",
                quality_score=0.95,
                uptime_pct=99.0,
            )
        ],
        identity=test_id,
        now=now,
    )
    valid_path = tmp_path / "valid_peers.json"
    valid_path.write_text(valid_seed.model_dump_json(), encoding="utf-8")
    assert compute_seed_federation_status(1, now, seed_manifest_path=valid_path)["signature_verified"] is True

    tampered = json.loads(valid_path.read_text(encoding="utf-8"))
    tampered["seed_nodes"][0]["node_alias"] = "tampered-seed"
    tampered_path = tmp_path / "tampered_peers.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    assert compute_seed_federation_status(1, now, seed_manifest_path=tampered_path)["signature_verified"] is False

    missing_path = tmp_path / "does_not_exist.json"
    assert compute_seed_federation_status(0, now, seed_manifest_path=missing_path)["signature_verified"] is None

    # 3. Peer telemetry: unmeasured heartbeats -> None; measured heartbeats -> exact ratio; memory_mb -> None
    peer_unmeasured = PeerMetric(
        node_pubkey="a" * 64,
        node_alias="peer-unmeasured",
        ws_url="wss://unmeasured.example:8765",
        total_heartbeats_sent=0,
        successful_heartbeats=0,
    )
    peer_measured = PeerMetric(
        node_pubkey="b" * 64,
        node_alias="peer-measured",
        ws_url="wss://measured.example:8765",
        total_heartbeats_sent=20,
        successful_heartbeats=19,
        grounded_citations_count=9,
        total_citations_count=10,
    )
    db_session.add(peer_unmeasured)
    db_session.add(peer_measured)

    # 4. DB Audit/Violation metrics (excluding non-authoritative fastmcp_remote_worker_anchor receipts)
    snap = Snapshot(
        url="https://example.org/measured-story",
        content_sha256="sha256:" + "1" * 64,
        simhash_64="0x1111",
    )
    db_session.add(snap)
    await db_session.commit()
    await db_session.refresh(snap)
    assert snap.id is not None

    a1 = Audit(
        snapshot_id=snap.id,
        content_sha256=snap.content_sha256,
        suspicion_score=10.0,
        score_delta=2.0,
        classification="CLEAN",
    )
    a2 = Audit(
        snapshot_id=snap.id,
        content_sha256=snap.content_sha256,
        suspicion_score=14.0,
        score_delta=6.0,
        classification="CLEAN",
    )
    non_auth = Audit(
        snapshot_id=snap.id,
        content_sha256=snap.content_sha256,
        suspicion_score=99.0,
        score_delta=999.0,
        classification="DECEPTIVE",
        evaluation_method=REMOTE_WORKER_ANCHOR_METHOD,
    )
    db_session.add(a1)
    db_session.add(a2)
    db_session.add(non_auth)
    await db_session.commit()
    await db_session.refresh(a1)
    await db_session.refresh(non_auth)
    assert a1.id is not None and non_auth.id is not None

    # B2: Before any citations/violations exist, audits alone MUST yield grounding_quotient=None (never fake 1.0)
    pre_citation_metrics = await compute_epistemic_consensus_metrics(db_session, [])
    assert pre_citation_metrics["grounding_quotient"] is None

    db_session.add(
        Violation(
            audit_id=a1.id,
            rule_id="SPJ-1.1",
            rule_uri="journalistic-ethics:seek-truth/SPJ-1.1@v1.0.0",
            domain="JOURNALISTIC_ETHICS",
            cluster_id="SEEK_TRUTH",
            severity=2,
            confidence=0.9,
            quote_or_element="verbatim grounded quote",
            reasoning="Grounded check",
        )
    )
    db_session.add(
        Violation(
            audit_id=non_auth.id,
            rule_id="SPJ-1.1",
            rule_uri="journalistic-ethics:seek-truth/SPJ-1.1@v1.0.0",
            domain="JOURNALISTIC_ETHICS",
            cluster_id="SEEK_TRUTH",
            severity=5,
            confidence=1.0,
            quote_or_element="",
            reasoning="Unauthoritative anchor must be ignored",
        )
    )
    await db_session.commit()

    peered = await compute_network_mesh_health(db_session)
    by_alias = {n["alias"]: n for n in peered["nodes"]}
    assert by_alias["peer-unmeasured"]["uptime_pct"] is None
    assert by_alias["peer-unmeasured"]["memory_mb"] is None
    assert by_alias["peer-unmeasured"]["grounding_quotient"] is None
    assert by_alias["peer-measured"]["uptime_pct"] == 95.0
    assert by_alias["peer-measured"]["memory_mb"] is None
    assert by_alias["peer-measured"]["grounding_quotient"] == 0.9

    ec = peered["cluster_topology"]["epistemic_consensus"]
    # 9 peer grounded + 1 public violation grounded = 10 / 11 = 0.9091 (non-authoritative empty quote excluded!)
    assert ec["grounding_quotient"] == round(10 / 11, 4)
    # stdev([2.0, 6.0]) = 2.828 (non-authoritative 999.0 delta excluded!)
    assert ec["score_delta_stdev"] == 2.828
    # Multi-audit group (10.0 vs 14.0, spread 4.0 <= 15.0) converged -> 100.0%
    assert ec["galileo_convergence_pct"] == 100.0

    # Direct helper check with no peers also excludes non-authoritative empty quote (1 grounded / 1 public viol = 1.0)
    audit_only_metrics = await compute_epistemic_consensus_metrics(db_session, [])
    assert audit_only_metrics["grounding_quotient"] == 1.0
    assert audit_only_metrics["score_delta_stdev"] == 2.828


@pytest.mark.governance
@pytest.mark.unit
def test_hosted_installer_source_url_and_posix_syntax(web_dir: Path) -> None:
    """P1-20: Verify install.sh checks git, installs from GitHub via uv/pipx/pip, and is POSIX sh -n clean."""
    install_sh = web_dir / "credence.run" / "install.sh"
    assert install_sh.is_file(), "web/credence.run/install.sh must exist"
    content = install_sh.read_text(encoding="utf-8")

    assert "command -v git" in content, "install.sh must verify git is installed before cloning source"
    assert "uv tool install --upgrade git+https://github.com/artibyrd/credence" in content
    assert "pipx install git+https://github.com/artibyrd/credence" in content
    assert "python3 -m pip install --user --upgrade git+https://github.com/artibyrd/credence" in content
    assert "pipx install credence" not in content, "install.sh must not install unpublished bare PyPI 'credence'"
    assert "pip install --user --upgrade credence\n" not in content

    sh_bin = shutil.which("sh")
    assert sh_bin is not None, "POSIX sh binary must be available on PATH"
    res = subprocess.run([sh_bin, "-n", str(install_sh)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"install.sh failed sh -n syntax check: {res.stderr}"


@pytest.mark.governance
@pytest.mark.unit
def test_edge_worker_syntax_and_origin_auth_header_stripping(web_dir: Path) -> None:
    """N3: Verify web/_worker.js strips untrusted X-Credence-Edge-Auth, injects configured secret, and parses cleanly."""
    worker_js = web_dir / "_worker.js"
    assert worker_js.is_file(), "web/_worker.js must exist"
    content = worker_js.read_text(encoding="utf-8")

    assert "headers.delete('X-Credence-Edge-Auth')" in content
    assert "env.CREDENCE_EDGE_ORIGIN_SECRET" in content
    assert "headers.set('X-Credence-Edge-Auth'" in content
    assert content.count("buildProxyHeaders(") >= 4, "All 3 proxy paths must invoke buildProxyHeaders helper"
    assert "redirect: 'manual'" in content, "Backend proxy fetches carrying edge auth must use redirect: 'manual'"
    assert "redirect: 'follow'" not in content, "Backend proxy fetches must never follow redirects with edge auth"

    node_bin = shutil.which("node")
    if node_bin is not None:
        res = subprocess.run([node_bin, "--check", str(worker_js)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"_worker.js failed node --check: {res.stderr}"


@pytest.mark.governance
@pytest.mark.unit
def test_zero_dev_cloudrun_leak_or_mock_workers_in_web_assets(web_dir: Path) -> None:
    """Assert zero hardcoded dev Cloud Run URLs or mock volunteer worker arrays exist in web/ assets."""
    forbidden_tokens = [
        "credence-dev-865363499314.us-central1.run.app",
        "arbiter-alpha",
        "deepseek-runner",
    ]
    violations = []
    for asset_path in list(web_dir.rglob("*.js")) + list(web_dir.rglob("*.html")):
        if asset_path.name == "_worker.js":
            continue
        content = asset_path.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            if token in content:
                violations.append((str(asset_path.relative_to(web_dir.parent)), token))
    assert not violations, f"Environment isolation / zero-mock boundary violation detected in web assets: {violations}"


@pytest.mark.governance
@pytest.mark.unit
def test_docs_formatters_inline_html_sanitization_and_doc_loader_css_escape(tmp_path: Path) -> None:
    """P1-6: Node ES-module tests for credence-docs formatters.js inline HTML sanitization and doc-loader.js CSS.escape."""
    docs_root = REPO_ROOT.parent / "credence-docs"
    formatters_js = docs_root / "modules" / "formatters.js"
    doc_loader_js = docs_root / "modules" / "doc-loader.js"
    if not formatters_js.is_file() or not doc_loader_js.is_file():
        pytest.skip("Sibling credence-docs repository not present in workspace")

    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary must be available on PATH"

    runner = tmp_path / "test_docs_p1_6.mjs"
    runner.write_text(
        f"""
import assert from 'node:assert/strict';

const cssEscapeCalls = [];
const querySelectorCalls = [];

function cssEscapeSpec(val) {{
  cssEscapeCalls.push(val);
  return String(val).replace(/([^a-zA-Z0-9_-])/g, '\\\\$1');
}}

function validateQuotedAttrSelector(selector) {{
  // Mirrors browser CSSOM behavior: unescaped quotes inside [attr="..."] throw SyntaxError.
  const quoted = selector.match(/^[^\\[]*\\[[a-zA-Z0-9_-]+="(.*)"\\]$/);
  if (!quoted) {{
    throw new SyntaxError(`Invalid selector syntax: ${{selector}}`);
  }}
  const inner = quoted[1];
  for (let i = 0; i < inner.length; i += 1) {{
    if (inner[i] === '\\\\') {{
      i += 1;
      continue;
    }}
    if (inner[i] === '"') {{
      throw new SyntaxError(`Unescaped quote in CSS selector: ${{selector}}`);
    }}
  }}
}}

globalThis.window = {{
  location: {{ hostname: 'docs.credence.run', pathname: '/', href: 'https://docs.credence.run/' }},
  pageYOffset: 0,
  addEventListener() {{}},
  scrollTo() {{}},
}};
globalThis.requestAnimationFrame = (cb) => cb();
globalThis.document = {{
  addEventListener() {{}},
  getElementById() {{
    return null;
  }},
  querySelector(selector) {{
    querySelectorCalls.push(selector);
    validateQuotedAttrSelector(selector);
    return null;
  }},
}};
globalThis.CSS = {{ escape: cssEscapeSpec }};

const {{ formatInline }} = await import({json.dumps(formatters_js.as_uri())});
const {{ scrollToAnchor }} = await import({json.dumps(doc_loader_js.as_uri())});

// 1. formatInline must sanitize dangerous inline HTML tags, event handlers, and javascript: URIs
const scriptRes = formatInline('Hello <script>window.__xss=1</script> world');
assert.ok(!/<script/i.test(scriptRes), `Expected <script> stripped, got: ${{scriptRes}}`);
assert.ok(!scriptRes.includes('window.__xss'), `Expected script body stripped, got: ${{scriptRes}}`);
assert.ok(!/<\\/script/i.test(scriptRes), `Expected </script> stripped, got: ${{scriptRes}}`);

const imgRes = formatInline('Bad <img src=x onerror="window.__xss=1"> img');
assert.ok(!/onerror\\s*=/i.test(imgRes), `Expected onerror stripped, got: ${{imgRes}}`);

const jsHrefRes = formatInline('Click <a href="javascript:alert(1)">here</a>');
assert.ok(!/javascript:/i.test(jsHrefRes), `Expected javascript: URI neutralized, got: ${{jsHrefRes}}`);
assert.ok(jsHrefRes.includes('href="#"'), `Expected href="#" fallback, got: ${{jsHrefRes}}`);

const iframeRes = formatInline('Frame <iframe src="https://evil.example"></iframe> end');
assert.ok(!/<iframe/i.test(iframeRes), `Expected <iframe> stripped, got: ${{iframeRes}}`);

const safeRes = formatInline('Safe <span class="pill">OK</span> <mark>key</mark> online=true `<script>alert(1)</script>`');
assert.ok(safeRes.includes('<span class="pill">OK</span>'), `Expected safe <span> preserved, got: ${{safeRes}}`);
assert.ok(safeRes.includes('<mark>key</mark>'), `Expected safe <mark> preserved, got: ${{safeRes}}`);
assert.ok(safeRes.includes('online=true'), `Expected prose online=true preserved, got: ${{safeRes}}`);
assert.ok(safeRes.includes('<code>&lt;script&gt;alert(1)&lt;/script&gt;</code>'), `Expected code span escaped, got: ${{safeRes}}`);

// 2. scrollToAnchor must escape special characters with CSS.escape(cleanId)
const originalSetTimeout = globalThis.setTimeout;
globalThis.setTimeout = () => 0;
try {{
  const payload1 = 'section"] , body[data-x="1';
  scrollToAnchor(`#${{payload1}}`);
  assert.ok(cssEscapeCalls.includes(payload1), `Expected CSS.escape called with ${{payload1}}`);
  assert.ok(querySelectorCalls.length >= 2, 'Expected document.querySelector to be invoked with escaped selectors');

  const payload2 = 'inv:1.2[beta]"quote';
  scrollToAnchor(payload2);
  assert.ok(cssEscapeCalls.includes(payload2), `Expected CSS.escape called with ${{payload2}}`);

  // Also verify graceful Node fallback when globalThis.CSS is absent
  delete globalThis.CSS;
  scrollToAnchor('#fallback"quote[1]:test');
}} finally {{
  globalThis.setTimeout = originalSetTimeout;
}}

process.stdout.write(JSON.stringify({{ ok: true, cssEscapeCalls: cssEscapeCalls.length, querySelectorCalls: querySelectorCalls.length }}));
""".strip(),
        encoding="utf-8",
    )

    proc = subprocess.run([node_bin, str(runner)], capture_output=True, text=True, check=False, timeout=20)
    assert proc.returncode == 0, f"Node P1-6 docs test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    result = json.loads(proc.stdout)
    assert result["ok"] is True


@pytest.mark.governance
@pytest.mark.unit
def test_admin_cockpit_extraction_zero_hardcoded_tenant_and_zero_innerhtml(web_dir: Path) -> None:
    """P1-1: admin.credence.run extracts JS to <500-LOC admin-init.js with zero innerHTML, zero InMaricopa, zero Gemini 3.7."""
    admin_html = web_dir / "admin.credence.run" / "index.html"
    admin_js = web_dir / "assets" / "pages" / "admin-init.js"
    assert admin_html.is_file(), "web/admin.credence.run/index.html must exist"
    assert admin_js.is_file(), "web/assets/pages/admin-init.js must exist"

    html_text = admin_html.read_text(encoding="utf-8")
    js_text = admin_js.read_text(encoding="utf-8")

    # 1. Extracted ES module script tag & zero inline JS blocks in admin.credence.run/index.html
    assert "/assets/pages/admin-init.js" in html_text, (
        "admin.credence.run/index.html must load /assets/pages/admin-init.js"
    )
    inline_scripts = [
        m.group(2).strip()
        for m in re.finditer(r"<script([^>]*)>(.*?)</script>", html_text, re.DOTALL)
        if "src=" not in m.group(1) and "application/ld+json" not in m.group(1) and m.group(2).strip()
    ]
    assert inline_scripts == [], "admin.credence.run/index.html must contain zero inline JS script blocks"

    # 2. Cohesive <500 LOC module, zero innerHTML sinks, uses dom-safety.js
    js_lines = js_text.splitlines()
    assert len(js_lines) < 500, f"admin-init.js must be <500 LOC, got {len(js_lines)}"
    assert ".innerHTML" not in js_text, (
        "admin-init.js must use safe DOM builders from dom-safety.js, zero innerHTML sinks"
    )
    assert "./dom-safety.js" in js_text, "admin-init.js must import safe DOM helpers from ./dom-safety.js"

    # 3. Zero hardcoded tenant sentinel strings, zero stale Gemini 3.7, zero static fake ACTIVE (300s)
    combined = html_text + "\n" + js_text
    assert "InMaricopa.com" not in combined, "admin cockpit must not hardcode tenant 'InMaricopa.com'"
    assert "Gemini 3.7" not in combined, "admin cockpit must not contain stale 'Gemini 3.7' model labels"
    assert "ACTIVE (300s)" not in html_text, "admin cockpit must not hardcode static 'ACTIVE (300s)' badge"

    # 4. Dynamic endpoints & POST export-pack contract
    for required_endpoint in (
        "/api/sifter/status",
        "/api/boredom/status",
        "/api/feeds/sentinels",
        "/api/mesh/status",
        "/api/node/stats",
        "/api/db/export-pack",
    ):
        assert required_endpoint in js_text, f"admin-init.js must hydrate/invoke {required_endpoint}"
