"""RFC 8785 Canonical Attestation Pack Export & Inoculation Engine."""

from __future__ import annotations

import copy
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.config import settings
from credence.identity import (
    GENESIS_NODE_PUBLIC_KEY_HEX,
    NETWORK_ROOT_PUBLIC_KEY_HEX,
    NodeIdentity,
    canonical_json_bytes,
    extract_signable_payload,
    load_or_create_node_identity,
    parse_utc_datetime,
    sign_audit_report,
    verify_attestation_dict,
    verify_attestation_pack_bundle,
    verify_ed25519_payload_signature,
)
from credence.models import (
    NON_AUTHORITATIVE_AUDIT_METHODS,
    Audit,
    FeedItem,
    Snapshot,
    Violation,
    public_audit_clause,
)
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding

logger = logging.getLogger("credence.storage.backup.packs")

PersistOutcome = Literal["adopted", "superseded", "skipped", "conflict"]

_LEGACY_SEVERITY_MAP: Dict[str, int] = {
    "CRITICAL": 5,
    "HIGH": 4,
    "LOW": 1,
    "MEDIUM": 3,
    "MINOR": 1,
    "MODERATE": 3,
}


def _normalize_severity(raw: Any) -> int:
    """Coerce legacy string or int DB severities into valid [1, 5] integer bounds."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        return max(1, min(5, raw))
    if isinstance(raw, str):
        key = raw.strip().upper()
        if key in _LEGACY_SEVERITY_MAP:
            return _LEGACY_SEVERITY_MAP[key]
        try:
            return max(1, min(5, int(key)))
        except ValueError:
            return 3
    return 3


def _safe_json_dict(raw: Optional[str]) -> Dict[str, Any]:
    """Parse a JSON-encoded dict column safely, falling back to an empty dict."""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def build_signed_attestation_from_db(
    audit: Audit,
    snap: Optional[Snapshot],
    violations: List[Violation],
    identity: NodeIdentity,
) -> Optional[tuple[AuditReport, Dict[str, Any]]]:
    """Reconstitute a third-party verifiable AuditReport + signable_payload from DB rows.

    - Preserves original signed `audited_at` and valid stored peer/node signatures verbatim.
    - Signs genuinely unsigned local audit rows with the node's own Ed25519 identity.
    - Returns None (skipping export) when a row has a non-empty stored signature that fails
      verification (corrupt or tampered DB row) or carries a foreign pubkey without signature.
    """
    audited_at = parse_utc_datetime(audit.audited_at or datetime.now(timezone.utc))
    taxonomies_raw = _safe_json_dict(audit.taxonomies_used_json)
    taxonomies_used = {str(k): str(v) for k, v in taxonomies_raw.items()}
    sourcing_raw = _safe_json_dict(audit.sourcing_ratios_json)
    sourcing_ratios = {str(k): float(v) for k, v in sourcing_raw.items() if isinstance(v, (int, float))}

    findings = [
        SpecialistViolationFinding(
            rule_id=str(v.rule_id),
            rule_uri=str(v.rule_uri),
            domain=str(v.domain),
            cluster_id=str(v.cluster_id),
            severity=_normalize_severity(v.severity),
            confidence=max(0.0, min(1.0, float(v.confidence))),
            quote_or_element=str(v.quote_or_element),
            reasoning=str(v.reasoning),
            line_or_selector=v.line_or_selector,
            is_grounded=True,
        )
        for v in violations
    ]

    report = AuditReport(
        url=(snap.url if snap and snap.url else audit.content_sha256),
        content_sha256=audit.content_sha256,
        simhash_64=snap.simhash_64 if snap and snap.simhash_64 else "0x00",
        audited_at=audited_at,
        suspicion_score=max(0.0, min(100.0, float(audit.suspicion_score))),
        suspicion_density=max(0.0, float(audit.suspicion_density)),
        confidence_score=max(0.0, min(1.0, float(audit.confidence_score))),
        classification=audit.classification or "CLEAN",
        is_satire=bool(audit.is_satire),
        content_type=audit.content_type or "NEWS_ARTICLE",
        satire_notes=audit.satire_notes,
        violations=findings,
        taxonomies_used=taxonomies_used,
        node_pubkey=audit.node_pubkey,
        node_signature=audit.node_signature,
        quota_preserved=bool(audit.quota_preserved),
        evaluation_method=audit.evaluation_method or "llm_multi_agent",
        evaluation_model=audit.evaluation_model,
        taxonomy_root_hash=audit.taxonomy_root_hash,
        sourcing_ratios=sourcing_ratios,
        is_taxonomy_stale=False,
    )

    signable_payload = extract_signable_payload(report)
    if (
        audit.node_pubkey
        and audit.node_signature
        and verify_ed25519_payload_signature(signable_payload, audit.node_signature, audit.node_pubkey)
    ):
        return report, signable_payload

    if not audit.node_signature and (
        not audit.node_pubkey or audit.node_pubkey.lower() == identity.public_key_hex.lower()
    ):
        signed = sign_audit_report(report, identity)
        return signed, extract_signable_payload(signed)

    logger.warning(
        "Skipping export of DB audit row %s (%s): stored signature failed cryptographic verification",
        audit.id,
        audit.content_sha256,
    )
    return None


async def persist_verified_attestation(
    session: AsyncSession,
    item: Dict[str, Any],
    report: AuditReport,
    *,
    create_feed_item: bool = False,
    trusted_pubkeys: Optional[set[str] | frozenset[str]] = None,
) -> PersistOutcome:
    """Persist an already-verified AuditReport into Snapshot, Audit, and Violation tables.

    Preserves the original signed `audited_at` timestamp and all signed AuditReport fields.
    Prevents `content_sha256` squatting: a verified attestation signed by a trusted Genesis
    signer supersedes an existing row signed by an untrusted signer, whereas an untrusted
    signer can never overwrite an existing trusted row.
    """
    trusted_set = (
        {k.lower() for k in trusted_pubkeys}
        if trusted_pubkeys is not None
        else {GENESIS_NODE_PUBLIC_KEY_HEX.lower(), NETWORK_ROOT_PUBLIC_KEY_HEX.lower()}
    )

    stmt_audit = select(Audit).where(public_audit_clause(), Audit.content_sha256 == report.content_sha256)
    existing_audit = (await session.exec(stmt_audit)).first()
    stmt_snap = select(Snapshot).where(Snapshot.content_sha256 == report.content_sha256)
    snap = (await session.exec(stmt_snap)).first()

    if existing_audit is not None:
        existing_pub = (existing_audit.node_pubkey or "").lower()
        incoming_pub = (report.node_pubkey or "").lower()
        if existing_pub == incoming_pub and existing_audit.node_signature == report.node_signature:
            return "skipped"

        existing_is_trusted = existing_pub in trusted_set
        incoming_is_trusted = incoming_pub in trusted_set
        if incoming_is_trusted and not existing_is_trusted:
            if snap is not None:
                snap.url = report.url
                snap.captured_at = report.audited_at
                snap.simhash_64 = report.simhash_64
                snap.is_satire_cue = report.is_satire
                session.add(snap)

            existing_audit.audited_at = report.audited_at
            existing_audit.suspicion_score = report.suspicion_score
            existing_audit.suspicion_density = report.suspicion_density
            existing_audit.confidence_score = report.confidence_score
            existing_audit.classification = report.classification
            existing_audit.is_satire = report.is_satire
            existing_audit.content_type = report.content_type
            existing_audit.satire_notes = report.satire_notes
            existing_audit.node_pubkey = report.node_pubkey
            existing_audit.node_signature = report.node_signature
            existing_audit.taxonomies_used_json = json.dumps(report.taxonomies_used)
            existing_audit.quota_preserved = report.quota_preserved
            existing_audit.evaluation_method = report.evaluation_method
            existing_audit.evaluation_model = report.evaluation_model
            existing_audit.taxonomy_root_hash = report.taxonomy_root_hash
            existing_audit.sourcing_ratios_json = json.dumps(report.sourcing_ratios)
            session.add(existing_audit)

            if existing_audit.id is not None:
                old_viols = list(
                    (await session.exec(select(Violation).where(Violation.audit_id == existing_audit.id))).all()
                )
                for old_v in old_viols:
                    await session.delete(old_v)
                for v in report.violations:
                    session.add(
                        Violation(
                            audit_id=existing_audit.id,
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
            await session.commit()
            return "superseded"

        return "conflict"

    if snap is None:
        snap = Snapshot(
            url=report.url,
            captured_at=report.audited_at,
            content_sha256=report.content_sha256,
            simhash_64=report.simhash_64,
            title=str(item.get("title") or ""),
            byline=item.get("byline") if isinstance(item.get("byline"), str) else None,
            site_name=item.get("site_name") if isinstance(item.get("site_name"), str) else None,
            is_satire_cue=report.is_satire,
        )
        session.add(snap)
        await session.commit()
        await session.refresh(snap)

    if snap.id is None:
        return "skipped"

    snap_url = snap.url
    snap_title = snap.title or ""

    audit = Audit(
        snapshot_id=snap.id,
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
        evaluation_model=report.evaluation_model,
        taxonomy_root_hash=report.taxonomy_root_hash,
        sourcing_ratios_json=json.dumps(report.sourcing_ratios),
    )
    session.add(audit)
    await session.commit()
    await session.refresh(audit)

    if audit.id is not None:
        for v in report.violations:
            session.add(
                Violation(
                    audit_id=audit.id,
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
        await session.commit()

    if create_feed_item and snap_url:
        stmt_item = select(FeedItem).where(FeedItem.item_url == snap_url)
        feed_item = (await session.exec(stmt_item)).first()
        if feed_item is None:
            session.add(
                FeedItem(
                    feed_id=None,
                    item_url=snap_url,
                    title=snap_title,
                    discovered_at=report.audited_at,
                    processing_status="mesh_adopted",
                )
            )
            await session.commit()

    return "adopted"


async def export_attestation_pack(
    session: AsyncSession,
    output_path: Optional[Path] = None,
) -> Path:
    """Export all local audits into an RFC 8785 canonical, signed attestation bundle."""
    identity = load_or_create_node_identity()
    target_file = output_path or (settings.DATA_DIR / "seeds" / "genesis_attestations.json")
    target_file.parent.mkdir(parents=True, exist_ok=True)

    stmt = (
        select(Audit, Snapshot)
        .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id), isouter=True)
        .where(public_audit_clause())
        .order_by(col(Audit.audited_at).desc())
    )
    results = list((await session.exec(stmt)).all())

    attestation_items = []
    skipped_corrupt = 0
    for audit, snap in results:
        stmt_v = select(Violation).where(Violation.audit_id == audit.id)
        violations = list((await session.exec(stmt_v)).all())
        built = build_signed_attestation_from_db(audit, snap, violations, identity)
        if built is None:
            skipped_corrupt += 1
            continue
        report, signable_payload = built

        item = {
            **signable_payload,
            "title": snap.title if snap and snap.title else "",
            "byline": snap.byline if snap and snap.byline else "",
            "site_name": snap.site_name if snap and snap.site_name else "",
            "signable_payload": copy.deepcopy(signable_payload),
            "node_pubkey": report.node_pubkey,
            "node_signature": report.node_signature,
        }
        attestation_items.append(item)

    payload: Dict[str, Any] = {
        "protocol": "credence-attestation-pack/1.0",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "exporter_node_pubkey": identity.public_key_hex,
        "total_attestations": len(attestation_items),
        "attestations": attestation_items,
    }

    canon_bytes = canonical_json_bytes(payload)
    sig = identity.private_key.sign(canon_bytes)
    payload["bundle_signature"] = sig.hex()

    target_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info(
        "📦 Exported %d signed attestations to %s (skipped %d corrupt rows)",
        len(attestation_items),
        target_file,
        skipped_corrupt,
    )
    return target_file


async def import_attestation_pack(
    session: AsyncSession,
    pack_path_or_url: str | Path,
    *,
    trusted_pubkeys: Optional[set[str] | frozenset[str]] = None,
) -> Dict[str, Any]:
    """Import and inoculate cryptographically verified attestations from a pack with $0.00 token cost."""
    path_obj = Path(pack_path_or_url)
    if not path_obj.exists():
        raise FileNotFoundError(f"Attestation pack not found at {pack_path_or_url}")

    try:
        data = json.loads(path_obj.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {
            "status": "rejected",
            "error": f"Failed to parse attestation pack JSON: {exc}",
            "bundle_signature_valid": False,
            "adopted_count": 0,
            "superseded_untrusted": 0,
            "conflicts": 0,
            "skipped_existing": 0,
            "rejected_invalid_signatures": 0,
            "total_in_pack": 0,
        }
    if not isinstance(data, dict) or not isinstance(data.get("attestations"), list):
        return {
            "status": "rejected",
            "error": "Malformed attestation pack structure",
            "bundle_signature_valid": False,
            "adopted_count": 0,
            "superseded_untrusted": 0,
            "conflicts": 0,
            "skipped_existing": 0,
            "rejected_invalid_signatures": 0,
            "total_in_pack": 0,
        }

    attestations = data["attestations"]
    has_bundle_sig = "bundle_signature" in data
    allowed_keys = {k.lower() for k in trusted_pubkeys} if trusted_pubkeys is not None else None
    bundle_ok, bundle_err = verify_attestation_pack_bundle(data, trusted_pubkeys=allowed_keys)
    if not bundle_ok:
        logger.warning("Rejected attestation pack %s: %s", path_obj, bundle_err)
        return {
            "status": "rejected",
            "error": bundle_err,
            "bundle_signature_valid": False,
            "adopted_count": 0,
            "superseded_untrusted": 0,
            "conflicts": 0,
            "skipped_existing": 0,
            "rejected_invalid_signatures": len(attestations),
            "total_in_pack": len(attestations),
        }

    adopted_count = 0
    superseded_untrusted = 0
    conflicts = 0
    skipped_count = 0
    rejected_invalid_signatures = 0

    for item in attestations:
        report, _sp, err = verify_attestation_dict(item)
        if report is None:
            rejected_invalid_signatures += 1
            logger.warning("Skipped attestation with invalid signature during pack import: %s", err)
            continue
        if report.evaluation_method in NON_AUTHORITATIVE_AUDIT_METHODS:
            rejected_invalid_signatures += 1
            logger.warning("Skipped non-authoritative attestation (%s) during pack import", report.evaluation_method)
            continue
        if allowed_keys is not None and (report.node_pubkey or "").lower() not in allowed_keys:
            rejected_invalid_signatures += 1
            logger.warning("Skipped attestation from unpinned signer %s during pack import", report.node_pubkey)
            continue

        outcome = await persist_verified_attestation(
            session,
            item,
            report,
            create_feed_item=False,
            trusted_pubkeys=allowed_keys,
        )
        if outcome == "adopted":
            adopted_count += 1
        elif outcome == "superseded":
            adopted_count += 1
            superseded_untrusted += 1
        elif outcome == "conflict":
            conflicts += 1
            skipped_count += 1
        else:
            skipped_count += 1

    return {
        "status": "imported",
        "bundle_signature_valid": True if has_bundle_sig else None,
        "adopted_count": adopted_count,
        "superseded_untrusted": superseded_untrusted,
        "conflicts": conflicts,
        "skipped_existing": skipped_count,
        "rejected_invalid_signatures": rejected_invalid_signatures,
        "total_in_pack": len(attestations),
    }
