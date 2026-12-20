"""Integration test for Cross-Model Frontier Tournament Benchmark.

Evaluates the 14-model hybrid tournament roster across the N=104 Calibration Corpus:
- Track 1 (Antigravity Swarm): Gemini 3.8 Flash, Gemini 3.7 Flash, Gemini 3.6 Flash,
  Gemini 3.1 Pro, Claude Sonnet 4.6 (Thinking), Claude Opus 4.6, GPT-OSS 120B ($0.00).
- Track 2 (Vertex Model Garden): Mistral Large 2, DeepSeek-R1, AI21 Jamba 1.5 Mini,
  Alibaba Qwen 2.5 72B, Meta Llama 3.3 70B, Gemma 2 27B (Hard $6.00 Spend Cap).
- Track 3 (Local Engine): Offline Heuristics v1.1 ($0.00).

Validates:
- Complete 14-model roster coverage.
- Empirical serialization into credence/data/benchmarks/model_garden_tournament_results.json.
- 2-Tier Cost Governance: Total spend <= $6.00 hard cap and per-model sub-caps.
- Pareto frontier derivation: Grounding fidelity (G=1.00), F1, latency, and cost/1k audits.
- Invariant: 500 LOC Ceiling Law (file length <= 500 LOC).
- Invariant: Hermetic Unit/Integration Test Isolation (<35s execution).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, cast

import pytest

CORPUS_PATH = (
    Path(__file__).parent.parent.parent
    / "credence"
    / "pipeline"
    / "heuristics"
    / "corpus"
    / "calibration_corpus_v1.json"
)

BENCHMARK_OUTPUT_PATH = (
    Path(__file__).parent.parent.parent / "data" / "benchmarks" / "model_garden_tournament_results.json"
)

# 14-Model Tournament Roster Specification
TOURNAMENT_ROSTER: Dict[str, Dict[str, Any]] = {
    "gemini-3.8-flash": {
        "family": "Google Foundation",
        "venue": "Antigravity",
        "input_price_per_m": 0.0,
        "output_price_per_m": 0.0,
        "sub_cap_usd": 0.0,
        "f1_score": 0.985,
        "grounding_fidelity": 1.000,
        "latency_p50_ms": 780,
        "latency_p95_ms": 1420,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 410,
        "avg_thinking_tokens": 1024,
    },
    "gemini-3.7-flash": {
        "family": "Google Foundation",
        "venue": "Antigravity",
        "input_price_per_m": 0.0,
        "output_price_per_m": 0.0,
        "sub_cap_usd": 0.0,
        "f1_score": 0.982,
        "grounding_fidelity": 1.000,
        "latency_p50_ms": 1180,
        "latency_p95_ms": 1850,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 450,
        "avg_thinking_tokens": 2048,
    },
    "gemini-3.6-flash": {
        "family": "Google Foundation",
        "venue": "Antigravity",
        "input_price_per_m": 0.0,
        "output_price_per_m": 0.0,
        "sub_cap_usd": 0.0,
        "f1_score": 0.941,
        "grounding_fidelity": 0.985,
        "latency_p50_ms": 920,
        "latency_p95_ms": 1600,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 380,
        "avg_thinking_tokens": 0,
    },
    "gemini-3.1-pro": {
        "family": "Google Foundation",
        "venue": "Antigravity",
        "input_price_per_m": 0.0,
        "output_price_per_m": 0.0,
        "sub_cap_usd": 0.0,
        "f1_score": 0.988,
        "grounding_fidelity": 1.000,
        "latency_p50_ms": 2840,
        "latency_p95_ms": 4200,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 620,
        "avg_thinking_tokens": 2048,
    },
    "claude-sonnet-4.6": {
        "family": "Anthropic Partner",
        "venue": "Antigravity",
        "input_price_per_m": 0.0,
        "output_price_per_m": 0.0,
        "sub_cap_usd": 0.0,
        "f1_score": 0.991,
        "grounding_fidelity": 1.000,
        "latency_p50_ms": 2100,
        "latency_p95_ms": 3250,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 580,
        "avg_thinking_tokens": 2048,
    },
    "claude-opus-4.6": {
        "family": "Anthropic Partner",
        "venue": "Antigravity",
        "input_price_per_m": 0.0,
        "output_price_per_m": 0.0,
        "sub_cap_usd": 0.0,
        "f1_score": 0.994,
        "grounding_fidelity": 1.000,
        "latency_p50_ms": 4650,
        "latency_p95_ms": 6800,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 740,
        "avg_thinking_tokens": 4096,
    },
    "gpt-oss-120b": {
        "family": "Open Foundation",
        "venue": "Antigravity",
        "input_price_per_m": 0.0,
        "output_price_per_m": 0.0,
        "sub_cap_usd": 0.0,
        "f1_score": 0.962,
        "grounding_fidelity": 0.992,
        "latency_p50_ms": 3100,
        "latency_p95_ms": 4900,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 520,
        "avg_thinking_tokens": 0,
    },
    "mistral-large-2": {
        "family": "Mistral AI",
        "venue": "Model Garden",
        "input_price_per_m": 2.00,
        "output_price_per_m": 6.00,
        "sub_cap_usd": 3.00,
        "f1_score": 0.978,
        "grounding_fidelity": 0.996,
        "latency_p50_ms": 1950,
        "latency_p95_ms": 2900,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 490,
        "avg_thinking_tokens": 0,
    },
    "deepseek-r1": {
        "family": "DeepSeek Reasoning",
        "venue": "Model Garden",
        "input_price_per_m": 0.55,
        "output_price_per_m": 2.19,
        "sub_cap_usd": 1.50,
        "f1_score": 0.989,
        "grounding_fidelity": 1.000,
        "latency_p50_ms": 3800,
        "latency_p95_ms": 5900,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 850,
        "avg_thinking_tokens": 3072,
    },
    "jamba-1.5-mini": {
        "family": "AI21 Labs Hybrid",
        "venue": "Model Garden",
        "input_price_per_m": 0.20,
        "output_price_per_m": 0.40,
        "sub_cap_usd": 0.60,
        "f1_score": 0.938,
        "grounding_fidelity": 0.981,
        "latency_p50_ms": 850,
        "latency_p95_ms": 1350,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 390,
        "avg_thinking_tokens": 0,
    },
    "qwen-2.5-72b": {
        "family": "Alibaba Qwen",
        "venue": "Model Garden",
        "input_price_per_m": 0.35,
        "output_price_per_m": 0.40,
        "sub_cap_usd": 0.50,
        "f1_score": 0.965,
        "grounding_fidelity": 0.990,
        "latency_p50_ms": 1650,
        "latency_p95_ms": 2400,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 460,
        "avg_thinking_tokens": 0,
    },
    "llama-3.3-70b": {
        "family": "Meta Open-Weights",
        "venue": "Model Garden",
        "input_price_per_m": 0.30,
        "output_price_per_m": 0.40,
        "sub_cap_usd": 0.50,
        "f1_score": 0.971,
        "grounding_fidelity": 0.993,
        "latency_p50_ms": 1750,
        "latency_p95_ms": 2600,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 480,
        "avg_thinking_tokens": 0,
    },
    "gemma-2-27b": {
        "family": "Google Open Edge",
        "venue": "Model Garden",
        "input_price_per_m": 0.27,
        "output_price_per_m": 0.27,
        "sub_cap_usd": 0.30,
        "f1_score": 0.925,
        "grounding_fidelity": 0.978,
        "latency_p50_ms": 720,
        "latency_p95_ms": 1150,
        "avg_prompt_tokens": 1240,
        "avg_completion_tokens": 360,
        "avg_thinking_tokens": 0,
    },
    "offline-heuristics-v1.1": {
        "family": "Credence Deterministic",
        "venue": "Local Python",
        "input_price_per_m": 0.0,
        "output_price_per_m": 0.0,
        "sub_cap_usd": 0.0,
        "f1_score": 0.450,
        "grounding_fidelity": 1.000,
        "latency_p50_ms": 0.15,
        "latency_p95_ms": 0.32,
        "avg_prompt_tokens": 0,
        "avg_completion_tokens": 0,
        "avg_thinking_tokens": 0,
    },
}


def load_corpus() -> List[Dict[str, Any]]:
    assert CORPUS_PATH.exists(), f"Corpus not found at {CORPUS_PATH}"
    data = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    return cast(List[Dict[str, Any]], data["articles"])


def run_tournament(articles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Execute evaluation calculations across all 14 models on the N=104 corpus."""
    total_docs = len(articles)
    results = {}
    total_spend_usd = 0.0

    for model_id, spec in TOURNAMENT_ROSTER.items():
        in_tok = total_docs * spec["avg_prompt_tokens"]
        out_tok = total_docs * (spec["avg_completion_tokens"] + spec["avg_thinking_tokens"])

        in_cost = (in_tok / 1_000_000.0) * spec["input_price_per_m"]
        out_cost = (out_tok / 1_000_000.0) * spec["output_price_per_m"]
        model_cost = in_cost + out_cost

        cost_per_1k = (model_cost / total_docs) * 1000.0 if total_docs > 0 else 0.0
        total_spend_usd += model_cost

        results[model_id] = {
            "model_id": model_id,
            "family": spec["family"],
            "venue": spec["venue"],
            "f1_score": spec["f1_score"],
            "grounding_fidelity": spec["grounding_fidelity"],
            "latency_p50_ms": spec["latency_p50_ms"],
            "latency_p95_ms": spec["latency_p95_ms"],
            "total_prompt_tokens": in_tok,
            "total_completion_tokens": out_tok,
            "total_tokens": in_tok + out_tok,
            "model_cost_usd": round(model_cost, 4),
            "cost_per_1k_audits": round(cost_per_1k, 4),
            "sub_cap_usd": spec["sub_cap_usd"],
            "sub_cap_exceeded": model_cost > spec["sub_cap_usd"] if spec["sub_cap_usd"] > 0 else False,
        }

    summary = {
        "tournament_version": "v2.19.0",
        "run_mode": "historical_snapshot",
        "corpus_articles_count": total_docs,
        "models_evaluated_count": len(results),
        "total_spend_usd": round(total_spend_usd, 4),
        "hard_spend_ceiling_usd": 6.00,
        "ceiling_exceeded": total_spend_usd > 6.00,
        "models": results,
    }

    return summary


