"""Hermetic unit tests and offline Tier 2 gate for the Canonical Model Registry.

Validates:
1. Canonical ModelSpec schema completeness across active and legacy replay models.
2. Offline sunset horizon (30 days), active status, pricing parity, and Antigravity-harness alignment gate.
3. Negative detection of expired, imminent-sunset, inactive, unaligned, and unpriced models.
4. `credence models check` CLI (offline default, --json, and mocked --live drift discovery).
"""

from __future__ import annotations

import json
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from credence.cli.commands.models import run_models_check_command, run_models_list_command
from credence.cli.main import build_parser
from credence.config import COST_PROFILES, CostProfile, CostProfileConfig, settings
from credence.pipeline.governor import MODEL_PRICING_PER_MILLION
from credence.pipeline.model_registry import (
    MODEL_REGISTRY,
    VALID_STATUSES,
    VALID_SURFACES,
    VALID_THINKING_MODES,
    audit_model_catalog,
    compute_agy_catalog_drift,
    compute_thinking_mode,
    fetch_live_agy_models,
    get_model_pricing_per_million,
    get_model_spec,
    normalize_model_id,
    parse_agy_models_output,
)


@pytest.mark.unit
def test_model_registry_schema_and_active_gemini4_catalog() -> None:
    """Verify every registered model has valid metadata and the active Gemini 3.8 / 4 lineup is present."""
    assert len(MODEL_REGISTRY) >= 12

    for model_id, spec in MODEL_REGISTRY.items():
        assert spec.model_id == model_id
        assert spec.family
        assert spec.supported_surfaces
        assert spec.supported_surfaces.issubset(VALID_SURFACES)
        assert spec.thinking_mode in VALID_THINKING_MODES
        assert spec.status in VALID_STATUSES
        for key in ("prompt", "completion", "thinking"):
            assert key in spec.pricing_per_million
            assert spec.pricing_per_million[key] >= 0.0

    # Active Antigravity-aligned Gemini 4 & Helium lineup
    active_gemini = [
        "gemini-4-hydrogen",
        "gemini-helium",
        "gemini-4-neon",
        "gemini-4-carbon",
    ]
    for model_id in active_gemini:
        active_spec = get_model_spec(model_id)
        assert active_spec is not None, f"Missing active model {model_id}"
        assert active_spec.status == "active"
        assert active_spec.thinking_mode == "level"
        assert "antigravity-harness" in active_spec.supported_surfaces
        assert "gemini-api" in active_spec.supported_surfaces

    # Retired Antigravity harness models must NOT advertise antigravity-harness surface
    for retired_harness_id in ("gemini-3.8-flash", "gemini-4-argon", "gpt-oss-120b"):
        retired_spec = get_model_spec(retired_harness_id)
        assert retired_spec is not None, f"Historical model {retired_harness_id} missing from registry"
        assert "antigravity-harness" not in retired_spec.supported_surfaces


@pytest.mark.unit
def test_legacy_models_retained_for_historical_replay() -> None:
    """Verify legacy models remain in model_registry.py as deprecated/retired with pricing preserved."""
    legacy_models = [
        "gemini-3.7-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash-lite",
        "gemini-1.5-pro",
    ]
    for model_id in legacy_models:
        spec = get_model_spec(model_id)
        assert spec is not None, f"Legacy model {model_id} missing from registry"
        assert spec.status in ("deprecated", "retired")
        assert spec.replacement_model is not None
        assert get_model_spec(spec.replacement_model) is not None
        assert model_id in MODEL_PRICING_PER_MILLION


@pytest.mark.unit
def test_normalize_model_id_and_thinking_mode_resolution() -> None:
    """Verify provider/API prefixes normalize cleanly and thinking modes resolve deterministically."""
    assert normalize_model_id("google/gemini-3.8-flash") == "gemini-3.8-flash"
    assert normalize_model_id("models/gemini-4-neon") == "gemini-4-neon"
    assert normalize_model_id("meta/llama-3.3-70b-instruct-maas") == "meta/llama-3.3-70b-instruct-maas"

    assert compute_thinking_mode("google/gemini-3.8-flash") == "level"
    assert compute_thinking_mode("gemini-helium") == "level"
    assert compute_thinking_mode("gemini-helium-high") == "level"
    assert compute_thinking_mode("gemini-4-carbon") == "level"
    assert compute_thinking_mode("gemini-4.5-pro") == "level"
    assert compute_thinking_mode("gemini-3.7-flash") == "budget"
    assert compute_thinking_mode("gemini-2.5-flash-lite") == "budget"
    assert compute_thinking_mode("gemini-2.0-flash-lite") == "none"
    assert compute_thinking_mode("gemini-1.5-pro") == "none"


