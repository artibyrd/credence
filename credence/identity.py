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
