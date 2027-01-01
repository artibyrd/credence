"""Submission Persistence & Consensus Finalization for Mempool API.

Extracted from queue.py to keep modules cohesive under the 500-LOC soft trigger with strict DAG imports.
Verified worker submissions are staged on AuditJob.staged_submissions_json until consensus quorum
finalizes, ensuring zero pre-consensus or anonymous text:// rows leak into public Audit/Violation tables
or inflate worker reputation telemetry / domain expertise.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.config import settings
from credence.mesh.models import BadgeAward
from credence.models import (
    MEMPOOL_UNANCHORED_PROVISIONAL_METHOD,
    Audit,
    AuditJob,
    DomainMetric,
    FeedItem,
    Snapshot,
    Violation,
    WorkerRecord,
    public_audit_clause,
)
from credence.pipeline.schemas import AuditReport
from credence.server.api.queue_guards import (
    MAX_TOKENS_DONATED_PER_SUBMIT,
    compute_consensus_verdict,
    compute_effective_quorum,
    has_met_consensus_quorum,
)
from credence.server.api.queue_trust import (
    classify_trusted_participants,
    resolve_trusted_worker_pubkeys,
)
from credence.server.api.worker_telemetry import credit_finalized_worker_telemetry
from credence.server.api.workers import compute_worker_quality_score
from credence.subjects.expertise import (
    _compute_prior_baseline,
    _parse_recent_deviations,
    compute_divergence_acceleration_dampening,
    compute_metric_days_active,
    get_node_subject_metric_summary,
)
from credence.worker.leases import resolve_model_family


def parse_iso_utc(raw: str) -> datetime:
    """Parse an ISO-8601 timestamp string and ensure UTC timezone awareness."""
    dt = datetime.fromisoformat(raw)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _parse_staged_submissions(raw_json: Optional[str]) -> List[Dict[str, Any]]:
    """Decode staged pre-consensus worker submissions safely."""
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return []
    return [entry for entry in parsed if isinstance(entry, dict) and entry.get("worker_pubkey")]


async def _materialize_finalized_audits(
    session: AsyncSession,
    job: AuditJob,
    completed_workers: List[str],
    staged_by_pubkey: Dict[str, Dict[str, Any]],
    legacy_audit_by_pubkey: Dict[str, Audit],
    trusted_participant_pubkeys: set[str],
) -> None:
    """Persist Snapshot, Audit, and Violation rows strictly once trust-anchored consensus has finalized."""
    snapshot = (await session.exec(select(Snapshot).where(Snapshot.url == job.url))).first()
    if not snapshot:
        first_rep_dict: Dict[str, Any] = next(
            (staged_by_pubkey[pk].get("report", {}) for pk in completed_workers if pk in staged_by_pubkey),
            {},
        )
        snapshot = Snapshot(
            url=job.url,
            content_sha256=job.content_sha256 or str(first_rep_dict.get("content_sha256") or ""),
            simhash_64=str(first_rep_dict.get("simhash_64") or "0x0"),
            clean_text_length=len(job.normalized_text or ""),
            word_count=len((job.normalized_text or "").split()),
        )
        session.add(snapshot)
        await session.flush()

    for pubkey in completed_workers:
        if pubkey in legacy_audit_by_pubkey and pubkey not in staged_by_pubkey:
            continue
        entry = staged_by_pubkey.get(pubkey)
        if not entry:
            continue
        rep = AuditReport.model_validate(entry["report"])
        eval_method = (
            "worker_volunteer_mempool"
            if pubkey in trusted_participant_pubkeys
            else MEMPOOL_UNANCHORED_PROVISIONAL_METHOD
        )
        audit_record = Audit(
            snapshot_id=snapshot.id,
            content_sha256=snapshot.content_sha256,
            suspicion_score=rep.suspicion_score,
            suspicion_density=rep.suspicion_density,
            confidence_score=rep.confidence_score,
            classification=rep.classification,
            is_satire=rep.is_satire,
            content_type=rep.content_type,
            node_pubkey=rep.node_pubkey,
            node_signature=rep.node_signature,
            evaluation_method=eval_method,
            evaluation_model=str(entry.get("model_slug") or rep.evaluation_model or ""),
        )
        session.add(audit_record)
        await session.flush()

        for v in rep.violations:
            session.add(
                Violation(
                    audit_id=audit_record.id,
                    rule_id=v.rule_id,
                    rule_uri=v.rule_uri,
                    domain=v.domain,
                    cluster_id=v.cluster_id,
                    severity=v.severity,
                    confidence=v.confidence,
                    quote_or_element=v.quote_or_element,
                    reasoning=v.reasoning,
                )
            )


async def record_grounding_rejection(
    session: AsyncSession,
    worker: WorkerRecord,
    job: AuditJob,
    remaining_leases: List[Dict[str, Any]],
    now: datetime,
) -> None:
    """Slash worker quality score and release lease on ungrounded submission."""
    worker.grounding_rejections_count += 1
    worker.quality_score = compute_worker_quality_score(
        worker.total_completed,
        worker.bounties_cleared,
        worker.grounded_violations_count,
        worker.first_seen,
        worker.grounding_rejections_count,
        worker.divergence_slashes_count,
    )
    worker.last_seen = now
    job.active_leases_json = json.dumps(remaining_leases)
    if not remaining_leases and job.status == "claimed":
        job.status = "pending"
    session.add(worker)
    session.add(job)
    await session.commit()


async def persist_verified_submission(
    session: AsyncSession,
    job: AuditJob,
    worker: WorkerRecord,
    report_obj: AuditReport,
    model_family: str,
    model_slug: str,
    worker_pubkey: str,
    matched_lease: Dict[str, Any],
    remaining_leases: List[Dict[str, Any]],
    completed_models: List[str],
    completed_workers: List[str],
    raw_tokens: Any,
    now: datetime,
    is_operator_submission: bool = False,
) -> Tuple[List[BadgeAward], bool, bool]:
    """Stage verified worker submission and materialize Audits, telemetry, and expertise only on trust-anchored consensus."""
    try:
        clamped_tokens = max(0, min(int(raw_tokens), MAX_TOKENS_DONATED_PER_SUBMIT))
    except (TypeError, ValueError):
        clamped_tokens = 0

    elapsed_sec: Optional[float] = None
    acquired_raw: Optional[str] = matched_lease.get("acquired_at")
    if acquired_raw:
        elapsed_sec = round(max(0.0, (now - parse_iso_utc(acquired_raw)).total_seconds()), 3)

    # Update job lease, completion sets, and staged buffer (zero pre-consensus Audit or telemetry writes)
    job.active_leases_json = json.dumps(remaining_leases)
    completed_models.append(model_family)
    completed_workers.append(worker_pubkey)
    job.completed_models_json = json.dumps(completed_models)
    job.completed_workers_json = json.dumps(completed_workers)

    staged_submissions = [
        entry
        for entry in _parse_staged_submissions(job.staged_submissions_json)
        if entry.get("worker_pubkey") != worker_pubkey
    ]
    staged_submissions.append(
        {
            "worker_pubkey": worker_pubkey,
            "model_family": model_family,
            "model_slug": model_slug,
            "tokens_donated": clamped_tokens,
            "elapsed_sec": elapsed_sec,
            "submitted_at": now.isoformat(),
            "is_operator_submission": bool(is_operator_submission),
            "report": report_obj.model_dump(mode="json"),
        }
    )
    job.staged_submissions_json = json.dumps(staged_submissions)

    quorum_met = has_met_consensus_quorum(job, completed_workers, completed_models)
    if not remaining_leases and not quorum_met:
        job.status = "pending"

    is_anonymous_text = (not job.is_operator_enqueued) and job.url.lower().startswith("text://")

    # Record worker liveness only until consensus finalizes (N10)
    worker.model_slug = model_slug
    worker.model_family = model_family
    worker.last_seen = now
    session.add(worker)

    awards: List[BadgeAward] = []
    awaiting_trust_anchor = False

    if quorum_met:
        await session.flush()

        staged_by_pubkey = {str(entry["worker_pubkey"]): entry for entry in staged_submissions}
        participating_workers = (
            await session.exec(select(WorkerRecord).where(col(WorkerRecord.worker_pubkey).in_(completed_workers)))
        ).all()
        worker_by_pubkey = {w.worker_pubkey: w for w in participating_workers}
        trusted_pubkeys = resolve_trusted_worker_pubkeys()
        trusted_participant_pubkeys, _ = classify_trusted_participants(
            completed_workers=completed_workers,
            completed_models=completed_models,
            staged_by_pubkey=staged_by_pubkey,
            worker_by_pubkey=worker_by_pubkey,
            trusted_pubkeys=trusted_pubkeys,
        )

        # P0-S2-1 Trust-Anchored Finalization Gate: never finalize without >=1 trust anchor
        if not trusted_participant_pubkeys:
            awaiting_trust_anchor = True
            if not remaining_leases:
                job.status = "pending"
            job.is_consensus_ready = False
            job.consensus_verdict_json = None
            session.add(job)
            await session.commit()
            return [], False, True

        subject_id: Optional[str] = getattr(job, "subject_id", None) or getattr(job, "subject_tag", None)
        if not subject_id:
            feed_item = (await session.exec(select(FeedItem).where(FeedItem.item_url == job.url))).first()
            if feed_item and feed_item.subject_id:
                subject_id = feed_item.subject_id

        missing_pubkeys = [pk for pk in completed_workers if pk not in staged_by_pubkey]
        legacy_audit_by_pubkey: Dict[str, Audit] = {}
        if missing_pubkeys:
            existing_snap = (await session.exec(select(Snapshot).where(Snapshot.url == job.url))).first()
            if existing_snap and existing_snap.id is not None:
                legacy_rows = (
                    await session.exec(
                        select(Audit)
                        .where(
                            public_audit_clause(),
                            Audit.snapshot_id == existing_snap.id,
                            col(Audit.node_pubkey).in_(missing_pubkeys),
                        )
                        .order_by(col(Audit.id))
                    )
                ).all()
                for row in legacy_rows:
                    if row.node_pubkey:
                        legacy_audit_by_pubkey[row.node_pubkey] = row

        worker_qualities = {w.worker_pubkey: w.quality_score for w in participating_workers}
        peer_recent_deviations: Dict[str, List[float]] = {}
        peer_baseline_deviations: Dict[str, Optional[float]] = {}
        for w in participating_workers:
            w_recent = _parse_recent_deviations(w.recent_deviations_json)
            prior_evals = w.consensus_evaluations_count if w.consensus_evaluations_count > 0 else w.total_completed
            w_baseline = _compute_prior_baseline(prior_evals, w.median_deviations_sum, w_recent)
            peer_recent_deviations[w.worker_pubkey] = w_recent
            peer_baseline_deviations[w.worker_pubkey] = w_baseline

        subject_expertise_map: Optional[Dict[str, float]] = None
        peer_eval_counts: Dict[str, int] = {}
        peer_unique_domains: Optional[Dict[str, int]] = None
        peer_days_active: Dict[str, float] = {}
        if subject_id:
            subject_expertise_map = {}
            peer_unique_domains = {}
            for w in participating_workers:
                exp_val, eval_cnt, dom_cnt, days_cnt = await get_node_subject_metric_summary(
                    session, w.worker_pubkey, subject_id
                )
                subject_expertise_map[w.worker_pubkey] = exp_val
                peer_eval_counts[w.worker_pubkey] = eval_cnt
                peer_unique_domains[w.worker_pubkey] = dom_cnt
                peer_days_active[w.worker_pubkey] = days_cnt
            dm_rows = (
                await session.exec(
                    select(DomainMetric).where(
                        DomainMetric.subject_id == subject_id,
                        col(DomainMetric.node_pubkey).in_(completed_workers),
                    )
                )
            ).all()
            for dm in dm_rows:
                dm_recent = _parse_recent_deviations(dm.recent_deviations_json)
                dm_baseline = _compute_prior_baseline(dm.evaluations_count, dm.median_deviations_sum, dm_recent)
                dm_damp = compute_divergence_acceleration_dampening(dm_recent, baseline_deviation=dm_baseline)
                w_damp = compute_divergence_acceleration_dampening(
                    peer_recent_deviations.get(dm.node_pubkey, []),
                    baseline_deviation=peer_baseline_deviations.get(dm.node_pubkey),
                )
                if dm_damp < w_damp:
                    peer_recent_deviations[dm.node_pubkey] = dm_recent
                    peer_baseline_deviations[dm.node_pubkey] = dm_baseline
        else:
            for w in participating_workers:
                peer_eval_counts[w.worker_pubkey] = max(w.consensus_evaluations_count, w.total_completed)
                peer_days_active[w.worker_pubkey] = compute_metric_days_active(w.first_seen, w.last_seen)

        audits_list: List[Dict[str, Any]] = []
        scores_by_pubkey: Dict[str, float] = {}
        viol_counts_by_pubkey: Dict[str, int] = {}
        for pubkey in completed_workers:
            w_rec = worker_by_pubkey.get(pubkey)
            if pubkey in staged_by_pubkey:
                entry = staged_by_pubkey[pubkey]
                rep_data = entry.get("report") or {}
                viols_data = list(rep_data.get("violations") or [])
                slug = str(entry.get("model_slug") or rep_data.get("evaluation_model") or "")
                family = str(entry.get("model_family") or (resolve_model_family(slug) if slug else "general"))
                score_val = float(rep_data.get("suspicion_score", 0.0))
                scores_by_pubkey[pubkey] = score_val
                viol_counts_by_pubkey[pubkey] = len(viols_data)
                audits_list.append(
                    {
                        "url": job.url,
                        "content_sha256": str(rep_data.get("content_sha256") or job.content_sha256),
                        "node_pubkey": pubkey,
                        "model_family": family,
                        "suspicion_score": score_val,
                        "confidence_score": float(rep_data.get("confidence_score", 0.9)),
                        "classification": str(rep_data.get("classification") or "CLEAN"),
                        "is_satire": bool(rep_data.get("is_satire", False)),
                        "violations": viols_data,
                    }
                )
            elif pubkey in legacy_audit_by_pubkey:
                a = legacy_audit_by_pubkey[pubkey]
                viols = list((await session.exec(select(Violation).where(Violation.audit_id == a.id))).all())
                family = (
                    resolve_model_family(a.evaluation_model)
                    if a.evaluation_model
                    else (w_rec.model_family if w_rec else "general")
                )
                scores_by_pubkey[pubkey] = float(a.suspicion_score)
                viol_counts_by_pubkey[pubkey] = len(viols)
                audits_list.append(
                    {
                        "url": job.url,
                        "content_sha256": a.content_sha256,
                        "node_pubkey": a.node_pubkey,
                        "model_family": family,
                        "suspicion_score": a.suspicion_score,
                        "confidence_score": a.confidence_score,
                        "classification": a.classification,
                        "is_satire": a.is_satire,
                        "violations": [v.model_dump() for v in viols],
                    }
                )

        # Authoritative consensus runs strictly over trust-anchored/graduated participants (anti-pre-stuffing defense)
        authoritative_audits = [a for a in audits_list if a["node_pubkey"] in trusted_participant_pubkeys]
        verdict_dict = compute_consensus_verdict(
            authoritative_audits,
            worker_qualities,
            peer_recent_deviations=peer_recent_deviations,
            subject_id=subject_id,
            subject_expertise_map=subject_expertise_map,
            peer_baseline_deviations=peer_baseline_deviations,
            peer_eval_counts=peer_eval_counts,
            peer_unique_domains=peer_unique_domains,
            peer_days_active=peer_days_active,
        )

        # Single-Lineage Galileo Auto-Escalation: expand quorum +1 (up to cap 4) before materializing Audits
        grounded_families = {
            a["model_family"]
            for a in authoritative_audits
            if any(v.get("is_grounded", True) for v in a.get("violations", []))
        }
        other_families = {a["model_family"] for a in authoritative_audits} - grounded_families
        all_other_clean = bool(other_families) and all(
            float(a.get("suspicion_score", 0.0)) <= 15.0
            for a in authoritative_audits
            if a["model_family"] in other_families
        )

        effective_quorum = compute_effective_quorum(job)
        if (
            settings.MEMPOOL_GALILEO_ESCALATION_ENABLED
            and verdict_dict.get("galileo_override") is True
            and len(grounded_families) == 1
            and all_other_clean
            and effective_quorum < 4
        ):
            verdict_dict["provisional_galileo"] = True
            job.target_quorum = min(4, effective_quorum + 1)
            job.is_consensus_ready = False
            job.status = "claimed" if remaining_leases else "pending"
            job.completed_at = None
            job.consensus_verdict_json = json.dumps(verdict_dict)
            session.add(job)
            await session.commit()
            return [], False, False

        verdict_dict["trust_anchored"] = True
        job.status = "completed"
        job.is_consensus_ready = True
        job.completed_at = now
        job.staged_submissions_json = "[]"
        job.consensus_verdict_json = None if is_anonymous_text else json.dumps(verdict_dict)
        session.add(job)

        if not is_anonymous_text:
            await _materialize_finalized_audits(
                session=session,
                job=job,
                completed_workers=completed_workers,
                staged_by_pubkey=staged_by_pubkey,
                legacy_audit_by_pubkey=legacy_audit_by_pubkey,
                trusted_participant_pubkeys=trusted_participant_pubkeys,
            )
            awards = await credit_finalized_worker_telemetry(
                session=session,
                job=job,
                completed_workers=completed_workers,
                completed_models=completed_models,
                worker_by_pubkey=worker_by_pubkey,
                staged_by_pubkey=staged_by_pubkey,
                scores_by_pubkey=scores_by_pubkey,
                viol_counts_by_pubkey=viol_counts_by_pubkey,
                submitting_pubkey=worker_pubkey,
                median_score=float(verdict_dict["median_score"]),
                subject_id=subject_id,
                now=now,
                trusted_participant_pubkeys=trusted_participant_pubkeys,
            )

    session.add(job)
    await session.commit()
    return awards, job.is_consensus_ready, awaiting_trust_anchor
