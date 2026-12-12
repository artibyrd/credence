"""Hermetic unit tests for the domain-agnostic longitudinal audit replay engine and CLI.

Validates ($0.00 spend, zero network I/O, API-key env isolation):
- Strict default synthetic URL & dummy hash filtering (+ --include-synthetic opt-in).
- --venue auto local-first AntigravityCLIProvider routing & commercial API fallback.
- Profile-derived default spend cap (COST_PROFILES[profile].max_daily_budget_usd),
  pre-flight model_registry.py cost math, and hard SpendCapExceededError / mid-run halt.
- Tie-aware Spearman rank correlation & Plan 4 MATTR domain aggregation.
- Archived HTML snapshot resolution (full sha256 + prefix) & pure engine replay.
- Mk1 Eyeball delta flagging (|Delta| >= 15.0, band flip, grounding drop).
- Explicit HTTP_404 / BOT_WALL error tagging without score fabrication.
- CLI parser & command runner (dry-run JSON + Markdown output to tmp_path).
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Optional
from unittest.mock import patch

import pytest

from credence.cli.commands.replay import run_replay_command
from credence.cli.main import build_parser
from credence.config import COST_PROFILES, CostProfile
from credence.pipeline.adapters import AntigravityCLIProvider, BaseLLMProvider, GeminiProvider, LLMResponse
from credence.pipeline.replay import (
    BaselineRecord,
    SpendCapExceededError,
    compute_mk1_flags,
    compute_replay_cost_estimate,
    compute_spearman_rank_correlation,
    is_synthetic_record,
    load_baseline_records,
    render_replay_markdown,
    resolve_archived_snapshot,
    resolve_replay_provider,
    run_longitudinal_replay,
)

_VALID_SHA_A = "sha256:" + "a1b2c3d4" * 8
_VALID_SHA_B = "sha256:" + "f0e1d2c3" * 8
_VALID_SHA_C = "sha256:" + "9876abcd" * 8


class _StubReplayProvider(BaseLLMProvider):
    """Deterministic in-memory provider returning grounded findings for hermetic replay tests."""

    def __init__(
        self,
        model_name: str = "gemini-4-neon",
        *,
        violate_quote: Optional[str] = None,
        rule_id: str = "SPJ-3.1",
        severity: int = 5,
        prompt_tokens: int = 2000,
        completion_tokens: int = 400,
        thinking_tokens: int = 600,
    ) -> None:
        self.model_name = model_name
        self.violate_quote = violate_quote
        self.rule_id = rule_id
        self.severity = severity
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.thinking_tokens = thinking_tokens
        self.calls: int = 0

    def has_credentials(self) -> bool:
        return True

    async def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        thinking_budget: Optional[int] = None,
        temperature: float = 0.1,
        thinking_level: Optional[str] = None,
    ) -> LLMResponse:
        self.calls += 1
        # Satire triage prompt check
        if "satire" in prompt.lower() and "is_satire" in prompt.lower():
            return LLMResponse(
                text='{"is_satire": false, "confidence": 0.99, "classification": "NEWS_ARTICLE", "satire_cues_found": []}',
                prompt_tokens=self.prompt_tokens,
                completion_tokens=100,
                thinking_tokens=0,
                provider_name="stub",
                model_name=self.model_name,
            )

        if self.violate_quote and self.rule_id in prompt:
            payload = {
                "violations": [
                    {
                        "rule_id": self.rule_id,
                        "severity": self.severity,
                        "confidence": 0.95,
                        "quote_or_element": self.violate_quote,
                        "reasoning": "Deterministic grounded test finding.",
                    }
                ]
            }
            text = json.dumps(payload)
        else:
            text = '{"violations": []}'

        return LLMResponse(
            text=text,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            thinking_tokens=self.thinking_tokens,
            provider_name="stub",
            model_name=self.model_name,
        )


def _write_sample_baseline(tmp_path: Path) -> Path:
    reports = [
        {
            "url": "https://authentic-news.org/council-budget-2026",
            "title": "City Council Approves Water Infrastructure Bond",
            "byline": "Elena Vasquez",
            "content_sha256": _VALID_SHA_A,
            "suspicion_score": 12.0,
            "suspicion_density": 0.5,
            "classification": "CLEAN",
            "is_satire": False,
            "evaluation_model": "gemini-3.7-flash",
            "violations": [],
        },
        {
            "url": "https://authentic-news.org/sponsored-wellness-opening",
            "title": "New Laser Wellness Clinic Opens Downtown",
            "byline": "Staff",
            "content_sha256": _VALID_SHA_B,
            "suspicion_score": 74.0,
            "suspicion_density": 4.2,
            "classification": "DECEPTIVE",
            "is_satire": False,
            "evaluation_model": "gemini-3.7-flash",
            "violations": [{"rule_id": "SPJ-3.3"}],
        },
        {
            "url": "https://local-herald.com/synthetic-leak",
            "title": "Synthetic Fixture",
            "content_sha256": "sha256:aaaabbbbccccddddeeeeffff0000111122223333444455556666777788889999",
            "suspicion_score": 35.0,
            "classification": "LOW_SUSPICION",
            "evaluation_model": "gemini-3.7-flash",
            "violations": [],
        },
        {
            "url": "https://suspicious-promotions.fake/pop-up",
            "title": "Fake Domain",
            "content_sha256": _VALID_SHA_C,
            "suspicion_score": 92.5,
            "classification": "DECEPTIVE",
            "evaluation_model": "gemini-3.7-flash",
            "violations": [],
        },
        {
            "url": "https://authentic-news.org/dummy-hash-test",
            "title": "Dummy Hash Entry",
            "content_sha256": "sha256_dummy_rest_01",
            "suspicion_score": 55.0,
            "classification": "SUSPICIOUS",
            "evaluation_model": "gemini-3.7-flash",
            "violations": [],
        },
    ]
    baseline_path = tmp_path / "reports.json"
    baseline_path.write_text(json.dumps({"total_reports": len(reports), "reports": reports}), encoding="utf-8")
    return baseline_path


@pytest.mark.unit
def test_hermetic_unit_api_key_isolation() -> None:
    """Confirm v2.26.3 auto_hermetic_unit_env scrubs ambient commercial LLM keys."""
    for var in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        assert var not in os.environ


@pytest.mark.unit
def test_synthetic_url_and_dummy_hash_filtering(tmp_path: Path) -> None:
    """Strict default filtering removes fake TLDs, synthetic domains, and dummy hashes."""
    baseline = _write_sample_baseline(tmp_path)

    authentic, total, filtered = load_baseline_records(baseline_path=baseline)
    assert total == 5
    assert filtered == 3
    assert len(authentic) == 2
    assert all(r.domain == "authentic-news.org" for r in authentic)

    # Opt-in includes synthetic records
    all_recs, total_inc, filtered_inc = load_baseline_records(baseline_path=baseline, include_synthetic=True)
    assert total_inc == 5
    assert filtered_inc == 0
    assert len(all_recs) == 5

    # Sequential nibble dummy hash is also flagged as synthetic
    seq_rec = BaselineRecord(
        url="https://www.propublica.org/article/example-seq",
        domain="www.propublica.org",
        content_sha256="sha256:0a1b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef",
    )
    assert is_synthetic_record(seq_rec) is True


@pytest.mark.unit
def test_load_baseline_from_sqlite_and_urls_file(tmp_path: Path) -> None:
    """load_baseline_records supports SQLite baselines and targeted --urls-file overlays."""
    db_path = tmp_path / "baseline.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE snapshot (
            id INTEGER PRIMARY KEY, url TEXT, title TEXT, byline TEXT,
            content_sha256 TEXT, captured_at TEXT
        );
        CREATE TABLE audit (
            id INTEGER PRIMARY KEY, snapshot_id INTEGER, suspicion_score REAL,
            suspicion_density REAL, classification TEXT, is_satire INTEGER,
            evaluation_model TEXT, evaluation_method TEXT, audited_at TEXT
        );
        CREATE TABLE violation (id INTEGER PRIMARY KEY, audit_id INTEGER, rule_id TEXT);
        INSERT INTO snapshot VALUES (1, 'https://civic-journal.org/water-plan', 'Water Plan', 'Jane Doe',
            'sha256:a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4', '2026-09-01T00:00:00Z');
        INSERT INTO audit VALUES (1, 1, 18.5, 1.2, 'LOW_SUSPICION', 0, 'gemini-3.7-flash', 'llm_multi_agent', '2026-09-01T00:01:00Z');
        INSERT INTO violation VALUES (1, 1, 'SPJ-1.1');
        """
    )
    conn.commit()
    conn.close()

    urls_file = tmp_path / "cohort.txt"
    urls_file.write_text(
        "# targeted cohort\nhttps://civic-journal.org/water-plan\nhttps://civic-journal.org/new-story\n",
        encoding="utf-8",
    )

    recs, total, filtered = load_baseline_records(baseline_path=db_path, urls_file=urls_file)
    assert total == 2
    assert filtered == 0
    assert recs[0].suspicion_score == 18.5
    assert recs[0].rule_ids == ["SPJ-1.1"]
    assert recs[1].url == "https://civic-journal.org/new-story"
    assert recs[1].suspicion_score is None