@pytest.mark.unit
def test_model_catalog_freshness_and_sunset_dates() -> None:
    """Offline Tier 2 Governance Gate: active presets & defaults must be active, unexpired, priced, and harness-aligned."""
    report = audit_model_catalog(horizon_days=30)
    errors = [i for i in report.issues if i.severity == "error"]
    assert report.passed, f"Model catalog freshness gate failed: {errors}"

    # Verify pricing table is derived directly from model_registry.py with zero drift
    registry_pricing = get_model_pricing_per_million()
    assert MODEL_PRICING_PER_MILLION == registry_pricing

    # Verify every active LLM profile model declares antigravity-harness and has pricing parity
    for profile in (CostProfile.FREE, CostProfile.ECONOMY, CostProfile.BALANCED, CostProfile.ULTRA):
        cfg = COST_PROFILES[profile]
        for model_id in (cfg.primary_model, cfg.escalation_model, cfg.triage_model):
            spec = get_model_spec(model_id)
            assert spec is not None
            assert spec.status == "active"
            assert "antigravity-harness" in spec.supported_surfaces
            assert model_id in MODEL_PRICING_PER_MILLION

    # Verify Settings defaults are active and harness-aligned
    for default_model in (
        settings.DEFAULT_SPECIALIST_MODEL,
        settings.DEFAULT_TRIAGE_MODEL,
        settings.DEFAULT_WORKER_MODEL,
    ):
        spec = get_model_spec(default_model)
        assert spec is not None
        assert spec.status == "active"
        assert "antigravity-harness" in spec.supported_surfaces


@pytest.mark.unit
def test_audit_catches_expired_imminent_inactive_unaligned_and_unpriced_models() -> None:
    """Negative gate checks: audit_model_catalog catches sunset, status, harness, and pricing violations."""
    base_cfg = COST_PROFILES[CostProfile.ECONOMY]

    # 1. Imminent sunset (gemini-2.5-flash-lite sunsets 2026-12-01; checking as of 2026-11-23 is 8 days away)
    imminent_profiles = {
        CostProfile.ECONOMY: base_cfg.model_copy(update={"triage_model": "gemini-2.5-flash-lite"}),
    }
    rep_imminent = audit_model_catalog(
        as_of=date(2026, 11, 23),
        horizon_days=30,
        profiles=imminent_profiles,
        default_models={},
    )
    assert not rep_imminent.passed
    codes = {i.code for i in rep_imminent.issues}
    assert "SUNSET_IMMINENT" in codes
    assert "INACTIVE_MODEL" in codes

    # 2. Already-expired sunset (gemini-2.0-flash-lite retired 2026-06-01)
    expired_profiles = {
        CostProfile.FREE: COST_PROFILES[CostProfile.FREE].model_copy(update={"primary_model": "gemini-2.0-flash-lite"}),
    }
    rep_expired = audit_model_catalog(
        as_of=date(2026, 11, 23),
        horizon_days=30,
        profiles=expired_profiles,
        default_models={},
    )
    assert not rep_expired.passed
    assert any(i.code == "SUNSET_EXPIRED" for i in rep_expired.issues)

    # 3. Active API model NOT aligned with antigravity-harness (gemini-3.5-flash-lite)
    unaligned_profiles: dict[CostProfile, CostProfileConfig] = {
        CostProfile.ECONOMY: base_cfg.model_copy(update={"triage_model": "gemini-3.5-flash-lite"}),
    }
    rep_unaligned = audit_model_catalog(
        as_of=date(2026, 11, 23),
        horizon_days=30,
        profiles=unaligned_profiles,
        default_models={},
    )
    assert not rep_unaligned.passed
    assert any(i.code == "HARNESS_UNALIGNED" for i in rep_unaligned.issues)

    # 4. Missing pricing entry
    rep_unpriced = audit_model_catalog(
        as_of=date(2026, 11, 23),
        horizon_days=30,
        profiles={CostProfile.FREE: COST_PROFILES[CostProfile.FREE]},
        default_models={},
        pricing_table={},
    )
    assert not rep_unpriced.passed
    assert any(i.code == "PRICING_MISSING" for i in rep_unpriced.issues)


