"""Hermetic unit tests for the multi-provider cross-model benchmark harness.

Validates ($0.00 spend, zero network I/O):
- Multi-provider adapter routing via resolve_provider_for_model.
- Strict thinkingLevel-only enforcement (never thinkingBudget) on Gemini 3.8 & Gemini 4.
- Hard spend-cap enforcement before request dispatch (sequential & concurrent).
- --dry-run pre-flight estimation without any HTTP requests.
- CLI flag parsing (--max-spend-usd, --models, --output, --dry-run) and hermetic output.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional
from unittest.mock import AsyncMock, patch

import pytest

from credence.pipeline.adapters import (
    AntigravityCLIProvider,
    BaseLLMProvider,
    ClaudeProvider,
    GeminiProvider,
    LLMResponse,
    OllamaProvider,
    OpenAICompatibleProvider,
    OpenAIProvider,
    VertexModelGardenProvider,
    resolve_antigravity_cli_model,
)
from credence.pipeline.cross_model_benchmark import (
    SpendCapExceededError,
    UnpricedModelError,
    build_cli_parser,
    compute_call_cost_usd,
    compute_dry_run_plan,
    enforce_spend_cap,
    invoke_model_adapter,
    main,
    parse_batch_tournament_response,
    resolve_provider_for_model,
    run_corpus_tournament,
)


class _StubProvider(BaseLLMProvider):
    """In-memory stub LLM provider for hermetic spend-cap and telemetry tests."""

    def __init__(
        self, model_name: str, prompt_tokens: int = 1000, completion_tokens: int = 500, thinking_tokens: int = 500
    ):
        self.model_name = model_name
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.thinking_tokens = thinking_tokens
        self.calls: list[dict[str, object]] = []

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
        self.calls.append(
            {
                "thinking_budget": thinking_budget,
                "thinking_level": thinking_level,
                "temperature": temperature,
            }
        )
        return LLMResponse(
            text='{"violations": []}',
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            thinking_tokens=self.thinking_tokens,
            provider_name="stub",
            model_name=self.model_name,
        )


def _write_mini_corpus(tmp_path: Path, count: int = 4) -> Path:
    articles = [
        {
            "id": f"art_{i}",
            "url": f"https://example.org/a/{i}",
            "domain": "example.org",
            "title": f"County Water Report {i}",
            "text": "Officials published the annual reservoir recharge measurement on Thursday.",
            "archetype": "CLEAN_FACTUAL_NEWS",
            "expected_score": 0.0,
            "expected_classification": "CLEAN",
            "expected_violations": [],
            "is_satire": False,
        }
        for i in range(count)
    ]
    corpus_file = tmp_path / "mini_corpus.json"
    corpus_file.write_text(json.dumps({"corpus_version": "v1.0.0", "articles": articles}), encoding="utf-8")
    return corpus_file


@pytest.mark.unit
def test_resolve_provider_for_model_routes_all_families(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify multi-provider adapter routing across local Antigravity CLI, Gemini, Claude, DeepSeek, Vertex, Ollama, OpenAI."""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("VERTEX_BEARER_TOKEN", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("OPENAI_COMPATIBLE_BASE_URL", raising=False)

    assert resolve_provider_for_model("offline-heuristic") is None
    assert isinstance(resolve_provider_for_model("gemini-4-neon", api_key="k"), GeminiProvider)
    assert isinstance(resolve_provider_for_model("claude-sonnet-5-5", api_key="k"), ClaudeProvider)
    assert isinstance(resolve_provider_for_model("deepseek-r1", api_key="k"), OpenAICompatibleProvider)
    assert isinstance(resolve_provider_for_model("meta/llama-3.3-70b-instruct-maas"), VertexModelGardenProvider)
    assert isinstance(resolve_provider_for_model("llama3.3:70b"), OllamaProvider)
    assert isinstance(resolve_provider_for_model("gpt-oss-120b", api_key="k"), OpenAIProvider)

    # Local Antigravity CLI default routing when agy is on PATH and venue="auto"
    with patch("shutil.which", return_value="/usr/bin/agy"):
        assert isinstance(resolve_provider_for_model("gemini-4-neon", venue="auto"), AntigravityCLIProvider)
        assert isinstance(resolve_provider_for_model("gemini-helium", venue="auto"), AntigravityCLIProvider)
        assert isinstance(resolve_provider_for_model("claude-opus-5-5", venue="auto"), AntigravityCLIProvider)
        # Retired harness models fall through to their commercial API providers instead of agy
        assert isinstance(resolve_provider_for_model("gemini-3.8-flash", venue="auto"), GeminiProvider)
        assert isinstance(resolve_provider_for_model("gemini-4-argon", venue="auto"), GeminiProvider)
        assert isinstance(resolve_provider_for_model("gpt-oss-120b", venue="auto"), OpenAIProvider)
        assert isinstance(resolve_provider_for_model("gemini-4-neon", venue="api"), GeminiProvider)

    assert resolve_antigravity_cli_model("gemini-4-hydrogen", "low") == "gemini-4-hydrogen-low"
    assert resolve_antigravity_cli_model("gemini-helium", None) == "gemini-helium-high"
    assert resolve_antigravity_cli_model("gemini-3.8-flash", "minimal") == "gemini-3.8-flash-low"
    assert resolve_antigravity_cli_model("claude-opus-5-5", "high") == "claude-opus-5-5-high"
    assert resolve_antigravity_cli_model("gpt-oss-120b", None) == "gpt-oss-120b-medium"


@pytest.mark.unit
def test_parse_batch_tournament_response_maps_article_ids() -> None:
    """Batch response parser isolates per-article findings cleanly by article ID."""
    from credence.taxonomy_loader import registry

    registry.load_all()
    batch = [
        {"id": "a1", "title": "Clean", "text": "Factual report."},
        {"id": "a2", "title": "Ad", "text": "Call today for free estimate."},
    ]
    raw = json.dumps(
        {
            "results": [
                {"id": "a1", "violations": []},
                {
                    "id": "a2",
                    "violations": [
                        {
                            "rule_id": "DP-1.1",
                            "severity": 4,
                            "confidence": 0.9,
                            "quote_or_element": "Call today for free estimate.",
                            "reasoning": "Undisclosed advertorial CTA.",
                        }
                    ],
                },
            ]
        }
    )
    parsed = parse_batch_tournament_response(raw, batch, registry)
    assert set(parsed.keys()) == {"a1", "a2"}
    assert parsed["a1"] == []
    assert len(parsed["a2"]) == 1
    assert parsed["a2"][0].rule_id == "DP-1.1"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_invoke_model_adapter_strips_thinking_budget_on_gemini4() -> None:
    """Gemini 3.8/4 level-mode models must never receive thinkingBudget even if caller passes one."""
    stub = _StubProvider("gemini-4-neon")
    await invoke_model_adapter(
        "gemini-4-neon",
        "Audit prompt",
        thinking_level="medium",
        thinking_budget=4096,
        provider=stub,
    )
    assert len(stub.calls) == 1
    assert stub.calls[0]["thinking_level"] == "medium"
    assert stub.calls[0]["thinking_budget"] is None


@pytest.mark.unit
def test_enforce_spend_cap_raises_before_breach() -> None:
    """enforce_spend_cap allows exact ceiling and raises SpendCapExceededError on any overrun."""
    enforce_spend_cap(5.50, 0.50, 6.00, model_id="gemini-4-carbon")

    with pytest.raises(SpendCapExceededError, match="Hard spend cap exceeded"):
        enforce_spend_cap(5.99, 0.02, 6.00, model_id="claude-opus-5-5")

    with pytest.raises(SpendCapExceededError, match="negative spend ceiling"):
        enforce_spend_cap(0.0, 0.0, -1.0)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_corpus_tournament_enforces_hard_spend_cap_before_dispatch(tmp_path: Path) -> None:
    """Hard spend cap aborts strictly before dispatching any over-budget LLM call."""
    corpus_file = _write_mini_corpus(tmp_path, count=5)
    stub = _StubProvider("claude-opus-5-5", prompt_tokens=1000, completion_tokens=500, thinking_tokens=0)

    # Zero cap must fail before the very first call is dispatched
    with pytest.raises(SpendCapExceededError):
        await run_corpus_tournament(
            corpus_file,
            model_ids=["claude-opus-5-5"],
            max_spend_usd=0.0001,
            concurrency=1,
            provider_factory=lambda _m: stub,
        )
    assert len(stub.calls) == 0

    # Cap that fits ~1 call of claude-opus-5-5 ($15/$75 per M -> ~0.03-0.05/call) must halt before all 5 run
    single_call_cost = compute_call_cost_usd("claude-opus-5-5", 1000, 500, 0)
    with pytest.raises(SpendCapExceededError):
        await run_corpus_tournament(
            corpus_file,
            model_ids=["claude-opus-5-5"],
            max_spend_usd=single_call_cost * 1.4,
            concurrency=1,
            provider_factory=lambda _m: stub,
        )
    assert 1 <= len(stub.calls) < 5


@pytest.mark.unit
@pytest.mark.asyncio
async def test_dry_run_makes_zero_network_calls(tmp_path: Path) -> None:
    """--dry-run returns pre-flight cost estimate with $0.00 actual spend and zero HTTP calls."""
    corpus_file = _write_mini_corpus(tmp_path, count=3)

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        plan = await run_corpus_tournament(
            corpus_file,
            model_ids=["gemini-3.8-flash", "gemini-4-neon", "offline-heuristic"],
            max_spend_usd=6.00,
            dry_run=True,
        )
        assert mock_post.await_count == 0
        assert plan["run_mode"] == "dry_run"
        assert plan["corpus_articles_count"] == 3
        assert plan["hard_spend_ceiling_usd"] == 6.0
        assert plan["within_spend_cap"] is True
        assert set(plan["models"].keys()) == {"gemini-3.8-flash", "gemini-4-neon", "offline-heuristic"}
        assert plan["models"]["offline-heuristic"]["estimated_cost_usd"] == 0.0


@pytest.mark.unit
def test_cli_flags_and_offline_heuristic_output_hermetic(tmp_path: Path) -> None:
    """CLI parses --max-spend-usd, --models, --output, --dry-run and writes cleanly to tmp_path."""
    parser = build_cli_parser()
    parsed = parser.parse_args(
        ["--max-spend-usd", "4.50", "--models", "gemini-3.8-flash,offline-heuristic", "--dry-run"]
    )
    assert parsed.max_spend_usd == 4.50
    assert parsed.models == "gemini-3.8-flash,offline-heuristic"
    assert parsed.dry_run is True

    corpus_file = _write_mini_corpus(tmp_path, count=3)
    out_file = tmp_path / "out.json"
    exit_code = main(
        [
            "--corpus",
            str(corpus_file),
            "--models",
            "offline-heuristic",
            "--max-spend-usd",
            "6.00",
            "--output",
            str(out_file),
        ]
    )
    assert exit_code == 0
    assert out_file.exists()
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["run_mode"] == "live_empirical"
    assert data["models_evaluated_count"] == 1
    assert data["total_spend_usd"] == 0.0
    assert data["ceiling_exceeded"] is False


class _FailingBillingProvider(BaseLLMProvider):
    """Stub provider that always fails with an AI Studio monthly spending cap 429."""

    def __init__(self, model_name: str):
        self.model_name = model_name
        self.attempts = 0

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
        self.attempts += 1
        raise RuntimeError("Gemini API error (429): Your project has exceeded its monthly spending cap.")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fatal_billing_error_aborts_early_and_zeroes_metrics(tmp_path: Path) -> None:
    """Zero-completion runs must report 0.0 F1/grounding, capture sample_error, and fail fast."""
    corpus_file = _write_mini_corpus(tmp_path, count=6)
    failing = _FailingBillingProvider("gemini-3.8-flash")
    summary = await run_corpus_tournament(
        corpus_file,
        model_ids=["gemini-3.8-flash"],
        max_spend_usd=6.00,
        concurrency=1,
        provider_factory=lambda _m: failing,
    )
    stats = summary["models"]["gemini-3.8-flash"]
    assert failing.attempts == 1
    assert stats["completed_articles"] == 0
    assert stats["errors_count"] == 6
    assert stats["f1_score"] == 0.0
    assert stats["grounding_fidelity"] == 0.0
    assert "monthly spending cap" in stats["sample_error"]


@pytest.mark.unit
def test_compute_call_cost_usd_fails_closed_on_unregistered_billable_models() -> None:
    """Unregistered models must fail closed on billable venues instead of defaulting to $0.00."""
    assert issubclass(UnpricedModelError, ValueError)

    # Registered models (bare and prefixed) compute exact pricing cleanly
    cost_hydrogen = compute_call_cost_usd("gemini-4-hydrogen", 1_000_000, 1_000_000, 0)
    assert cost_hydrogen == pytest.approx(0.75)
    assert compute_call_cost_usd("google/gemini-4-hydrogen", 1_000_000, 1_000_000, 0) == pytest.approx(0.75)

    # Default fail-closed (allow_unpriced=False) raises UnpricedModelError / ValueError
    with pytest.raises(UnpricedModelError, match="unregistered-frontier-99"):
        compute_call_cost_usd("unregistered-frontier-99", 1000, 500, 0)

    # Billable venue="api" ALWAYS fails closed even if allow_unpriced=True is passed
    with pytest.raises(UnpricedModelError, match="unregistered-frontier-99"):
        compute_call_cost_usd("unregistered-frontier-99", 1000, 500, 0, allow_unpriced=True, venue="api")

    # Explicit allow_unpriced=True (non-API) or local/free venues resolve to $0.00
    assert compute_call_cost_usd("unregistered-frontier-99", 1000, 500, 0, allow_unpriced=True) == 0.0
    for free_venue in ("local", "offline", "ollama", "antigravity", "agy", "Local Python"):
        assert compute_call_cost_usd("unregistered-frontier-99", 1000, 500, 0, venue=free_venue) == 0.0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_tournament_and_replay_fail_closed_on_unpriced_api_model(tmp_path: Path) -> None:
    """Billable tournament dispatch, dry-run, and replay reject unpriced models before any call."""
    from credence.config import CostProfile
    from credence.pipeline.replay import compute_replay_cost_estimate

    corpus_file = _write_mini_corpus(tmp_path, count=2)
    stub = _StubProvider("mystery-paid-model")

    with pytest.raises(UnpricedModelError, match="mystery-paid-model"):
        await run_corpus_tournament(
            corpus_file,
            model_ids=["mystery-paid-model"],
            max_spend_usd=6.00,
            concurrency=1,
            venue="api",
            provider_factory=lambda _m: stub,
        )
    assert len(stub.calls) == 0

    # Dry-run on billable API venue also rejects unpriced models
    articles = json.loads(corpus_file.read_text(encoding="utf-8"))["articles"]
    with pytest.raises(UnpricedModelError, match="gemini-99-unregistered"):
        compute_dry_run_plan(
            [("gemini-99-unregistered", "medium", "custom")],
            articles,
            venue="api",
        )

    # Local self-hosted Ollama / localhost vLLM models remain allowed at $0.00
    local_plan = compute_dry_run_plan(
        [("qwen2.5:14b", None, "custom")],
        articles,
        venue="auto",
    )
    assert local_plan["models"]["qwen2.5:14b"]["estimated_cost_usd"] == 0.0

    # Replay pre-flight cost estimate rejects unpriced models on billable API venue, allows local agy
    with pytest.raises(UnpricedModelError, match="mystery-paid-model"):
        compute_replay_cost_estimate(
            cohort_size=5,
            profile=CostProfile.BALANCED,
            venue="api",
            model_override="mystery-paid-model",
            resolved_venue="api",
        )
    est_agy = compute_replay_cost_estimate(
        cohort_size=5,
        profile=CostProfile.BALANCED,
        venue="agy",
        model_override="mystery-local-model",
        resolved_venue="agy",
    )
    assert est_agy.billable_est_usd == 0.0
