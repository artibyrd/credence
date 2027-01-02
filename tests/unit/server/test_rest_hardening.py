"""Unit & ASGI Seam Tests for Credence v2.35.0 REST Hardening & Honest Telemetry.

Covers:
- P0-NEW-2: /cron/boredom Google OIDC Bearer JWT end-to-end ASGI auth + GET 405
- P1-3: /api/db/export-pack auth + POST-only, /api/db/restore path traversal containment,
        6 state-mutating GET routes -> 405, feeds.py & germinate malformed param 400s
- P1-2: system.py honest telemetry (api_get_mesh_status real PeerMetric count,
        api_node_stats real p50 latency & observed rate), domains.py strictly read-only GET
        reputation + operator-gated real AuditJob appeal enqueue
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from httpx import ASGITransport, AsyncClient
from sqlmodel import select

from credence.config import CostProfile, settings
from credence.db import get_async_session, init_db
from credence.models import Audit, AuditJob, DomainReputation, PeerMetric, Snapshot, utc_now
from credence.server.app import create_server_app
from credence.server.middleware import security as security_mod
from credence.server.middleware.telemetry import global_telemetry

OP_KEY = "rest-hardening-operator-secret-235"
OP_HEADERS = {"Authorization": f"Bearer {OP_KEY}"}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_to_b64url(val: int) -> str:
    byte_len = max(1, (val.bit_length() + 7) // 8)
    return _b64url(val.to_bytes(byte_len, byteorder="big"))


def _make_rsa_jwk(kid: str = "google-cron-kid-1") -> tuple[rsa.RSAPrivateKey, dict[str, Any]]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = priv.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _int_to_b64url(pub.n),
        "e": _int_to_b64url(pub.e),
    }
    return priv, jwk


def _sign_jwt(priv: rsa.RSAPrivateKey, header: dict[str, Any], payload: dict[str, Any]) -> str:
    h_seg = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_seg = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = priv.sign(f"{h_seg}.{p_seg}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    return f"{h_seg}.{p_seg}.{_b64url(sig)}"


@pytest.fixture
async def hardened_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[Path, None]:
    from credence.db import close_db

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "rest_hardening.db"
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", OP_KEY)
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "CREDENCE_BACKUP_BUCKET", None)
    monkeypatch.setattr(settings, "CREDENCE_BACKUP_DIR", backup_dir)
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings, "DB_PATH", db_path)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setattr(settings, "CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL", None)
    monkeypatch.setattr(settings, "CREDENCE_CRON_AUDIENCE", None)
    await close_db()
    await init_db()
    yield backup_dir
    await close_db()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cron_boredom_google_oidc_bearer_e2e_asgi(
    hardened_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0-NEW-2: /cron/boredom accepts valid Google OIDC JWT over ASGI and rejects forged/unauth requests."""
    priv, jwk = _make_rsa_jwk("google-kid-e2e")
    sa_email = "credence-boredom-cron-sa@credence-prod-505902.iam.gserviceaccount.com"
    expected_aud = "https://credence-server-test.a.run.app/cron/boredom"

    monkeypatch.setattr(settings, "CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL", sa_email)
    monkeypatch.setattr(settings, "CREDENCE_CRON_AUDIENCE", expected_aud)
    security_mod.clear_cf_access_jwks_cache()
    monkeypatch.setattr(security_mod, "_fetch_google_oidc_jwks", lambda: [jwk])

    now = int(time.time())
    valid_oidc = _sign_jwt(
        priv,
        {"alg": "RS256", "kid": "google-kid-e2e"},
        {
            "iss": "https://accounts.google.com",
            "aud": expected_aud,
            "email": sa_email,
            "email_verified": True,
            "iat": now - 5,
            "exp": now + 300,
        },
    )
    wrong_aud_oidc = _sign_jwt(
        priv,
        {"alg": "RS256", "kid": "google-kid-e2e"},
        {
            "iss": "https://accounts.google.com",
            "aud": "https://wrong.a.run.app/cron/boredom",
            "email": sa_email,
            "email_verified": True,
            "iat": now - 5,
            "exp": now + 300,
        },
    )

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        assert (await client.get("/cron/boredom")).status_code == 405
        assert (await client.post("/cron/boredom")).status_code == 401
        assert (
            await client.post("/cron/boredom", headers={"Authorization": f"Bearer {wrong_aud_oidc}"})
        ).status_code == 401

        ok = await client.post("/cron/boredom", headers={"Authorization": f"Bearer {valid_oidc}"})
        assert ok.status_code == 200
        assert ok.json()["status"] in ("completed", "skipped")


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutating_path",
    [
        "/cron/boredom",
        "/api/db/export-pack",
        "/api/cost/budget",
        "/api/audit",
        "/api/germinate",
        "/api/roots/expand",
        "/api/boredom/cycle",
        "/api/feeds/sentinel",
    ],
)
async def test_state_mutating_routes_reject_get_with_405(
    hardened_env: Path,
    mutating_path: str,
) -> None:
    """P1-3: State-mutating and export endpoints drop GET and return 405 Method Not Allowed."""
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        resp = await client.get(mutating_path, headers=OP_HEADERS)
        assert resp.status_code == 405, f"GET {mutating_path} must return 405, got {resp.status_code}"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_db_export_pack_auth_and_restore_path_traversal_containment(
    hardened_env: Path,
    tmp_path: Path,
) -> None:
    """P1-3: /api/db/export-pack requires admin POST; /api/db/restore blocks path traversal outside backup dir."""
    app = create_server_app(enable_sifter=False, enable_boredom=False)

    # Create a file outside backup dir and a symlink inside backup dir pointing outside
    outside_file = tmp_path / "secret_outside.db.gz"
    outside_file.write_bytes(b"not-a-backup")
    escape_link = hardened_env / "escape_link.db.gz"
    escape_link.symlink_to(outside_file)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # 1. /api/db/export-pack: unauth POST -> 401, auth POST -> 200
        assert (await client.post("/api/db/export-pack")).status_code == 401
        ok_export = await client.post("/api/db/export-pack", headers=OP_HEADERS)
        assert ok_export.status_code == 200
        assert "attestations" in ok_export.json()

        # 2. /api/db/restore: unauth -> 401
        assert (await client.post("/api/db/restore", json={"archive_path": "snap.db.gz"})).status_code == 401

        # 3. /api/db/restore: traversal paths -> 400
        traversal_paths = [
            "../../etc/passwd",
            "/etc/passwd",
            str(outside_file),
            f"{hardened_env}/../secret_outside.db.gz",
            str(escape_link),
            str(hardened_env),
            "   ",
        ]
        for bad_path in traversal_paths:
            resp = await client.post(
                "/api/db/restore",
                headers=OP_HEADERS,
                json={"archive_path": bad_path},
            )
            assert resp.status_code == 400, f"archive_path={bad_path!r} must return 400, got {resp.status_code}"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_feeds_and_germinate_invalid_params_return_400(hardened_env: Path) -> None:
    """P1-3: Malformed int/float/CostProfile query or JSON inputs return 400 Bad Request instead of 500."""
    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        assert (await client.get("/api/feeds/stream?limit=notanint")).status_code == 400
        assert (await client.get("/api/feeds/stream?limit=0")).status_code == 400
        assert (await client.get("/api/roots/candidates?limit=abc")).status_code == 400
        assert (await client.get("/api/roots/candidates?limit=-5")).status_code == 400

        assert (
            await client.post("/api/roots/expand", headers=OP_HEADERS, json={"max_sources": "abc"})
        ).status_code == 400
        assert (
            await client.post("/api/roots/expand", headers=OP_HEADERS, json={"max_sources": True})
        ).status_code == 400

        assert (
            await client.post("/api/boredom/cycle", headers=OP_HEADERS, json={"burst": "not-int"})
        ).status_code == 400
        assert (await client.post("/api/boredom/cycle", headers=OP_HEADERS, json={"ratio": "nan"})).status_code == 400
        assert (
            await client.post("/api/boredom/cycle", headers=OP_HEADERS, json={"ratio": "not-float"})
        ).status_code == 400

        assert (
            await client.post(
                "/api/feeds/sentinel",
                headers=OP_HEADERS,
                json={"target": "https://example.org/feed/", "interval_seconds": "abc"},
            )
        ).status_code == 400
        assert (
            await client.post(
                "/api/feeds/sentinel",
                headers=OP_HEADERS,
                json={"target": "https://example.org/feed/", "interval_seconds": True},
            )
        ).status_code == 400

        assert (await client.post("/api/germinate", headers=OP_HEADERS, json={"burst": "abc"})).status_code == 400
        assert (
            await client.post("/api/germinate", headers=OP_HEADERS, json={"burst": 0, "profile": "bogus_tier"})
        ).status_code == 400