@pytest.mark.unit
def test_venue_auto_routes_local_first_agy_and_api_fallback() -> None:
    """--venue auto prefers local AntigravityCLIProvider ($0.00) when agy is available."""
    with patch("credence.pipeline.adapters_antigravity.shutil.which", return_value="/usr/local/bin/agy"):
        provider, model_id, venue, billable = resolve_replay_provider(
            profile=CostProfile.BALANCED, venue="auto", model_override="gemini-4-neon"
        )
        assert isinstance(provider, AntigravityCLIProvider)
        assert model_id == "gemini-4-neon"
        assert venue == "agy"
        assert billable is False

    # Missing agy falls back to commercial API provider
    with patch("credence.pipeline.adapters_antigravity.shutil.which", return_value=None):
        provider, model_id, venue, billable = resolve_replay_provider(
            profile=CostProfile.BALANCED, venue="auto", model_override="gemini-4-neon"
        )
        assert isinstance(provider, GeminiProvider)
        assert venue == "api"
        assert billable is True

    # Explicit --venue api bypasses agy even when present
    with patch("credence.pipeline.adapters_antigravity.shutil.which", return_value="/usr/local/bin/agy"):
        provider, _, venue, billable = resolve_replay_provider(profile=CostProfile.BALANCED, venue="api")
        assert isinstance(provider, GeminiProvider)
        assert venue == "api"
        assert billable is True

    # Offline profile returns no provider and $0.00 billable
    provider, model_id, venue, billable = resolve_replay_provider(profile=CostProfile.OFFLINE, venue="auto")
    assert provider is None
    assert model_id == "offline-heuristic"
    assert venue == "offline"
    assert billable is False


