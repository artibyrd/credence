"""Integration Gauntlet: Operator-Authenticated Mesh Attestation -> Remote Inoculation.

Verifies:
1. Local node generates valid, epistemically consistent signed AuditReport.
2. Anonymous POST /api/mesh/submit-attestation is rejected with 401 pointing to the mempool.
3. Operator-authenticated POST /api/mesh/submit-attestation verifies RFC 8785 Ed25519 signature
   and adopts report into SQLite without token spend.
4. Subsequent model comparison queries reflect the contributed audit pass.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from credence.config import settings
from credence.db import close_db, get_async_session, init_db
from credence.identity import load_or_create_node_identity, sign_audit_report
from credence.pipeline.schemas import AuditReport
from credence.server.app import create_server_app
from credence.storage.revisions import get_model_comparison_matrix


@pytest.mark.unit
@pytest.mark.asyncio
async def test_ephemeral_contributor_submission_gauntlet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Execute complete end-to-end operator-authenticated mesh attestation workflow."""
    db_path = tmp_path / "mesh_gauntlet.db"
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "gauntlet-operator-secret-42")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.setattr(settings, "DB_PATH", db_path)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")

    await close_db()
    await init_db()

    try:
        test_url = "https://local-herald.com/blotters/unique-case-98765"
        identity = load_or_create_node_identity()
        local_report = AuditReport(
            url=test_url,
            content_sha256="sha256:9999888877776666555544443333222211110000aaaabbbbccccddddeeeeffff",
            simhash_64="0x9876543210fedcba",
            audited_at=datetime.now(timezone.utc),
            suspicion_score=0.0,
            suspicion_density=0.0,
            confidence_score=0.25,
            classification="CLEAN",
            violations=[],
            taxonomies_used={},
            evaluation_method="offline_structural_heuristic@v1.1.0",
            quota_preserved=True,
        )
        local_report = sign_audit_report(local_report, identity)
        assert local_report.node_pubkey is not None
        assert local_report.node_signature is not None

        # Step 2: Submit to Starlette Server via mesh gateway
        app = create_server_app(enable_sifter=False, enable_boredom=False)
        client = TestClient(app)

        payload = local_report.model_dump(mode="json")

        # Anonymous submission fails closed (401) and guides caller to volunteer mempool
        anon_resp = client.post("/api/mesh/submit-attestation", json=payload)
        assert anon_resp.status_code == 401
        assert "/api/queue/claim" in anon_resp.json()["error"]

        # Operator-authenticated submission succeeds (200)
        resp = client.post(
            "/api/mesh/submit-attestation",
            headers={"Authorization": "Bearer gauntlet-operator-secret-42"},
            json=payload,
        )
        assert resp.status_code == 200
        res_data = resp.json()
        assert res_data["status"] == "adopted"
        assert res_data["url"] == test_url

        # Step 3: Verify inoculation in local DB and check comparison matrix
        async with get_async_session() as session:
            matrix = await get_model_comparison_matrix(session, test_url)
            assert len(matrix.passes) >= 1
            assert matrix.passes[0].content_sha256 == local_report.content_sha256
    finally:
        await close_db()
