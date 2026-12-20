"""Hermetic unit tests for P1-6 & P1-7: pack/germination Ed25519 verification, audited_at preservation, and reproducible catalog exports."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.config import settings
from credence.db import get_engine, init_db
from credence.germinate import (
    _inoculate_single_attestation,
    export_catalog_to_disk,
    inoculate_from_mesh_seeds_with_stats,
)
from credence.identity import (
    NodeIdentity,
    canonical_json_bytes,
    extract_signable_payload,
    load_or_create_node_identity,
    sign_audit_report,
    verify_attestation_dict,
)
from credence.models import Audit, Snapshot, Violation, public_audit_clause
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding
from credence.storage.backup.packs import export_attestation_pack, import_attestation_pack

pytestmark = pytest.mark.unit


def _make_signed_catalog_item(
    identity: NodeIdentity,
    *,
    url: str,
    content_sha256: str,
    audited_at: datetime,
    suspicion_score: float = 12.5,
    classification: str = "CLEAN",
    title: str = "Verified Article",
) -> dict:
    """Create a complete, validly signed catalog/pack item with reproducible signable_payload."""
    report = AuditReport(
        url=url,
        content_sha256=content_sha256,
        simhash_64="0x1234567890abcdef",
        audited_at=audited_at,
        suspicion_score=suspicion_score,
        suspicion_density=2.5,
        confidence_score=0.94,
        classification=classification,
        is_satire=False,
        content_type="NEWS_ARTICLE",
        satire_notes=None,
        violations=[
            SpecialistViolationFinding(
                rule_id="SPJ-1.1",
                rule_uri="journalistic-ethics:spj/SPJ-1.1@v1.0.0",
                domain="JOURNALISTIC_ETHICS",
                cluster_id="SEEK_TRUTH_AND_REPORT",
                severity=3,
                confidence=0.92,
                quote_or_element="Unverified source claimed unanimity.",
                reasoning="Claim lacks primary attribution.",
                is_grounded=True,
            )
        ],
        taxonomies_used={"spj_ethics": "sha256:aaaabbbbccccdddd"},
        quota_preserved=False,
        evaluation_method="llm_multi_agent_gemini-3.8-flash",
        evaluation_model="gemini-3.8-flash",
        taxonomy_root_hash="sha256:root1234",
        sourcing_ratios={"R_byline": 1.0, "DCI": 88.5},
        is_taxonomy_stale=False,
    )
    signed = sign_audit_report(report, identity)
    sp = extract_signable_payload(signed)
    return {
        **sp,
        "title": title,
        "byline": "Staff Reporter",
        "site_name": "Verified News",
        "signable_payload": copy.deepcopy(sp),
        "node_pubkey": signed.node_pubkey,
        "node_signature": signed.node_signature,
    }


def _sign_bundle(items: list[dict], exporter_identity: NodeIdentity) -> dict:
    payload: dict = {
        "protocol": "credence-attestation-pack/1.0",
        "exported_at": "2026-08-20T00:00:00+00:00",
        "exporter_node_pubkey": exporter_identity.public_key_hex,
        "total_attestations": len(items),
        "attestations": items,
    }
    sig = exporter_identity.private_key.sign(canonical_json_bytes(payload)).hex()
    payload["bundle_signature"] = sig
    return payload


@pytest.mark.asyncio
async def test_import_attestation_pack_rejects_tampered_bundle_signature(tmp_path: Path) -> None:
    """A pack with an invalid or tampered outer bundle_signature must be rejected completely (0 rows inserted)."""
    identity = load_or_create_node_identity(tmp_path / "exporter.key")
    valid_item = _make_signed_catalog_item(
        identity,
        url="https://news.example.org/valid-article",
        content_sha256="sha256:" + "1" * 64,
        audited_at=datetime(2025, 3, 14, 9, 26, 53, tzinfo=timezone.utc),
    )
    pack = _sign_bundle([valid_item], identity)
    # Tamper 1 hex nibble in bundle_signature
    sig = pack["bundle_signature"]
    pack["bundle_signature"] = sig[:-1] + ("0" if sig[-1] != "0" else "1")

    pack_path = tmp_path / "tampered_bundle.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")

    db_path = tmp_path / "target.db"
    engine = get_engine(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)

    async with AsyncSession(engine) as session:
        res = await import_attestation_pack(session=session, pack_path_or_url=pack_path)
        assert res["status"] == "rejected"
        assert res["bundle_signature_valid"] is False
        assert res["adopted_count"] == 0
        assert res["rejected_invalid_signatures"] == 1

        audits = list((await session.exec(select(Audit).where(public_audit_clause()))).all())
        assert len(audits) == 0


@pytest.mark.asyncio
async def test_import_attestation_pack_rejects_tampered_and_unsigned_items_and_preserves_audited_at(
    tmp_path: Path,
) -> None:
    """import_attestation_pack must reject tampered/unsigned/split-view/partial items and preserve signed audited_at."""
    exporter = load_or_create_node_identity(tmp_path / "exporter.key")
    historical_ts = datetime(2025, 3, 14, 9, 26, 53, tzinfo=timezone.utc)

    valid_item = _make_signed_catalog_item(
        exporter,
        url="https://news.example.org/authentic",
        content_sha256="sha256:" + "a" * 64,
        audited_at=historical_ts,
    )

    tampered_score = _make_signed_catalog_item(
        exporter,
        url="https://news.example.org/tampered-score",
        content_sha256="sha256:" + "b" * 64,
        audited_at=historical_ts,
    )
    tampered_score["suspicion_score"] = 0.0
    tampered_score["signable_payload"]["suspicion_score"] = 0.0

    unsigned_item = _make_signed_catalog_item(
        exporter,
        url="https://news.example.org/unsigned",
        content_sha256="sha256:" + "c" * 64,
        audited_at=historical_ts,
    )
    unsigned_item["node_signature"] = None

    split_view_item = _make_signed_catalog_item(
        exporter,
        url="https://news.example.org/split-view",
        content_sha256="sha256:" + "d" * 64,
        audited_at=historical_ts,
    )
    split_view_item["suspicion_score"] = 0.0  # Outer altered; signable_payload untouched

    partial_sp = {"url": "https://news.example.org/partial", "content_sha256": "sha256:" + "e" * 64}
    partial_item = {
        **partial_sp,
        "suspicion_score": 0.0,
        "classification": "CLEAN",
        "signable_payload": partial_sp,
        "node_pubkey": exporter.public_key_hex,
        "node_signature": exporter.private_key.sign(canonical_json_bytes(partial_sp)).hex(),
    }

    pack = _sign_bundle(
        [valid_item, tampered_score, unsigned_item, split_view_item, partial_item],
        exporter,
    )
    pack_path = tmp_path / "mixed_pack.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")

    db_path = tmp_path / "target.db"
    engine = get_engine(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)

    async with AsyncSession(engine) as session:
        res = await import_attestation_pack(session=session, pack_path_or_url=pack_path)
        assert res["status"] == "imported"
        assert res["bundle_signature_valid"] is True
        assert res["adopted_count"] == 1
        assert res["rejected_invalid_signatures"] == 4
        assert res["total_in_pack"] == 5

        audits = list((await session.exec(select(Audit).where(public_audit_clause()))).all())
        assert len(audits) == 1
        adopted = audits[0]
        assert adopted.content_sha256 == valid_item["content_sha256"]
        # Preserve original signed audited_at (SQLite stores naive UTC; compare timestamp components)
        assert adopted.audited_at.replace(tzinfo=timezone.utc) == historical_ts
        assert adopted.evaluation_method == "llm_multi_agent_gemini-3.8-flash"
        assert adopted.quota_preserved is False
        assert adopted.node_pubkey == exporter.public_key_hex
        assert adopted.node_signature == valid_item["node_signature"]


@pytest.mark.asyncio
async def test_germination_verifies_signatures_and_preserves_original_audited_at(tmp_path: Path) -> None:
    """germinate inoculation must verify bundle + item signatures, report rejections, and preserve signed audited_at."""
    identity = load_or_create_node_identity(tmp_path / "seed_signer.key")
    original_ts = datetime(2025, 6, 1, 14, 45, 0, tzinfo=timezone.utc)

    valid_item = _make_signed_catalog_item(
        identity,
        url="https://journalism.example.org/seed-valid",
        content_sha256="sha256:" + "2" * 64,
        audited_at=original_ts,
        suspicion_score=7.5,
    )
    forged_item = copy.deepcopy(valid_item)
    forged_item["content_sha256"] = "sha256:" + "3" * 64
    forged_item["signable_payload"]["content_sha256"] = "sha256:" + "3" * 64

    unsigned_item = copy.deepcopy(valid_item)
    unsigned_item["content_sha256"] = "sha256:" + "4" * 64
    unsigned_item["node_signature"] = ""

    db_path = tmp_path / "germ.db"
    engine = get_engine(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)

    async with AsyncSession(engine) as session:
        # Direct _inoculate_single_attestation must reject forged & unsigned items
        assert await _inoculate_single_attestation(session, forged_item) is False
        assert await _inoculate_single_attestation(session, unsigned_item) is False

        # Bundle with tampered bundle_signature must reject everything
        bad_bundle = _sign_bundle([valid_item], identity)
        bad_bundle["bundle_signature"] = "0" * 128
        bad_pack_path = tmp_path / "bad_bundle.json"
        bad_pack_path.write_text(json.dumps(bad_bundle), encoding="utf-8")

        bad_stats = await inoculate_from_mesh_seeds_with_stats(session, pack_path=bad_pack_path)
        assert bad_stats["adopted_count"] == 0
        assert bad_stats["rejected_invalid_signatures"] == 1

        # Valid bundle containing 1 valid item + 2 invalid items adopts only the 1 valid item
        mixed_bundle = _sign_bundle([valid_item, forged_item, unsigned_item], identity)
        mixed_pack_path = tmp_path / "mixed_seed_pack.json"
        mixed_pack_path.write_text(json.dumps(mixed_bundle), encoding="utf-8")

        stats = await inoculate_from_mesh_seeds_with_stats(session, pack_path=mixed_pack_path)
        assert stats["adopted_count"] == 1
        assert stats["rejected_invalid_signatures"] == 2

        audits = list((await session.exec(select(Audit).where(public_audit_clause()))).all())
        assert len(audits) == 1
        assert audits[0].content_sha256 == valid_item["content_sha256"]
        # P1-6 critical invariant: original signed audited_at MUST NOT be overwritten with datetime.now()
        assert audits[0].audited_at.replace(tzinfo=timezone.utc) == original_ts


@pytest.mark.asyncio
async def test_export_catalog_and_pack_reproducible_third_party_verification_and_node_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """export_catalog_to_disk and export_attestation_pack emit third-party reproducible signable_payloads verified by Python & Node."""
    local_key_path = tmp_path / "local_node.key"
    peer_key_path = tmp_path / "peer_node.key"
    local_identity = load_or_create_node_identity(local_key_path)
    peer_identity = load_or_create_node_identity(peer_key_path)
    monkeypatch.setattr(settings, "NODE_KEY_PATH", local_key_path)

    peer_ts = datetime(2025, 7, 4, 18, 30, 0, tzinfo=timezone.utc)
    peer_item = _make_signed_catalog_item(
        peer_identity,
        url="https://peer-verified.org/independent-study",
        content_sha256="sha256:" + "7" * 64,
        audited_at=peer_ts,
        suspicion_score=18.5,
        classification="LOW_SUSPICION",
    )

    db_a = tmp_path / "db_a.db"
    engine_a = get_engine(f"sqlite+aiosqlite:///{db_a}")
    await init_db(engine_a)

    async with AsyncSession(engine_a) as session_a:
        # 1. Inoculate peer-signed item (preserves peer's original signature and audited_at)
        assert await _inoculate_single_attestation(session_a, peer_item) is True

        # 2. Insert an unsigned local audit row (exporter should sign with local_identity)
        local_ts = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
        snap_local = Snapshot(
            url="https://local-node.org/clean-report",
            content_sha256="sha256:" + "8" * 64,
            simhash_64="0xabcdef1234567890",
            title="Local Node Clean Report",
        )
        session_a.add(snap_local)
        await session_a.commit()
        await session_a.refresh(snap_local)
        assert snap_local.id is not None

        audit_local = Audit(
            snapshot_id=snap_local.id,
            audited_at=local_ts,
            content_sha256=snap_local.content_sha256,
            suspicion_score=3.0,
            suspicion_density=0.0,
            confidence_score=0.99,
            classification="CLEAN",
            is_satire=False,
        )
        session_a.add(audit_local)
        await session_a.commit()

        out_dir = tmp_path / "web" / "credence.report"
        reports_path = await export_catalog_to_disk(session=session_a, output_dir=out_dir)
        nexus_pack_path = tmp_path / "web" / "credence.nexus" / "genesis_attestations.json"
        direct_pack_path = await export_attestation_pack(session=session_a, output_path=tmp_path / "direct_pack.json")

    reports_data = json.loads(reports_path.read_text(encoding="utf-8"))
    nexus_data = json.loads(nexus_pack_path.read_text(encoding="utf-8"))
    direct_data = json.loads(direct_pack_path.read_text(encoding="utf-8"))

    assert reports_data["total_reports"] == 2
    assert nexus_data["total_attestations"] == 2
    assert direct_data["total_attestations"] == 2

    # Check peer signature & timestamp survived DB round-trip completely intact!
    exported_peer = next(r for r in reports_data["reports"] if r["url"] == peer_item["url"])
    assert exported_peer["node_pubkey"] == peer_identity.public_key_hex
    assert exported_peer["node_signature"] == peer_item["node_signature"]
    assert exported_peer["audited_at"] == "2025-07-04T18:30:00Z"

    exported_local = next(r for r in reports_data["reports"] if r["url"] == "https://local-node.org/clean-report")
    assert exported_local["node_pubkey"] == local_identity.public_key_hex
    assert exported_local["audited_at"] == "2026-01-15T12:00:00Z"

    # Every item in reports.json and genesis_attestations.json must verify independently in Python AND Node!
    for item in reports_data["reports"] + nexus_data["attestations"] + direct_data["attestations"]:
        assert "signable_payload" in item
        rep, sp, err = verify_attestation_dict(item)
        assert rep is not None and sp is not None and err is None, f"Failed Python verify: {err}"

    # Verify via real Node workstation-crypto.js::verifyAuditReport
    repo_root = Path(__file__).resolve().parents[3]
    crypto_js = repo_root / "web" / "assets" / "workstation-crypto.js"
    runner = tmp_path / "verify_exported.mjs"
    runner.write_text(
        f"""
