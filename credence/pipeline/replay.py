"""Reusable Domain-Agnostic Longitudinal Audit Replay Engine for Credence.

Re-evaluates archived cohorts (from `reports.json`, local SQLite DB, or a URL list)
against historical baselines to measure Before vs. After epistemic, grounding,
entropy, and cost deltas across model generations and scoring updates.

Key invariants enforced:
- `inv-sovereign-config-decoupling`: zero hardcoded tenant domains.
- Local-First Execution Policy (`--venue auto`): routes `"antigravity-harness"`
  models through local `AntigravityCLIProvider` ($0.00 external API billing) before
  falling back to commercial APIs under `COST_PROFILES[profile].max_daily_budget_usd`.
- Strict synthetic-URL & dummy-hash filtering by default (`--include-synthetic` opt-in).
- Zero-fabrication error telemetry: records `HTTP_404`, `BOT_WALL`, `NO_SNAPSHOT`,
  and `ERROR` explicitly without polluting score averages.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from credence.config import COST_PROFILES, CostProfile, CostProfileConfig
from credence.pipeline.adapters import AntigravityCLIProvider, BaseLLMProvider, LLMResponse
from credence.pipeline.cross_model_benchmark import resolve_provider_for_model
from credence.pipeline.cross_model_scoring import SpendCapExceededError, compute_call_cost_usd
from credence.pipeline.evaluator import evaluate_snapshot
from credence.pipeline.model_registry import get_model_spec, normalize_model_id
from credence.pipeline.replay_io import (
    SYNTHETIC_DOMAINS,
    VALID_SHA256_RE,
    build_snapshot_index,
    fetch_live_snapshot,
    find_archived_snapshot_path,
    is_synthetic_record,
    load_baseline_records,
    resolve_archived_snapshot,
)
from credence.pipeline.replay_report import (
    MK1_SCORE_DELTA_THRESHOLD,
    BaselineRecord,
    DomainAggregateDelta,
    ReplayArticleDelta,
    ReplayCostEstimate,
    ReplayResult,
    compute_domain_aggregates,
    compute_mk1_flags,
    compute_spearman_rank_correlation,
    render_replay_markdown,
)
from credence.taxonomy_loader import TaxonomyRegistry, registry

REPLAY_SCHEMA_VERSION = "1.0.0"

# Per-profile estimated token budgets per full cluster-swarm article pass:
# (prompt_tokens, completion_plus_thinking_tokens, escalation_probability, escalation_output_tokens)
_PROFILE_TOKEN_MODEL: Dict[CostProfile, Tuple[int, int, float, int]] = {
    CostProfile.OFFLINE: (0, 0, 0.0, 0),
    CostProfile.FREE: (18_000, 4_000, 0.0, 0),
    CostProfile.ECONOMY: (18_000, 10_000, 0.0, 0),
    CostProfile.BALANCED: (18_000, 22_000, 0.20, 13_000),
    CostProfile.ULTRA: (24_000, 60_000, 0.20, 18_000),
}


def resolve_replay_provider(
    *,
    profile: CostProfile,
    venue: str = "auto",
    model_override: Optional[str] = None,
    provider_override: Optional[BaseLLMProvider] = None,
) -> Tuple[Optional[BaseLLMProvider], str, str, bool]:
    """Resolve replay LLM provider, canonical model ID, execution venue, and billable flag."""
    profile_cfg = COST_PROFILES[profile]
    resolved_model = normalize_model_id(model_override) if model_override else profile_cfg.primary_model

    if provider_override is not None:
        is_agy = isinstance(provider_override, AntigravityCLIProvider)
        resolved_v = "agy" if is_agy else ("api" if venue == "api" else "custom")
        return provider_override, getattr(provider_override, "model_name", resolved_model), resolved_v, (venue == "api")

    if profile == CostProfile.OFFLINE or resolved_model == "offline-heuristic":
        return None, "offline-heuristic", "offline", False

    venue_norm = (venue or "auto").strip().lower()
    if venue_norm not in ("auto", "agy", "api"):
        raise ValueError(f"Unsupported venue '{venue}'. Must be one of: auto, agy, api.")

    spec = get_model_spec(resolved_model)
    supports_agy = bool(spec and "antigravity-harness" in spec.supported_surfaces)

    if venue_norm == "agy":
        return AntigravityCLIProvider(model_name=resolved_model), resolved_model, "agy", False

    if venue_norm == "auto" and supports_agy:
        agy_provider = AntigravityCLIProvider(model_name=resolved_model)
        if agy_provider.has_credentials():
            return agy_provider, resolved_model, "agy", False

    api_provider = resolve_provider_for_model(resolved_model, venue="api")
    return api_provider, resolved_model, "api", True


def compute_replay_cost_estimate(
    *,
    cohort_size: int,
    profile: CostProfile,
    venue: str = "auto",
    model_override: Optional[str] = None,
    max_spend_usd: Optional[float] = None,
    resolved_venue: Optional[str] = None,
) -> ReplayCostEstimate:
    """Compute upfront pre-flight USD cost estimate from `model_registry.py` pricing."""
    cfg = COST_PROFILES[profile]
    primary_model = normalize_model_id(model_override) if model_override else cfg.primary_model
    escalation_model = normalize_model_id(model_override) if model_override else cfg.escalation_model
    triage_model = normalize_model_id(model_override) if model_override else cfg.triage_model

    if resolved_venue is None:
        _, _, resolved_venue, _ = resolve_replay_provider(profile=profile, venue=venue, model_override=model_override)

    is_billable = resolved_venue == "api" and profile != CostProfile.OFFLINE
    cost_venue = "api" if is_billable else resolved_venue
    prompt_tok, out_tok, esc_prob, esc_out_tok = _PROFILE_TOKEN_MODEL.get(profile, (18_000, 15_000, 0.0, 0))
    primary_cost = compute_call_cost_usd(
        primary_model, prompt_tok, out_tok, 0, allow_unpriced=not is_billable, venue=cost_venue
    )
    esc_cost = (
        esc_prob
        * compute_call_cost_usd(
            escalation_model, prompt_tok, esc_out_tok, 0, allow_unpriced=not is_billable, venue=cost_venue
        )
        if esc_prob > 0
        else 0.0
    )
    per_article_api_eq = round(primary_cost + esc_cost, 6)
    total_api_eq = round(per_article_api_eq * max(0, cohort_size), 6)

    billable_est = total_api_eq if is_billable else 0.0
    effective_cap = float(max_spend_usd) if max_spend_usd is not None else float(cfg.max_daily_budget_usd)

    return ReplayCostEstimate(
        cohort_size=max(0, cohort_size),
        profile=profile.value,
        venue=venue,
        resolved_venue=resolved_venue,
        primary_model=primary_model,
        escalation_model=escalation_model,
        triage_model=triage_model,
        per_article_api_equivalent_usd=per_article_api_eq,
        total_api_equivalent_est_usd=total_api_eq,
        billable_est_usd=billable_est,
        max_spend_usd=round(effective_cap, 4),
        exceeds_cap=bool(is_billable and billable_est > effective_cap + 1e-9),
    )


class _MeteredReplayProvider(BaseLLMProvider):
    """Concurrency-bounded metering wrapper around a BaseLLMProvider for replay telemetry."""

    def __init__(self, inner: BaseLLMProvider, concurrency: int = 3) -> None:
        self._inner = inner
        self.model_name = inner.model_name
        self._sem = asyncio.Semaphore(max(1, concurrency))
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.thinking_tokens = 0
        self.call_count = 0
        self.error_count = 0

    def reset_counters(self) -> None:
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.thinking_tokens = 0
        self.call_count = 0
        self.error_count = 0

    def has_credentials(self) -> bool:
        return self._inner.has_credentials()

    async def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        thinking_budget: Optional[int] = None,
        temperature: float = 0.1,
        thinking_level: Optional[str] = None,
    ) -> LLMResponse:
        async with self._sem:
            self.call_count += 1
            try:
                resp = await self._inner.generate(
                    prompt=prompt,
                    system_instruction=system_instruction,
                    thinking_budget=thinking_budget,
                    temperature=temperature,
                    thinking_level=thinking_level,
                )
            except Exception:
                self.error_count += 1
                raise
            self.prompt_tokens += int(resp.prompt_tokens)
            self.completion_tokens += int(resp.completion_tokens)
            self.thinking_tokens += int(resp.thinking_tokens)
            return resp


async def run_longitudinal_replay(
    *,
    baseline_path: Optional[Path] = None,
    urls_file: Optional[Path] = None,
    domains: Optional[Sequence[str]] = None,
    source_mode: str = "auto",
    venue: str = "auto",
    profile: CostProfile | str = CostProfile.BALANCED,
    model_override: Optional[str] = None,
    max_spend_usd: Optional[float] = None,
    limit: Optional[int] = None,
    include_synthetic: bool = False,
    dry_run: bool = False,
    snapshot_dir: Optional[Path] = None,
    provider_override: Optional[BaseLLMProvider] = None,
    live_fetcher: Optional[Callable[[str], Any]] = None,
    reg: Optional[TaxonomyRegistry] = None,
) -> ReplayResult:
    """Execute a domain-agnostic longitudinal audit replay and produce a structured Delta Report."""
    if source_mode not in ("snapshots", "live", "auto"):
        raise ValueError(f"Unsupported source_mode '{source_mode}'. Must be snapshots, live, or auto.")

    active_profile = profile if isinstance(profile, CostProfile) else CostProfile(profile.strip().lower())
    profile_cfg: CostProfileConfig = COST_PROFILES[active_profile].model_copy()
    if model_override:
        norm_override = normalize_model_id(model_override)
        profile_cfg.primary_model = norm_override
        profile_cfg.escalation_model = norm_override
        profile_cfg.triage_model = norm_override

    records, total_loaded, filtered_synthetic = load_baseline_records(
        baseline_path=baseline_path,
        urls_file=urls_file,
        domains=domains,
        include_synthetic=include_synthetic,
        limit=limit,
    )

    snapshot_index = build_snapshot_index(snapshot_dir)
    snapshot_paths: Dict[str, Optional[Path]] = {
        rec.url: (
            find_archived_snapshot_path(rec, snapshot_index=snapshot_index, snapshot_dir=snapshot_dir)
            if source_mode in ("snapshots", "auto")
            else None
        )
        for rec in records
    }

    snapshot_hit_count = sum(1 for v in snapshot_paths.values() if v is not None)
    effective_cohort_count = snapshot_hit_count if source_mode == "snapshots" else len(records)

    raw_provider, resolved_model, resolved_venue, is_billable = resolve_replay_provider(
        profile=active_profile,
        venue=venue,
        model_override=model_override,
        provider_override=provider_override,
    )

    cost_estimate = compute_replay_cost_estimate(
        cohort_size=effective_cohort_count,
        profile=active_profile,
        venue=venue,
        model_override=model_override,
        max_spend_usd=max_spend_usd,
        resolved_venue=resolved_venue,
    )

    if not dry_run and cost_estimate.exceeds_cap:
        raise SpendCapExceededError(
            f"Estimated billable replay spend (${cost_estimate.billable_est_usd:.4f}) exceeds "
            f"--max-spend-usd cap (${cost_estimate.max_spend_usd:.2f}) for profile '{active_profile.value}'. "
            "Pass an explicit --max-spend-usd override or use --venue auto/agy."
        )

    generated_at = datetime.now(timezone.utc).isoformat()
    article_deltas: List[ReplayArticleDelta] = []
    actual_billable_spend = 0.0
    api_equivalent_spend = 0.0
    budget_halted = False

    if dry_run:
        for rec in records:
            has_snap = snapshot_paths.get(rec.url) is not None
            status = "NO_SNAPSHOT" if (source_mode == "snapshots" and not has_snap) else "DRY_RUN"
            src_used = "skipped" if status == "NO_SNAPSHOT" else ("snapshot" if has_snap else "live")
            article_deltas.append(
                ReplayArticleDelta(
                    url=rec.url,
                    domain=rec.domain,
                    title=rec.title,
                    source_mode=src_used,
                    fetch_status=status,
                    old_model=rec.evaluation_model,
                    old_score=rec.suspicion_score,
                    old_classification=rec.classification,
                    old_rule_ids=list(rec.rule_ids),
                    extracted_text=rec.article_text,
                )
            )
    else:
        active_reg = reg or registry
        if not active_reg.list_catalogs():
            active_reg.load_all()

        metered_provider = (
            _MeteredReplayProvider(raw_provider, concurrency=profile_cfg.concurrency_limit)
            if raw_provider is not None
            else None
        )
        fetcher = live_fetcher or fetch_live_snapshot

        for rec in records:
            if is_billable and actual_billable_spend >= cost_estimate.max_spend_usd:
                budget_halted = True
                break

            snap = (
                resolve_archived_snapshot(rec, snapshot_index=snapshot_index, snapshot_dir=snapshot_dir)
                if source_mode in ("snapshots", "auto") and snapshot_paths.get(rec.url) is not None
                else None
            )
            src_used = "snapshot"

            if snap is None:
                if source_mode == "snapshots":
                    article_deltas.append(
                        ReplayArticleDelta(
                            url=rec.url,
                            domain=rec.domain,
                            title=rec.title,
                            source_mode="skipped",
                            fetch_status="NO_SNAPSHOT",
                            old_model=rec.evaluation_model,
                            old_score=rec.suspicion_score,
                            old_classification=rec.classification,
                            old_rule_ids=list(rec.rule_ids),
                            error_message="No archived snapshot found in snapshot_dir",
                        )
                    )
                    continue
                src_used = "live"
                snap, fetch_status, fetch_err = await fetcher(rec.url)
                if snap is None or fetch_status != "OK":
                    article_deltas.append(
                        ReplayArticleDelta(
                            url=rec.url,
                            domain=rec.domain,
                            title=rec.title,
                            source_mode=src_used,
                            fetch_status=fetch_status,
                            old_model=rec.evaluation_model,
                            old_score=rec.suspicion_score,
                            old_classification=rec.classification,
                            old_rule_ids=list(rec.rule_ids),
                            error_message=fetch_err,
                        )
                    )
                    continue

            if metered_provider is not None:
                metered_provider.reset_counters()

            t0 = time.perf_counter()
            report = await evaluate_snapshot(
                snap,
                reg=active_reg,
                session=None,
                sign_result=False,
                profile_override=profile_cfg,
                provider=metered_provider,
            )
            elapsed = round(time.perf_counter() - t0, 2)

            p_tok = metered_provider.prompt_tokens if metered_provider else 0
            c_tok = metered_provider.completion_tokens if metered_provider else 0
            th_tok = metered_provider.thinking_tokens if metered_provider else 0
            spec_errs = metered_provider.error_count if metered_provider else 0
            article_api_eq = compute_call_cost_usd(
                resolved_model,
                p_tok,
                c_tok,
                th_tok,
                allow_unpriced=not is_billable,
                venue="api" if is_billable else resolved_venue,
            )
            article_billable = article_api_eq if is_billable else 0.0
            api_equivalent_spend += article_api_eq
            actual_billable_spend += article_billable

            total_viols = len(report.violations)
            grounded_viols = sum(1 for v in report.violations if v.is_grounded)
            grounding_rate = round(grounded_viols / total_viols, 4) if total_viols > 0 else 1.0

            old_rules = sorted(set(rec.rule_ids))
            new_rules = sorted({v.rule_id for v in report.violations})
            added_rules = sorted(set(new_rules) - set(old_rules))
            removed_rules = sorted(set(old_rules) - set(new_rules))

            score_delta = (
                round(report.suspicion_score - rec.suspicion_score, 1) if rec.suspicion_score is not None else None
            )
            mk1_flagged, mk1_reasons = compute_mk1_flags(
                old_score=rec.suspicion_score,
                new_score=report.suspicion_score,
                old_classification=rec.classification,
                new_classification=report.classification,
                grounding_rate=grounding_rate,
                threshold=MK1_SCORE_DELTA_THRESHOLD,
            )
            if spec_errs > 0:
                mk1_flagged = True
                mk1_reasons.append(f"specialist call errors: {spec_errs}")
            if report.quota_preserved and active_profile != CostProfile.OFFLINE:
                mk1_flagged = True
                mk1_reasons.append("fallback to offline heuristics (quota_preserved)")

            hash_changed = bool(
                src_used == "live"
                and rec.content_sha256
                and VALID_SHA256_RE.match(rec.content_sha256.lower())
                and snap.content_sha256 != rec.content_sha256
            )

            article_deltas.append(
                ReplayArticleDelta(
                    url=rec.url,
                    domain=rec.domain,
                    title=snap.extracted.title or rec.title,
                    source_mode=src_used,
                    fetch_status="OK",
                    content_hash_changed=hash_changed,
                    old_model=rec.evaluation_model,
                    old_score=rec.suspicion_score,
                    old_classification=rec.classification,
                    new_model=report.evaluation_model,
                    new_score=report.suspicion_score,
                    new_classification=report.classification,
                    new_suspicion_density=report.suspicion_density,
                    score_delta=score_delta,
                    grounding_rate=grounding_rate,
                    violations_count=total_viols,
                    old_rule_ids=old_rules,
                    new_rule_ids=new_rules,
                    added_rules=added_rules,
                    removed_rules=removed_rules,
                    mk1_flagged=mk1_flagged,
                    mk1_reasons=mk1_reasons,
                    tokens_used=report.tokens_used,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    thinking_tokens=th_tok,
                    billable_cost_usd=article_billable,
                    api_equivalent_cost_usd=article_api_eq,
                    duration_seconds=elapsed,
                    sourcing_ratios=dict(report.sourcing_ratios),
                    is_satire=report.is_satire,
                    quota_preserved=report.quota_preserved,
                    content_sha256=snap.content_sha256,
                    extracted_text=snap.extracted.clean_text,
                    specialist_errors=spec_errs,
                )
            )

    evaluated_items = [a for a in article_deltas if a.fetch_status == "OK" and a.new_score is not None]
    failed_items = [a for a in article_deltas if a.fetch_status not in ("OK", "DRY_RUN")]

    paired_old = [a.old_score for a in evaluated_items if a.old_score is not None and a.new_score is not None]
    paired_new = [a.new_score for a in evaluated_items if a.old_score is not None and a.new_score is not None]
    overall_rho = compute_spearman_rank_correlation(paired_old, paired_new)

    grounding_values = [a.grounding_rate for a in evaluated_items if a.grounding_rate is not None]
    overall_grounding = round(sum(grounding_values) / len(grounding_values), 4) if grounding_values else None

    domain_aggregates = compute_domain_aggregates(article_deltas, records)
    flagged_count = sum(1 for a in article_deltas if a.mk1_flagged)

    return ReplayResult(
        schema_version=REPLAY_SCHEMA_VERSION,
        generated_at=generated_at,
        baseline_path=str(baseline_path) if baseline_path else None,
        source_mode=source_mode,
        venue=venue,
        resolved_venue=resolved_venue,
        profile=active_profile.value,
        resolved_model=resolved_model,
        total_baseline_records=total_loaded,
        filtered_synthetic_count=filtered_synthetic,
        selected_count=len(records),
        snapshot_hit_count=snapshot_hit_count,
        evaluated_count=len(evaluated_items),
        failed_count=len(failed_items),
        dry_run=dry_run,
        cost_estimate=cost_estimate,
        actual_billable_spend_usd=round(actual_billable_spend, 6),
        api_equivalent_spend_usd=round(api_equivalent_spend, 6),
        budget_halted=budget_halted,
        overall_grounding_rate=overall_grounding,
        overall_spearman_rho=overall_rho,
        flagged_count=flagged_count,
        article_deltas=article_deltas,
        domain_aggregates=domain_aggregates,
    )


__all__ = [
    "MK1_SCORE_DELTA_THRESHOLD",
    "REPLAY_SCHEMA_VERSION",
    "SYNTHETIC_DOMAINS",
    "BaselineRecord",
    "DomainAggregateDelta",
    "ReplayArticleDelta",
    "ReplayCostEstimate",
    "ReplayResult",
    "SpendCapExceededError",
    "build_snapshot_index",
    "compute_domain_aggregates",
    "compute_mk1_flags",
    "compute_replay_cost_estimate",
    "compute_spearman_rank_correlation",
    "fetch_live_snapshot",
    "is_synthetic_record",
    "load_baseline_records",
    "render_replay_markdown",
    "resolve_archived_snapshot",
    "resolve_replay_provider",
    "run_longitudinal_replay",
]
