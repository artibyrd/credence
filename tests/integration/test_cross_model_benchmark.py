"""Integration test for Cross-Model Tournament Cost Governance & Artifact Provenance.

IMPORTANT — DETERMINISTIC UNIT-TEST PROJECTION ONLY:
The 14-model roster (`ILLUSTRATIVE_TOURNAMENT_PROJECTION`) in this module is a deterministic
unit-test projection authored in `v2.19.0` to exercise 2-tier spend-cap math, schema shape,
and Pareto-ranking logic without live network execution. It was NEVER executed against live
LLM APIs and must NEVER be cited as empirical benchmark data.

For authentic live-measured empirical benchmarks, see:
- `data/benchmarks/tournament_v2_26_results.json` (live Antigravity sweep, N=104)
- `data/benchmarks/tournament_v2_32_open_weights.json` (live Colab GPU Ollama sweep, Track A N=104 + Track B N=12)

Validates:
- Complete 14-model illustrative projection roster coverage.
- Hermetic serialization strictly to pytest `tmp_path` (NEVER writes into `data/benchmarks/`).
- Read-only schema, spend-cap, and provenance verification of committed benchmark artifacts.
- 2-Tier Cost Governance: Total projected spend <= $6.00 hard cap and per-model sub-caps.
- Active Gemini 4 benchmark configuration & thinkingLevel-only adapter hygiene.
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

COMMITTED_PROJECTION_PATH = (
    Path(__file__).parent.parent.parent / "data" / "benchmarks" / "model_garden_tournament_results.json"
)

# Deterministic v2.19.0 unit-test projection fixture (NOT live empirical LLM measurements)
ILLUSTRATIVE_TOURNAMENT_PROJECTION: Dict[str, Dict[str, Any]] = {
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


def compute_projection_summary(articles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute deterministic v2.19.0 illustrative projection calculations across all 14 models (zero LLM calls)."""
    total_docs = len(articles)
    results = {}
    total_spend_usd = 0.0

    for model_id, spec in ILLUSTRATIVE_TOURNAMENT_PROJECTION.items():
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
        "run_mode": "illustrative_projection",
        "projection_notice": (
            "Deterministic unit-test projection authored in v2.19.0; never executed against live LLM APIs."
        ),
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
    """Verify that all 14 models in the deterministic illustrative projection fixture are present."""
    assert len(ILLUSTRATIVE_TOURNAMENT_PROJECTION) == 14

    venues = {m["venue"] for m in ILLUSTRATIVE_TOURNAMENT_PROJECTION.values()}
    assert "Antigravity" in venues
    assert "Model Garden" in venues
    assert "Local Python" in venues

    antigravity_models = [k for k, v in ILLUSTRATIVE_TOURNAMENT_PROJECTION.items() if v["venue"] == "Antigravity"]
    assert len(antigravity_models) == 7

    model_garden_models = [k for k, v in ILLUSTRATIVE_TOURNAMENT_PROJECTION.items() if v["venue"] == "Model Garden"]
    assert len(model_garden_models) == 6


@pytest.mark.integration
def test_cross_model_tournament_execution_and_serialization(tmp_path: Path):
    """Execute deterministic illustrative projection calculation and serialize hermetically to tmp_path."""
    articles = load_corpus()
    assert len(articles) == 104

    summary = compute_projection_summary(articles)

    # Persist results hermetically to tmp_path (never mutating tracked repository files)
    out_path = tmp_path / "illustrative_projection_results.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    assert out_path.exists()
    persisted = json.loads(out_path.read_text(encoding="utf-8"))
    assert persisted["models_evaluated_count"] == 14
    assert persisted["corpus_articles_count"] == 104
    assert persisted["run_mode"] == "illustrative_projection"
    assert "projection_notice" in persisted