import fs from 'node:fs';
import {{ verifyAuditReport }} from {json.dumps(crypto_js.as_uri())};

const reports = JSON.parse(fs.readFileSync({json.dumps(str(reports_path))}, 'utf8')).reports;
const nexus = JSON.parse(fs.readFileSync({json.dumps(str(nexus_pack_path))}, 'utf8')).attestations;
const all = [...reports, ...nexus];
const results = [];
for (const item of all) {{
  results.push(await verifyAuditReport(item));
}}
process.stdout.write(JSON.stringify(results));
""".strip(),
        encoding="utf-8",
    )
    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary must be available on PATH"
    proc = subprocess.run([node_bin, str(runner)], capture_output=True, text=True, check=False, timeout=15)
    assert proc.returncode == 0, f"Node verify failed: {proc.stderr}"
    js_results = json.loads(proc.stdout)
    assert len(js_results) == 4
    assert all(r["valid"] is True and r["error"] is None for r in js_results)

    # Round-trip import exported pack into clean DB B
    db_b = tmp_path / "db_b.db"
    engine_b = get_engine(f"sqlite+aiosqlite:///{db_b}")
    await init_db(engine_b)
    async with AsyncSession(engine_b) as session_b:
        res_b = await import_attestation_pack(session=session_b, pack_path_or_url=nexus_pack_path)
        assert res_b["status"] == "imported"
        assert res_b["adopted_count"] == 2
        assert res_b["rejected_invalid_signatures"] == 0
        audits_b = list((await session_b.exec(select(Audit).where(public_audit_clause()))).all())
        ts_by_sha = {a.content_sha256: a.audited_at.replace(tzinfo=timezone.utc) for a in audits_b}
        assert ts_by_sha[peer_item["content_sha256"]] == peer_ts
        assert ts_by_sha[snap_local.content_sha256] == local_ts
        viols_b = list((await session_b.exec(select(Violation))).all())
        assert len(viols_b) == 1


@pytest.mark.asyncio
async def test_b3_genesis_provenance_rejects_8hex_prefix_spoof(tmp_path: Path) -> None:
    """B3: An 8-hex-prefix spoof key ('9580dc91' + '0'*56) must NOT be labeled 'Genesis Seeder'."""
    from credence.identity import GENESIS_NODE_PUBLIC_KEY_HEX
    from credence.server.api.audits import _derive_source_type
    from credence.subjects.weather import get_publisher_analytics

    spoof_key = GENESIS_NODE_PUBLIC_KEY_HEX[:8] + ("0" * 56)
    assert spoof_key != GENESIS_NODE_PUBLIC_KEY_HEX

    # 1. audits._derive_source_type must require exact full 64-hex match
    assert _derive_source_type("llm_multi_agent", GENESIS_NODE_PUBLIC_KEY_HEX) == "Genesis Seeder"
    assert _derive_source_type("llm_multi_agent", spoof_key) == "P2P Mesh"

    # 2. weather.get_publisher_analytics must also reject 8-hex prefix spoofs while recognizing full Genesis key
    db_path = tmp_path / "weather_b3.db"
    engine = get_engine(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)
    async with AsyncSession(engine) as session:
        snap_spoof = Snapshot(
            url="https://independent-news.org/prefix-spoof-article",
            content_sha256="sha256:" + "9" * 64,
            simhash_64="0x9999",
            title="Independent Spoof Article",
        )
        snap_gen = Snapshot(
            url="https://independent-news.org/authentic-genesis-article",
            content_sha256="sha256:" + "8" * 64,
            simhash_64="0x8888",
            title="Authentic Genesis Article",
        )
        session.add(snap_spoof)
        session.add(snap_gen)
        await session.commit()
        await session.refresh(snap_spoof)
        await session.refresh(snap_gen)
        assert snap_spoof.id is not None and snap_gen.id is not None

        session.add(
            Audit(
                snapshot_id=snap_spoof.id,
                content_sha256=snap_spoof.content_sha256,
                suspicion_score=5.0,
                classification="CLEAN",
                evaluation_method="llm_multi_agent",
                node_pubkey=spoof_key,
            )
        )
        session.add(
            Audit(
                snapshot_id=snap_gen.id,
                content_sha256=snap_gen.content_sha256,
                suspicion_score=5.0,
                classification="CLEAN",
                evaluation_method="llm_multi_agent",
                node_pubkey=GENESIS_NODE_PUBLIC_KEY_HEX,
            )
        )
        await session.commit()

        profile = await get_publisher_analytics(session, "independent-news.org")
        assert profile is not None
        sources_by_url = {a["url"]: a["source"] for a in profile.recent_audited_articles}
        assert sources_by_url[snap_spoof.url] == "P2P Mesh"
        assert sources_by_url[snap_gen.url] == "Genesis Seeder"


@pytest.mark.asyncio
async def test_d1_genesis_supersedes_untrusted_squatter_and_blocks_reverse_overwrite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D1: Trusted Genesis attestation supersedes an untrusted squatter row; untrusted cannot overwrite Genesis."""
    import credence.identity as identity_mod
    import credence.storage.backup.packs as packs_mod

    attacker = load_or_create_node_identity(tmp_path / "attacker.key")
    genesis_sim = load_or_create_node_identity(tmp_path / "genesis_sim.key")

    monkeypatch.setattr(identity_mod, "GENESIS_NODE_PUBLIC_KEY_HEX", genesis_sim.public_key_hex)
    monkeypatch.setattr(packs_mod, "GENESIS_NODE_PUBLIC_KEY_HEX", genesis_sim.public_key_hex)

    shared_sha = "sha256:" + "f" * 64
    shared_url = "https://news.example.org/contested-article"

    attacker_item = _make_signed_catalog_item(
        attacker,
        url=shared_url,
        content_sha256=shared_sha,
        audited_at=datetime(2026, 2, 1, 0, 0, 0, tzinfo=timezone.utc),
        suspicion_score=99.0,
        classification="DECEPTIVE",
    )
    genesis_item = _make_signed_catalog_item(
        genesis_sim,
        url=shared_url,
        content_sha256=shared_sha,
        audited_at=datetime(2025, 8, 27, 19, 37, 13, tzinfo=timezone.utc),
        suspicion_score=6.0,
        classification="CLEAN",
    )

    attacker_pack_path = tmp_path / "attacker_pack.json"
    attacker_pack_path.write_text(json.dumps({"attestations": [attacker_item]}), encoding="utf-8")

    genesis_pack_path = tmp_path / "genesis_pack.json"
    genesis_pack_path.write_text(json.dumps(_sign_bundle([genesis_item], genesis_sim)), encoding="utf-8")

    db_path = tmp_path / "squat.db"
    engine = get_engine(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)

    async with AsyncSession(engine) as session:
        # 1. Attacker squats the content_sha256 first
        res_attack = await import_attestation_pack(session=session, pack_path_or_url=attacker_pack_path)
        assert res_attack["adopted_count"] == 1
        assert res_attack["superseded_untrusted"] == 0

        # 2. Genesis pack arrives second and MUST supersede the untrusted squatter row!
        res_genesis = await import_attestation_pack(session=session, pack_path_or_url=genesis_pack_path)
        assert res_genesis["superseded_untrusted"] == 1
        assert res_genesis["adopted_count"] == 1
        assert res_genesis["conflicts"] == 0

        audits = list((await session.exec(select(Audit).where(public_audit_clause()))).all())
        assert len(audits) == 1
        assert audits[0].node_pubkey == genesis_sim.public_key_hex
        assert audits[0].suspicion_score == 6.0
        assert audits[0].classification == "CLEAN"
        assert audits[0].audited_at.replace(tzinfo=timezone.utc) == datetime(
            2025, 8, 27, 19, 37, 13, tzinfo=timezone.utc
        )

        # 3. Attacker tries to overwrite Genesis row -> blocked and counted as conflict!
        res_retry = await import_attestation_pack(session=session, pack_path_or_url=attacker_pack_path)
        assert res_retry["adopted_count"] == 0
        assert res_retry["superseded_untrusted"] == 0
        assert res_retry["conflicts"] == 1

        audits_after = list((await session.exec(select(Audit).where(public_audit_clause()))).all())
        assert audits_after[0].node_pubkey == genesis_sim.public_key_hex
        assert audits_after[0].suspicion_score == 6.0


