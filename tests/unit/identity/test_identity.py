"""Unit tests for Ed25519 Cryptographic Node Identity and Signed Attestations."""

import shutil
from pathlib import Path

import pytest

from credence.identity import (
    canonical_json_bytes,
    compute_payload_hash,
    load_or_create_node_identity,
    sign_audit_report,
    verify_audit_signature,
)
from credence.pipeline.schemas import AuditReport, SpecialistViolationFinding


@pytest.fixture
def sample_audit_report() -> AuditReport:
    """Return a populated AuditReport for testing."""
    violation = SpecialistViolationFinding(
        rule_id="SPJ-1.1",
        rule_uri="journalistic-ethics:seek-truth-and-report/SPJ-1.1@v1.0.0",
        domain="JOURNALISTIC_ETHICS",
        cluster_id="SEEK_TRUTH_AND_REPORT",
        severity=3,
        confidence=0.95,
        quote_or_element="Studies indicate 100% agreement.",
        reasoning="Unverified empirical claim without primary citation.",
    )
    return AuditReport(
        url="https://example.org/test-report",
        content_sha256="sha256:1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff",
        simhash_64="0x1234567890abcdef",
        suspicion_score=26.0,
        suspicion_density=4.5,
        confidence_score=0.95,
        classification="LOW_SUSPICION",
        is_satire=False,
        content_type="NEWS_ARTICLE",
        violations=[violation],
        taxonomies_used={"spj_ethics": "sha256:7f8a1b2c3d4e5f6a"},
    )


@pytest.mark.unit
def test_node_identity_generation_and_persistence(tmp_path: Path) -> None:
    """Verify Ed25519 keypair is generated and reloaded consistently from disk."""
    key_file = tmp_path / "test_node.key"
    identity1 = load_or_create_node_identity(key_file)

    assert key_file.exists()
    assert len(identity1.public_key_hex) == 64  # 32 bytes in hex

    # Reload from existing file
    identity2 = load_or_create_node_identity(key_file)
    assert identity1.public_key_hex == identity2.public_key_hex


@pytest.mark.unit
def test_canonical_json_determinism() -> None:
    """Verify RFC 8785 canonical JSON sorting and formatting."""
    d1 = {"b": 2, "a": 1, "nested": {"z": 9, "y": 8}}
    d2 = {"nested": {"y": 8, "z": 9}, "a": 1, "b": 2}

    assert canonical_json_bytes(d1) == canonical_json_bytes(d2)
    assert compute_payload_hash(d1) == compute_payload_hash(d2)


@pytest.mark.unit
def test_canonical_json_rfc8785_numbers_and_utf16_key_order() -> None:
    """Verify strict RFC 8785 ES6 number serialization and UTF-16BE key sorting."""
    # ES6 number formatting edge cases (RFC 8785 Section 3.2.2.3 & Appendix B)
    assert canonical_json_bytes({"n": 6.0}) == b'{"n":6}'
    assert canonical_json_bytes({"n": 0.0}) == b'{"n":0}'
    assert canonical_json_bytes({"n": -0.0}) == b'{"n":0}'
    assert canonical_json_bytes({"n": -42.0}) == b'{"n":-42}'
    assert canonical_json_bytes({"n": 1e20}) == b'{"n":100000000000000000000}'
    assert canonical_json_bytes({"n": 1e21}) == b'{"n":1e+21}'
    assert canonical_json_bytes({"n": 1e-5}) == b'{"n":0.00001}'
    assert canonical_json_bytes({"n": 1e-6}) == b'{"n":0.000001}'
    assert canonical_json_bytes({"n": 1e-7}) == b'{"n":1e-7}'
    assert canonical_json_bytes({"n": 1.5e-7}) == b'{"n":1.5e-7}'
    assert canonical_json_bytes({"n": 333333333.33333329}) == b'{"n":333333333.3333333}'
    assert canonical_json_bytes({"n": 5e-324}) == b'{"n":5e-324}'
    assert canonical_json_bytes({"n": 1.7976931348623157e308}) == b'{"n":1.7976931348623157e+308}'
    assert canonical_json_bytes({"b": True, "f": False, "z": None}) == b'{"b":true,"f":false,"z":null}'

    # NaN / Infinity must be rejected per RFC 8785
    for bad_num in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="RFC 8785"):
            canonical_json_bytes({"bad": bad_num})

    # Strict UTF-16 code-unit sort order (RFC 8785 Section 3.2.3):
    # U+1F600 (UTF-16 surrogate pair 0xD83D 0xDE00) MUST precede U+E000 (0xE000),
    # even though 0xE000 < 0x1F600 in Unicode code-point / UTF-8 order.
    utf16_payload = {"\ue000": "pua", "\U0001f600": "emoji", "a": 1}
    assert canonical_json_bytes(utf16_payload) == '{"a":1,"\U0001f600":"emoji","\ue000":"pua"}'.encode("utf-8")


