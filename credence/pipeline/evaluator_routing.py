"""Profile-Aware Model Routing, Triage, and Ambiguity Escalation for Credence Evaluator.

Companion module to `credence.pipeline.evaluator` keeping `evaluator.py` lean (<500 LOC) while
wiring `CostProfileConfig` triage, primary, and escalation models into live execution.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, List, Optional, Sequence, Tuple

from sqlmodel.ext.asyncio.session import AsyncSession

from credence.config import CostProfileConfig
from credence.ingestion.snapshot import DualCaptureResult
from credence.pipeline.adapters import BaseLLMProvider, LLMResponse
from credence.pipeline.governor import evaluate_quality_and_should_escalate
from credence.pipeline.model_registry import normalize_model_id
from credence.pipeline.schemas import SpecialistViolationFinding
from credence.pipeline.scoring import (
    compute_aggregate_confidence,
    compute_calibrated_score,
    compute_raw_suspicion,
)
from credence.pipeline.subagents import (
    build_cluster_specialist_prompt,
    build_satire_provenance_prompt,
    parse_cluster_response,
    parse_satire_response,
    validate_all_violations,
)
from credence.taxonomy_loader import TaxonomyRegistry

AMBIGUOUS_SCORE_BAND: Tuple[float, float] = (12.0, 45.0)


@dataclass
class RoutedLLMEvalResult:
    """Outcome of a profile-routed multi-stage LLM evaluation (triage -> primary -> escalation)."""

    is_satire: bool
    content_type: str
    satire_notes: Optional[str]
    violations: List[SpecialistViolationFinding]
    model_name: str
    total_tokens_used: int
    escalated: bool = False
    escalation_reason: Optional[str] = None


def resolve_role_provider(
    *,
    role_model_id: Optional[str],
    primary_provider: BaseLLMProvider,
    provider_injected: bool,
    provider_resolver: Callable[..., Optional[BaseLLMProvider]],
) -> BaseLLMProvider:
    """Resolve a profile role provider (triage/escalation), preserving explicitly injected providers."""
    if provider_injected or not role_model_id:
        return primary_provider
    if normalize_model_id(role_model_id) == normalize_model_id(primary_provider.model_name):
        return primary_provider
    resolved = provider_resolver(model_id=role_model_id)
    if resolved is not None and resolved.has_credentials():
        if normalize_model_id(resolved.model_name) == normalize_model_id(role_model_id):
            return resolved
    return primary_provider


def should_escalate_evaluation(
    profile_override: Optional[CostProfileConfig],
    checked_violations: List[SpecialistViolationFinding],
    confidence: float,
    preliminary_score: float,
) -> Tuple[bool, str]:
    """Determine whether the profile's escalation model should run secondary verification."""
    if profile_override is None:
        return False, "NO_PROFILE"

    has_escalation_target = (
        profile_override.enable_deep_verification
        or profile_override.escalation_model != profile_override.primary_model
        or profile_override.escalation_thinking_level != profile_override.default_thinking_level
    )
    if not has_escalation_target:
        return False, "NO_ESCALATION_TARGET"

    if profile_override.enable_deep_verification:
        return True, "DEEP_VERIFICATION_ENABLED"

    gate_escalate, gate_reason = evaluate_quality_and_should_escalate(
        checked_violations, confidence=confidence, suspicion_score=preliminary_score
    )
    if gate_escalate:
        return True, gate_reason

    lo, hi = AMBIGUOUS_SCORE_BAND
    if lo <= preliminary_score <= hi:
        return True, f"Ambiguous intermediate suspicion score ({preliminary_score:.1f} in [{lo:.1f}, {hi:.1f}])."

    return False, "QUALITY_VERIFIED"


def _find_cluster_domain(cluster: Any, active_reg: TaxonomyRegistry) -> str:
    cat = next(
        (
            c
            for c in active_reg.list_catalogs()
            if any(
                cl.cluster_id == cluster.cluster_id or cluster.cluster_id.startswith(cl.cluster_id) for cl in c.clusters
            )
        ),
        None,
    )
    return cat.domain if cat else "GENERAL"


