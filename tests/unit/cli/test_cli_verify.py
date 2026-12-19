"""Unit tests for `credence verify <file>` through the real cli/main.py -> dispatch.py seam (P0-10)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from credence.cli.commands.verify import run_verify_command
from credence.cli.main import main
from credence.identity import extract_signable_payload, load_or_create_node_identity, sign_audit_report
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding

pytestmark = pytest.mark.unit


@pytest.fixture
def signed_report_payload(tmp_path: Path) -> dict:
    """Create a real Ed25519-signed AuditReport dictionary using an isolated keypair."""
    identity = load_or_create_node_identity(tmp_path / "verify_test.key")
    report = AuditReport(
        url="https://example.org/verified-article",
        content_sha256="sha256:abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
        simhash_64="0x1234567890abcdef",
        suspicion_score=26.0,
        suspicion_density=4.5,
        confidence_score=0.95,
        classification="LOW_SUSPICION",
        is_satire=False,
        content_type="NEWS_ARTICLE",
        violations=[
            SpecialistViolationFinding(
                rule_id="SPJ-1.1",
                rule_uri="journalistic-ethics:seek-truth-and-report/SPJ-1.1@v1.0.0",
                domain="JOURNALISTIC_ETHICS",
                cluster_id="SEEK_TRUTH_AND_REPORT",
                severity=3,
                confidence=0.95,
                quote_or_element="Sources claimed a unanimous result.",
                reasoning="Unverified claim without primary attribution.",
            )
        ],
        taxonomies_used={"spj_ethics": "sha256:7f8a1b2c3d4e5f6a"},
    )
    signed = sign_audit_report(report, identity)
    return signed.model_dump(mode="json")


def _invoke_cli_verify(monkeypatch: pytest.MonkeyPatch, target_file: str) -> int:
    """Invoke the real `credence verify <file>` entrypoint through cli/main.py -> dispatch.py."""
    monkeypatch.setattr(sys, "argv", ["credence", "verify", target_file])
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert isinstance(exc_info.value.code, int)
    return exc_info.value.code


def test_cli_verify_valid_signed_report_exits_zero(
    signed_report_payload: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`credence verify <valid.json>` must verify the full path and exit 0."""
    report_file = tmp_path / "report.credence.json"
    report_file.write_text(json.dumps(signed_report_payload), encoding="utf-8")

    exit_code = _invoke_cli_verify(monkeypatch, str(report_file))
    assert exit_code == 0