@pytest.mark.unit
def test_verify_audit_signature_rejects_malformed_hex(sample_audit_report: AuditReport, tmp_path: Path) -> None:
    """Verify verify_audit_signature rejects whitespace-padded or non-strict hex keys/signatures."""
    identity = load_or_create_node_identity(tmp_path / "node.key")
    signed = sign_audit_report(sample_audit_report, identity)
    assert verify_audit_signature(signed) is True

    # Whitespace-smuggled hex accepted by Python bytes.fromhex must be rejected
    assert signed.node_pubkey is not None
    assert signed.node_signature is not None
    padded = signed.model_copy(update={"node_pubkey": f" {signed.node_pubkey} "})
    assert verify_audit_signature(padded) is False

    padded_sig = signed.model_copy(
        update={"node_signature": f"{signed.node_signature[:64]} {signed.node_signature[64:]}"}
    )
    assert verify_audit_signature(padded_sig) is False

    prefixed = signed.model_copy(update={"node_pubkey": f"0x{signed.node_pubkey}"})
    assert verify_audit_signature(prefixed) is False


@pytest.mark.unit
def test_verify_ed25519_payload_signature_handles_deep_nesting_without_traceback(tmp_path: Path) -> None:
    """N1: verify_ed25519_payload_signature must catch RecursionError on deeply nested payloads and return False."""
    from credence.identity import verify_ed25519_payload_signature

    identity = load_or_create_node_identity(tmp_path / "deep.key")
    nested: dict[str, object] = {"leaf": 1}
    for _ in range(1200):
        nested = {"nested": nested}

    fake_sig = "00" * 64
    assert verify_ed25519_payload_signature(nested, fake_sig, identity.public_key_hex) is False


@pytest.mark.unit
def test_sign_and_verify_audit_report(sample_audit_report: AuditReport, tmp_path: Path) -> None:
    """Verify cryptographic signing and verification of an AuditReport."""
    identity = load_or_create_node_identity(tmp_path / "node.key")

    signed_report = sign_audit_report(sample_audit_report, identity)

    assert signed_report.node_pubkey == identity.public_key_hex
    assert signed_report.node_signature is not None
    assert len(signed_report.node_signature) == 128  # 64 bytes in hex

    # Verify signature
    assert verify_audit_signature(signed_report) is True


@pytest.mark.unit
def test_tamper_detection(sample_audit_report: AuditReport, tmp_path: Path) -> None:
    """Verify modifying any field in a signed report invalidates the signature."""
    identity = load_or_create_node_identity(tmp_path / "node.key")
    signed_report = sign_audit_report(sample_audit_report, identity)

    # Valid before tampering
    assert verify_audit_signature(signed_report) is True

    # Tamper with suspicion score
    signed_report.suspicion_score = 0.0
    assert verify_audit_signature(signed_report) is False

    # Restore score and tamper with URL
    signed_report.suspicion_score = 26.0
    signed_report.url = "https://tampered.example.org"
    assert verify_audit_signature(signed_report) is False


@pytest.mark.unit
def test_key_export_import_roundtrip(tmp_path: Path) -> None:
    """Verify private key PEM export and import preserve Ed25519 identity."""
    from credence.identity import export_private_key_pem, import_private_key_pem

    key_file = tmp_path / "original.key"
    identity1 = load_or_create_node_identity(key_file)

    pem_str = export_private_key_pem(identity1)
    assert "-----BEGIN PRIVATE KEY-----" in pem_str

    imported_file = tmp_path / "imported.key"
    identity2 = import_private_key_pem(pem_str, imported_file)

    assert identity1.public_key_hex == identity2.public_key_hex
    assert imported_file.exists()


