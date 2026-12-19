"""Ed25519 Cryptographic Identity and Signed Attestations for Credence Nodes.

Provides:
- Node keypair generation and secure on-disk persistence.
- RFC 8785 canonical JSON serialization for tamper-proof attestation signing.
- Cryptographic signature generation and verification.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from credence.config import settings
from credence.pipeline.schemas import AuditReport

_HEX_64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_128_RE = re.compile(r"^[0-9a-fA-F]{128}$")

# Canonical Network Root Authority Public Key (pinned identically in `credence/root.pub`
# and `web/credence.foundation/keys/root.pub`, served at https://keys.credence.foundation/root.pub).
# Governs signed taxonomy catalogs, bootstrap seed manifests (`peers.json`), and official releases.
NETWORK_ROOT_PUBLIC_KEY_HEX: str = "9580dc91601992b33e3fd76718fcf94a69c76bf233b634221a9ae2ee59974cd0"

# Genesis Node Identity Public Key used by the bootstrap seeder node to sign genesis
# per-article AuditReport attestations. Architecturally distinct from NETWORK_ROOT_PUBLIC_KEY_HEX
# (co-custodied during genesis bootstrap until air-gapped HSM rotation splits root vs. node custody).
GENESIS_NODE_PUBLIC_KEY_HEX: str = "9580dc91601992b33e3fd76718fcf94a69c76bf233b634221a9ae2ee59974cd0"


@dataclass
class NodeIdentity:
    """Represents a local Credence node's cryptographic identity."""

    private_key: ed25519.Ed25519PrivateKey
    public_key: ed25519.Ed25519PublicKey
    public_key_hex: str
    key_path: Path


def _rfc8785_utf16_sort_key(s: str) -> bytes:
    """Return UTF-16BE bytes for strict RFC 8785 object member key sorting."""
    return s.encode("utf-16-be")


def _rfc8785_format_float(value: float) -> str:
    """Format an IEEE 754 binary64 float strictly per RFC 8785 Section 3.2.2.3 (ECMAScript Number::toString)."""
    if math.isnan(value) or math.isinf(value):
        raise ValueError("RFC 8785 JCS does not permit NaN or Infinity values.")
    if value == 0.0:
        # Normalizes both +0.0 and -0.0 to "0"
        return "0"

    sign = "-" if value < 0 else ""
    abs_val = -value if value < 0 else value

    raw = repr(abs_val)
    if "e" in raw or "E" in raw:
        mantissa, exp_part = raw.lower().split("e", 1)
        exp = int(exp_part)
    else:
        mantissa = raw
        exp = 0

    if "." in mantissa:
        int_part, frac_part = mantissa.split(".", 1)
        digits = int_part + frac_part
        frac_len = len(frac_part)
    else:
        digits = mantissa
        frac_len = 0

    stripped_leading = digits.lstrip("0")
    sig_digits = stripped_leading.rstrip("0")
    k = len(sig_digits)
    n = len(stripped_leading) + exp - frac_len

    # ECMA-262 Number::toString(m, 10) cases
    if k <= n <= 21:
        formatted = sig_digits + ("0" * (n - k))
    elif 0 < n <= 21:
        formatted = f"{sig_digits[:n]}.{sig_digits[n:]}"
    elif -6 < n <= 0:
        formatted = f"0.{'0' * (-n)}{sig_digits}"
    else:
        e = n - 1
        exp_sign = "+" if e > 0 else "-"
        exp_str = f"e{exp_sign}{abs(e)}"
        if k == 1:
            formatted = f"{sig_digits}{exp_str}"
        else:
            formatted = f"{sig_digits[0]}.{sig_digits[1:]}{exp_str}"

    return f"{sign}{formatted}"