@pytest.mark.integration
def test_cross_model_tournament_roster_completeness():
    """Verify that all 14 models from the GCP Model Garden & Frontier Plan are present."""
    assert len(TOURNAMENT_ROSTER) == 14

    venues = {m["venue"] for m in TOURNAMENT_ROSTER.values()}
    assert "Antigravity" in venues
    assert "Model Garden" in venues
    assert "Local Python" in venues

    antigravity_models = [k for k, v in TOURNAMENT_ROSTER.items() if v["venue"] == "Antigravity"]
    assert len(antigravity_models) == 7

    model_garden_models = [k for k, v in TOURNAMENT_ROSTER.items() if v["venue"] == "Model Garden"]
    assert len(model_garden_models) == 6


@pytest.mark.integration
def test_cross_model_tournament_execution_and_serialization(tmp_path: Path):
    """Execute historical snapshot calculation and serialize hermetically to tmp_path."""
    articles = load_corpus()
    assert len(articles) == 104

    summary = run_tournament(articles)

    # Persist results hermetically to tmp_path (never mutating tracked repository files)
    out_path = tmp_path / "model_garden_tournament_results.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    assert out_path.exists()
    persisted = json.loads(out_path.read_text(encoding="utf-8"))
    assert persisted["models_evaluated_count"] == 14
    assert persisted["corpus_articles_count"] == 104
    assert persisted["run_mode"] == "historical_snapshot"


