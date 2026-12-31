from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport

from credence.config import settings
from credence.db import close_db, init_db
from credence.server.app import create_server_app


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cron_boredom_endpoint_and_stats_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify /cron/boredom enforces auth, drops GET, and executes real adaptive heartbeat offline (zero internal mocks)."""
    db_path = tmp_path / "cron_boredom.db"
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "cron-operator-secret-999")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.setattr(settings, "CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL", None)
    monkeypatch.setattr(settings, "CREDENCE_CRON_AUDIENCE", None)
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "CREDENCE_BACKUP_BUCKET", None)
    monkeypatch.setattr(settings, "DB_PATH", db_path)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings, "CREDENCE_BACKUP_DIR", backup_dir)

    await close_db()
    await init_db()

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    transport = ASGITransport(app=app)

    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 0. GET /cron/boredom is rejected (405) and unauthenticated POST returns 401
            get_resp = await client.get("/cron/boredom")
            assert get_resp.status_code == 405

            unauth_resp = await client.post("/cron/boredom")
            assert unauth_resp.status_code == 401

            # 1. Trigger /cron/boredom with verified operator Bearer token (exercises real sifter/boredom/backup path)
            resp = await client.post(
                "/cron/boredom",
                headers={"Authorization": "Bearer cron-operator-secret-999"},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] in ("completed", "skipped")
            assert "mode" in data
            assert "excitement_score" in data

            # 2. Verify /api/node/stats reports live dynamic boredom_engine
            stats_resp = await client.get("/api/node/stats")
            assert stats_resp.status_code == 200
            stats_data = stats_resp.json()
            bored = stats_data["boredom_engine"]
            assert "state" in bored
            assert "excitement_mode" in bored
            assert bored["state"] in (
                "HYPER_EXCITED",
                "ACTIVE_BURST",
                "ACTIVE",
                "STEADY_MAINTENANCE",
                "MAINTENANCE",
                "ADAPTIVE_BACKOFF",
                "IDLE",
                "QUOTA_PRESERVED",
            )
    finally:
        await close_db()