def _rfc8785_serialize(obj: Any, _seen: set[int] | None = None) -> str:
    """Recursively serialize a JSON-compatible Python value per RFC 8785 JCS."""
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, int):
        if -(2**53 - 1) <= obj <= (2**53 - 1):
            return str(obj)
        try:
            return _rfc8785_format_float(float(obj))
        except OverflowError as exc:
            raise ValueError("Integer exceeds IEEE 754 double range for RFC 8785 JCS.") from exc
    if isinstance(obj, float):
        return _rfc8785_format_float(obj)
    if isinstance(obj, str):
        try:
            obj.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("RFC 8785 JCS strings must contain valid Unicode scalar values.") from exc
        return json.dumps(obj, ensure_ascii=False)
    if isinstance(obj, (list, tuple)):
        seen = _seen if _seen is not None else set()
        obj_id = id(obj)
        if obj_id in seen:
            raise ValueError("Circular reference detected during RFC 8785 JCS canonicalization.")
        seen.add(obj_id)
        try:
            return "[" + ",".join(_rfc8785_serialize(item, seen) for item in obj) + "]"
        finally:
            seen.remove(obj_id)
    if isinstance(obj, dict):
        seen = _seen if _seen is not None else set()
        obj_id = id(obj)
        if obj_id in seen:
            raise ValueError("Circular reference detected during RFC 8785 JCS canonicalization.")
        for k in obj:
            if not isinstance(k, str):
                raise TypeError(f"RFC 8785 JCS object keys must be strings, got {type(k).__name__}.")
        seen.add(obj_id)
        try:
            sorted_keys = sorted(obj.keys(), key=_rfc8785_utf16_sort_key)
            members = [f"{_rfc8785_serialize(k, seen)}:{_rfc8785_serialize(obj[k], seen)}" for k in sorted_keys]
            return "{" + ",".join(members) + "}"
        finally:
            seen.remove(obj_id)
    raise TypeError(f"Object of type {type(obj).__name__} is not RFC 8785 JCS serializable.")


def canonical_json_bytes(data: Any) -> bytes:
    """Serialize a JSON-compatible structure into deterministic RFC 8785 JCS canonical UTF-8 bytes."""
    return _rfc8785_serialize(data).encode("utf-8")


def compute_payload_hash(data: Any) -> str:
    """Compute SHA-256 hash of canonical JSON payload."""
    raw_bytes = canonical_json_bytes(data)
    digest = hashlib.sha256(raw_bytes).hexdigest()
    return f"sha256:{digest}"


def generate_node_keypair() -> ed25519.Ed25519PrivateKey:
    """Generate a new Ed25519 private key."""
    return ed25519.Ed25519PrivateKey.generate()


def load_or_create_node_identity(key_path: Path | str | None = None) -> NodeIdentity:
    """Load existing Ed25519 key from environment or disk, or generate and persist a new one."""
    import os

    # 1. Environment variable injection (for headless Docker, Cloud Run, or CI/CD)
    # Only apply env fallback when caller did not explicitly specify a key_path.
    env_pem = os.environ.get("CREDENCE_NODE_KEY_PEM") if key_path is None else None
    if env_pem and env_pem.strip():
        try:
            private_key = serialization.load_pem_private_key(env_pem.encode("utf-8"), password=None)
            if not isinstance(private_key, ed25519.Ed25519PrivateKey):
                raise ValueError("Key provided via CREDENCE_NODE_KEY_PEM is not an Ed25519 private key.")
        except Exception as e:
            if isinstance(e, ValueError) and "Ed25519" in str(e):
                raise
            raise ValueError(f"Failed to load Ed25519 key from CREDENCE_NODE_KEY_PEM: {e}") from e

        public_key = private_key.public_key()
        pub_raw_bytes = public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return NodeIdentity(
            private_key=private_key,
            public_key=public_key,
            public_key_hex=pub_raw_bytes.hex(),
            key_path=Path(":memory:env:CREDENCE_NODE_KEY_PEM"),
        )

    # 2. File-based persistence
    target_path = Path(key_path) if key_path else settings.NODE_KEY_PATH

    if target_path.exists():
        pem_data = target_path.read_bytes()
        try:
            private_key = serialization.load_pem_private_key(pem_data, password=None)
            if not isinstance(private_key, ed25519.Ed25519PrivateKey):
                raise ValueError(f"Key at {target_path} is not an Ed25519 key.")
        except Exception as e:
            if isinstance(e, ValueError) and "Ed25519" in str(e):
                raise
            raise ValueError(f"Corrupted or invalid key at {target_path}: {e}") from e
    else:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        private_key = generate_node_keypair()
        pem_data = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        target_path.write_bytes(pem_data)
        # Set restrictive permissions on private key file
        try:
            target_path.chmod(0o600)
        except OSError:
            pass  # noqa: S110

    public_key = private_key.public_key()
    pub_raw_bytes = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    public_key_hex = pub_raw_bytes.hex()

    return NodeIdentity(
        private_key=private_key,
        public_key=public_key,
        public_key_hex=public_key_hex,
        key_path=target_path,
    )


def export_private_key_pem(identity: NodeIdentity) -> str:
    """Export the NodeIdentity private key as a PKCS8 PEM string."""
    pem_bytes = identity.private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return pem_bytes.decode("utf-8")