@pytest.mark.unit
def test_profile_derived_cost_estimate_and_spend_cap_math() -> None:
    """compute_replay_cost_estimate derives pricing from model_registry.py and COST_PROFILES caps."""
    est_stage1 = compute_replay_cost_estimate(
        cohort_size=15, profile=CostProfile.BALANCED, venue="api", resolved_venue="api"
    )
    assert est_stage1.max_spend_usd == COST_PROFILES[CostProfile.BALANCED].max_daily_budget_usd == 0.50
    assert 0.20 <= est_stage1.billable_est_usd <= 0.40
    assert est_stage1.exceeds_cap is False

    # 80 articles on BALANCED exceeds $0.50 default cap on paid API
    est_stage2_default = compute_replay_cost_estimate(
        cohort_size=80, profile=CostProfile.BALANCED, venue="api", resolved_venue="api"
    )
    assert est_stage2_default.exceeds_cap is True
    assert 1.10 <= est_stage2_default.total_api_equivalent_est_usd <= 2.00

    # Explicit --max-spend-usd 3.00 allows Stage 2 on paid API
    est_stage2_override = compute_replay_cost_estimate(
        cohort_size=80,
        profile=CostProfile.BALANCED,
        venue="api",
        max_spend_usd=3.00,
        resolved_venue="api",
    )
    assert est_stage2_override.exceeds_cap is False

    # Local agy venue reports commercial API equivalent while keeping billable_est_usd at $0.00
    est_agy = compute_replay_cost_estimate(
        cohort_size=80, profile=CostProfile.BALANCED, venue="agy", resolved_venue="agy"
    )
    assert est_agy.billable_est_usd == 0.0
    assert est_agy.total_api_equivalent_est_usd > 1.0
    assert est_agy.exceeds_cap is False