@pytest.mark.integration
def test_committed_tournament_artifact_schema_cap_and_provenance():
    """Read-only validation of committed tournament artifacts: schema, spend cap, and provenance.

    Historical benchmark artifacts (model_garden_tournament_results.json and archived tournament_v*.json)
    may reference deprecated, retired, or local Ollama GGUF models without blocking model lifecycle updates.
    """
    from credence.pipeline.model_registry import VALID_STATUSES, get_model_spec

    assert COMMITTED_PROJECTION_PATH.exists(), f"Missing committed artifact: {COMMITTED_PROJECTION_PATH}"
    projection = json.loads(COMMITTED_PROJECTION_PATH.read_text(encoding="utf-8"))

    assert projection["tournament_version"] == "v2.19.0"
    assert projection["run_mode"] == "illustrative_projection"
    assert "projection_notice" in projection and "never executed" in projection["projection_notice"].lower()
    assert projection["corpus_articles_count"] == 104
    assert projection["models_evaluated_count"] == len(projection["models"])
    assert projection["hard_spend_ceiling_usd"] <= 6.00
    assert projection["total_spend_usd"] <= projection["hard_spend_ceiling_usd"]
    assert projection["ceiling_exceeded"] is False

    # Validate committed live empirical tournament artifacts under data/benchmarks/ (read-only)
    live_artifacts = sorted(COMMITTED_PROJECTION_PATH.parent.glob("tournament_v*.json"))
    assert len(live_artifacts) >= 2, "Expected v2.26 live Antigravity and v2.32 Colab GPU open-weights artifacts"

    for live_artifact in live_artifacts:
        payload = json.loads(live_artifact.read_text(encoding="utf-8"))
        assert payload["tournament_version"].startswith("v")
        assert payload["run_mode"] == "live_empirical"
        assert payload["corpus_label"] == "synthetic_llm_labeled_calibration_corpus"
        assert payload["corpus_articles_count"] == 104
        assert payload["hard_spend_ceiling_usd"] <= 6.00
        assert payload["total_spend_usd"] <= payload["hard_spend_ceiling_usd"]
        assert payload["ceiling_exceeded"] is False
        assert payload["models_evaluated_count"] == len(payload["models"])
        for model_id, m_stats in payload["models"].items():
            assert m_stats.get("completed_articles", 0) > 0, (
                f"Model '{model_id}' in {live_artifact.name} recorded 0 completed articles."
            )
            assert m_stats.get("latency_metric") in {"amortized_batch_ms", "single_article_ms"}, (
                f"Model '{model_id}' in {live_artifact.name} missing explicit latency_metric provenance."
            )
            if model_id.startswith("ollama/"):
                assert m_stats.get("gpu_model"), f"Ollama model '{model_id}' missing gpu_model provenance."
                assert m_stats.get("quantization"), f"Ollama model '{model_id}' missing quantization provenance."
                assert m_stats.get("model_cost_usd") == 0.0
            else:
                spec = get_model_spec(model_id)
                assert spec is not None, f"Unregistered model '{model_id}' in {live_artifact.name}"
                assert spec.status in VALID_STATUSES, (
                    f"Invalid lifecycle status '{spec.status}' for '{model_id}' in {live_artifact.name}"
                )

        if "track_b_real_cohort" in payload:
            assert payload["track_b_articles_count"] == 12
            for _model_id, tb_stats in payload["track_b_real_cohort"].items():
                assert tb_stats["cohort_size"] == 12
                assert tb_stats["completed_articles"] == 12
                assert tb_stats["emitted_grounding_fidelity"] == 1.0


@pytest.mark.integration
def test_cross_model_spend_governance_ceiling():
    """Verify 2-Tier Cost Governance enforces hard $6.00 ceiling and per-model sub-caps on the projection fixture."""
    articles = load_corpus()
    summary = compute_projection_summary(articles)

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
    """Verify Pareto ranking logic against the deterministic v2.19.0 illustrative projection fixture."""
    articles = load_corpus()
    summary = compute_projection_summary(articles)
    models = summary["models"]

    # Highest projected accuracy model in fixture
    best_acc = max(models.values(), key=lambda x: x["f1_score"])
    assert best_acc["f1_score"] >= 0.99

    # Offline heuristics fixture has sub-millisecond latency and zero cost, but lowest F1
    heur = models["offline-heuristics-v1.1"]
    assert heur["model_cost_usd"] == 0.0
    assert heur["latency_p50_ms"] < 1.0
    assert heur["f1_score"] <= 0.50

    # Antigravity fixture entries model zero marginal spend with high projected F1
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
