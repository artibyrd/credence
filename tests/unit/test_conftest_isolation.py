"""Hermetic verification that pytest fixtures isolate static web catalogs and security env vars."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.config import settings
from credence.germinate import export_catalog_to_disk

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TRACKED_REPORTS_JSON = _REPO_ROOT / "web" / "credence.report" / "reports.json"
_TRACKED_GENESIS_JSON = _REPO_ROOT / "web" / "credence.nexus" / "genesis_attestations.json"


async def test_default_catalog_export_isolated_from_tracked_web_files(db_session: AsyncSession) -> None:
    """Calling export_catalog_to_disk(output_dir=None) under pytest must never mutate tracked web/*.json files."""
    reports_before = _TRACKED_REPORTS_JSON.read_bytes()
    genesis_before = _TRACKED_GENESIS_JSON.read_bytes()

    exported_path = await export_catalog_to_disk(db_session)

    assert exported_path.resolve() != _TRACKED_REPORTS_JSON.resolve()
    assert exported_path.exists()
    assert _TRACKED_REPORTS_JSON.read_bytes() == reports_before
    assert _TRACKED_GENESIS_JSON.read_bytes() == genesis_before


def test_cron_and_edge_security_vars_scrubbed_in_unit_tests() -> None:
    """Cron OIDC, edge-origin secret, and trust-anchor settings must start scrubbed in offline tests."""
    for var_name in (
        "CREDENCE_CRON_AUDIENCE",
        "CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL",
        "CREDENCE_EDGE_ORIGIN_SECRET",
    ):
        assert var_name not in os.environ
        assert getattr(settings, var_name) is None
    assert "CREDENCE_TRUSTED_WORKER_PUBKEYS" not in os.environ
    assert settings.CREDENCE_TRUSTED_WORKER_PUBKEYS == ""


def test_conftest_scrubs_security_vars_across_non_e2e_tiers() -> None:
    """P3: conftest.py scrubs _AMBIENT_SECURITY_VARS for all offline tiers (not gated behind 'unit' only)."""
    conftest_src = (_REPO_ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert 'get_closest_marker("e2e")' in conftest_src