@pytest.mark.unit
def test_spearman_rank_correlation_and_mk1_flags() -> None:
    """Verify tie-aware Spearman rho and Mk1 Eyeball delta flagging rules."""
    assert compute_spearman_rank_correlation([10.0, 20.0, 30.0, 40.0], [12.0, 25.0, 31.0, 45.0]) == 1.0
    assert compute_spearman_rank_correlation([10.0, 20.0, 30.0], [30.0, 20.0, 10.0]) == -1.0
    assert compute_spearman_rank_correlation([10.0], [10.0]) is None
    assert compute_spearman_rank_correlation([5.0, 5.0, 5.0], [1.0, 2.0, 3.0]) is None

    # Ties handled cleanly
    rho_ties = compute_spearman_rank_correlation([10.0, 10.0, 30.0, 50.0], [5.0, 8.0, 25.0, 60.0])
    assert rho_ties is not None and rho_ties > 0.9

    flagged, reasons = compute_mk1_flags(
        old_score=20.0,
        new_score=42.0,
        old_classification="LOW_SUSPICION",
        new_classification="SUSPICIOUS",
        grounding_rate=1.0,
    )
    assert flagged is True
    assert any("|Δ|=22.0" in r for r in reasons)
    assert any("band flip" in r for r in reasons)

    not_flagged, empty_reasons = compute_mk1_flags(
        old_score=10.0,
        new_score=14.0,
        old_classification="CLEAN",
        new_classification="CLEAN",
        grounding_rate=1.0,
    )
    assert not_flagged is False
    assert empty_reasons == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_snapshot_replay_and_live_error_tagging(tmp_path: Path) -> None:
    """Verify archived snapshot replay, grounded scoring, MATTR entropy, and explicit HTTP_404/BOT_WALL tags."""
    baseline = _write_sample_baseline(tmp_path)
    snap_dir = tmp_path / "snapshots"
    sha_dir = snap_dir / "sha256"
    sha_dir.mkdir(parents=True)

    # Save archived HTML for the first authentic article only
    quote = "Mayor secretly owns forty percent of the land parcel sold without public disclosure."
    html_body = (
        "<html><head><title>City Council Approves Water Infrastructure Bond</title></head>"
        f"<body><article><p>By Elena Vasquez.</p><p>{quote}</p>"
        "<p>Municipal engineers reviewed independent reservoir measurements across three aquifers "
        "before submitting the annual hydrological report to regional planners and auditors.</p>"
        "</article></body></html>"
    )
    (sha_dir / f"{_VALID_SHA_A.removeprefix('sha256:')}.html").write_text(html_body, encoding="utf-8")

    # Verify resolve_archived_snapshot works directly (both by SHA-256 and canonical URL fallback)
    rec_a = BaselineRecord(
        url="https://authentic-news.org/council-budget-2026",
        domain="authentic-news.org",
        content_sha256=_VALID_SHA_A,
    )
    resolved = resolve_archived_snapshot(rec_a, snapshot_dir=snap_dir)
    assert resolved is not None
    assert quote in resolved.extracted.clean_text

    # Canonical URL fallback matches archived DOM even when baseline hash differs
    canon_html = (
        '<html><head><link rel="canonical" href="https://authentic-news.org/canon-only-story/">'
        "<title>Canonical Match</title></head><body><p>Body text for canonical snapshot lookup.</p></body></html>"
    )
    (sha_dir / "deadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef.html").write_text(
        canon_html, encoding="utf-8"
    )
    rec_canon = BaselineRecord(
        url="https://authentic-news.org/canon-only-story",
        domain="authentic-news.org",
        content_sha256="sha256:" + "11223344" * 8,
    )
    resolved_canon = resolve_archived_snapshot(rec_canon, snapshot_dir=snap_dir)
    assert resolved_canon is not None
    assert "canonical snapshot lookup" in resolved_canon.extracted.clean_text

    # Stub live fetcher returns HTTP_404 for the second article (which has no archived snapshot)
    async def _fake_fetcher(url: str):
        return None, "HTTP_404", "HTTP 404"

    stub = _StubReplayProvider(model_name="gemini-4-neon", violate_quote=quote, rule_id="SPJ-3.1", severity=5)
    result = await run_longitudinal_replay(
        baseline_path=baseline,
        source_mode="auto",
        venue="agy",
        profile=CostProfile.BALANCED,
        snapshot_dir=snap_dir,
        provider_override=stub,
        live_fetcher=_fake_fetcher,
    )

    assert result.selected_count == 2
    assert result.filtered_synthetic_count == 3
    assert result.snapshot_hit_count == 1
    assert result.evaluated_count == 1
    assert result.failed_count == 1
    assert result.overall_grounding_rate == 1.0
    assert result.actual_billable_spend_usd == 0.0
    assert result.api_equivalent_spend_usd > 0.0

    first = result.article_deltas[0]
    second = result.article_deltas[1]
    assert first.source_mode == "snapshot"
    assert first.fetch_status == "OK"
    assert first.new_score is not None and first.new_score > 30.0
    assert "SPJ-3.1" in first.added_rules
    assert first.mk1_flagged is True

    assert second.source_mode == "live"
    assert second.fetch_status == "HTTP_404"
    assert second.new_score is None

    # Domain aggregate preserves Plan 4 MATTR fields and does not pollute average with failed article
    assert len(result.domain_aggregates) == 1
    dom = result.domain_aggregates[0]
    assert dom.evaluated_count == 1
    assert dom.failed_count == 1
    assert dom.new_mean_suspicion == first.new_score
    assert 0.0 <= dom.h_penalized <= 1.0
    assert dom.is_astroturf_flagged is False

    md = render_replay_markdown(result)
    assert "Per-Domain Aggregate Comparison" in md
    assert "HTTP_404" in md
    assert "+SPJ-3.1" in md