async def _run_cluster_swarm(
    clusters: Sequence[Any],
    snapshot: DualCaptureResult,
    active_reg: TaxonomyRegistry,
    provider: BaseLLMProvider,
    thinking_level: str,
) -> Tuple[List[SpecialistViolationFinding], int, int, int]:
    """Run granular specialist cluster evaluations in parallel and return parsed findings + token totals."""
    specialist_tasks = []
    for cluster in clusters:
        domain_name = _find_cluster_domain(cluster, active_reg)
        p_text = build_cluster_specialist_prompt(cluster, snapshot.extracted, domain_name=domain_name)
        specialist_tasks.append((cluster, domain_name, provider.generate(p_text, thinking_level=thinking_level)))

    results = await asyncio.gather(*[t[2] for t in specialist_tasks], return_exceptions=True)
    prompt_tok = comp_tok = think_tok = 0
    findings: List[SpecialistViolationFinding] = []
    for (cluster, domain_name, _), resp in zip(specialist_tasks, results, strict=True):
        if isinstance(resp, LLMResponse):
            prompt_tok += resp.prompt_tokens
            comp_tok += resp.completion_tokens
            think_tok += resp.thinking_tokens
            parsed_rep = parse_cluster_response(resp.text, cluster, domain_name=domain_name, reg=active_reg)
            findings.extend(parsed_rep.violations)
    return findings, prompt_tok, comp_tok, think_tok