def import_private_key_pem(pem_data: str | bytes, key_path: Path | None = None) -> NodeIdentity:
    """Validate and persist an Ed25519 private key from PEM format."""
    raw_bytes = pem_data.encode("utf-8") if isinstance(pem_data, str) else pem_data
    try:
        private_key = serialization.load_pem_private_key(raw_bytes, password=None)
        if not isinstance(private_key, ed25519.Ed25519PrivateKey):
            raise ValueError("Provided PEM does not contain a valid Ed25519 private key.")
    except Exception as e:
        if isinstance(e, ValueError) and "Ed25519" in str(e):
            raise
        raise ValueError(f"Corrupted or unsupported private key PEM: {e}") from e

    target_path = key_path or settings.NODE_KEY_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(raw_bytes)
    try:
        target_path.chmod(0o600)
    except OSError:
        pass

    public_key = private_key.public_key()
    pub_raw_bytes = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return NodeIdentity(
        private_key=private_key,
        public_key=public_key,
        public_key_hex=pub_raw_bytes.hex(),
        key_path=target_path,
    )


def generate_new_keypair_at_path(key_path: Path | None = None, overwrite: bool = False) -> NodeIdentity:
    """Generate a fresh Ed25519 keypair and persist it to the specified path."""
    target_path = key_path or settings.NODE_KEY_PATH
    if target_path.exists() and not overwrite:
        raise FileExistsError(f"Key file already exists at {target_path}. Use overwrite=True or --force to replace.")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    private_key = generate_node_keypair()
    pem_data = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    target_path.write_bytes(pem_data)
    try:
        target_path.chmod(0o600)
    except OSError:
        pass

    public_key = private_key.public_key()
    pub_raw_bytes = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return NodeIdentity(
        private_key=private_key,
        public_key=public_key,
        public_key_hex=pub_raw_bytes.hex(),
        key_path=target_path,
    )


def extract_signable_payload(report: AuditReport) -> Dict[str, Any]:
    """Extract dict representation of AuditReport excluding signature fields."""
    data = report.model_dump(mode="json")
    data.pop("node_signature", None)
    data.pop("node_pubkey", None)
    return data


def sign_audit_report(report: AuditReport, identity: NodeIdentity) -> AuditReport:
    """Sign an AuditReport with the node's private key, attaching public key and signature."""
    payload = extract_signable_payload(report)
    canonical_bytes = canonical_json_bytes(payload)

    signature_bytes = identity.private_key.sign(canonical_bytes)
    report.node_pubkey = identity.public_key_hex
    report.node_signature = signature_bytes.hex()

    return report


def verify_ed25519_payload_signature(
    payload: Dict[str, Any],
    signature_hex: str | None,
    pubkey_hex: str | None,
) -> bool:
    """Verify an Ed25519 signature over RFC 8785 canonical JSON bytes of a signable payload."""
    if (
        not isinstance(pubkey_hex, str)
        or not isinstance(signature_hex, str)
        or not _HEX_64_RE.fullmatch(pubkey_hex)
        or not _HEX_128_RE.fullmatch(signature_hex)
    ):
        return False

    try:
        pubkey_bytes = bytes.fromhex(pubkey_hex)
        signature_bytes = bytes.fromhex(signature_hex)
        public_key = ed25519.Ed25519PublicKey.from_public_bytes(pubkey_bytes)
        canonical_bytes = canonical_json_bytes(payload)
        public_key.verify(signature_bytes, canonical_bytes)
        return True
    except (ValueError, TypeError, InvalidSignature, RecursionError):
        return False


def verify_audit_signature(report: AuditReport) -> bool:
    """Verify that an AuditReport's signature matches its canonical content and public key."""
    if not report.node_pubkey or not report.node_signature:
        return False

    payload = extract_signable_payload(report)
    return verify_ed25519_payload_signature(payload, report.node_signature, report.node_pubkey)


# Alias for backward compatibility
verify_audit_report = verify_audit_signature
verify_attestation_signature = verify_audit_signature

AUDIT_REPORT_SIGNABLE_FIELDS: frozenset[str] = frozenset(
    name for name in AuditReport.model_fields if name not in ("node_pubkey", "node_signature")
)