@pytest.mark.unit
@pytest.mark.asyncio
async def test_spend_cap_aborts_before_paid_api_dispatch(tmp_path: Path) -> None:
    """Exceeding --max-spend-usd on --venue api raises SpendCapExceededError before any LLM call."""
    baseline = _write_sample_baseline(tmp_path)
    stub = _StubReplayProvider(model_name="gemini-4-neon")

    with pytest.raises(SpendCapExceededError):
        await run_longitudinal_replay(
            baseline_path=baseline,
            source_mode="auto",
            venue="api",
            profile=CostProfile.ULTRA,
            max_spend_usd=0.01,
            snapshot_dir=tmp_path / "empty_snaps",
            provider_override=stub,
        )
    assert stub.calls == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cli_parser_and_dry_run_command(tmp_path: Path) -> None:
    """CLI parses all replay flags and --dry-run writes JSON + Markdown at $0.00 spend."""
    baseline = _write_sample_baseline(tmp_path)
    out_json = tmp_path / "delta.json"
    out_md = tmp_path / "delta.md"

    parser = build_parser()
    args = parser.parse_args(
        [
            "replay",
            "--baseline",
            str(baseline),
            "--domain",
            "authentic-news.org",
            "--source",
            "auto",
            "--venue",
            "auto",
            "--profile",
            "balanced",
            "--model",
            "gemini-4-neon",
            "--max-spend-usd",
            "1.50",
            "--limit",
            "5",
            "--dry-run",
            "--output",
            str(out_json),
            "--markdown-out",
            str(out_md),
        ]
    )
    assert args.command == "replay"
    assert args.domains == ["authentic-news.org"]
    assert args.venue == "auto"
    assert args.model == "gemini-4-neon"
    assert args.max_spend_usd == 1.50
    assert args.dry_run is True

    rc = await run_replay_command(
        baseline=str(baseline),
        domains=["authentic-news.org"],
        source="auto",
        venue="auto",
        profile="balanced",
        model="gemini-4-neon",
        max_spend_usd=1.50,
        limit=5,
        dry_run=True,
        output=str(out_json),
        markdown_out=str(out_md),
        snapshot_dir=str(tmp_path / "no_snaps"),
    )
    assert rc == 0
    assert out_json.exists()
    assert out_md.exists()

    parsed = json.loads(out_json.read_text(encoding="utf-8"))
    assert parsed["dry_run"] is True
    assert parsed["selected_count"] == 2
    assert parsed["filtered_synthetic_count"] == 3
    assert parsed["actual_billable_spend_usd"] == 0.0
    assert parsed["cost_estimate"]["max_spend_usd"] == 1.50