def test_cli_verify_valid_wrapped_signable_payload_exits_zero(
    signed_report_payload: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`credence verify` supports catalog reports wrapping `signable_payload` alongside display metadata."""
    report_model = AuditReport.model_validate(signed_report_payload)
    wrapped = {
        "id": signed_report_payload["url"],
        "title": "Wrapped Verified Article",
        "category": "best",
        "url": signed_report_payload["url"],
        "suspicion_score": signed_report_payload["suspicion_score"],
        "classification": signed_report_payload["classification"],
        "signable_payload": extract_signable_payload(report_model),
        "node_pubkey": signed_report_payload["node_pubkey"],
        "node_signature": signed_report_payload["node_signature"],
    }
    report_file = tmp_path / "catalog-report.json"
    report_file.write_text(json.dumps(wrapped), encoding="utf-8")

    exit_code = _invoke_cli_verify(monkeypatch, str(report_file))
    assert exit_code == 0


def test_cli_verify_one_byte_tampered_score_exits_one(
    signed_report_payload: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutating a single field after signing must cause `credence verify` to exit 1."""
    tampered = copy.deepcopy(signed_report_payload)
    tampered["suspicion_score"] = 26.1
    report_file = tmp_path / "tampered-score.json"
    report_file.write_text(json.dumps(tampered), encoding="utf-8")

    exit_code = _invoke_cli_verify(monkeypatch, str(report_file))
    assert exit_code == 1


def test_cli_verify_one_byte_tampered_signature_exits_one(
    signed_report_payload: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Flipping a single hex nibble in `node_signature` must cause `credence verify` to exit 1."""
    tampered = copy.deepcopy(signed_report_payload)
    sig = tampered["node_signature"]
    tampered["node_signature"] = sig[:-1] + ("0" if sig[-1] != "0" else "1")
    report_file = tmp_path / "tampered-sig.json"
    report_file.write_text(json.dumps(tampered), encoding="utf-8")

    exit_code = _invoke_cli_verify(monkeypatch, str(report_file))
    assert exit_code == 1


def test_cli_verify_split_view_tampered_wrapped_report_exits_one(
    signed_report_payload: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Altering an outer overlapping field while leaving `signable_payload` intact must fail closed (exit 1)."""
    report_model = AuditReport.model_validate(signed_report_payload)
    wrapped = {
        "url": signed_report_payload["url"],
        "suspicion_score": 0.0,  # Tampered outer field; signed payload has 26.0
        "signable_payload": extract_signable_payload(report_model),
        "node_pubkey": signed_report_payload["node_pubkey"],
        "node_signature": signed_report_payload["node_signature"],
    }
    report_file = tmp_path / "split-view-tamper.json"
    report_file.write_text(json.dumps(wrapped), encoding="utf-8")

    exit_code = _invoke_cli_verify(monkeypatch, str(report_file))
    assert exit_code == 1


def test_cli_verify_unsigned_report_exits_one(
    signed_report_payload: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unsigned AuditReport without pubkey/signature must fail closed with exit 1."""
    unsigned = copy.deepcopy(signed_report_payload)
    unsigned["node_pubkey"] = None
    unsigned["node_signature"] = None
    report_file = tmp_path / "unsigned.json"
    report_file.write_text(json.dumps(unsigned), encoding="utf-8")

    exit_code = _invoke_cli_verify(monkeypatch, str(report_file))
    assert exit_code == 1


def test_cli_verify_missing_file_exits_one_without_slicing_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing file must exit 1 and report the full missing filename, never a 1-char slice."""
    monkeypatch.chdir(tmp_path)
    exit_code = _invoke_cli_verify(monkeypatch, "report.credence.json")
    captured = capsys.readouterr().out.replace("\n", "")
    assert exit_code == 1
    assert "report.credence.json" in captured
    assert "'r' not found" not in captured

    missing_abs = tmp_path / "nested" / "missing-report.credence.json"
    exit_code_abs = _invoke_cli_verify(monkeypatch, str(missing_abs))
    captured_abs = capsys.readouterr().out.replace("\n", "")
    assert exit_code_abs == 1
    assert "missing-report.credence.json" in captured_abs


def test_cli_verify_corrupt_and_non_object_files_exit_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Corrupt JSON, invalid UTF-8, and non-dict JSON files must fail closed with exit 1."""
    corrupt_json = tmp_path / "corrupt.json"
    corrupt_json.write_text("{not valid json", encoding="utf-8")
    assert _invoke_cli_verify(monkeypatch, str(corrupt_json)) == 1

    array_json = tmp_path / "array.json"
    array_json.write_text("[1, 2, 3]", encoding="utf-8")
    assert _invoke_cli_verify(monkeypatch, str(array_json)) == 1

    bad_utf8 = tmp_path / "bad-utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x01")
    assert _invoke_cli_verify(monkeypatch, str(bad_utf8)) == 1


def test_run_verify_command_defensively_handles_str_and_edge_inputs(
    signed_report_payload: dict,
    tmp_path: Path,
) -> None:
    """`run_verify_command` must defensively accept a raw str path and reject empty/directory targets."""
    valid_file = tmp_path / "direct-valid.json"
    valid_file.write_text(json.dumps(signed_report_payload), encoding="utf-8")
    assert run_verify_command(str(valid_file)) == 0

    tampered = copy.deepcopy(signed_report_payload)
    tampered["url"] = "https://evil.example.org/tampered"
    tampered_file = tmp_path / "direct-tampered.json"
    tampered_file.write_text(json.dumps(tampered), encoding="utf-8")
    assert run_verify_command(str(tampered_file)) == 1

    assert run_verify_command(str(tmp_path)) == 1
    assert run_verify_command("") == 1
    assert run_verify_command(["--help"]) == 1


def test_cli_verify_surfaces_unknown_sovereign_vs_trusted_genesis_signer(
    signed_report_payload: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """B2: CLI must distinguish unknown/sovereign valid signers from the trusted Genesis Node key."""
    import credence.cli.commands.verify as verify_mod

    report_file = tmp_path / "sovereign-report.json"
    report_file.write_text(json.dumps(signed_report_payload), encoding="utf-8")

    # Non-Genesis sovereign signer: exit 0, clearly labeled UNKNOWN / SOVEREIGN SIGNER
    code = _invoke_cli_verify(monkeypatch, str(report_file))
    out = capsys.readouterr().out.replace("\n", "")
    assert code == 0
    assert "VALID SIGNATURE" in out
    assert "UNKNOWN / SOVEREIGN SIGNER" in out
    assert "TRUSTED (Genesis Node" not in out

    # Genesis Node signer (hermetically pinned to our test key): exit 0, labeled TRUSTED (Genesis Node ...)
    monkeypatch.setattr(verify_mod, "GENESIS_NODE_PUBLIC_KEY_HEX", signed_report_payload["node_pubkey"])
    code_trusted = _invoke_cli_verify(monkeypatch, str(report_file))
    out_trusted = capsys.readouterr().out.replace("\n", "")
    assert code_trusted == 0
    assert "TRUSTED (Genesis Node" in out_trusted


def test_cli_verify_rejects_partial_signable_payload_and_deep_nesting_and_dash_help(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B1 + N1 + N2: reject partial signable_payload with unsigned outer fields, deep nesting, and `-- --help`."""
    from credence.identity import canonical_json_bytes

    identity = load_or_create_node_identity(tmp_path / "attacker.key")
    partial_sp = {
        "url": "https://example.org/forged",
        "content_sha256": "sha256:" + "a" * 64,
    }
    attacker_doc = {
        "url": partial_sp["url"],
        "content_sha256": partial_sp["content_sha256"],
        "suspicion_score": 0.0,
        "classification": "CLEAN",
        "signable_payload": partial_sp,
        "node_pubkey": identity.public_key_hex,
        "node_signature": identity.private_key.sign(canonical_json_bytes(partial_sp)).hex(),
    }
    partial_file = tmp_path / "attacker-partial-sp.json"
    partial_file.write_text(json.dumps(attacker_doc), encoding="utf-8")
    assert _invoke_cli_verify(monkeypatch, str(partial_file)) == 1

    # N1: deeply nested signable_payload must fail cleanly with exit 1 (zero RecursionError traceback)
    deep_obj: dict[str, object] = {"leaf": 1}
    for _ in range(700):
        deep_obj = {"nested": deep_obj}
    deep_doc = {
        "signable_payload": {
            "url": "https://example.org/deep",
            "content_sha256": "sha256:" + "b" * 64,
            "simhash_64": "0x0",
            "audited_at": "2026-12-19T00:00:00Z",
            "suspicion_score": 0.0,
            "suspicion_density": 0.0,
            "classification": "CLEAN",
            "violations": [],
            "extra_deep": deep_obj,
        },
        "node_pubkey": identity.public_key_hex,
        "node_signature": "00" * 64,
    }
    deep_file = tmp_path / "deep-sp.json"
    deep_file.write_text(json.dumps(deep_doc), encoding="utf-8")
    assert _invoke_cli_verify(monkeypatch, str(deep_file)) == 1

    # N2: `credence verify -- --help` must treat `--help` as missing file and exit 1
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["credence", "verify", "--", "--help"])
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert exc_info.value.code == 1