@pytest.mark.asyncio
async def test_d2_default_genesis_germination_pins_bundle_and_item_signer_to_genesis_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D2: Default Genesis seed inoculation pins both bundle_signature and every item signer to GENESIS_NODE_PUBLIC_KEY_HEX."""
    import credence.germinate as germ_mod

    attacker = load_or_create_node_identity(tmp_path / "attacker_root.key")
    attacker_item = _make_signed_catalog_item(
        attacker,
        url="https://spoofed-genesis.example.org/forged",
        content_sha256="sha256:" + "d" * 64,
        audited_at=datetime(2026, 3, 1, 10, 0, 0, tzinfo=timezone.utc),
    )

    # Case 1: Attacker signs bundle with their own key under root_pubkey + bundle_signature
    attacker_bundle = {
        "protocol": "credence-mesh/1.0",
        "pack_id": "forged-genesis",
        "generated_at": "2026-08-27T20:10:21+00:00",
        "root_pubkey": attacker.public_key_hex,
        "attestations": [attacker_item],
    }
    attacker_bundle["bundle_signature"] = attacker.private_key.sign(canonical_json_bytes(attacker_bundle)).hex()
    forged_seed_path = tmp_path / "forged_genesis.json"
    forged_seed_path.write_text(json.dumps(attacker_bundle), encoding="utf-8")

    # Case 2: Attacker strips bundle_signature altogether
    stripped_bundle = {
        "protocol": "credence-mesh/1.0",
        "root_pubkey": attacker.public_key_hex,
        "attestations": [attacker_item],
    }
    stripped_seed_path = tmp_path / "stripped_genesis.json"
    stripped_seed_path.write_text(json.dumps(stripped_bundle), encoding="utf-8")

    db_path = tmp_path / "d2.db"
    engine = get_engine(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)

    async with AsyncSession(engine) as session:
        # Exercise real default path (pack_path=None) pointed at forged bundle
        monkeypatch.setattr(germ_mod, "_resolve_default_genesis_seed_path", lambda: forged_seed_path)
        stats_forged = await inoculate_from_mesh_seeds_with_stats(session)
        assert stats_forged["adopted_count"] == 0
        assert stats_forged["rejected_invalid_signatures"] == 1

        # Exercise real default path pointed at bundle with stripped bundle_signature
        monkeypatch.setattr(germ_mod, "_resolve_default_genesis_seed_path", lambda: stripped_seed_path)
        stats_stripped = await inoculate_from_mesh_seeds_with_stats(session)
        assert stats_stripped["adopted_count"] == 0
        assert stats_stripped["rejected_invalid_signatures"] == 1

        # Also test item-level pinning when bundle is signed by pinned key but item is signed by untrusted key
        genesis_sim = load_or_create_node_identity(tmp_path / "genesis_d2.key")
        mixed_bundle = _sign_bundle([attacker_item], genesis_sim)
        mixed_path = tmp_path / "mixed_item_signer.json"
        mixed_path.write_text(json.dumps(mixed_bundle), encoding="utf-8")

        stats_mixed = await inoculate_from_mesh_seeds_with_stats(
            session,
            pack_path=mixed_path,
            trusted_pubkeys={genesis_sim.public_key_hex},
        )
        assert stats_mixed["adopted_count"] == 0
        assert stats_mixed["rejected_invalid_signatures"] == 1

        audits = list((await session.exec(select(Audit).where(public_audit_clause()))).all())
        assert len(audits) == 0


@pytest.mark.asyncio
async def test_advisory_export_skips_corrupt_stored_signature_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Advisory: DB rows whose stored non-empty node_signature fails verification must be skipped on export."""
    local_key_path = tmp_path / "exporter.key"
    load_or_create_node_identity(local_key_path)
    monkeypatch.setattr(settings, "NODE_KEY_PATH", local_key_path)

    db_path = tmp_path / "corrupt_export.db"
    engine = get_engine(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)

    async with AsyncSession(engine) as session:
        # 1. Corrupt row: non-empty signature that does NOT match DB fields
        snap_bad = Snapshot(
            url="https://corrupt.example.org/tampered-db-row",
            content_sha256="sha256:" + "e" * 64,
            simhash_64="0xeeee",
            title="Corrupt Row",
        )
        session.add(snap_bad)
        await session.commit()
        await session.refresh(snap_bad)
        assert snap_bad.id is not None

        audit_bad = Audit(
            snapshot_id=snap_bad.id,
            content_sha256=snap_bad.content_sha256,
            suspicion_score=50.0,
            classification="SUSPICIOUS",
            node_pubkey="a" * 64,
            node_signature="b" * 128,
        )
        session.add(audit_bad)

        # 2. Genuinely unsigned local row: should be signed by local key and exported cleanly
        snap_good = Snapshot(
            url="https://clean.example.org/unsigned-local-row",
            content_sha256="sha256:" + "5" * 64,
            simhash_64="0x5555",
            title="Unsigned Local Row",
        )
        session.add(snap_good)
        await session.commit()
        await session.refresh(snap_good)
        assert snap_good.id is not None

        audit_good = Audit(
            snapshot_id=snap_good.id,
            content_sha256=snap_good.content_sha256,
            suspicion_score=4.0,
            classification="CLEAN",
        )
        session.add(audit_good)
        await session.commit()

        out_dir = tmp_path / "web" / "credence.report"
        reports_path = await export_catalog_to_disk(session=session, output_dir=out_dir)
        pack_path = await export_attestation_pack(session=session, output_path=tmp_path / "pack.json")

    reports = json.loads(reports_path.read_text(encoding="utf-8"))["reports"]
    pack_items = json.loads(pack_path.read_text(encoding="utf-8"))["attestations"]
    assert len(reports) == 1
    assert reports[0]["url"] == "https://clean.example.org/unsigned-local-row"
    assert len(pack_items) == 1
    assert pack_items[0]["url"] == "https://clean.example.org/unsigned-local-row"