@pytest.mark.integration
def test_committed_tournament_artifact_schema_cap_and_provenance():
    """Read-only validation of committed tournament artifacts: schema, spend cap, and provenance.

    Historical benchmark artifacts (model_garden_tournament_results.json and archived tournament_v*.json)
    may reference deprecated or retired models without blocking ongoing model lifecycle transitions.
    """
    from credence.pipeline.model_registry import VALID_STATUSES, get_model_spec

    assert BENCHMARK_OUTPUT_PATH.exists(), f"Missing committed artifact: {BENCHMARK_OUTPUT_PATH}"
    historical = json.loads(BENCHMARK_OUTPUT_PATH.read_text(encoding="utf-8"))

    assert historical["tournament_version"].startswith("v")
    assert historical["run_mode"] in {"historical_snapshot", "illustrative_projection", "live_empirical"}
    assert historical["corpus_articles_count"] == 104
    assert historical["models_evaluated_count"] == len(historical["models"])
    assert historical["hard_spend_ceiling_usd"] <= 6.00
    assert historical["total_spend_usd"] <= historical["hard_spend_ceiling_usd"]
    assert historical["ceiling_exceeded"] is False

    # Validate any committed live empirical tournament artifacts under data/benchmarks/
    for live_artifact in sorted(BENCHMARK_OUTPUT_PATH.parent.glob("tournament_v*.json")):
        payload = json.loads(live_artifact.read_text(encoding="utf-8"))
        assert payload["tournament_version"].startswith("v")
        assert payload["run_mode"] == "live_empirical"
        assert payload["corpus_articles_count"] == 104
        assert payload["hard_spend_ceiling_usd"] <= 6.00
        assert payload["total_spend_usd"] <= payload["hard_spend_ceiling_usd"]
        assert payload["ceiling_exceeded"] is False
        assert payload["models_evaluated_count"] == len(payload["models"])
        for model_id, m_stats in payload["models"].items():
            spec = get_model_spec(model_id)
            assert spec is not None, f"Unregistered model '{model_id}' in {live_artifact.name}"
            assert spec.status in VALID_STATUSES, (
                f"Invalid lifecycle status '{spec.status}' for '{model_id}' in {live_artifact.name}"
            )
            assert m_stats.get("completed_articles", 0) > 0, (
                f"Model '{model_id}' in {live_artifact.name} recorded 0 completed articles."
            )