async def run_routed_llm_evaluation(
    *,
    snapshot: DualCaptureResult,
    clusters: Sequence[Any],
    active_reg: TaxonomyRegistry,
    primary_provider: BaseLLMProvider,
    provider_injected: bool,
    profile_override: Optional[CostProfileConfig],
    dom_structural_violations: List[SpecialistViolationFinding],
    initial_is_satire: bool,
    initial_content_type: str,
    initial_satire_notes: Optional[str],
    session: Optional[AsyncSession],
    provider_resolver: Callable[..., Optional[BaseLLMProvider]],
    record_usage_fn: Callable[..., Awaitable[Any]],
) -> RoutedLLMEvalResult:
    """Execute triage -> primary cluster swarm -> conditional ambiguity/deep escalation."""
    is_satire = initial_is_satire
    content_type = initial_content_type
    satire_notes = initial_satire_notes

    triage_level = profile_override.triage_thinking_level if profile_override else "low"
    cluster_level = profile_override.default_thinking_level if profile_override else "medium"
    escalation_level = profile_override.escalation_thinking_level if profile_override else cluster_level

    triage_provider = resolve_role_provider(
        role_model_id=profile_override.triage_model if profile_override else None,
        primary_provider=primary_provider,
        provider_injected=provider_injected,
        provider_resolver=provider_resolver,
    )

    # 1a. Satire & provenance triage pass
    satire_prompt = build_satire_provenance_prompt(snapshot.extracted, reg=active_reg)
    satire_resp = await triage_provider.generate(satire_prompt, thinking_level=triage_level)
    satire_verdict = parse_satire_response(satire_resp.text)
    if satire_verdict.is_satire or snapshot.extracted.is_satire_cue:
        is_satire = True
        content_type = satire_verdict.classification if satire_verdict.is_satire else "SATIRE_PARODY"
        satire_notes = (
            satire_verdict.notes
            or f"Satire cues: {', '.join(satire_verdict.satire_cues_found or snapshot.extracted.satire_cue_reasons)}"
        )

    # 1b. Primary cluster-level specialist swarm
    discovered: List[SpecialistViolationFinding] = list(dom_structural_violations)
    existing_keys = {(v.rule_id, v.quote_or_element) for v in discovered}

    prim_findings, prim_in, prim_out, prim_think = await _run_cluster_swarm(
        clusters=clusters,
        snapshot=snapshot,
        active_reg=active_reg,
        provider=primary_provider,
        thinking_level=cluster_level,
    )
    for finding in prim_findings:
        key = (finding.rule_id, finding.quote_or_element)
        if key not in existing_keys:
            discovered.append(finding)
            existing_keys.add(key)

    # 1c. Preliminary grounding & ambiguity/deep-verification escalation gate
    full_source_text = (
        f"{snapshot.extracted.title or ''}\n{snapshot.extracted.byline or ''}\n{snapshot.extracted.clean_text}"
    )
    prelim_checked = validate_all_violations(discovered, raw_text=full_source_text, raw_html=snapshot.raw_html)
    prelim_grounded = [v for v in prelim_checked if v.is_grounded]
    prelim_raw = compute_raw_suspicion(prelim_grounded)
    prelim_score = compute_calibrated_score(raw_score=prelim_raw, is_satire=is_satire)
    prelim_conf = compute_aggregate_confidence(prelim_grounded)

    do_escalate, esc_reason = should_escalate_evaluation(
        profile_override=profile_override,
        checked_violations=prelim_checked,
        confidence=prelim_conf,
        preliminary_score=prelim_score,
    )

    esc_in = esc_out = esc_think = 0
    effective_model_name = primary_provider.model_name
    escalation_provider: Optional[BaseLLMProvider] = None

    if do_escalate and profile_override is not None:
        escalation_provider = resolve_role_provider(
            role_model_id=profile_override.escalation_model,
            primary_provider=primary_provider,
            provider_injected=provider_injected,
            provider_resolver=provider_resolver,
        )
        flagged_cluster_ids = {v.cluster_id for v in prelim_checked if v.cluster_id}
        target_clusters = [c for c in clusters if c.cluster_id in flagged_cluster_ids] or list(clusters)
        esc_findings, esc_in, esc_out, esc_think = await _run_cluster_swarm(
            clusters=target_clusters,
            snapshot=snapshot,
            active_reg=active_reg,
            provider=escalation_provider,
            thinking_level=escalation_level,
        )
        for finding in esc_findings:
            key = (finding.rule_id, finding.quote_or_element)
            if key not in existing_keys:
                discovered.append(finding)
                existing_keys.add(key)
        effective_model_name = escalation_provider.model_name

    # Record per-role token attribution in SQLite governor ledger
    triage_in, triage_out, triage_think = (
        satire_resp.prompt_tokens,
        satire_resp.completion_tokens,
        satire_resp.thinking_tokens,
    )
    total_tokens = (
        triage_in + triage_out + triage_think + prim_in + prim_out + prim_think + esc_in + esc_out + esc_think
    )

    if session is not None:
        if triage_provider.model_name != primary_provider.model_name:
            await record_usage_fn(
                session=session,
                model_name=triage_provider.model_name,
                prompt_tokens=triage_in,
                completion_tokens=triage_out,
                thinking_tokens=triage_think,
                caller="evaluator_triage",
            )
            await record_usage_fn(
                session=session,
                model_name=primary_provider.model_name,
                prompt_tokens=prim_in,
                completion_tokens=prim_out,
                thinking_tokens=prim_think,
                caller="evaluator_pipeline",
            )
        else:
            await record_usage_fn(
                session=session,
                model_name=primary_provider.model_name,
                prompt_tokens=triage_in + prim_in,
                completion_tokens=triage_out + prim_out,
                thinking_tokens=triage_think + prim_think,
                caller="evaluator_pipeline",
            )
        if do_escalate and escalation_provider is not None:
            await record_usage_fn(
                session=session,
                model_name=escalation_provider.model_name,
                prompt_tokens=esc_in,
                completion_tokens=esc_out,
                thinking_tokens=esc_think,
                caller="evaluator_escalation",
                was_escalated=True,
            )

    return RoutedLLMEvalResult(
        is_satire=is_satire,
        content_type=content_type,
        satire_notes=satire_notes,
        violations=discovered,
        model_name=effective_model_name,
        total_tokens_used=total_tokens,
        escalated=do_escalate,
        escalation_reason=esc_reason if do_escalate else None,
    )


__all__ = [
    "AMBIGUOUS_SCORE_BAND",
    "RoutedLLMEvalResult",
    "resolve_role_provider",
    "run_routed_llm_evaluation",
    "should_escalate_evaluation",
]