def parse_utc_datetime(value: datetime | str | None) -> datetime:
    """Parse an ISO-8601 string or datetime and normalize strictly to timezone-aware UTC."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValueError("Empty ISO-8601 datetime string.")
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    raise ValueError("Missing or invalid ISO-8601 datetime value.")


def verify_attestation_dict(
    data: Any,
) -> tuple[AuditReport | None, Dict[str, Any] | None, str | None]:
    """Fail-closed verifier for raw or `signable_payload`-wrapped attestation dictionaries.

    Validates strict 64-hex pubkey / 128-hex signature, required AuditReport schema fields,
    envelope consistency against outer fields (blocking split-view and partial-payload attacks),
    explicit `audited_at` presence, and Ed25519 signature over RFC 8785 canonical JSON bytes.
    """
    if not isinstance(data, dict):
        return None, None, "Attestation entry must be a JSON object"

    pubkey = data.get("node_pubkey")
    signature = data.get("node_signature")
    if not isinstance(pubkey, str) or not _HEX_64_RE.fullmatch(pubkey):
        return None, None, "Missing or invalid node_pubkey (expected 64 hex chars)"
    if not isinstance(signature, str) or not _HEX_128_RE.fullmatch(signature):
        return None, None, "Missing or invalid node_signature (expected 128 hex chars)"

    if "signable_payload" in data:
        sp = data["signable_payload"]
        if not isinstance(sp, dict) or not sp or "node_pubkey" in sp or "node_signature" in sp:
            return None, None, "Malformed signable_payload"

        # Guard against split-view & partial-payload smuggling
        for key, signed_val in sp.items():
            if key in data:
                try:
                    if canonical_json_bytes(data[key]) != canonical_json_bytes(signed_val):
                        return None, None, f"Envelope mismatch on field '{key}'"
                except (TypeError, ValueError, RecursionError) as exc:
                    return None, None, f"Non-canonical value on field '{key}': {exc}"

        for key in AUDIT_REPORT_SIGNABLE_FIELDS:
            if key in data and key not in sp:
                return None, None, f"Envelope mismatch: outer AuditReport field '{key}' absent from signable_payload"

        raw_audited_at = sp.get("audited_at")
        if not isinstance(raw_audited_at, str) or not raw_audited_at.strip():
            return None, None, "Missing or invalid required signable_payload field 'audited_at'"

        try:
            parsed_audited_at = parse_utc_datetime(raw_audited_at)
            report = AuditReport.model_validate({**sp, "node_pubkey": pubkey, "node_signature": signature})
            report.audited_at = parsed_audited_at
        except Exception as exc:
            return None, None, f"Invalid signable_payload schema: {exc}"

        for req_field in ("url", "content_sha256", "classification"):
            if not getattr(report, req_field, "").strip():
                return None, None, f"Empty required AuditReport field '{req_field}'"

        if not verify_ed25519_payload_signature(sp, signature, pubkey):
            return None, None, "Ed25519 signature verification failed"
        return report, sp, None

    raw_audited_at = data.get("audited_at")
    if not isinstance(raw_audited_at, str) or not raw_audited_at.strip():
        return None, None, "Missing or invalid required AuditReport field 'audited_at'"

    try:
        parsed_audited_at = parse_utc_datetime(raw_audited_at)
        report = AuditReport.model_validate(data)
        report.audited_at = parsed_audited_at
    except Exception as exc:
        return None, None, f"Invalid AuditReport schema: {exc}"

    for req_field in ("url", "content_sha256", "classification"):
        if not getattr(report, req_field, "").strip():
            return None, None, f"Empty required AuditReport field '{req_field}'"

    raw_signable = {k: v for k, v in data.items() if k not in ("node_pubkey", "node_signature")}
    if not (verify_audit_signature(report) and verify_ed25519_payload_signature(raw_signable, signature, pubkey)):
        return None, None, "Ed25519 signature verification failed"
    return report, raw_signable, None


def verify_attestation_pack_bundle(
    data: Any,
    *,
    trusted_pubkeys: set[str] | frozenset[str] | None = None,
    require_bundle_signature: bool = False,
) -> tuple[bool, str | None]:
    """Verify outer `bundle_signature` of an attestation pack (fail-closed, optional signer pinning)."""
    if not isinstance(data, dict):
        return False, "Attestation pack root must be a JSON object"
    if "bundle_signature" not in data:
        if require_bundle_signature:
            return False, "Missing required bundle_signature"
        return True, None
    sig = data.get("bundle_signature")
    pubkey = data.get("exporter_node_pubkey") or data.get("root_pubkey")
    if trusted_pubkeys is not None:
        allowed = {k.lower() for k in trusted_pubkeys}
        if not isinstance(pubkey, str) or pubkey.lower() not in allowed:
            return False, f"Untrusted bundle signer pubkey: {pubkey}"
    bundle_payload = {k: v for k, v in data.items() if k != "bundle_signature"}
    if not verify_ed25519_payload_signature(bundle_payload, sig, pubkey):
        return False, "Invalid or tampered bundle_signature"
    return True, None
