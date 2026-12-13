"""Longitudinal Replay Statistics, Domain Aggregation & Markdown Reporting.

Pure, domain-agnostic analytics module supporting `credence.pipeline.replay`:
- Spearman rank-order correlation (with tie-aware average ranking).
- Per-domain longitudinal aggregation (DCI, R_byline, R_single, R_COI, ASI,
  Plan 4 canonical MATTR topic entropy, astroturf flag, Spearman rho).
- Mk1 Eyeball delta flagging (|Delta Score| >= 15.0 or classification band flip).
- Structured JSON serialization and Markdown delta report rendering.

Adheres strictly to `inv-sovereign-config-decoupling` (zero hardcoded tenant domains)
and `compute_*` naming ontology.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from credence.pipeline.entropy import compute_penalized_topic_entropy, is_astroturf_flagged
from credence.pipeline.scoring import compute_domain_dci

MK1_SCORE_DELTA_THRESHOLD: float = 15.0


@dataclass
class BaselineRecord:
    """Normalized historical baseline audit record from reports.json, SQLite, or URL list."""

    url: str
    domain: str
    title: str = ""
    byline: str = ""
    content_sha256: str = ""
    suspicion_score: Optional[float] = None
    suspicion_density: float = 0.0
    classification: Optional[str] = None
    is_satire: bool = False
    evaluation_model: Optional[str] = None
    evaluation_method: Optional[str] = None
    rule_ids: List[str] = field(default_factory=list)
    article_text: str = ""


@dataclass
class ReplayCostEstimate:
    """Upfront pre-flight cost estimate derived from model_registry.py pricing."""

    cohort_size: int
    profile: str
    venue: str
    resolved_venue: str
    primary_model: str
    escalation_model: str
    triage_model: str
    per_article_api_equivalent_usd: float
    total_api_equivalent_est_usd: float
    billable_est_usd: float
    max_spend_usd: float
    exceeds_cap: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReplayArticleDelta:
    """Per-article Before vs. After longitudinal replay delta."""

    url: str
    domain: str
    title: str
    source_mode: str  # snapshot | live | skipped
    fetch_status: str  # OK | HTTP_404 | BOT_WALL | NO_SNAPSHOT | ERROR | DRY_RUN
    content_hash_changed: bool = False
    old_model: Optional[str] = None
    old_score: Optional[float] = None
    old_classification: Optional[str] = None
    new_model: Optional[str] = None
    new_score: Optional[float] = None
    new_classification: Optional[str] = None
    new_suspicion_density: float = 0.0
    score_delta: Optional[float] = None
    grounding_rate: Optional[float] = None
    violations_count: int = 0
    old_rule_ids: List[str] = field(default_factory=list)
    new_rule_ids: List[str] = field(default_factory=list)
    added_rules: List[str] = field(default_factory=list)
    removed_rules: List[str] = field(default_factory=list)
    mk1_flagged: bool = False
    mk1_reasons: List[str] = field(default_factory=list)
    tokens_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    thinking_tokens: int = 0
    billable_cost_usd: float = 0.0
    api_equivalent_cost_usd: float = 0.0
    duration_seconds: float = 0.0
    sourcing_ratios: Dict[str, float] = field(default_factory=dict)
    is_satire: bool = False
    quota_preserved: bool = False
    content_sha256: str = ""
    extracted_text: str = ""
    specialist_errors: int = 0
    error_message: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        # Keep JSON concise by omitting full article body while retaining length telemetry
        text = payload.pop("extracted_text", "")
        payload["extracted_word_count"] = len(text.split()) if text else 0
        return payload


@dataclass
class DomainAggregateDelta:
    """Per-domain aggregate longitudinal comparison including Plan 4 MATTR topic entropy."""

    domain: str
    article_count: int
    evaluated_count: int
    failed_count: int
    old_mean_suspicion: Optional[float]
    new_mean_suspicion: Optional[float]
    old_dci: Optional[float]
    new_dci: Optional[float]
    r_byline: float
    r_single: float
    r_coi: float
    asi: float
    h_penalized: float
    h_normalized: float
    c_top3: float
    mattr: float
    is_astroturf_flagged: bool
    spearman_rho: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReplayResult:
    """Complete structured result of a longitudinal audit replay run."""

    schema_version: str
    generated_at: str
    baseline_path: Optional[str]
    source_mode: str
    venue: str
    resolved_venue: str
    profile: str
    resolved_model: str
    total_baseline_records: int
    filtered_synthetic_count: int
    selected_count: int
    snapshot_hit_count: int
    evaluated_count: int
    failed_count: int
    dry_run: bool
    cost_estimate: ReplayCostEstimate
    actual_billable_spend_usd: float
    api_equivalent_spend_usd: float
    budget_halted: bool
    overall_grounding_rate: Optional[float]
    overall_spearman_rho: Optional[float]
    flagged_count: int
    article_deltas: List[ReplayArticleDelta] = field(default_factory=list)
    domain_aggregates: List[DomainAggregateDelta] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "generated_at": self.generated_at,
            "baseline_path": self.baseline_path,
            "source_mode": self.source_mode,
            "venue": self.venue,
            "resolved_venue": self.resolved_venue,
            "profile": self.profile,
            "resolved_model": self.resolved_model,
            "total_baseline_records": self.total_baseline_records,
            "filtered_synthetic_count": self.filtered_synthetic_count,
            "selected_count": self.selected_count,
            "snapshot_hit_count": self.snapshot_hit_count,
            "evaluated_count": self.evaluated_count,
            "failed_count": self.failed_count,
            "dry_run": self.dry_run,
            "cost_estimate": self.cost_estimate.to_dict(),
            "actual_billable_spend_usd": round(self.actual_billable_spend_usd, 6),
            "api_equivalent_spend_usd": round(self.api_equivalent_spend_usd, 6),
            "budget_halted": self.budget_halted,
            "overall_grounding_rate": self.overall_grounding_rate,
            "overall_spearman_rho": self.overall_spearman_rho,
            "flagged_count": self.flagged_count,
            "domain_aggregates": [d.to_dict() for d in self.domain_aggregates],
            "article_deltas": [a.to_dict() for a in self.article_deltas],
        }


def _average_ranks(values: Sequence[float]) -> List[float]:
    """Assign 1-based average ranks with tie handling."""
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * len(values)
    i = 0
    n = len(indexed)
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def compute_spearman_rank_correlation(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """Compute tie-aware Spearman rank correlation rho in [-1.0, 1.0].

    Returns None when fewer than 2 paired observations exist or either rank vector
    has zero variance.
    """
    if len(xs) != len(ys) or len(xs) < 2:
        return None

    rx = _average_ranks(xs)
    ry = _average_ranks(ys)
    mean_x = sum(rx) / len(rx)
    mean_y = sum(ry) / len(ry)

    cov = sum((a - mean_x) * (b - mean_y) for a, b in zip(rx, ry, strict=True))
    var_x = sum((a - mean_x) ** 2 for a in rx)
    var_y = sum((b - mean_y) ** 2 for b in ry)
    denom = math.sqrt(var_x * var_y)
    if denom <= 0.0:
        return None
    rho = max(-1.0, min(1.0, cov / denom))
    return round(rho, 4)


def compute_mk1_flags(
    *,
    old_score: Optional[float],
    new_score: Optional[float],
    old_classification: Optional[str],
    new_classification: Optional[str],
    grounding_rate: Optional[float],
    threshold: float = MK1_SCORE_DELTA_THRESHOLD,
) -> Tuple[bool, List[str]]:
    """Determine whether an article delta requires Mk1 Eyeball triage."""
    reasons: List[str] = []
    if old_score is not None and new_score is not None:
        delta = new_score - old_score
        if abs(delta) >= threshold:
            reasons.append(f"|Δ|={abs(delta):.1f} (>= {threshold:.1f})")
    if old_classification and new_classification and old_classification != new_classification:
        reasons.append(f"band flip: {old_classification} -> {new_classification}")
    if grounding_rate is not None and grounding_rate < 1.0:
        reasons.append(f"grounding drop: G={grounding_rate:.2f}")
    return bool(reasons), reasons


def compute_domain_aggregates(
    article_deltas: Sequence[ReplayArticleDelta],
    baseline_records: Sequence[BaselineRecord],
) -> List[DomainAggregateDelta]:
    """Aggregate per-domain DCI, sourcing ratios, Plan 4 MATTR entropy, and Spearman rho."""
    by_domain: Dict[str, List[ReplayArticleDelta]] = defaultdict(list)
    for item in article_deltas:
        by_domain[item.domain].append(item)

    baseline_by_domain: Dict[str, List[BaselineRecord]] = defaultdict(list)
    for rec in baseline_records:
        baseline_by_domain[rec.domain].append(rec)

    aggregates: List[DomainAggregateDelta] = []
    for domain in sorted(by_domain.keys()):
        items = by_domain[domain]
        evaluated = [a for a in items if a.fetch_status == "OK" and a.new_score is not None]
        failed = [a for a in items if a.fetch_status not in ("OK", "DRY_RUN")]

        old_scores = [a.old_score for a in evaluated if a.old_score is not None]
        new_scores = [a.new_score for a in evaluated if a.new_score is not None]
        paired_old = [a.old_score for a in evaluated if a.old_score is not None and a.new_score is not None]
        paired_new = [a.new_score for a in evaluated if a.old_score is not None and a.new_score is not None]

        old_mean = round(sum(old_scores) / len(old_scores), 1) if old_scores else None
        new_mean = round(sum(new_scores) / len(new_scores), 1) if new_scores else None

        # Baseline DCI from baseline records in this domain
        base_recs = baseline_by_domain.get(domain, [])
        base_with_scores = [r for r in base_recs if r.suspicion_score is not None]
        if base_with_scores:
            base_mean_s = sum(float(r.suspicion_score or 0.0) for r in base_with_scores) / len(base_with_scores)
            base_mean_d = sum(float(r.suspicion_density or 0.0) for r in base_with_scores) / len(base_with_scores)
            base_byline_named = sum(
                1 for r in base_with_scores if (r.byline or "").strip() and "staff" not in (r.byline or "").lower()
            )
            old_dci = compute_domain_dci(
                mean_suspicion=base_mean_s,
                mean_density=base_mean_d,
                r_byline_avg=base_byline_named / len(base_with_scores),
            )
        else:
            old_dci = None

        if evaluated:
            r_byline = round(sum(a.sourcing_ratios.get("r_byline", 0.0) for a in evaluated) / len(evaluated), 1)
            r_single = round(sum(a.sourcing_ratios.get("r_single", 0.0) for a in evaluated) / len(evaluated), 1)
            r_coi = round(sum(a.sourcing_ratios.get("r_coi", 0.0) for a in evaluated) / len(evaluated), 1)
            asi = round(sum(a.sourcing_ratios.get("asi", 100.0) for a in evaluated) / len(evaluated), 1)
            mean_density = sum(a.new_suspicion_density for a in evaluated) / len(evaluated)
            new_dci = compute_domain_dci(
                mean_suspicion=float(new_mean or 0.0),
                mean_density=mean_density,
                r_byline_avg=r_byline / 100.0,
            )
        else:
            r_byline = 0.0
            r_single = 0.0
            r_coi = 0.0
            asi = 100.0
            new_dci = None

        # Plan 4 canonical MATTR topic entropy over evaluated text (fallback to titles)
        corpus_texts = [
            f"{a.title} {a.extracted_text}".strip() if a.extracted_text else a.title
            for a in items
            if (a.extracted_text or a.title)
        ]
        entropy_res = compute_penalized_topic_entropy(corpus_texts)
        astroturf = is_astroturf_flagged(corpus_texts)
        rho = compute_spearman_rank_correlation(paired_old, paired_new)

        aggregates.append(
            DomainAggregateDelta(
                domain=domain,
                article_count=len(items),
                evaluated_count=len(evaluated),
                failed_count=len(failed),
                old_mean_suspicion=old_mean,
                new_mean_suspicion=new_mean,
                old_dci=old_dci,
                new_dci=new_dci,
                r_byline=r_byline,
                r_single=r_single,
                r_coi=r_coi,
                asi=asi,
                h_penalized=entropy_res.h_penalized,
                h_normalized=entropy_res.h_normalized,
                c_top3=entropy_res.c_top3,
                mattr=entropy_res.mattr,
                is_astroturf_flagged=astroturf,
                spearman_rho=rho,
            )
        )
    return aggregates


def render_replay_markdown(result: ReplayResult) -> str:
    """Render a structured Before vs. After Markdown Delta Report."""
    lines: List[str] = [
        "# Credence Longitudinal Audit Replay — Delta Report",
        "",
        f"- **Generated At**: `{result.generated_at}`",
        f"- **Baseline**: `{result.baseline_path or 'urls-file'}`",
        f"- **Profile / Model**: `{result.profile}` / `{result.resolved_model}`",
        f"- **Execution Venue**: `{result.venue}` (resolved: `{result.resolved_venue}`)",
        f"- **Source Mode**: `{result.source_mode}` (snapshot hits: `{result.snapshot_hit_count}/{result.selected_count}`)",
        f"- **Cohort**: `{result.selected_count}` selected (`{result.filtered_synthetic_count}` synthetic filtered out of `{result.total_baseline_records}`)",
        f"- **Evaluated / Failed**: `{result.evaluated_count}` OK / `{result.failed_count}` failed"
        + (" (`DRY-RUN`)" if result.dry_run else ""),
        f"- **Overall Grounding ($G$)**: `{result.overall_grounding_rate if result.overall_grounding_rate is not None else 'N/A'}`",
        f"- **Overall Spearman ($\\rho$)**: `{result.overall_spearman_rho if result.overall_spearman_rho is not None else 'N/A'}`",
        f"- **Spend (Billable / API-Equivalent / Cap)**: `${result.actual_billable_spend_usd:.4f}` / `${result.api_equivalent_spend_usd:.4f}` / `${result.cost_estimate.max_spend_usd:.2f}`"
        + (f" (est. `${result.cost_estimate.total_api_equivalent_est_usd:.4f}` API-eq)" if result.dry_run else ""),
        f"- **Mk1 Flagged Deltas**: `{result.flagged_count}`",
        "",
    ]

    if result.domain_aggregates:
        lines.extend(
            [
                "## Per-Domain Aggregate Comparison",
                "",
                "| Domain | N (OK/Fail) | Old DCI | New DCI | R_byline | R_single | R_COI | ASI | H_penalized (MATTR) | C_top3 | Astroturf? | Spearman ρ |",
                "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for dom in result.domain_aggregates:
            old_dci_s = f"{dom.old_dci:.1f}" if dom.old_dci is not None else "—"
            new_dci_s = f"{dom.new_dci:.1f}" if dom.new_dci is not None else "—"
            rho_s = f"{dom.spearman_rho:.4f}" if dom.spearman_rho is not None else "—"
            astro_s = "FLAGGED" if dom.is_astroturf_flagged else "Clear"
            lines.append(
                f"| `{dom.domain}` | {dom.article_count} ({dom.evaluated_count}/{dom.failed_count}) | "
                f"{old_dci_s} | {new_dci_s} | {dom.r_byline:.1f}% | {dom.r_single:.1f}% | "
                f"{dom.r_coi:.1f}% | {dom.asi:.1f} | {dom.h_penalized:.3f} ({dom.mattr:.3f}) | "
                f"{dom.c_top3:.3f} | {astro_s} | {rho_s} |"
            )
        lines.append("")

    lines.extend(
        [
            "## Per-Article Before vs. After Delta Table",
            "",
            "| URL | Source | Old Model & Score/Band | New Model & Score/Band | Δ Score | G | Rule Diff (+ / -) | Mk1 Flag |",
            "| :--- | :---: | :--- | :--- | :---: | :---: | :--- | :--- |",
        ]
    )
    for item in result.article_deltas:
        old_str = (
            f"{item.old_model or '—'}: {item.old_score:.1f} ({item.old_classification or '—'})"
            if item.old_score is not None
            else "—"
        )
        if item.fetch_status == "OK" and item.new_score is not None:
            new_str = f"{item.new_model or '—'}: {item.new_score:.1f} ({item.new_classification or '—'})"
            delta_str = f"{item.score_delta:+.1f}" if item.score_delta is not None else "—"
            g_str = f"{item.grounding_rate:.2f}" if item.grounding_rate is not None else "1.00"
        else:
            new_str = f"`{item.fetch_status}`"
            delta_str = "—"
            g_str = "—"
        diff_parts: List[str] = []
        if item.added_rules:
            diff_parts.append("+" + ",".join(item.added_rules))
        if item.removed_rules:
            diff_parts.append("-" + ",".join(item.removed_rules))
        rule_diff_str = " ".join(diff_parts) if diff_parts else "—"
        mk1_str = "; ".join(item.mk1_reasons) if item.mk1_flagged else "—"
        src_str = f"{item.source_mode}" + (" (hashΔ)" if item.content_hash_changed else "")
        lines.append(
            f"| {item.url} | {src_str} | {old_str} | {new_str} | {delta_str} | {g_str} | {rule_diff_str} | {mk1_str} |"
        )

    flagged_items = [a for a in result.article_deltas if a.mk1_flagged]
    if flagged_items:
        lines.extend(["", "## Mk1 Eyeball Flagged Deltas", ""])
        for item in flagged_items:
            delta_txt = f"{item.score_delta:+.1f}" if item.score_delta is not None else "N/A"
            lines.append(
                f"- **{item.url}** (`{item.old_score}` -> `{item.new_score}`, Δ `{delta_txt}`): "
                f"{'; '.join(item.mk1_reasons)}"
            )

    lines.append("")
    return "\n".join(lines)


__all__ = [
    "MK1_SCORE_DELTA_THRESHOLD",
    "BaselineRecord",
    "DomainAggregateDelta",
    "ReplayArticleDelta",
    "ReplayCostEstimate",
    "ReplayResult",
    "compute_domain_aggregates",
    "compute_mk1_flags",
    "compute_spearman_rank_correlation",
    "render_replay_markdown",
]
