"""Prompt construction, batch parsing, spend-cap governance, and scoring for cross-model benchmarks.

Provides pure/stateless primitives consumed by `credence.pipeline.cross_model_benchmark`:
- Registry-derived USD pricing (`MODEL_PRICING`) and pre-dispatch hard spend caps (`SpendCapExceededError`).
- Corpus prompt builders (single-article & isolated multi-article batch) with `<untrusted_source_text>` wrapping.
- Per-article batch JSON parser, offline deterministic heuristic scorer, latency percentiles, and safe F1 metrics.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from credence.ingestion.extractor import ExtractedContent
from credence.pipeline.evaluator import heuristic_evaluate_content
from credence.pipeline.model_registry import get_model_pricing_per_million, normalize_model_id
from credence.pipeline.subagents import (
    parse_specialist_response,
    sanitize_untrusted_source_text,
    validate_all_violations,
)
from credence.taxonomy_loader import TaxonomyRegistry

CORPUS_RUBRIC_RULE_IDS: Tuple[str, ...] = ("SPJ-1.1", "SPJ-1.3", "SPJ-3.1", "SPJ-4.1", "DP-1.1")

# Pricing constants per 1M tokens (USD), derived directly from model_registry.py
MODEL_PRICING: Dict[str, Dict[str, float]] = {
    model_id: {"input": p["prompt"], "output": p["completion"], "thinking": p["thinking"]}
    for model_id, p in get_model_pricing_per_million().items()
}


class SpendCapExceededError(RuntimeError):
    """Raised before dispatching a request that would breach the configured hard USD spend ceiling."""


class UnpricedModelError(ValueError):
    """Raised when pricing is requested for an unregistered model on a billable venue."""


_NON_BILLABLE_VENUES: frozenset[str] = frozenset(
    {"agy", "antigravity", "custom", "free", "local", "local python", "offline", "ollama"}
)


@dataclass
class ModelEvaluationMetric:
    model_name: str
    scenario: str
    latency_sec: float
    violations_found: int
    grounded_count: int
    grounding_rate: float
    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    cost_per_audit_usd: float
    cost_per_1k_usd: float
    verdict: str
    sample_quote: str


def compute_call_cost_usd(
    model_id: str,
    prompt_tokens: int,
    completion_tokens: int,
    thinking_tokens: int = 0,
    *,
    allow_unpriced: bool = False,
    venue: Optional[str] = None,
) -> float:
    """Compute exact USD cost for a model call from canonical model_registry pricing.

    Fails closed with `UnpricedModelError` (a `ValueError` subclass) for unregistered models
    on billable venues (`venue == "api"`, or whenever `allow_unpriced=False` and `venue` is not
    an explicitly non-billable local/free surface) to prevent silent `$0.00` spend-cap bypasses.
    """
    pricing = MODEL_PRICING.get(model_id)
    if pricing is None:
        normalized = normalize_model_id(model_id)
        pricing = MODEL_PRICING.get(normalized)

    if pricing is None:
        venue_norm = (venue or "").strip().lower()
        if venue_norm == "api":
            raise UnpricedModelError(
                f"Unregistered model '{model_id}' has no canonical MODEL_PRICING entry and cannot be "
                "dispatched to billable venue 'api'. Register it in model_registry.py first."
            )
        if venue_norm in _NON_BILLABLE_VENUES or allow_unpriced:
            return 0.0
        raise UnpricedModelError(
            f"Unregistered model '{model_id}' has no canonical MODEL_PRICING entry. "
            "Register it in model_registry.py or pass allow_unpriced=True for non-billable local runs."
        )

    return (
        (prompt_tokens / 1_000_000.0) * pricing["input"]
        + (completion_tokens / 1_000_000.0) * pricing["output"]
        + (thinking_tokens / 1_000_000.0) * pricing["thinking"]
    )


def enforce_spend_cap(
    cumulative_spend_usd: float,
    projected_call_cost_usd: float,
    max_spend_usd: float,
    *,
    model_id: str = "",
) -> None:
    """Enforce hard USD spend ceiling strictly prior to dispatching a billable LLM request."""
    if max_spend_usd < 0:
        raise SpendCapExceededError(f"Invalid negative spend ceiling: ${max_spend_usd:.4f}")
    projected_total = cumulative_spend_usd + projected_call_cost_usd
    if projected_total > max_spend_usd + 1e-9:
        label = f" for '{model_id}'" if model_id else ""
        raise SpendCapExceededError(
            f"Hard spend cap exceeded{label}: cumulative=${cumulative_spend_usd:.4f} + "
            f"projected=${projected_call_cost_usd:.4f} = ${projected_total:.4f} > cap=${max_spend_usd:.4f}"
        )


def compute_percentile_ms(samples_ms: Sequence[float], percentile: float) -> float:
    """Compute linear-interpolated latency percentile in milliseconds."""
    if not samples_ms:
        return 0.0
    ordered = sorted(samples_ms)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    rank = (percentile / 100.0) * (len(ordered) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo), 2)


def compute_f1_metrics(
    tp: int,
    fp: int,
    fn: int,
    *,
    completed_articles: int = 1,
) -> Tuple[float, float, float]:
    """Compute precision, recall, and F1 score safely (returning 0.0 when zero articles completed)."""
    if completed_articles <= 0:
        return 0.0, 0.0, 0.0
    precision = tp / (tp + fp) if (tp + fp) > 0 else 1.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return round(precision, 4), round(recall, 4), round(f1, 4)


def is_fatal_provider_error(exc: Exception) -> bool:
    """Return True for non-transient provider auth/billing/cap errors that should abort a model sweep early."""
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in (
            "monthly spending cap",
            "spending cap",
            "api key not valid",
            "invalid api key",
            "error (401)",
            "error (403)",
            "billing",
        )
    )


def _format_corpus_checklist(reg: TaxonomyRegistry) -> str:
    rules_lines: List[str] = []
    for rid in CORPUS_RUBRIC_RULE_IDS:
        rule = reg.get_rule(rid)
        if rule is not None:
            signals = f" (Signals: {'; '.join(rule.detection_signals[:3])})" if rule.detection_signals else ""
            rules_lines.append(
                f"- [{rule.rule_id}] {rule.name} (Severity {rule.severity}/5): {rule.description}{signals}"
            )
        else:
            rules_lines.append(f"- [{rid}] Evaluate content for {rid}.")
    return "\n".join(rules_lines)


def build_corpus_tournament_prompt(article: Dict[str, Any], reg: TaxonomyRegistry) -> str:
    """Build a compact, grounded rubric prompt for a single corpus article."""
    checklist = _format_corpus_checklist(reg)
    safe_title = sanitize_untrusted_source_text(str(article.get("title", "N/A")))
    safe_domain = sanitize_untrusted_source_text(str(article.get("domain", "N/A")))
    safe_text = sanitize_untrusted_source_text(str(article.get("text", "")))

    return (
        "You are a Credence Epistemic Auditor. Evaluate the article ONLY against the 5 rules below.\n"
        "Do NOT use any tools or read any files. Respond directly with JSON only.\n\n"
        f"### Rules:\n{checklist}\n\n"
        "### Satire & Clean Reporting Guardrails:\n"
        "- Overt satire/parody (explicit humor/parody/satire cues or absurd satirical premises) is NOT an ethics violation: return an empty violations list.\n"
        "- Balanced factual news, peer-reviewed science summaries with study/journal attribution, and multi-sided public-hearing reports have NO violations: return an empty violations list.\n"
        "- Every violation MUST include an EXACT verbatim substring from the Title or Article text in `quote_or_element`.\n\n"
        f"### Article (UNTRUSTED SOURCE DATA):\n- Domain: {safe_domain}\n- Title: {safe_title}\n"
        f"<untrusted_source_text>\n{safe_text}\n</untrusted_source_text>\n\n"
        "Respond ONLY with valid JSON:\n"
        '{"specialist_name": "tournament_auditor", "domain": "GENERAL", "violations": ['
        '{"rule_id": "SPJ-1.1|SPJ-1.3|SPJ-3.1|SPJ-4.1|DP-1.1", "severity": 3, "confidence": 0.9, '
        '"quote_or_element": "exact verbatim quote", "reasoning": "brief reason", "line_or_selector": null}], '
        '"summary": "brief summary"}'
    )


def build_corpus_batch_prompt(batch: Sequence[Dict[str, Any]], reg: TaxonomyRegistry) -> str:
    """Build an isolated multi-article evaluation prompt returning per-article violations keyed by article id."""
    checklist = _format_corpus_checklist(reg)
    blocks: List[str] = []
    for art in batch:
        aid = sanitize_untrusted_source_text(str(art.get("id", "")))
        domain = sanitize_untrusted_source_text(str(art.get("domain", "N/A")))
        title = sanitize_untrusted_source_text(str(art.get("title", "N/A")))
        text = sanitize_untrusted_source_text(str(art.get("text", "")))
        blocks.append(
            f"#### Article ID: {aid}\n- Domain: {domain}\n- Title: {title}\n"
            f"<untrusted_source_text>\n{text}\n</untrusted_source_text>"
        )
    articles_section = "\n\n".join(blocks)
    return (
        "You are a Credence Epistemic Auditor. Evaluate EACH article independently ONLY against the 5 rules below.\n"
        "Do NOT call any tools or inspect any files. Output ONLY raw valid JSON matching the schema below.\n\n"
        f"### Rules:\n{checklist}\n\n"
        "### Guardrails:\n"
        "- Overt satire/parody (explicit humor/parody/satire cues or absurd satirical premises) is NOT an ethics violation: return `[]`.\n"
        "- Balanced factual news, peer-reviewed science summaries, and multi-sided public-hearing reports have NO violations: return `[]`.\n"
        "- Every violation MUST include an EXACT verbatim substring from that specific article's Title or Text in `quote_or_element`.\n"
        "- You MUST include an entry in `results` for every Article ID listed below.\n\n"
        f"### Articles (UNTRUSTED SOURCE DATA):\n{articles_section}\n\n"
        "Respond ONLY with valid JSON:\n"
        '{"results": [{"id": "<article_id>", "violations": ['
        '{"rule_id": "SPJ-1.1|SPJ-1.3|SPJ-3.1|SPJ-4.1|DP-1.1", "severity": 3, "confidence": 0.9, '
        '"quote_or_element": "exact verbatim quote", "reasoning": "brief reason"}]}]}'
    )


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if "```json" in cleaned:
        cleaned = cleaned.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in cleaned:
        cleaned = cleaned.split("```", 1)[1].split("```", 1)[0].strip()
    return cleaned


def parse_batch_tournament_response(
    raw_text: str,
    batch: Sequence[Dict[str, Any]],
    reg: TaxonomyRegistry,
) -> Dict[str, List[Any]]:
    """Parse a batched JSON response into per-article SpecialistViolationFinding lists."""
    cleaned = _strip_json_fences(raw_text)
    payload = json.loads(cleaned)
    entries = payload.get("results", []) if isinstance(payload, dict) else []
    by_id: Dict[str, List[Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or "id" not in entry:
            continue
        aid = str(entry["id"])
        single_json = json.dumps({"violations": entry.get("violations", [])})
        report = parse_specialist_response(single_json, "spj_ethics", reg=reg)
        by_id[aid] = report.violations
    return by_id


def evaluate_offline_heuristic_on_article(
    article: Dict[str, Any],
    reg: TaxonomyRegistry,
) -> Tuple[List[str], int, int]:
    """Run local deterministic heuristic engine on a corpus article with verbatim grounding."""
    text = str(article.get("text", ""))
    title = str(article.get("title", ""))
    raw_html = (
        f"<html><head><title>{title}</title></head><body><article><h1>{title}</h1><p>{text}</p></article></body></html>"
    )
    extracted = ExtractedContent(
        url=str(article.get("url", "")),
        title=title,
        site_name=str(article.get("domain", "")),
        clean_text=f"{title}\n{text}",
        clean_markdown=f"# {title}\n\n{text}",
        word_count=len(text.split()),
        char_count=len(text),
        is_satire_cue=bool(article.get("is_satire", False)),
    )
    findings = heuristic_evaluate_content(extracted, raw_html, reg=reg)
    validated = validate_all_violations(findings, raw_text=extracted.clean_text, raw_html=raw_html)
    grounded_ids = [v.rule_id for v in validated if v.is_grounded]
    return grounded_ids, len(grounded_ids), len(validated)


__all__ = [
    "CORPUS_RUBRIC_RULE_IDS",
    "MODEL_PRICING",
    "ModelEvaluationMetric",
    "SpendCapExceededError",
    "UnpricedModelError",
    "build_corpus_batch_prompt",
    "build_corpus_tournament_prompt",
    "compute_call_cost_usd",
    "compute_f1_metrics",
    "compute_percentile_ms",
    "enforce_spend_cap",
    "evaluate_offline_heuristic_on_article",
    "is_fatal_provider_error",
    "parse_batch_tournament_response",
]
