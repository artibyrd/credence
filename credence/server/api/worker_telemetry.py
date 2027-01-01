"""Finalized Worker Telemetry, Badge Accrual & Domain Expertise Admission Gates.

Extracted from queue_persistence.py to keep modules cohesive under the 500-LOC soft trigger.
Ensures worker reputation telemetry (bounties_cleared, quality_score, badges) and subject
DomainMetric expertise accrue strictly on finalized consensus jobs (never pre-consensus,
never anonymous text://, and never quorum < 3 / < 2 families / self-enqueued jobs).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.mesh.models import BadgeAward
from credence.mesh.worker_badges import evaluate_worker_badges
from credence.models import AuditJob, WorkerRecord
from credence.server.api.queue_guards import (
    MAX_TOKENS_DONATED_PER_SUBMIT,
    PUBLIC_MIN_MODEL_FAMILIES,
    PUBLIC_MIN_QUORUM,
)
from credence.server.api.queue_trust import UNANCHORED_SEVERE_DEVIATION_SLASH_THRESHOLD
from credence.server.api.workers import compute_worker_quality_score
from credence.subjects.expertise import (
    RECENT_WINDOW_SIZE,
    SLASH_STREAK_THRESHOLD,
    _compute_prior_baseline,
    _parse_recent_deviations,
    compute_divergence_acceleration_dampening,
    record_domain_evaluation,
)


def is_eligible_for_domain_expertise(
    job: AuditJob,
    completed_workers: List[str],
    completed_models: List[str],
    worker_pubkey: str,
) -> bool:
    """Return True iff a finalized consensus pass qualifies for subject DomainMetric accrual."""
    if len(set(completed_workers)) < PUBLIC_MIN_QUORUM:
        return False
    if len(set(completed_models)) < PUBLIC_MIN_MODEL_FAMILIES:
        return False
    if not job.url.lower().startswith(("http://", "https://")):
        return False
    if job.is_operator_enqueued:
        if job.enqueued_by_pubkey and worker_pubkey == job.enqueued_by_pubkey:
            return False
        if job.client_affinity and job.client_affinity.strip().lower() == worker_pubkey:
            return False
    return True


async def credit_finalized_worker_telemetry(
    session: AsyncSession,
    job: AuditJob,
    completed_workers: List[str],
    completed_models: List[str],
    worker_by_pubkey: Dict[str, WorkerRecord],
    staged_by_pubkey: Dict[str, Dict[str, Any]],
    scores_by_pubkey: Dict[str, float],
    viol_counts_by_pubkey: Dict[str, int],
    submitting_pubkey: str,
    median_score: float,
    subject_id: Optional[str],
    now: datetime,
    trusted_participant_pubkeys: Optional[set[str]] = None,
) -> List[BadgeAward]:
    """Credit finalized consensus telemetry, deviation slashing, badges, and eligible DomainMetric rows."""
    existing_workers = (await session.exec(select(WorkerRecord))).all()
    known_families: set[str] = set()
    for ew in existing_workers:
        if ew.total_completed > 0 and ew.model_family:
            known_families.add(ew.model_family)
        for mf in json.loads(ew.distinct_models_json or "[]"):
            known_families.add(mf)

    submitting_awards: List[BadgeAward] = []

    for pubkey in completed_workers:
        w_rec = worker_by_pubkey.get(pubkey)
        if not w_rec or pubkey not in scores_by_pubkey:
            continue

        staged_entry = staged_by_pubkey.get(pubkey) or {}
        w_family = str(staged_entry.get("model_family") or w_rec.model_family or "general")
        w_slug = str(staged_entry.get("model_slug") or w_rec.model_slug or "")
        viol_count = viol_counts_by_pubkey.get(pubkey, 0)

        try:
            clamped_tokens = max(0, min(int(staged_entry.get("tokens_donated", 0)), MAX_TOKENS_DONATED_PER_SUBMIT))
        except (TypeError, ValueError):
            clamped_tokens = 0

        if w_family not in known_families:
            w_rec.pioneer_families_count += 1
            known_families.add(w_family)

        distinct_models = json.loads(w_rec.distinct_models_json or "[]")
        if w_family not in distinct_models:
            distinct_models.append(w_family)
        w_rec.distinct_models_json = json.dumps(distinct_models)

        elapsed_sec = staged_entry.get("elapsed_sec")
        if isinstance(elapsed_sec, (int, float)) and not isinstance(elapsed_sec, bool):
            elapsed_val = max(0.0, float(elapsed_sec))
            if w_rec.fastest_turnaround_sec is None or elapsed_val < w_rec.fastest_turnaround_sec:
                w_rec.fastest_turnaround_sec = round(elapsed_val, 3)

        pass_ts = now
        raw_sub_ts = staged_entry.get("submitted_at")
        if isinstance(raw_sub_ts, str) and raw_sub_ts:
            try:
                pass_ts = datetime.fromisoformat(raw_sub_ts)
            except ValueError:
                pass_ts = now
        if pass_ts.weekday() >= 5:
            w_rec.weekend_completed_count += 1
        if 0 <= pass_ts.hour < 6:
            w_rec.night_owl_completed_count += 1

        prior_evals = (
            w_rec.consensus_evaluations_count if w_rec.consensus_evaluations_count > 0 else w_rec.total_completed
        )

        w_rec.model_family = w_family
        if w_slug:
            w_rec.model_slug = w_slug
        w_rec.total_completed += 1
        w_rec.bounties_cleared += 1
        w_rec.tokens_donated += clamped_tokens
        w_rec.grounded_violations_count += viol_count
        w_rec.last_seen = now
        if pubkey == submitting_pubkey:
            w_rec.consensus_anchors_count += 1

        deviation = abs(scores_by_pubkey[pubkey] - median_score)
        w_rec.consensus_evaluations_count = prior_evals + 1
        w_rec.median_deviations_sum += deviation

        recent_devs = _parse_recent_deviations(w_rec.recent_deviations_json)
        recent_devs = (recent_devs + [deviation])[-RECENT_WINDOW_SIZE:]
        w_rec.recent_deviations_json = json.dumps(recent_devs)

        baseline = _compute_prior_baseline(
            max(w_rec.consensus_evaluations_count, w_rec.total_completed),
            w_rec.median_deviations_sum,
            recent_devs,
        )
        dampening = compute_divergence_acceleration_dampening(recent_devs, baseline_deviation=baseline)
        if dampening == 0.0:
            w_rec.consecutive_zero_dampening += 1
        else:
            w_rec.consecutive_zero_dampening = 0

        if w_rec.consecutive_zero_dampening >= SLASH_STREAK_THRESHOLD:
            w_rec.divergence_slashes_count += 1
            w_rec.consecutive_zero_dampening = 0
        elif (
            trusted_participant_pubkeys is not None
            and pubkey not in trusted_participant_pubkeys
            and deviation >= UNANCHORED_SEVERE_DEVIATION_SLASH_THRESHOLD
        ):
            # Immediately slash unanchored newcomers submitting severe smear/whitewash outliers
            w_rec.divergence_slashes_count += 1

        w_rec.quality_score = compute_worker_quality_score(
            w_rec.total_completed,
            w_rec.bounties_cleared,
            w_rec.grounded_violations_count,
            w_rec.first_seen,
            w_rec.grounding_rejections_count,
            w_rec.divergence_slashes_count,
        )
        awards = evaluate_worker_badges(w_rec)
        w_rec.badges_unlocked_json = json.dumps([a.model_dump() for a in awards])
        if pubkey == submitting_pubkey:
            submitting_awards = awards
        session.add(w_rec)

        if subject_id and is_eligible_for_domain_expertise(
            job, completed_workers, completed_models, w_rec.worker_pubkey
        ):
            await record_domain_evaluation(
                session=session,
                node_pubkey=w_rec.worker_pubkey,
                subject_id=subject_id,
                median_deviation=deviation,
                grounded_quotes=viol_count,
                total_quotes=viol_count,
                origin_fqdn=job.url,
            )

    return submitting_awards
