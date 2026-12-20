"""Cross-Model Epistemic & Economic Pareto Benchmark for Credence.

Multi-provider benchmark and corpus tournament harness routing through
`credence.pipeline.adapters` and `credence.pipeline.model_registry`:
- Local Antigravity CLI Harness (`AntigravityCLIProvider`, default for `"antigravity-harness"` models at $0.00 spend)
- Google Gemini 3.8 & Gemini 4 REST API (`thinkingLevel` only; never `thinkingBudget`)
- Anthropic Claude 5.5 (`ClaudeProvider`)
- Vertex Model Garden & Open-Weights (`VertexModelGardenProvider`, `OpenAICompatibleProvider`, `OllamaProvider`)
- Deterministic local baseline (`offline-heuristic`, $0.00)

Enforces a hard USD spend cap before dispatching any billable API request and supports
`--dry-run` pre-flight cost & credential estimation with $0.00 spend.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from rich.console import Console
from rich.table import Table

from credence.ingestion.extractor import extract_clean_content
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
    compute_thinking_config,
    get_llm_provider,
)
from credence.pipeline.cross_model_scoring import (
    CORPUS_RUBRIC_RULE_IDS,
    MODEL_PRICING,
    ModelEvaluationMetric,
    SpendCapExceededError,
    UnpricedModelError,
    build_corpus_batch_prompt,
    build_corpus_tournament_prompt,
    compute_call_cost_usd,
    compute_f1_metrics,
    compute_percentile_ms,
    enforce_spend_cap,
    evaluate_offline_heuristic_on_article,
    is_fatal_provider_error,
    parse_batch_tournament_response,
)
from credence.pipeline.evaluator import heuristic_evaluate_content
from credence.pipeline.model_registry import compute_thinking_mode, get_model_spec
from credence.pipeline.subagents import (
    build_specialist_prompt,
    parse_specialist_response,
    validate_all_violations,
)
from credence.taxonomy_loader import TaxonomyRegistry, registry

console = Console()

DEFAULT_MAX_SPEND_USD = 6.00
DEFAULT_CORPUS_PATH = Path(__file__).resolve().parent / "heuristics" / "corpus" / "calibration_corpus_v1.json"

# Active Antigravity-aligned Gemini 4 & Helium fixture benchmark configs: (model_id, thinking_level, label)
ACTIVE_BENCHMARK_CONFIGS: List[Tuple[str, str, str]] = [
    ("gemini-4-hydrogen", "low", "gemini-4-hydrogen"),
    ("gemini-helium", "high", "gemini-helium"),
    ("gemini-4-neon", "medium", "gemini-4-neon"),
    ("gemini-4-carbon", "high", "gemini-4-carbon"),
]

# Full multi-provider tournament candidate lineup: (model_id, thinking_level, family_label)
TOURNAMENT_CANDIDATE_CONFIGS: List[Tuple[str, Optional[str], str]] = [
    ("gemini-4-hydrogen", "low", "Google Gemini 4"),
    ("gemini-helium", "high", "Google Gemini 4"),
    ("gemini-4-neon", "medium", "Google Gemini 4"),
    ("gemini-4-carbon", "high", "Google Gemini 4"),
    ("gemini-3.8-flash", "medium", "Google Gemini 3.8"),
    ("gemini-4-argon", "medium", "Google Gemini 4"),
    ("claude-sonnet-5-5", "medium", "Anthropic Claude 5.5"),
    ("claude-opus-5-5", "high", "Anthropic Claude 5.5"),
    ("deepseek-r1", None, "DeepSeek Reasoning"),
    ("meta/llama-3.3-70b-instruct-maas", None, "Meta Open-Weights"),
    ("gpt-oss-120b", "medium", "Open Foundation"),
    ("offline-heuristic", None, "Credence Deterministic"),
]

_ESTIMATED_THINKING_TOKENS: Dict[Optional[str], int] = {
    None: 0,
    "minimal": 64,
    "low": 384,
    "medium": 1024,
    "high": 2048,
}
_ESTIMATED_COMPLETION_TOKENS = 280


@dataclass
class _SpendTracker:
    """Async-safe cumulative and in-flight USD spend ledger for hard cap enforcement."""

    max_spend_usd: float
    cumulative_spend_usd: float = 0.0
    reserved_spend_usd: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


__all__ = [
    "ACTIVE_BENCHMARK_CONFIGS",
    "CORPUS_RUBRIC_RULE_IDS",
    "DEFAULT_CORPUS_PATH",
    "DEFAULT_MAX_SPEND_USD",
    "MODEL_PRICING",
    "TOURNAMENT_CANDIDATE_CONFIGS",
    "ModelEvaluationMetric",
    "SpendCapExceededError",
    "UnpricedModelError",
    "build_cli_parser",
    "build_corpus_batch_prompt",
    "build_corpus_tournament_prompt",
    "compute_call_cost_usd",
    "compute_dry_run_plan",
    "compute_f1_metrics",
    "compute_percentile_ms",
    "enforce_spend_cap",
    "invoke_model_adapter",
    "main",
    "parse_batch_tournament_response",
    "resolve_candidate_specs",
    "resolve_provider_for_model",
    "run_corpus_tournament",
    "run_full_cross_model_benchmark",
    "run_model_benchmark_fixture",
]


def _is_non_billable_provider(provider: Optional[BaseLLMProvider]) -> bool:
    """Return True when a provider runs on a $0.00 local/self-hosted surface (agy, Ollama, localhost vLLM)."""
    if provider is None:
        return True
    if isinstance(provider, (AntigravityCLIProvider, OllamaProvider)):
        return True
    if isinstance(provider, OpenAICompatibleProvider):
        base = getattr(provider, "base_url", "").lower()
        if "localhost" in base or "127.0.0.1" in base:
            return True
    return False


def resolve_provider_for_model(
    model_id: str,
    api_key: Optional[str] = None,
    *,
    venue: str = "auto",
) -> Optional[BaseLLMProvider]:
    """Instantiate the appropriate multi-provider adapter for a canonical model ID.

    In `venue="auto"` (default), `"antigravity-harness"` models prefer local `AntigravityCLIProvider`
    (`agy` CLI at $0.00 external API spend) whenever `api_key` is not explicitly forced and `agy` is installed.
    """
    if model_id == "offline-heuristic":
        return None

    spec = get_model_spec(model_id)
    surfaces = spec.supported_surfaces if spec else frozenset()

    if venue == "antigravity":
        if "antigravity-harness" in surfaces:
            return AntigravityCLIProvider(model_name=model_id)
        return None

    if venue == "auto" and api_key is None and "antigravity-harness" in surfaces:
        agy_provider = AntigravityCLIProvider(model_name=model_id)
        if agy_provider.has_credentials():
            return agy_provider

    if "gemini-api" in surfaces or model_id.startswith("gemini-"):
        return GeminiProvider(api_key=api_key, model_name=model_id)
    if "anthropic" in surfaces or model_id.startswith("claude-"):
        return ClaudeProvider(api_key=api_key, model_name=model_id)
    if model_id.startswith("deepseek"):
        deepseek_key = api_key if api_key is not None else os.environ.get("DEEPSEEK_API_KEY", "")
        if deepseek_key:
            return OpenAICompatibleProvider(
                base_url="https://api.deepseek.com/v1",
                api_key=deepseek_key,
                model_name=model_id,
            )
        if os.environ.get("VERTEX_BEARER_TOKEN") or os.environ.get("GOOGLE_CLOUD_PROJECT"):
            return VertexModelGardenProvider(model_name=model_id)
        return OpenAICompatibleProvider(base_url="https://api.deepseek.com/v1", api_key="", model_name=model_id)
    if "vertex-model-garden" in surfaces and "openai" not in surfaces:
        return VertexModelGardenProvider(model_name=model_id)
    if "ollama" in surfaces or ":" in model_id:
        return OllamaProvider(model_name=model_id)
    if "openai" in surfaces or model_id.startswith("gpt-"):
        if model_id == "gpt-oss-120b" and os.environ.get("OPENAI_COMPATIBLE_BASE_URL"):
            return OpenAICompatibleProvider(api_key=api_key, model_name=model_id)
        return OpenAIProvider(api_key=api_key, model_name=model_id)
    return get_llm_provider()


async def invoke_model_adapter(
    model_name: str,
    prompt: str,
    *,
    thinking_level: Optional[str] = None,
    thinking_budget: Optional[int] = None,
    api_key: Optional[str] = None,
    provider: Optional[BaseLLMProvider] = None,
    venue: str = "auto",
) -> LLMResponse:
    """Invoke a resolved multi-provider adapter with strict thinkingLevel/thinkingBudget hygiene."""
    active_provider = provider or resolve_provider_for_model(model_name, api_key=api_key, venue=venue)
    if active_provider is None:
        raise ValueError(f"No LLM provider adapter available for model '{model_name}'.")

    mode = compute_thinking_mode(model_name)
    effective_budget = None if mode == "level" else thinking_budget
    thinking_cfg = compute_thinking_config(
        model_name,
        thinking_budget=effective_budget,
        thinking_level=thinking_level,
    )
    if mode == "level" and thinking_cfg is not None and "thinkingBudget" in thinking_cfg:
        raise ValueError(f"Invariant breach: thinkingBudget cannot be sent to level-mode model '{model_name}'.")

    effective_level = thinking_cfg["thinkingLevel"] if (mode == "level" and thinking_cfg) else thinking_level
    return await active_provider.generate(
        prompt=prompt,
        thinking_budget=effective_budget,
        thinking_level=effective_level,
        temperature=0.1,
    )


def resolve_candidate_specs(model_ids: Optional[Sequence[str]] = None) -> List[Tuple[str, Optional[str], str]]:
    """Resolve requested model IDs into (model_id, thinking_level, family_label) tuples."""
    by_id = {m_id: (m_id, lvl, fam) for m_id, lvl, fam in TOURNAMENT_CANDIDATE_CONFIGS}
    if not model_ids:
        return list(TOURNAMENT_CANDIDATE_CONFIGS)

    resolved: List[Tuple[str, Optional[str], str]] = []
    for raw_id in model_ids:
        clean_id = raw_id.strip()
        if not clean_id:
            continue
        if clean_id in by_id:
            resolved.append(by_id[clean_id])
        else:
            spec = get_model_spec(clean_id)
            default_level = "medium" if compute_thinking_mode(clean_id) == "level" else None
            resolved.append((clean_id, default_level, spec.family if spec else "custom"))
    return resolved


def compute_dry_run_plan(
    candidate_specs: Sequence[Tuple[str, Optional[str], str]],
    articles: Sequence[Dict[str, Any]],
    *,
    max_spend_usd: float = DEFAULT_MAX_SPEND_USD,
    venue: str = "auto",
    reg: Optional[TaxonomyRegistry] = None,
) -> Dict[str, Any]:
    """Estimate token volume, credential readiness, and USD cost without making any API calls."""
    active_reg = reg or registry
    if not active_reg.list_catalogs():
        active_reg.load_all()

    est_prompt_tokens_total = sum(len(build_corpus_tournament_prompt(a, active_reg)) // 4 for a in articles)
    total_docs = len(articles)
    models_plan: Dict[str, Dict[str, Any]] = {}
    estimated_runnable_spend = 0.0
    estimated_all_spend = 0.0

    for model_id, thinking_level, family in candidate_specs:
        if model_id == "offline-heuristic":
            has_creds, resolved_venue = True, "Local Python"
            est_in = est_out = est_think = 0
            est_cost = 0.0
        else:
            provider = resolve_provider_for_model(model_id, venue=venue)
            has_creds = bool(provider is not None and provider.has_credentials())
            is_agy = isinstance(provider, AntigravityCLIProvider)
            is_non_billable = _is_non_billable_provider(provider)
            if is_agy:
                resolved_venue = "Antigravity"
            elif isinstance(provider, OllamaProvider):
                resolved_venue = "ollama"
            elif is_non_billable and provider is not None:
                resolved_venue = "local"
            else:
                resolved_venue = "api" if provider is not None else "unavailable"
            est_in = est_prompt_tokens_total
            est_out = total_docs * _ESTIMATED_COMPLETION_TOKENS
            est_think = (
                0
                if compute_thinking_mode(model_id) == "none"
                else total_docs * _ESTIMATED_THINKING_TOKENS.get(thinking_level, 0)
            )
            est_cost = (
                0.0 if is_non_billable else compute_call_cost_usd(model_id, est_in, est_out, est_think, venue="api")
            )

        estimated_all_spend += est_cost
        if has_creds:
            estimated_runnable_spend += est_cost

        models_plan[model_id] = {
            "model_id": model_id,
            "family": family,
            "venue": resolved_venue,
            "thinking_level": thinking_level,
            "credentials_available": has_creds,
            "estimated_prompt_tokens": est_in,
            "estimated_completion_tokens": est_out,
            "estimated_thinking_tokens": est_think,
            "estimated_cost_usd": round(est_cost, 4),
        }

    return {
        "run_mode": "dry_run",
        "venue_mode": venue,
        "corpus_articles_count": total_docs,
        "hard_spend_ceiling_usd": round(max_spend_usd, 4),
        "estimated_runnable_spend_usd": round(estimated_runnable_spend, 4),
        "estimated_all_models_spend_usd": round(estimated_all_spend, 4),
        "within_spend_cap": estimated_runnable_spend <= max_spend_usd + 1e-9,
        "models": models_plan,
    }


async def _evaluate_model_on_corpus(
    *,
    model_id: str,
    thinking_level: Optional[str],
    family: str,
    venue: str,
    provider: Optional[BaseLLMProvider],
    articles: Sequence[Dict[str, Any]],
    spend: _SpendTracker,
    concurrency: int,
    batch_size: int,
) -> Dict[str, Any]:
    """Evaluate a single candidate model across all corpus articles under the shared spend tracker."""
    is_agy = isinstance(provider, AntigravityCLIProvider)
    is_non_billable = _is_non_billable_provider(provider)
    effective_batch = 1 if model_id == "offline-heuristic" else max(1, batch_size)
    batches = [list(articles[i : i + effective_batch]) for i in range(0, len(articles), effective_batch)]

    latencies_ms: List[float] = []
    batch_latencies_ms: List[float] = []
    total_in = total_out = total_think = 0
    corpus_prompt_tokens_est = 0
    total_grounded = total_raw_findings = 0
    det_tp = det_fp = det_fn = 0
    rule_tp = rule_fp = rule_fn = 0
    satire_total = satire_neutralized = 0
    completed_articles = error_count = 0
    sample_error: Optional[str] = None
    abort_model = False
    model_spend_usd = 0.0
    sem = asyncio.Semaphore(max(1, concurrency))

    def _score_article(article: Dict[str, Any], predicted_rules: set[str]) -> None:
        nonlocal det_tp, det_fp, det_fn, rule_tp, rule_fp, rule_fn, satire_total, satire_neutralized, completed_articles
        expected_rules = set(article.get("expected_violations", []))
        is_satire = bool(article.get("is_satire", False))
        completed_articles += 1
        if is_satire:
            satire_total += 1
            if not predicted_rules:
                satire_neutralized += 1
        exp_pos, pred_pos = bool(expected_rules), bool(predicted_rules)
        if exp_pos and pred_pos:
            det_tp += 1
        elif not exp_pos and pred_pos:
            det_fp += 1
        elif exp_pos and not pred_pos:
            det_fn += 1
        rule_tp += len(expected_rules & predicted_rules)
        rule_fp += len(predicted_rules - expected_rules)
        rule_fn += len(expected_rules - predicted_rules)

    async def _eval_batch(batch: List[Dict[str, Any]]) -> None:
        nonlocal model_spend_usd, total_in, total_out, total_think, corpus_prompt_tokens_est
        nonlocal total_grounded, total_raw_findings, error_count, sample_error, abort_model

        if abort_model:
            error_count += len(batch)
            return

        if model_id == "offline-heuristic":
            art = batch[0]
            t0 = time.perf_counter()
            pred_list, g_cnt, raw_cnt = evaluate_offline_heuristic_on_article(art, registry)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            total_grounded += g_cnt
            total_raw_findings += raw_cnt
            _score_article(art, set(pred_list))
            return

        prompt = (
            build_corpus_tournament_prompt(batch[0], registry)
            if len(batch) == 1
            else build_corpus_batch_prompt(batch, registry)
        )
        est_in = len(prompt) // 4
        est_out = len(batch) * _ESTIMATED_COMPLETION_TOKENS
        est_think = (
            0 if compute_thinking_mode(model_id) == "none" else _ESTIMATED_THINKING_TOKENS.get(thinking_level, 0)
        )
        est_call_cost = (
            0.0 if is_non_billable else compute_call_cost_usd(model_id, est_in, est_out, est_think, venue="api")
        )

        async with spend.lock:
            if abort_model:
                error_count += len(batch)
                return
            enforce_spend_cap(
                spend.cumulative_spend_usd + spend.reserved_spend_usd,
                est_call_cost,
                spend.max_spend_usd,
                model_id=model_id,
            )
            spend.reserved_spend_usd += est_call_cost

        try:
            async with sem:
                if abort_model:
                    error_count += len(batch)
                    return
                t0 = time.perf_counter()
                try:
                    resp = await invoke_model_adapter(
                        model_id,
                        prompt,
                        thinking_level=thinking_level,
                        provider=provider,
                    )
                    wall_ms = (time.perf_counter() - t0) * 1000.0
                    call_ms = (resp.duration_seconds * 1000.0) if resp.duration_seconds is not None else wall_ms
                except SpendCapExceededError:
                    raise
                except Exception as exc:
                    error_count += len(batch)
                    if sample_error is None:
                        sample_error = str(exc)[:240]
                    if is_fatal_provider_error(exc):
                        abort_model = True
                    return

            actual_cost = (
                0.0
                if is_non_billable
                else compute_call_cost_usd(
                    model_id, resp.prompt_tokens, resp.completion_tokens, resp.thinking_tokens, venue="api"
                )
            )
            async with spend.lock:
                spend.cumulative_spend_usd += actual_cost
                model_spend_usd += actual_cost
                total_in += resp.prompt_tokens
                total_out += resp.completion_tokens
                total_think += resp.thinking_tokens
                corpus_prompt_tokens_est += est_in
                batch_latencies_ms.append(call_ms)
                per_art_ms = call_ms / len(batch)
                latencies_ms.extend([per_art_ms] * len(batch))
        finally:
            async with spend.lock:
                spend.reserved_spend_usd = max(0.0, spend.reserved_spend_usd - est_call_cost)

        try:
            if len(batch) == 1:
                report = parse_specialist_response(resp.text, "spj_ethics", reg=registry)
                parsed_map = {str(batch[0].get("id", "")): report.violations}
            else:
                parsed_map = parse_batch_tournament_response(resp.text, batch, registry)
        except Exception as exc:
            error_count += len(batch)
            if sample_error is None:
                sample_error = f"JSON parse error: {str(exc)[:200]}"
            return

        for art in batch:
            aid = str(art.get("id", ""))
            if aid not in parsed_map:
                error_count += 1
                if sample_error is None:
                    sample_error = f"Missing article id '{aid}' in batch response"
                continue
            source_text = f"{art.get('title', '')}\n{art.get('text', '')}"
            validated = validate_all_violations(parsed_map[aid], raw_text=source_text, raw_html=source_text)
            grounded = [v for v in validated if v.is_grounded]
            total_grounded += len(grounded)
            total_raw_findings += len(validated)
            _score_article(art, {v.rule_id for v in grounded})

    if concurrency <= 1 or model_id == "offline-heuristic":
        for b in batches:
            await _eval_batch(b)
    else:
        await asyncio.gather(*(_eval_batch(b) for b in batches))

    det_prec, det_rec, det_f1 = compute_f1_metrics(det_tp, det_fp, det_fn, completed_articles=completed_articles)
    _, _, rule_micro_f1 = compute_f1_metrics(rule_tp, rule_fp, rule_fn, completed_articles=completed_articles)
    if completed_articles <= 0:
        grounding_fidelity = satire_rate = 0.0
    else:
        grounding_fidelity = round(total_grounded / total_raw_findings, 4) if total_raw_findings > 0 else 1.0
        satire_rate = round(satire_neutralized / satire_total, 4) if satire_total > 0 else 1.0

    cost_per_1k = (model_spend_usd / completed_articles) * 1000.0 if completed_articles > 0 else 0.0
    comm_in = corpus_prompt_tokens_est if is_agy else total_in
    comm_cost = compute_call_cost_usd(
        model_id,
        comm_in,
        total_out,
        total_think,
        allow_unpriced=is_non_billable,
        venue=None if is_non_billable else "api",
    )
    comm_cost_per_1k = (comm_cost / completed_articles) * 1000.0 if completed_articles > 0 else 0.0

    entry: Dict[str, Any] = {
        "model_id": model_id,
        "family": family,
        "venue": venue,
        "thinking_level": thinking_level,
        "batch_size": effective_batch,
        "completed_articles": completed_articles,
        "f1_score": det_f1,
        "precision": det_prec,
        "recall": det_rec,
        "rule_micro_f1": rule_micro_f1,
        "grounding_fidelity": grounding_fidelity,
        "satire_neutralization_rate": satire_rate,
        "latency_p50_ms": compute_percentile_ms(latencies_ms, 50.0),
        "latency_p95_ms": compute_percentile_ms(latencies_ms, 95.0),
        "batch_latency_p50_ms": compute_percentile_ms(batch_latencies_ms, 50.0),
        "total_prompt_tokens": total_in,
        "total_completion_tokens": total_out,
        "total_thinking_tokens": total_think,
        "total_tokens": total_in + total_out + total_think,
        "model_cost_usd": round(model_spend_usd, 6),
        "cost_per_1k_audits": round(cost_per_1k, 4),
        "commercial_api_equivalent_cost_per_1k": round(comm_cost_per_1k, 4),
        "errors_count": error_count,
    }
    if sample_error is not None:
        entry["sample_error"] = sample_error
    return entry


async def run_corpus_tournament(
    corpus_path: Path = DEFAULT_CORPUS_PATH,
    *,
    model_ids: Optional[Sequence[str]] = None,
    max_spend_usd: float = DEFAULT_MAX_SPEND_USD,
    dry_run: bool = False,
    output_path: Optional[Path] = None,
    concurrency: int = 4,
    venue: str = "auto",
    batch_size: Optional[int] = None,
    tournament_version: str = "v2.26.0",
    provider_factory: Optional[Any] = None,
) -> Dict[str, Any]:
    """Execute a multi-provider benchmark sweep over calibration_corpus_v1.json under a hard spend cap."""
    corpus_data = json.loads(corpus_path.read_text(encoding="utf-8"))
    articles: List[Dict[str, Any]] = list(corpus_data.get("articles", []))
    if not registry.list_catalogs():
        registry.load_all()

    candidate_specs = resolve_candidate_specs(model_ids)
    if dry_run:
        return compute_dry_run_plan(candidate_specs, articles, max_spend_usd=max_spend_usd, venue=venue, reg=registry)

    spend = _SpendTracker(max_spend_usd=max_spend_usd, lock=asyncio.Lock())
    evaluated_models: Dict[str, Dict[str, Any]] = {}
    skipped_models: Dict[str, str] = {}

    for model_id, thinking_level, family in candidate_specs:
        if model_id == "offline-heuristic":
            provider: Optional[BaseLLMProvider] = None
            resolved_venue = "Local Python"
        else:
            provider = (
                provider_factory(model_id) if provider_factory else resolve_provider_for_model(model_id, venue=venue)
            )
            if provider is None or not provider.has_credentials():
                skipped_models[model_id] = "missing_credentials"
                continue
            if isinstance(provider, AntigravityCLIProvider):
                resolved_venue = "Antigravity"
            else:
                spec = get_model_spec(model_id)
                resolved_venue = sorted(spec.supported_surfaces)[0] if (spec and spec.supported_surfaces) else "api"

        eff_batch = batch_size if batch_size is not None else (8 if isinstance(provider, AntigravityCLIProvider) else 1)
        evaluated_models[model_id] = await _evaluate_model_on_corpus(
            model_id=model_id,
            thinking_level=thinking_level,
            family=family,
            venue=resolved_venue,
            provider=provider,
            articles=articles,
            spend=spend,
            concurrency=concurrency,
            batch_size=eff_batch,
        )

    summary: Dict[str, Any] = {
        "tournament_version": tournament_version,
        "run_mode": "live_empirical",
        "venue_mode": venue,
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "corpus_version": corpus_data.get("corpus_version", "v1.0.0"),
        "corpus_articles_count": len(articles),
        "models_evaluated_count": len(evaluated_models),
        "skipped_models": skipped_models,
        "total_spend_usd": round(spend.cumulative_spend_usd, 6),
        "hard_spend_ceiling_usd": round(max_spend_usd, 4),
        "ceiling_exceeded": spend.cumulative_spend_usd > max_spend_usd + 1e-9,
        "models": evaluated_models,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    return summary


async def run_model_benchmark_fixture(
    fixture_path: Path,
    scenario_label: str,
    api_key: Optional[str] = None,
) -> List[ModelEvaluationMetric]:
    """Evaluate a single HTML fixture across active candidate models using unified adapters."""
    raw_html = fixture_path.read_text(encoding="utf-8")
    extracted = extract_clean_content(raw_html, url=f"file://{fixture_path.name}")
    registry.load_all()

    results: List[ModelEvaluationMetric] = []
    prompt_spj = build_specialist_prompt("spj_ethics", extracted, reg=registry)

    t0 = time.perf_counter()
    heur_findings = heuristic_evaluate_content(extracted, raw_html, reg=registry)
    heur_val = validate_all_violations(heur_findings, raw_text=extracted.clean_text, raw_html=raw_html)
    t_heur = time.perf_counter() - t0
    grounded_heur = sum(1 for v in heur_val if v.is_grounded)
    g_rate_heur = (grounded_heur / len(heur_val)) * 100 if heur_val else 100.0

    results.append(
        ModelEvaluationMetric(
            model_name="offline-heuristic",
            scenario=scenario_label,
            latency_sec=round(t_heur, 4),
            violations_found=len(heur_val),
            grounded_count=grounded_heur,
            grounding_rate=round(g_rate_heur, 1),
            input_tokens=0,
            output_tokens=0,
            thinking_tokens=0,
            cost_per_audit_usd=0.00,
            cost_per_1k_usd=0.00,
            verdict="HEURISTIC",
            sample_quote=heur_val[0].quote_or_element[:40] if heur_val else "None",
        )
    )

    for base_model, level, config_label in ACTIVE_BENCHMARK_CONFIGS:
        t0 = time.perf_counter()
        try:
            resp = await invoke_model_adapter(base_model, prompt_spj, thinking_level=level, api_key=api_key)
            elapsed = resp.duration_seconds if resp.duration_seconds is not None else (time.perf_counter() - t0)
            report = parse_specialist_response(resp.text, "spj_ethics", reg=registry)
            validated = validate_all_violations(report.violations, raw_text=extracted.clean_text, raw_html=raw_html)
            grounded = sum(1 for v in validated if v.is_grounded)
            g_rate = (grounded / len(validated)) * 100 if validated else 100.0
            cost_audit = (
                0.0
                if resp.provider_name in ("antigravity", "ollama")
                else compute_call_cost_usd(
                    config_label, resp.prompt_tokens, resp.completion_tokens, resp.thinking_tokens, venue="api"
                )
            )
            results.append(
                ModelEvaluationMetric(
                    model_name=config_label,
                    scenario=scenario_label,
                    latency_sec=round(elapsed, 3),
                    violations_found=len(validated),
                    grounded_count=grounded,
                    grounding_rate=round(g_rate, 1),
                    input_tokens=resp.prompt_tokens,
                    output_tokens=resp.completion_tokens,
                    thinking_tokens=resp.thinking_tokens,
                    cost_per_audit_usd=round(cost_audit, 6),
                    cost_per_1k_usd=round(cost_audit * 1000, 4),
                    verdict=f"{len(validated)} findings",
                    sample_quote=validated[0].quote_or_element[:40] if validated else "None",
                )
            )
        except Exception as e:
            results.append(
                ModelEvaluationMetric(
                    model_name=config_label,
                    scenario=scenario_label,
                    latency_sec=0.0,
                    violations_found=0,
                    grounded_count=0,
                    grounding_rate=0.0,
                    input_tokens=0,
                    output_tokens=0,
                    thinking_tokens=0,
                    cost_per_audit_usd=0.0,
                    cost_per_1k_usd=0.0,
                    verdict=f"ERR: {str(e)[:25]}",
                    sample_quote="",
                )
            )

    return results


async def run_full_cross_model_benchmark() -> List[ModelEvaluationMetric]:
    """Run the 4-fixture HTML smoke benchmark across active Gemini 3.8 & Gemini 4 models."""
    api_key = os.environ.get("CREDENCE_GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY") or None
    fixtures_dir = Path(__file__).resolve().parent.parent.parent / "tests" / "fixtures" / "html"
    if not fixtures_dir.exists():
        fixtures_dir = Path("tests/fixtures/html")

    target_fixtures = [
        ("clean_article.html", "Ground Truth News"),
        ("fallacious_op_ed.html", "Fallacious Op-Ed"),
        ("deceptive_page.html", "Deceptive UX"),
        ("satire_article.html", "Overt Satire"),
    ]

    all_metrics: List[ModelEvaluationMetric] = []
    for fixture_name, label in target_fixtures:
        fixture_file = fixtures_dir / fixture_name
        if fixture_file.exists():
            console.print(f"[bold cyan]Auditing Fixture:[/] {label} ({fixture_name})")
            all_metrics.extend(await run_model_benchmark_fixture(fixture_file, label, api_key))

    table = Table(title="Credence Cross-Model Price-to-Performance Benchmark Matrix")
    for col, kw in [
        ("Model / Configuration", {"style": "cyan", "no_wrap": True}),
        ("Scenario", {"style": "white"}),
        ("Latency (s)", {"justify": "right"}),
        ("Violations", {"justify": "right"}),
        ("Grounding %", {"justify": "right", "style": "green"}),
        ("Thinking Tok", {"justify": "right"}),
        ("Cost / 1k ($)", {"justify": "right", "style": "yellow"}),
    ]:
        table.add_column(col, **kw)  # type: ignore[arg-type]

    for m in all_metrics:
        table.add_row(
            m.model_name,
            m.scenario,
            f"{m.latency_sec:.2f}s",
            str(m.violations_found),
            f"{m.grounding_rate:.1f}%",
            str(m.thinking_tokens),
            f"${m.cost_per_1k_usd:.4f}",
        )

    console.print(table)
    return all_metrics


def build_cli_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for the cross-model tournament harness."""
    parser = argparse.ArgumentParser(
        prog="python -m credence.pipeline.cross_model_benchmark",
        description="Run Credence multi-provider cross-model epistemic & economic Pareto benchmark.",
    )
    parser.add_argument("--mode", choices=("corpus", "fixtures"), default="corpus")
    parser.add_argument("--venue", choices=("auto", "antigravity", "api"), default="auto")
    parser.add_argument("--max-spend-usd", type=float, default=DEFAULT_MAX_SPEND_USD)
    parser.add_argument("--models", type=str, default="")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_PATH)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for Credence cross-model benchmark harness."""
    args = build_cli_parser().parse_args(argv)
    if args.mode == "fixtures":
        asyncio.run(run_full_cross_model_benchmark())
        return 0

    selected_models = [m.strip() for m in args.models.split(",") if m.strip()] if args.models else None
    result = asyncio.run(
        run_corpus_tournament(
            corpus_path=args.corpus,
            model_ids=selected_models,
            max_spend_usd=args.max_spend_usd,
            dry_run=args.dry_run,
            output_path=args.output,
            concurrency=args.concurrency,
            venue=args.venue,
            batch_size=args.batch_size,
        )
    )
    console.print_json(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
