"""FastMCP Tool & Resource Definitions for Credence."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import timedelta
from typing import Any, Optional

from mcp.server.mcpserver import Context, MCPServer
from sqlmodel import col, desc, select

from credence.config import COST_PROFILES, CostProfile, CostProfileConfig
from credence.db import get_async_session, init_db
from credence.ingestion.hasher import compute_content_sha256, compute_simhash
from credence.ingestion.security import MAX_INGESTION_PAYLOAD_BYTES, is_safe_url
from credence.models import Audit, AuditJob, Snapshot, Violation, WorkerRecord, public_audit_clause, utc_now
from credence.pipeline.evaluator import evaluate_snapshot
from credence.server.api.queue_guards import (
    PUBLIC_MIN_QUORUM,
    check_public_enqueue_rate_limit,
    has_met_consensus_quorum,
    resolve_authoritative_enqueue_content,
)
from credence.server.mcp.anchor_service import (
    execute_verify_and_anchor,
    serialize_violation_for_mcp,
    wrap_untrusted_mcp_text,
)
from credence.server.mcp.query_tools import _execute_browse_audits  # noqa: F401
from credence.server.middleware.security import OperatorAuthError, _extract_http_request, require_operator

logger = logging.getLogger("credence.server.mcp")

_MEMPOOL_WAIT_TIMEOUT_SECONDS: float = 25.0


def _extract_operator_status(ctx: Optional[Context], transport_mode: str = "http") -> bool:
    """Return True iff caller is local stdio or carries verified OPERATOR credentials (never loopback)."""
    try:
        require_operator(ctx, transport_mode=transport_mode, allow_loopback=False)
        return True
    except OperatorAuthError:
        return False


def _resolve_profile_override(profile: Optional[str]) -> tuple[Optional[CostProfileConfig], Optional[str]]:
    """Parse an optional CostProfile name into a CostProfileConfig, returning (config, error_message)."""
    if not profile:
        return None, None
    try:
        return COST_PROFILES[CostProfile(profile.strip().lower())], None
    except ValueError:
        valid = ", ".join(p.value for p in CostProfile)
        return None, f"Invalid profile '{profile}'. Expected one of: {valid}"


def _register_eval_tools(
    server: MCPServer,
    transport_mode: str = "http",
    include_privileged: bool = False,
) -> None:
    """Register evaluation tools with transport-aware trust boundaries."""

    @server.tool(
        name="credence_check_url",
        description="Fetch a URL snapshot, extract structured text, and evaluate against epistemic taxonomies with cache-first lookup and adaptive mempool wait when hosted workers are active.",
    )
    async def check_url(
        url: str,
        force: bool = False,
        profile: Optional[str] = None,
        ctx: Optional[Context] = None,
    ) -> str:
        from credence.pipeline.evaluator import audit_url
        from credence.server.api.queue import (
            clear_completion_state,
            get_completed_report,
            register_completion_listener,
        )

        is_privileged = _extract_operator_status(ctx, transport_mode=transport_mode)
        allow_local = transport_mode == "stdio"
        if not is_safe_url(url, allow_local=allow_local):
            return json.dumps({"status": "rejected", "error": "Target URL blocked by SSRF security policy"}, indent=2)

        await init_db()

        # Unauthenticated HTTP/SSE callers cannot force cache-busting or upgrade cost profiles
        effective_force = bool(force) if is_privileged else False

        # 1. Cache-first fastpath when not forcing fresh evaluation
        if not effective_force:
            async with get_async_session() as s:
                job_stmt = (
                    select(AuditJob)
                    .where(
                        AuditJob.url == url,
                        AuditJob.status == "completed",
                        col(AuditJob.is_consensus_ready).is_(True),
                    )
                    .order_by(desc(AuditJob.completed_at))
                    .limit(1)
                )
                existing_job = (await s.exec(job_stmt)).first()
                if (
                    existing_job
                    and existing_job.is_consensus_ready
                    and existing_job.consensus_verdict_json
                    and not (not existing_job.is_operator_enqueued and existing_job.url.lower().startswith("text://"))
                    and has_met_consensus_quorum(
                        existing_job,
                        json.loads(existing_job.completed_workers_json or "[]"),
                        json.loads(existing_job.completed_models_json or "[]"),
                    )
                ):
                    try:
                        parsed_verdict = json.loads(existing_job.consensus_verdict_json)
                    except (TypeError, ValueError):
                        parsed_verdict = None
                    if isinstance(parsed_verdict, dict) and parsed_verdict.get("trust_anchored") is True:
                        return json.dumps(
                            {
                                "url": url,
                                "status": "completed",
                                "consensus": parsed_verdict,
                            },
                            indent=2,
                        )

                snap = (
                    await s.exec(
                        select(Snapshot).where(Snapshot.url == url).order_by(desc(Snapshot.captured_at)).limit(1)
                    )
                ).first()
                if snap and snap.id is not None:
                    cached_audit = (
                        await s.exec(
                            select(Audit)
                            .where(public_audit_clause(), Audit.snapshot_id == snap.id)
                            .order_by(desc(Audit.audited_at))
                            .limit(1)
                        )
                    ).first()
                    if cached_audit:
                        viols = (await s.exec(select(Violation).where(Violation.audit_id == cached_audit.id))).all()
                        payload = {
                            "url": url,
                            "status": "cached",
                            "content_sha256": cached_audit.content_sha256,
                            "suspicion_score": cached_audit.suspicion_score,
                            "classification": cached_audit.classification,
                            "confidence_score": cached_audit.confidence_score,
                            "node_pubkey": cached_audit.node_pubkey,
                            "node_signature": cached_audit.node_signature,
                            "violations": [serialize_violation_for_mcp(v) for v in viols],
                        }
                        if cached_audit.satire_notes:
                            payload["satire_notes"] = wrap_untrusted_mcp_text(cached_audit.satire_notes)
                        return json.dumps(payload, indent=2, default=str)
        else:
            clear_completion_state(url)

        # 2. Unauthenticated HTTP/SSE callers: strictly cache-or-enqueue (NEVER invoke synchronous paid audit_url)
        if not is_privileged:
            job_id: Optional[str] = None
            has_active_workers = False
            event: Optional[asyncio.Event] = None

            async with get_async_session() as s:
                enq_stmt = select(AuditJob).where(AuditJob.url == url, col(AuditJob.status).in_(["pending", "claimed"]))
                existing_pending = (await s.exec(enq_stmt)).first()
                if existing_pending is not None:
                    job_id = existing_pending.job_id
                else:
                    http_request = _extract_http_request(ctx)
                    if http_request is None:
                        return json.dumps(
                            {
                                "url": url,
                                "status": "rejected",
                                "error": "Missing HTTP request context for unauthenticated public enqueue",
                            },
                            indent=2,
                        )
                    if not check_public_enqueue_rate_limit(http_request):
                        return json.dumps(
                            {
                                "url": url,
                                "status": "rate_limited",
                                "error": "Public enqueue rate limit exceeded; retry later or authenticate as an operator.",
                            },
                            indent=2,
                        )
                    norm_text, sha256, fetch_err = await resolve_authoritative_enqueue_content(
                        session=s,
                        url=url,
                        caller_text="",
                        caller_sha256="",
                        is_operator=False,
                    )
                    if fetch_err or not norm_text.strip():
                        return json.dumps(
                            {
                                "url": url,
                                "status": "rejected",
                                "error": fetch_err or "Authoritative content capture returned empty text",
                            },
                            indent=2,
                        )
                    job_id = str(uuid.uuid4())
                    s.add(
                        AuditJob(
                            job_id=job_id,
                            url=url,
                            content_sha256=sha256,
                            normalized_text=norm_text,
                            priority=1,
                            client_affinity="fastmcp-ide-session",
                            target_quorum=PUBLIC_MIN_QUORUM,
                            is_operator_enqueued=False,
                            status="pending",
                        )
                    )
                    await s.commit()

                recent_cutoff = utc_now() - timedelta(minutes=15)
                active_workers = (
                    await s.exec(select(WorkerRecord).where(WorkerRecord.last_seen >= recent_cutoff).limit(1))
                ).all()
                has_active_workers = bool(active_workers)
                if has_active_workers:
                    event = register_completion_listener(url)

            if has_active_workers and event is not None:
                try:
                    await asyncio.wait_for(event.wait(), timeout=_MEMPOOL_WAIT_TIMEOUT_SECONDS)
                    completed = get_completed_report(url)
                    if completed:
                        return json.dumps(completed, indent=2)
                except asyncio.TimeoutError:
                    logger.info(
                        "FastMCP adaptive mempool wait expired for unauthenticated HTTP caller; returning queued job %s.",
                        job_id,
                    )
                except Exception as e:
                    logger.debug("FastMCP queue listener exited early: %s", e)

            return json.dumps(
                {
                    "url": url,
                    "status": "queued",
                    "job_id": job_id,
                    "message": (
                        "Audit queued in volunteer mempool; poll credence_get_audit for completion."
                        if has_active_workers
                        else "No active volunteer workers online; audit queued in volunteer mempool."
                    ),
                },
                indent=2,
            )

        # 3. Privileged callers (local stdio or verified HTTP/SSE operator) may run full evaluation pipeline
        prof_cfg, prof_err = _resolve_profile_override(profile)
        if prof_err:
            return json.dumps({"status": "rejected", "error": prof_err}, indent=2)
        report = await audit_url(url, force_refresh=effective_force, profile_override=prof_cfg)
        return json.dumps(report.model_dump(mode="json"), indent=2)

    @server.tool(
        name="credence_verify_and_anchor",
        description="Verify and anchor evaluated findings with verbatim grounding (G=1.00) and strict Ed25519 trust boundaries.",
    )
    async def verify_and_anchor(
        url: str,
        normalized_text: str,
        suspicion_score: float,
        classification: str,
        violations: list[dict[str, Any]],
        model_name: str = "anthropic/claude-3-7-sonnet",
        worker_pubkey: Optional[str] = None,
        worker_signature: Optional[str] = None,
        audited_at: Optional[str] = None,
        ctx: Optional[Context] = None,
    ) -> str:
        return await execute_verify_and_anchor(
            url=url,
            normalized_text=normalized_text,
            suspicion_score=suspicion_score,
            classification=classification,
            violations=violations,
            model_name=model_name,
            is_stdio=(transport_mode == "stdio"),
            is_operator=_extract_operator_status(ctx, transport_mode="http"),
            worker_pubkey=worker_pubkey,
            worker_signature=worker_signature,
            audited_at=audited_at,
            http_request=_extract_http_request(ctx),
        )

    @server.tool(
        name="credence_evaluate_text",
        description="Evaluate arbitrary plain text for logical fallacies, deceptive patterns, and bias without network requests.",
    )
    async def evaluate_text(
        text: str,
        title: str = "Pasted Text Analysis",
        byline: str = "Direct MCP Input",
        profile: Optional[str] = None,
        ctx: Optional[Context] = None,
    ) -> str:
        from credence.ingestion.extractor import ExtractedContent
        from credence.ingestion.snapshot import DualCaptureResult

        if len(text.encode("utf-8")) > MAX_INGESTION_PAYLOAD_BYTES:
            return json.dumps(
                {
                    "status": "rejected",
                    "error": f"Input text exceeds maximum allowed size ({MAX_INGESTION_PAYLOAD_BYTES} bytes)",
                },
                indent=2,
            )

        is_privileged = _extract_operator_status(ctx, transport_mode=transport_mode)
        extracted = ExtractedContent(
            title=title,
            byline=byline,
            clean_text=text,
            word_count=len(text.split()),
            char_count=len(text),
            is_satire_cue=False,
        )
        snapshot = DualCaptureResult(
            url="text://inline",
            content_sha256=compute_content_sha256(text),
            simhash_64=compute_simhash(text),
            raw_html=f"<html><body><h1>{title}</h1><p>{text}</p></body></html>",
            screenshot_bytes=b"",
            extracted=extracted,
        )

        # Unauthenticated HTTP/SSE callers (P1-1 & ADR-0001): strictly offline heuristics, UNSIGNED, zero DB writes
        if not is_privileged:
            report = await evaluate_snapshot(
                snapshot,
                session=None,
                sign_result=False,
                profile_override=COST_PROFILES[CostProfile.OFFLINE],
            )
            return json.dumps(report.model_dump(mode="json"), indent=2)

        prof_cfg, prof_err = _resolve_profile_override(profile)
        if prof_err:
            return json.dumps({"status": "rejected", "error": prof_err}, indent=2)

        await init_db()
        async with get_async_session() as s:
            report = await evaluate_snapshot(snapshot, session=s, sign_result=True, profile_override=prof_cfg)

            snap_record = Snapshot(
                url="text://inline",
                content_sha256=snapshot.content_sha256,
                simhash_64=snapshot.simhash_64,
                clean_text_length=snapshot.extracted.char_count,
                word_count=snapshot.extracted.word_count,
                title=snapshot.extracted.title,
                byline=snapshot.extracted.byline,
                is_satire_cue=snapshot.extracted.is_satire_cue,
            )
            s.add(snap_record)
            await s.flush()

            audit_record = Audit(
                snapshot_id=snap_record.id,
                audited_at=report.audited_at,
                content_sha256=report.content_sha256,
                suspicion_score=report.suspicion_score,
                suspicion_density=report.suspicion_density,
                confidence_score=report.confidence_score,
                classification=report.classification,
                is_satire=report.is_satire,
                content_type=report.content_type,
                satire_notes=report.satire_notes,
                node_pubkey=report.node_pubkey,
                node_signature=report.node_signature,
                taxonomies_used_json=json.dumps(report.taxonomies_used),
                quota_preserved=report.quota_preserved,
                evaluation_method=report.evaluation_method,
            )
            s.add(audit_record)
            await s.flush()

            for v in report.violations:
                s.add(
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
                        line_or_selector=v.line_or_selector,
                    )
                )
            await s.commit()
            return json.dumps(report.model_dump(mode="json"), indent=2)

    @server.tool(
        name="credence_compare_models",
        description="Compare multi-model evaluation passes and score discrepancies for a given URL or article.",
    )
    async def compare_models(url: str) -> str:
        from credence.storage.revisions import get_model_comparison_matrix

        await init_db()
        async with get_async_session() as session:
            matrix = await get_model_comparison_matrix(session, url)
            return matrix.model_dump_json(indent=2)

    if include_privileged:

        @server.tool(
            name="credence_run_heuristics_benchmark",
            description="Run Tier 2 empirical calibration benchmark against the N=100+ static anchor corpus.",
        )
        async def run_heuristics_benchmark(
            corpus_path: Optional[str] = None,
            ctx: Optional[Context] = None,
        ) -> str:
            try:
                require_operator(ctx, transport_mode=transport_mode, allow_loopback=False)
            except OperatorAuthError as exc:
                return json.dumps({"status": "unauthorized", "error": str(exc)}, indent=2)

            from pathlib import Path

            from credence.pipeline.heuristics.benchmark import run_empirical_heuristic_calibration

            c_path = Path(corpus_path) if corpus_path else None
            result = run_empirical_heuristic_calibration(corpus_path=c_path)
            return result.model_dump_json(indent=2)