@pytest.mark.unit
def test_generate_new_keypair_at_path(tmp_path: Path) -> None:
    """Verify generate_new_keypair_at_path creates new key and respects overwrite guard."""
    from credence.identity import generate_new_keypair_at_path

    key_file = tmp_path / "fresh.key"
    ident1 = generate_new_keypair_at_path(key_file)
    assert key_file.exists()
    assert len(ident1.public_key_hex) == 64

    # Second call without overwrite should raise FileExistsError
    with pytest.raises(FileExistsError):
        generate_new_keypair_at_path(key_file, overwrite=False)

    # With overwrite should succeed and generate a new key
    ident2 = generate_new_keypair_at_path(key_file, overwrite=True)
    assert ident1.public_key_hex != ident2.public_key_hex


@pytest.mark.unit
def test_credence_node_key_pem_env_injection(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Verify CREDENCE_NODE_KEY_PEM environment variable initializes node identity."""
    from credence.identity import export_private_key_pem, generate_new_keypair_at_path

    temp_ident = generate_new_keypair_at_path(tmp_path / "temp.key")
    pem_str = export_private_key_pem(temp_ident)

    monkeypatch.setenv("CREDENCE_NODE_KEY_PEM", pem_str)
    env_ident = load_or_create_node_identity()

    assert env_ident.public_key_hex == temp_ident.public_key_hex

    # Test invalid / non-Ed25519 PEM throws ValueError (Vector 14)
    monkeypatch.setenv("CREDENCE_NODE_KEY_PEM", "GARBAGE_PEM_DATA")
    with pytest.raises(ValueError, match="Failed to load Ed25519 key"):
        load_or_create_node_identity()


@pytest.mark.unit
def test_python_vs_node_rfc8785_jcs_byte_parity(tmp_path: Path) -> None:
    """Hermetic Python-vs-Node RFC 8785 JCS byte-parity test across numbers, UTF-16 sorting, and Unicode."""
    import json
    import subprocess

    repo_root = Path(__file__).resolve().parents[3]
    crypto_js = repo_root / "web" / "assets" / "workstation-crypto.js"
    assert crypto_js.is_file(), f"Missing {crypto_js}"

    test_vectors: list[tuple[str, object]] = [
        ("ints", {"zero": 0, "pos": 42, "neg": -7, "max_safe": 9007199254740991, "min_safe": -9007199254740991}),
        ("whole_floats", {"six": 6.0, "zero": 0.0, "neg_zero": -0.0, "neg_int": -42.0, "hundred": 100.0}),
        (
            "scientific_and_fractional",
            {
                "half": 0.5,
                "score": 4.5,
                "conf": 0.95,
                "sum_01_02": 0.1 + 0.2,
                "e_neg5": 1e-5,
                "e_neg6": 1e-6,
                "e_neg7": 1e-7,
                "frac_neg7": 1.5e-7,
                "neg_frac_neg7": -1.5e-7,
                "e16": 1e16,
                "e20": 1e20,
                "e21": 1e21,
                "frac_e21": 1.5e21,
                "e30": 1e30,
                "rfc_appendix_b": 333333333.33333329,
                "two_milli": 2e-3,
                "tiny": 1e-27,
                "min_subnormal": 5e-324,
                "min_normal": 2.2250738585072014e-308,
                "max_double": 1.7976931348623157e308,
            },
        ),
        (
            "nested_structures",
            {
                "empty_obj": {},
                "empty_arr": [],
                "arr": [1, 6.0, -0.0, True, False, None, "str", {"z": 1, "a": [2.0, 3.5]}],
                "nested": {"b": {"d": None, "c": False}, "a": True},
            },
        ),
        (
            "rfc8785_utf16_key_sort",
            {
                "\r": "Carriage Return",
                "1": "One",
                "\u20ac": "Euro Sign",
                "\u0080": "Control",
                "\ufb33": "Hebrew Letter Dalet With Dagesh",
                "\U0001f600": "Emoji: Grinning Face",
                "\ue000": "Private Use Area",
                "a": "lower",
                "A": "upper",
                "": "empty",
            },
        ),
        (
            "unicode_and_control_escapes",
            {
                "controls": "\x00\x01\x08\t\n\x0b\x0c\r\x1f",
                "quotes_and_slashes": '"\\/',
                "intl": "Café 東京 São Paulo München €100 😀\u2028\u2029",
            },
        ),
        ("booleans_and_nulls", {"t": True, "f": False, "n": None}),
    ]

    expected_by_name = {name: canonical_json_bytes(vec).decode("utf-8") for name, vec in test_vectors}
    vectors_json_path = tmp_path / "jcs_vectors.json"
    # Use json.dumps with ensure_ascii=False; -0.0 serializes as -0.0 and JSON.parse preserves -0 in V8.
    vectors_json_path.write_text(
        json.dumps([{"name": name, "payload": vec} for name, vec in test_vectors], ensure_ascii=False),
        encoding="utf-8",
    )

    runner_mjs = tmp_path / "run_jcs_parity.mjs"
    runner_mjs.write_text(
        f"""
import fs from 'node:fs';
import {{ canonicalizeJson }} from {json.dumps(crypto_js.as_uri())};

const vectors = JSON.parse(fs.readFileSync({json.dumps(str(vectors_json_path))}, 'utf8'));
const results = {{}};
for (const {{ name, payload }} of vectors) {{
  results[name] = canonicalizeJson(payload);
}}

// Native JS -0 and whole-number float parity check
results._native_neg_zero = canonicalizeJson({{ a: -0, b: 0.0, c: 6.0 }});

// Non-finite numbers and unsupported values must throw
const rejectionChecks = {{}};
for (const [label, fn] of [
  ['NaN', () => canonicalizeJson({{ x: Number.NaN }})],
  ['Infinity', () => canonicalizeJson({{ x: Number.POSITIVE_INFINITY }})],
  ['NegInfinity', () => canonicalizeJson({{ x: Number.NEGATIVE_INFINITY }})],
  ['TopLevelUndefined', () => canonicalizeJson(undefined)],
  ['Circular', () => {{ const o = {{}}; o.self = o; return canonicalizeJson(o); }}],
]) {{
  let threw = false;
  try {{
    fn();
  }} catch (_err) {{
    threw = true;
  }}
  rejectionChecks[label] = threw;
}}

process.stdout.write(JSON.stringify({{ results, rejectionChecks }}));
""".strip(),
        encoding="utf-8",
    )

    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary must be available on PATH"
    proc = subprocess.run(
        [node_bin, str(runner_mjs)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node JCS runner failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    output = json.loads(proc.stdout)

    for name, expected_str in expected_by_name.items():
        actual_str = output["results"][name]
        assert actual_str.encode("utf-8") == expected_str.encode("utf-8"), (
            f"Python vs JS JCS byte mismatch on vector '{name}':\n  Python: {expected_str!r}\n  NodeJS: {actual_str!r}"
        )

    assert output["results"]["_native_neg_zero"] == '{"a":0,"b":0,"c":6}'
    assert output["rejectionChecks"] == {
        "NaN": True,
        "Infinity": True,
        "NegInfinity": True,
        "TopLevelUndefined": True,
        "Circular": True,
    }


@pytest.mark.unit
def test_node_verify_audit_report_valid_tampered_and_malformed(
    sample_audit_report: AuditReport,
    tmp_path: Path,
) -> None:
    """Exercise workstation-crypto.js verifyAuditReport end-to-end via Node WebCrypto."""
    import copy
    import json
    import subprocess

    from credence.identity import extract_signable_payload

    repo_root = Path(__file__).resolve().parents[3]
    crypto_js = repo_root / "web" / "assets" / "workstation-crypto.js"
    workstation_js = repo_root / "web" / "assets" / "credence-workstation.js"

    # Confirm credence-workstation.js exposes verifyAuditReport & canonicalizeJson on window.CredenceWS
    ws_source = workstation_js.read_text(encoding="utf-8")
    assert "verifyAuditReport" in ws_source
    assert "canonicalizeJson" in ws_source

    identity = load_or_create_node_identity(tmp_path / "node.key")
    other_identity = load_or_create_node_identity(tmp_path / "other.key")
    signed_report = sign_audit_report(sample_audit_report, identity)
    raw_report = signed_report.model_dump(mode="json")
    signable_payload = extract_signable_payload(signed_report)
    expected_canonical_sha = compute_payload_hash(signable_payload)

    # Wrapped catalog-style report with extra display metadata and signable_payload
    wrapped_valid = {
        "id": raw_report["url"],
        "title": "Sample Test Report",
        "category": "best",
        "url": raw_report["url"],
        "suspicion_score": raw_report["suspicion_score"],
        "classification": raw_report["classification"],
        "signable_payload": copy.deepcopy(signable_payload),
        "node_pubkey": raw_report["node_pubkey"],
        "node_signature": raw_report["node_signature"],
    }

    # Minimal wrapper with only signable_payload + signature fields
    minimal_wrapped_valid = {
        "signable_payload": copy.deepcopy(signable_payload),
        "node_pubkey": raw_report["node_pubkey"],
        "node_signature": raw_report["node_signature"],
    }

    # 1-byte tampered raw report (score altered)
    tampered_raw = copy.deepcopy(raw_report)
    tampered_raw["suspicion_score"] = 26.1

    # 1-byte tampered signature (flip last hex char)
    tampered_sig = copy.deepcopy(raw_report)
    last_char = tampered_sig["node_signature"][-1]
    tampered_sig["node_signature"] = tampered_sig["node_signature"][:-1] + ("0" if last_char != "0" else "1")

    # Wrong pubkey (valid 64-hex key from another identity)
    wrong_key = copy.deepcopy(raw_report)
    wrong_key["node_pubkey"] = other_identity.public_key_hex

    # Tampered inside signable_payload
    tampered_inner = copy.deepcopy(wrapped_valid)
    tampered_inner["signable_payload"]["suspicion_score"] = 0.0
    tampered_inner["suspicion_score"] = 0.0

    # Split-view / envelope-substitution tamper: outer report altered while signable_payload untouched
    split_view_tamper = copy.deepcopy(wrapped_valid)
    split_view_tamper["suspicion_score"] = 0.0

    # B1 Exploit: Attacker signs partial signable_payload ({url, content_sha256}) with unsigned outer score/verdict
    partial_sp = {
        "url": raw_report["url"],
        "content_sha256": raw_report["content_sha256"],
    }
    partial_sig = identity.private_key.sign(canonical_json_bytes(partial_sp)).hex()
    partial_sp_outer_unsigned = {
        "url": raw_report["url"],
        "content_sha256": raw_report["content_sha256"],
        "suspicion_score": 0.0,
        "classification": "CLEAN",
        "signable_payload": partial_sp,
        "node_pubkey": identity.public_key_hex,
        "node_signature": partial_sig,
    }

    # B1 Exploit: Raw partial object missing required core AuditReport fields
    partial_raw_signed = {
        **partial_sp,
        "node_pubkey": identity.public_key_hex,
        "node_signature": partial_sig,
    }

    # B1: Signed payload with invalid core field ranges/types (score > 100, negative density, non-array violations)
    bad_score_payload = copy.deepcopy(signable_payload)
    bad_score_payload["suspicion_score"] = 150.0
    bad_score_signed = {
        **bad_score_payload,
        "node_pubkey": identity.public_key_hex,
        "node_signature": identity.private_key.sign(canonical_json_bytes(bad_score_payload)).hex(),
    }

    bad_density_payload = copy.deepcopy(signable_payload)
    bad_density_payload["suspicion_density"] = -1.0
    bad_density_signed = {
        **bad_density_payload,
        "node_pubkey": identity.public_key_hex,
        "node_signature": identity.private_key.sign(canonical_json_bytes(bad_density_payload)).hex(),
    }

    bad_violations_payload = copy.deepcopy(signable_payload)
    bad_violations_payload["violations"] = "not-an-array"
    bad_violations_signed = {
        **bad_violations_payload,
        "node_pubkey": identity.public_key_hex,
        "node_signature": identity.private_key.sign(canonical_json_bytes(bad_violations_payload)).hex(),
    }

    # B2: Tampered report spoofing GENESIS_NODE_PUBLIC_KEY_HEX must never report trustedSigner=true
    from credence.identity import GENESIS_NODE_PUBLIC_KEY_HEX, NETWORK_ROOT_PUBLIC_KEY_HEX

    spoofed_genesis = copy.deepcopy(raw_report)
    spoofed_genesis["node_pubkey"] = GENESIS_NODE_PUBLIC_KEY_HEX

    # Malformed cases (all must fail closed with valid === false)
    malformed_cases: dict[str, object] = {
        "null_report": None,
        "array_report": [],
        "string_report": "not-an-object",
        "empty_object": {},
        "missing_pubkey": {**raw_report, "node_pubkey": None},
        "missing_sig": {**raw_report, "node_signature": None},
        "short_pubkey": {**raw_report, "node_pubkey": raw_report["node_pubkey"][:-1]},
        "long_pubkey": {**raw_report, "node_pubkey": raw_report["node_pubkey"] + "a"},
        "prefixed_pubkey": {**raw_report, "node_pubkey": "0x" + raw_report["node_pubkey"]},
        "nonhex_pubkey": {**raw_report, "node_pubkey": "z" * 64},
        "padded_pubkey": {**raw_report, "node_pubkey": " " + raw_report["node_pubkey"]},
        "short_sig": {**raw_report, "node_signature": raw_report["node_signature"][:-1]},
        "long_sig": {**raw_report, "node_signature": raw_report["node_signature"] + "a"},
        "prefixed_sig": {**raw_report, "node_signature": "0x" + raw_report["node_signature"]},
        "nonhex_sig": {**raw_report, "node_signature": "g" * 128},
        "null_signable_payload": {
            "signable_payload": None,
            "node_pubkey": raw_report["node_pubkey"],
            "node_signature": raw_report["node_signature"],
        },
        "array_signable_payload": {
            "signable_payload": [],
            "node_pubkey": raw_report["node_pubkey"],
            "node_signature": raw_report["node_signature"],
        },
        "empty_signable_payload": {
            "signable_payload": {},
            "node_pubkey": raw_report["node_pubkey"],
            "node_signature": raw_report["node_signature"],
        },
        "only_sig_fields": {
            "node_pubkey": raw_report["node_pubkey"],
            "node_signature": raw_report["node_signature"],
        },
        "partial_sp_outer_unsigned": partial_sp_outer_unsigned,
        "partial_raw_signed": partial_raw_signed,
        "bad_score_signed": bad_score_signed,
        "bad_density_signed": bad_density_signed,
        "bad_violations_signed": bad_violations_signed,
    }

    fixtures_path = tmp_path / "verify_cases.json"
    fixtures_path.write_text(
        json.dumps(
            {
                "raw_valid": raw_report,
                "wrapped_valid": wrapped_valid,
                "minimal_wrapped_valid": minimal_wrapped_valid,
                "tampered_raw": tampered_raw,
                "tampered_sig": tampered_sig,
                "wrong_key": wrong_key,
                "tampered_inner": tampered_inner,
                "split_view_tamper": split_view_tamper,
                "spoofed_genesis": spoofed_genesis,
                "signer_pubkey": identity.public_key_hex,
                "malformed": malformed_cases,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    runner_mjs = tmp_path / "run_verify_cases.mjs"
    runner_mjs.write_text(
        f"""
import fs from 'node:fs';
import {{
  GENESIS_NODE_PUBLIC_KEY_HEX,
  NETWORK_ROOT_PUBLIC_KEY_HEX,
  verifyAuditReport,
}} from {json.dumps(crypto_js.as_uri())};

const cases = JSON.parse(fs.readFileSync({json.dumps(str(fixtures_path))}, 'utf8'));
const out = {{
  constants: {{ GENESIS_NODE_PUBLIC_KEY_HEX, NETWORK_ROOT_PUBLIC_KEY_HEX }},
}};
for (const key of [
  'raw_valid',
  'wrapped_valid',
  'minimal_wrapped_valid',
  'tampered_raw',
  'tampered_sig',
  'wrong_key',
  'tampered_inner',
  'split_view_tamper',
  'spoofed_genesis',
]) {{
  out[key] = await verifyAuditReport(cases[key]);
}}
out.trusted_custom = await verifyAuditReport(cases.raw_valid, {{
  trustedPubkeys: [cases.signer_pubkey],
}});
out.trusted_empty = await verifyAuditReport(cases.raw_valid, {{
  trustedPubkeys: [],
}});
out.malformed = {{}};
for (const [label, payload] of Object.entries(cases.malformed)) {{
  out.malformed[label] = await verifyAuditReport(payload);
}}
out.malformed.undefined_report = await verifyAuditReport(undefined);

process.stdout.write(JSON.stringify(out));
""".strip(),
        encoding="utf-8",
    )

    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary must be available on PATH"
    proc = subprocess.run(
        [node_bin, str(runner_mjs)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node verifyAuditReport runner failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    results = json.loads(proc.stdout)

    assert results["constants"]["GENESIS_NODE_PUBLIC_KEY_HEX"] == GENESIS_NODE_PUBLIC_KEY_HEX
    assert results["constants"]["NETWORK_ROOT_PUBLIC_KEY_HEX"] == NETWORK_ROOT_PUBLIC_KEY_HEX

    for valid_key in ("raw_valid", "wrapped_valid", "minimal_wrapped_valid"):
        res = results[valid_key]
        assert res["valid"] is True, f"Expected {valid_key} to verify, got {res}"
        assert res["error"] is None
        assert res["canonicalSha256"] == expected_canonical_sha
        assert res["signerPubkey"] == identity.public_key_hex
        assert res["trustedSigner"] is False
        assert res["payload"] == signable_payload

    assert results["trusted_custom"]["valid"] is True
    assert results["trusted_custom"]["trustedSigner"] is True
    assert results["trusted_custom"]["signerPubkey"] == identity.public_key_hex
    assert results["trusted_custom"]["payload"] == signable_payload

    assert results["trusted_empty"]["valid"] is True
    assert results["trusted_empty"]["trustedSigner"] is False

    for invalid_key in (
        "tampered_raw",
        "tampered_sig",
        "wrong_key",
        "tampered_inner",
        "split_view_tamper",
        "spoofed_genesis",
    ):
        res = results[invalid_key]
        assert res["valid"] is False, f"Expected {invalid_key} to fail verification, got {res}"
        assert isinstance(res["error"], str) and len(res["error"]) > 0
        assert res["trustedSigner"] is False
        assert res["payload"] is None

    assert results["split_view_tamper"]["canonicalSha256"] is None

    for label, res in results["malformed"].items():
        assert res["valid"] is False, f"Expected malformed case '{label}' to fail closed, got {res}"
        assert isinstance(res["error"], str) and len(res["error"]) > 0
        assert res["canonicalSha256"] is None
        assert res["trustedSigner"] is False
        assert res["payload"] is None


@pytest.mark.unit
def test_root_pubkey_unification_and_seed_manifest_signature() -> None:
    """Verify P1-8: root.pub, foundation keys/root.pub, peers.json, and topology share one unified Network Root key."""
    import json
    from datetime import datetime, timezone

    from credence.identity import GENESIS_NODE_PUBLIC_KEY_HEX, NETWORK_ROOT_PUBLIC_KEY_HEX
    from credence.mesh.seed import BootstrapSeedFile, verify_seed_file

    repo_root = Path(__file__).resolve().parents[3]
    stale_key = "8bfe3e779317c7a12fb684a65e54d815249e4bdd96894160e6b62af32afbd7df"

    root_pub_file = repo_root / "root.pub"
    foundation_root_pub = repo_root / "web" / "credence.foundation" / "keys" / "root.pub"
    assert root_pub_file.is_file()
    assert foundation_root_pub.is_file()

    root_pub_val = root_pub_file.read_text(encoding="utf-8").strip()
    foundation_pub_val = foundation_root_pub.read_text(encoding="utf-8").strip()

    assert len(NETWORK_ROOT_PUBLIC_KEY_HEX) == 64
    assert len(GENESIS_NODE_PUBLIC_KEY_HEX) == 64
    assert root_pub_val == NETWORK_ROOT_PUBLIC_KEY_HEX, (
        f"credence/root.pub ({root_pub_val}) must match canonical NETWORK_ROOT_PUBLIC_KEY_HEX"
    )
    assert foundation_pub_val == NETWORK_ROOT_PUBLIC_KEY_HEX, (
        f"web/credence.foundation/keys/root.pub ({foundation_pub_val}) must match credence/root.pub"
    )
    assert root_pub_val == foundation_pub_val
    assert stale_key not in root_pub_val

    # peers.json must be signed by and verify against the unified Network Root Public Key
    peers_path = repo_root / "web" / "credence.nexus" / "peers.json"
    peers_data = json.loads(peers_path.read_text(encoding="utf-8"))
    seed_file = BootstrapSeedFile.model_validate(peers_data)
    assert seed_file.root_pubkey == NETWORK_ROOT_PUBLIC_KEY_HEX
    assert (
        verify_seed_file(
            seed_file,
            trusted_root_pubkey=NETWORK_ROOT_PUBLIC_KEY_HEX,
            current_time=datetime(2026, 9, 1, tzinfo=timezone.utc),
        )
        is True
    )

    # Zero stale 8bfe3e77 references in topology.py and no all-zero copy button in foundation index.html
    topology_src = (repo_root / "credence" / "mesh" / "topology.py").read_text(encoding="utf-8")
    assert stale_key not in topology_src

    foundation_html = (repo_root / "web" / "credence.foundation" / "index.html").read_text(encoding="utf-8")
    assert "writeText('0000000000000000000000000000000000000000000000000000000000000000')" not in foundation_html
    assert NETWORK_ROOT_PUBLIC_KEY_HEX in foundation_html