@pytest.mark.unit
@pytest.mark.asyncio
async def test_honest_mesh_status_and_node_stats_telemetry(
    hardened_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-2: Zero fabricated peer floors (1/4) or hardcoded eval duration (145.0) / throughput (413.8)."""
    monkeypatch.setattr(settings, "CREDENCE_PROFILE", CostProfile.BALANCED)
    monkeypatch.setattr(settings, "PEER_SEEDS", "wss://seed1.example:8765,wss://seed2.example:8765")
    global_telemetry.reset()

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # 1. Empty DB: /api/mesh/status must report connected_peers_count == 0 (never 1 or 4)
        mesh_empty = await client.get("/api/mesh/status")
        assert mesh_empty.status_code == 200
        mesh_data = mesh_empty.json()
        assert mesh_data["connected_peers_count"] == 0
        assert isinstance(mesh_data["node_pubkey"], str) and len(mesh_data["node_pubkey"]) > 0

        # 2. Fresh empty DB with zero measured requests: /api/node/stats has avg_eval_duration_ms=None, rate=0.0
        global_telemetry.reset()
        stats_empty = await client.get("/api/node/stats")
        assert stats_empty.status_code == 200
        proc_empty = stats_empty.json()["article_processing"]
        assert proc_empty["avg_eval_duration_ms"] is None
        assert proc_empty["evaluations_per_minute"] == 0.0

        # 3. Seed 2 active peers + 1 quarantined 0-heartbeat peer -> connected_peers_count == 2
        await init_db()
        async with get_async_session() as session:
            session.add(
                PeerMetric(
                    node_pubkey="aa" * 32,
                    ws_url="wss://peer1.example:8765",
                    traffic_class="FAST_LANE",
                    successful_heartbeats=5,
                )
            )
            session.add(
                PeerMetric(
                    node_pubkey="bb" * 32,
                    ws_url="wss://peer2.example:8765",
                    traffic_class="STANDARD",
                    successful_heartbeats=0,
                )
            )
            session.add(
                PeerMetric(
                    node_pubkey="cc" * 32,
                    ws_url="wss://peer3.example:8765",
                    traffic_class="QUARANTINED",
                    successful_heartbeats=0,
                )
            )
            # Seed 6 public audits today so observed rate over 120s uptime == 3.0 evals/min
            snap = Snapshot(
                url="https://example.org/rate-test",
                content_sha256="sha256:" + "e" * 64,
                simhash_64="0xeeee",
            )
            session.add(snap)
            await session.commit()
            await session.refresh(snap)
            assert snap.id is not None
            for idx in range(6):
                session.add(
                    Audit(
                        snapshot_id=snap.id,
                        content_sha256=f"sha256:{idx:064x}",
                        suspicion_score=5.0,
                        classification="CLEAN",
                        audited_at=utc_now(),
                    )
                )
            await session.commit()

        mesh_seeded = await client.get("/api/mesh/status")
        assert mesh_seeded.status_code == 200
        assert mesh_seeded.json()["connected_peers_count"] == 2

        # Simulate measured p50 latency and 120s uptime (6 audits / 2.0 min = 3.0 evals/min)
        global_telemetry.reset()
        global_telemetry.start_time = time.time() - 120.0
        global_telemetry.record_request(200, "/api/reports", 42.6)

        stats_live = await client.get("/api/node/stats")
        assert stats_live.status_code == 200
        proc_live = stats_live.json()["article_processing"]
        assert proc_live["avg_eval_duration_ms"] == 42.6
        assert proc_live["evaluations_per_minute"] == 3.0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_domain_reputation_read_only_and_appeal_auth_and_real_enqueue(
    hardened_env: Path,
) -> None:
    """P1-2: GET reputation writes 0 rows; POST appeal requires operator auth, 404s non-quarantined, enqueues real AuditJob."""
    await init_db()
    app = create_server_app(enable_sifter=False, enable_boredom=False)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # 1. GET /api/domain/reputation/<unaudited> returns UNAUDITED and writes ZERO rows
        rep_resp = await client.get("/api/domain/reputation/unaudited-random-999.example")
        assert rep_resp.status_code == 200
        rep_data = rep_resp.json()
        assert rep_data["domain"] == "unaudited-random-999.example"
        assert rep_data["status"] == "UNAUDITED"
        assert rep_data["audits_count"] == 0

        async with get_async_session() as session:
            rows = (await session.exec(select(DomainReputation))).all()
            assert len(rows) == 0, "GET /api/domain/reputation must be strictly read-only"

        # 2. Unauthenticated POST /api/domain/appeal -> 401
        unauth_appeal = await client.post("/api/domain/appeal/unaudited-random-999.example")
        assert unauth_appeal.status_code == 401

        # 3. Authenticated POST /api/domain/appeal on unaudited domain -> 404 (0 AuditJobs created)
        missing_appeal = await client.post(
            "/api/domain/appeal/unaudited-random-999.example",
            headers=OP_HEADERS,
        )
        assert missing_appeal.status_code == 404

        # Seed a TRUSTED domain (not quarantined) and a QUARANTINED_PROBATION domain
        async with get_async_session() as session:
            session.add(
                DomainReputation(
                    domain="trusted-paper.example",
                    reputation_score=88.0,
                    audits_count=10,
                    clean_audits_count=10,
                    status="TRUSTED",
                )
            )
            session.add(
                DomainReputation(
                    domain="quarantined-outlet.example",
                    reputation_score=12.0,
                    audits_count=5,
                    deceptive_audits_count=4,
                    consecutive_deceptive_count=3,
                    status="QUARANTINED_PROBATION",
                    quarantined_at=utc_now(),
                )
            )
            await session.commit()

        # Persisted domain GET returns stored record
        trusted_get = await client.get("/api/domain/reputation/trusted-paper.example")
        assert trusted_get.status_code == 200
        assert trusted_get.json()["status"] == "TRUSTED"
        assert trusted_get.json()["reputation_score"] == 88.0

        # Appeal against non-quarantined TRUSTED domain -> 404
        non_quarantined_appeal = await client.post(
            "/api/domain/appeal/trusted-paper.example",
            headers=OP_HEADERS,
        )
        assert non_quarantined_appeal.status_code == 404

        # Appeal against QUARANTINED_PROBATION domain -> 200 + real AuditJob row persisted!
        real_appeal = await client.post(
            "/api/domain/appeal/quarantined-outlet.example",
            headers=OP_HEADERS,
        )
        assert real_appeal.status_code == 200
        appeal_data = real_appeal.json()
        assert appeal_data["domain"] == "quarantined-outlet.example"
        assert appeal_data["appeal_status"] == "ENQUEUED"
        assert appeal_data["appeal_status"] != "QUEUED_FOR_EXPEDITED_AUDIT"
        job_id = appeal_data["job_id"]
        assert isinstance(job_id, str) and len(job_id) > 0

        async with get_async_session() as session:
            jobs = (await session.exec(select(AuditJob).where(AuditJob.job_id == job_id))).all()
            assert len(jobs) == 1
            assert jobs[0].url == "https://quarantined-outlet.example/"
            assert jobs[0].priority == 1
            assert jobs[0].status == "pending"
            assert jobs[0].is_operator_enqueued is True


@pytest.mark.unit
def test_deploy_workflows_and_terraform_n3_and_cron_oidc_wiring() -> None:
    """P1-5 + v2.35.4: Deploy workflows unconditionally mount N3 secret, wire OIDC cron + trusted workers, and check purge."""
    import yaml

    repo_root = Path(__file__).resolve().parents[3]
    for wf_name in ("deploy-backend.yml", "deploy-dev.yml"):
        wf_path = repo_root / ".github" / "workflows" / wf_name
        raw = wf_path.read_text(encoding="utf-8")
        parsed = yaml.safe_load(raw)
        assert isinstance(parsed, dict) and "jobs" in parsed
        # Least-privilege secretAccessor SAs lack secretmanager.secrets.get; never hide N3 mount behind describe
        assert "gcloud secrets describe credence-edge-origin-secret" not in raw
        assert "CREDENCE_EDGE_ORIGIN_SECRET=credence-edge-origin-secret:latest" in raw
        assert "CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL=" in raw
        assert "CREDENCE_CRON_AUDIENCE=" in raw
        assert "gcloud scheduler jobs describe credence-boredom-tick-cron" in raw
        assert "CREDENCE_TRUSTED_WORKER_PUBKEYS" in raw
        assert '--set-env-vars="^;^${ENV_VARS}"' in raw

    edge_wf_raw = (repo_root / ".github" / "workflows" / "deploy-edge.yml").read_text(encoding="utf-8")
    edge_parsed = yaml.safe_load(edge_wf_raw)
    assert isinstance(edge_parsed, dict) and "jobs" in edge_parsed
    assert ".success // false" in edge_wf_raw
    assert "::warning::" in edge_wf_raw

    secret_tf = (repo_root / "terraform" / "secret_manager.tf").read_text(encoding="utf-8")
    assert 'resource "google_secret_manager_secret" "edge_origin_secret"' in secret_tf
    assert 'secret_id = "credence-edge-origin-secret"' in secret_tf
    assert "sa_edge_origin_secret_access" in secret_tf

    cloud_run_tf = (repo_root / "terraform" / "cloud_run.tf").read_text(encoding="utf-8")
    assert 'name = "CREDENCE_EDGE_ORIGIN_SECRET"' in cloud_run_tf
    assert "google_secret_manager_secret.edge_origin_secret.secret_id" in cloud_run_tf
    assert 'name  = "CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL"' in cloud_run_tf
    assert 'name  = "CREDENCE_CRON_AUDIENCE"' in cloud_run_tf
    assert 'name  = "CREDENCE_TRUSTED_WORKER_PUBKEYS"' in cloud_run_tf

    vars_tf = (repo_root / "terraform" / "variables.tf").read_text(encoding="utf-8")
    assert 'variable "trusted_worker_pubkeys"' in vars_tf