@pytest.mark.unit
def test_cli_models_parser_shapes() -> None:
    """Verify CLI parser supports `credence models check [--live] [--json]`, `models list`, and `compare <url>`."""
    parser = build_parser()

    args_check = parser.parse_args(["models", "check"])
    assert args_check.command == "models"
    assert args_check.action == "check"
    assert args_check.live is False

    args_live = parser.parse_args(["models", "check", "--live", "--json", "--horizon-days", "45"])
    assert args_live.live is True
    assert args_live.json is True
    assert args_live.horizon_days == 45

    args_list = parser.parse_args(["models", "list"])
    assert args_list.action == "list"

    args_compare = parser.parse_args(["compare", "https://example.com/article"])
    assert args_compare.command == "compare"
    assert args_compare.url == "https://example.com/article"

    # P2-1: check & evaluate accept all 5 CostProfile values matching replay
    for prof in ("offline", "free", "economy", "balanced", "ultra"):
        chk = parser.parse_args(["check", "https://example.com", "--profile", prof])
        assert chk.profile == prof
        ev = parser.parse_args(["evaluate", "Sample prose", "--profile", prof])
        assert ev.profile == prof

    # Worker CLI defaults to active Antigravity-aligned Gemini model
    worker_args = parser.parse_args(["worker"])
    assert worker_args.model == "google/gemini-4-hydrogen"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cli_models_check_offline_and_live_mocked(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify `credence models check` offline default and optional --live Gemini API drift probe."""
    # Offline JSON check passes cleanly with zero network calls
    code_offline = await run_models_check_command(live=False, json_output=True)
    assert code_offline == 0
    out_offline = json.loads(capsys.readouterr().out)
    assert out_offline["passed"] is True
    assert out_offline["live_api_checked"] is False

    # Live check with mocked Gemini API + mocked live agy catalog surfacing a newly released model
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "models": [
            {"name": "models/gemini-4-hydrogen", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-helium", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-4-neon", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-4-carbon", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-4.5-krypton", "supportedGenerationMethods": ["generateContent"]},
        ]
    }
    mock_agy_models = [
        "gemini-4-hydrogen",
        "gemini-helium",
        "gemini-4-neon",
        "gemini-4-carbon",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
    ]
    with (
        patch("credence.cli.commands.models.resolve_provider_key", return_value="fake-gemini-key"),
        patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=mock_resp) as mock_get,
        patch("credence.cli.commands.models.shutil.which", return_value="/usr/bin/agy"),
        patch(
            "credence.cli.commands.models.fetch_live_agy_models", new_callable=AsyncMock, return_value=mock_agy_models
        ),
    ):
        code_live = await run_models_check_command(live=True, json_output=True)
        assert code_live == 0
        assert mock_get.await_count == 1
        out_live = json.loads(capsys.readouterr().out)
        assert out_live["live_api_checked"] is True
        assert out_live["live_agy_checked"] is True
        assert out_live["live_agy_missing_models"] == []
        assert "gemini-4.5-krypton" in out_live["live_new_models"]
        assert out_live["live_missing_models"] == []

    # Live check without configured API key or agy binary degrades gracefully without crashing
    with (
        patch("credence.cli.commands.models.resolve_provider_key", return_value=""),
        patch("credence.cli.commands.models.shutil.which", return_value=None),
    ):
        code_no_key = await run_models_check_command(live=True, json_output=True)
        assert code_no_key == 0
        out_no_key = json.loads(capsys.readouterr().out)
        assert out_no_key["live_api_checked"] is False
        assert out_no_key["live_error"] is not None
        assert out_no_key["live_agy_checked"] is False
        assert out_no_key["live_agy_error"] is not None

    # List command executes cleanly
    assert run_models_list_command(json_output=False) == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_parse_agy_models_and_live_agy_drift_and_sandbox_graceful_handling(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify agy stdout spinner/effort parsing, missing-model flagging, and read-only sandbox resilience."""
    raw_stdout = (
        "\r⠋ Loading models...\r⠙ Loading models...\r                         \r\n"
        "\r⠹ Fetching...\rgemini-4-neon-high            Gemini Neon (High)\n"
        "gemini-4-carbon-medium        Gemini Carbon (Medium)\n"
        "gemini-helium-high            Gemini Helium (High)\n"
        "gemini-4-hydrogen-low         Gemini Hydrogen (Low)\n"
        "claude-opus-5-5-high          Claude Opus 5.5 (High)\n"
        "claude-sonnet-5-5-medium      Claude Sonnet 5.5 (Medium)\n"
        "gemini-5-xenon-xhigh          Gemini Xenon (XHigh)\n"
    )
    parsed = parse_agy_models_output(raw_stdout)
    assert parsed == [
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "gemini-4-carbon",
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-5-xenon",
        "gemini-helium",
    ]

    new_models, missing_models = compute_agy_catalog_drift(parsed)
    assert "gemini-5-xenon" in new_models
    assert missing_models == []

    # Missing active profile model (e.g. gemini-4-neon rotated out of agy) fails live check with error
    partial_agy = ["gemini-4-hydrogen", "gemini-4-carbon", "gemini-helium"]
    with (
        patch("credence.cli.commands.models.resolve_provider_key", return_value=""),
        patch("credence.cli.commands.models.shutil.which", return_value="/usr/bin/agy"),
        patch("credence.cli.commands.models.fetch_live_agy_models", new_callable=AsyncMock, return_value=partial_agy),
    ):
        rc_missing = await run_models_check_command(live=True, json_output=True)
        assert rc_missing == 1
        out_missing = json.loads(capsys.readouterr().out)
        assert out_missing["passed"] is False
        assert out_missing["live_agy_checked"] is True
        assert "gemini-4-neon" in out_missing["live_agy_missing_models"]
        assert any(i["code"] == "LIVE_AGY_MODEL_MISSING" for i in out_missing["issues"])

    # Read-only sandbox failure (e.g. mkdir ... read-only file system) emits non-fatal warning
    sandbox_err = RuntimeError(
        "agy models failed (rc=1): Failed to start: mkdir /home/user/.gemini/antigravity-cli: read-only file system"
    )
    with (
        patch("credence.cli.commands.models.resolve_provider_key", return_value=""),
        patch("credence.cli.commands.models.shutil.which", return_value="/usr/bin/agy"),
        patch("credence.cli.commands.models.fetch_live_agy_models", new_callable=AsyncMock, side_effect=sandbox_err),
    ):
        rc_sandbox = await run_models_check_command(live=True, json_output=True)
        assert rc_sandbox == 0
        out_sandbox = json.loads(capsys.readouterr().out)
        assert out_sandbox["passed"] is True
        assert out_sandbox["live_agy_checked"] is False
        assert "read-only file system" in out_sandbox["live_agy_error"]
        assert any(i["code"] == "LIVE_AGY_PROBE_FAILED" and i["severity"] == "warning" for i in out_sandbox["issues"])


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_live_agy_models_subprocess_parsing_and_error_handling() -> None:
    """Verify fetch_live_agy_models parses real spinner output and reports non-zero sandbox exits cleanly."""
    ok_proc = MagicMock()
    ok_proc.returncode = 0
    ok_proc.communicate = AsyncMock(
        return_value=(
            b"\r\xe2\xa0\x8b Loading...\rgemini-4-neon-high  Gemini Neon (High)\ngemini-helium-high  Gemini Helium (High)\n",
            b"",
        )
    )
    with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=ok_proc):
        models = await fetch_live_agy_models(agy_bin="/usr/bin/agy")
        assert models == ["gemini-4-neon", "gemini-helium"]

    err_proc = MagicMock()
    err_proc.returncode = 1
    err_proc.communicate = AsyncMock(
        return_value=(b"", b"Failed to start: mkdir /home/user/.gemini/antigravity-cli: read-only file system\n")
    )
    with (
        patch("asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=err_proc),
        pytest.raises(RuntimeError, match="read-only file system"),
    ):
        await fetch_live_agy_models(agy_bin="/usr/bin/agy")

    with patch("shutil.which", return_value=None), pytest.raises(FileNotFoundError, match="not found on PATH"):
        await fetch_live_agy_models()