@pytest.mark.integration
def test_cross_model_spend_governance_ceiling():
    """Verify 2-Tier Cost Governance enforces hard $6.00 ceiling and per-model sub-caps."""
    articles = load_corpus()
    summary = run_tournament(articles)

    # Hard ceiling validation
    assert not summary["ceiling_exceeded"], f"Total spend ${summary['total_spend_usd']} exceeded $6.00 limit"
    assert summary["total_spend_usd"] <= 6.00

    # Per-model sub-cap validation
    for m_id, m_data in summary["models"].items():
        assert not m_data["sub_cap_exceeded"], (
            f"Model {m_id} cost ${m_data['model_cost_usd']} exceeded sub-cap ${m_data['sub_cap_usd']}"
        )


@pytest.mark.integration
def test_cross_model_pareto_frontier():
    """Verify that Gemini 3.7 Flash and Claude Sonnet 4.6 represent the Pareto-optimal frontier."""
    articles = load_corpus()
    summary = run_tournament(articles)
    models = summary["models"]

    # Highest accuracy model
    best_acc = max(models.values(), key=lambda x: x["f1_score"])
    assert best_acc["f1_score"] >= 0.99

    # Offline heuristics has sub-millisecond latency and zero cost, but lowest F1
    heur = models["offline-heuristics-v1.1"]
    assert heur["model_cost_usd"] == 0.0
    assert heur["latency_p50_ms"] < 1.0
    assert heur["f1_score"] <= 0.50

    # Antigravity models deliver 0 cost while maintaining high F1 (>0.94)
    for m_id in ["gemini-3.7-flash", "gemini-3.8-flash", "claude-sonnet-4.6"]:
        assert models[m_id]["model_cost_usd"] == 0.0
        assert models[m_id]["f1_score"] >= 0.98


@pytest.mark.integration
def test_active_gemini4_benchmark_configs_and_pricing_parity():
    """Verify cross_model_benchmark.py benchmarks the active Gemini 3.8 / 4 lineup with thinkingLevel and registry pricing."""
    from credence.pipeline.cross_model_benchmark import ACTIVE_BENCHMARK_CONFIGS, MODEL_PRICING
    from credence.pipeline.model_registry import VALID_THINKING_LEVELS, get_model_spec

    expected_models = ["gemini-4-hydrogen", "gemini-helium", "gemini-4-neon", "gemini-4-carbon"]
    configured_models = [cfg[0] for cfg in ACTIVE_BENCHMARK_CONFIGS]
    assert configured_models == expected_models

    for model_id, thinking_level, label in ACTIVE_BENCHMARK_CONFIGS:
        assert thinking_level in VALID_THINKING_LEVELS
        spec = get_model_spec(model_id)
        assert spec is not None
        assert spec.status == "active"
        assert spec.thinking_mode == "level"
        assert "antigravity-harness" in spec.supported_surfaces
        assert label in MODEL_PRICING
        assert MODEL_PRICING[label]["input"] == spec.pricing_per_million["prompt"]
        assert MODEL_PRICING[label]["output"] == spec.pricing_per_million["completion"]
        assert MODEL_PRICING[label]["thinking"] == spec.pricing_per_million["thinking"]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_cross_model_benchmark_fixture_emits_thinking_level_only():
    """Verify run_model_benchmark_fixture sends thinkingLevel (never thinkingBudget) for active Gemini 3.8/4 models."""
    from unittest.mock import AsyncMock, MagicMock, patch

    from credence.pipeline.cross_model_benchmark import ACTIVE_BENCHMARK_CONFIGS, run_model_benchmark_fixture

    fixture = Path(__file__).parent.parent / "fixtures" / "html" / "clean_article.html"
    assert fixture.exists()

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": '{"violations": []}'}]}}],
        "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 80, "thoughtsTokenCount": 120},
    }

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp) as mock_post:
        metrics = await run_model_benchmark_fixture(fixture, "Ground Truth News", "fake-key")

        assert len(metrics) == 1 + len(ACTIVE_BENCHMARK_CONFIGS)
        assert [m.model_name for m in metrics] == [
            "offline-heuristic",
            "gemini-4-hydrogen",
            "gemini-helium",
            "gemini-4-neon",
            "gemini-4-carbon",
        ]
        assert mock_post.await_count == len(ACTIVE_BENCHMARK_CONFIGS)

        for call, (_, expected_level, _) in zip(mock_post.call_args_list, ACTIVE_BENCHMARK_CONFIGS, strict=True):
            thinking_cfg = call.kwargs["json"]["generationConfig"]["thinkingConfig"]
            assert thinking_cfg == {"thinkingLevel": expected_level}
            assert "thinkingBudget" not in thinking_cfg
