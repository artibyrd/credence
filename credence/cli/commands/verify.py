"""Native Offline Attestation Bundle Verifier CLI for Credence.

Provides instant (<10ms) cryptographic verification of signed truth bundles
from local JSON files without requiring server daemon or network access.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from credence.identity import (
    GENESIS_NODE_PUBLIC_KEY_HEX,
    NETWORK_ROOT_PUBLIC_KEY_HEX,
    canonical_json_bytes,
    verify_attestation_signature,
    verify_ed25519_payload_signature,
)
from credence.pipeline.schemas import AuditReport

console = Console()

_AUDIT_REPORT_SIGNABLE_FIELDS = frozenset(
    name for name in AuditReport.model_fields if name not in ("node_pubkey", "node_signature")
)


def _verify_report_object(data: dict[str, Any]) -> tuple[AuditReport | None, bool, str | None]:
    """Validate and cryptographically verify either a raw AuditReport or wrapped signable_payload dict."""
    pubkey = data.get("node_pubkey")
    signature = data.get("node_signature")
    if not isinstance(pubkey, str) or not isinstance(signature, str):
        try:
            report = AuditReport.model_validate(data)
        except Exception:
            report = None
        return report, False, "Missing node_pubkey or node_signature"

    if "signable_payload" in data:
        sp = data["signable_payload"]
        if not isinstance(sp, dict) or not sp or "node_pubkey" in sp or "node_signature" in sp:
            return None, False, "Malformed signable_payload"

        # Guard against split-view & partial-payload tampering:
        # 1) Overlapping outer fields must match signable_payload canonical bytes.
        for key, signed_val in sp.items():
            if key in data:
                try:
                    if canonical_json_bytes(data[key]) != canonical_json_bytes(signed_val):
                        return None, False, f"Envelope mismatch on field '{key}'"
                except (TypeError, ValueError, RecursionError) as exc:
                    return None, False, f"Non-canonical value on field '{key}': {exc}"

        # 2) Any outer AuditReport schema field must be covered by signable_payload.
        for key in _AUDIT_REPORT_SIGNABLE_FIELDS:
            if key in data and key not in sp:
                return None, False, f"Envelope mismatch: outer AuditReport field '{key}' absent from signable_payload"

        try:
            report = AuditReport.model_validate({**sp, "node_pubkey": pubkey, "node_signature": signature})
        except Exception as exc:
            return None, False, f"Invalid signable_payload schema: {exc}"

        is_valid = verify_ed25519_payload_signature(sp, signature, pubkey)
        return report, is_valid, None if is_valid else "Ed25519 signature verification failed"

    try:
        report = AuditReport.model_validate(data)
    except Exception as exc:
        return None, False, f"Invalid AuditReport schema: {exc}"

    raw_signable = {k: v for k, v in data.items() if k not in ("node_pubkey", "node_signature")}
    is_valid = verify_attestation_signature(report) and verify_ed25519_payload_signature(
        raw_signable, signature, pubkey
    )
    return report, is_valid, None if is_valid else "Ed25519 signature verification failed"


def run_verify_command(args: str | list[str]) -> int:
    """Verify an offline JSON attestation report file.

    Args:
        args: Target .json file path (single str or argv-style list of strings).

    Returns:
        0 if attestation is cryptographically valid, 1 otherwise.
    """
    if isinstance(args, str):
        if not args.strip():
            console.print("[bold red]❌ Error:[/bold red] Attestation file path cannot be empty.")
            return 1
        arg_list = [args]
    else:
        arg_list = list(args)

    if not arg_list:
        console.print("[bold cyan]Usage:[/bold cyan] credence verify <bundle.json>")
        console.print("Verifies Ed25519 signature, RFC 8785 canonical bytes, and DOM grounding in <10ms offline.")
        return 1

    raw_target = arg_list[0]
    if not isinstance(raw_target, str) or not raw_target.strip():
        console.print("[bold red]❌ Error:[/bold red] Attestation file path cannot be empty.")
        return 1

    file_path = Path(raw_target)
    if not file_path.is_file():
        console.print(f"[bold red]❌ Error:[/bold red] Attestation file '{file_path}' not found.")
        return 1

    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except Exception as e:
        console.print(f"[bold red]❌ Error:[/bold red] Failed to parse attestation JSON: {e}")
        return 1

    if not isinstance(data, dict):
        console.print("[bold red]❌ Error:[/bold red] Attestation file must contain a JSON object.")
        return 1

    report, is_valid, error_detail = _verify_report_object(data)
    if report is None:
        console.print(f"[bold red]❌ Error:[/bold red] Failed to validate attestation: {error_detail}")
        return 1

    text = Text()
    text.append(f"File: {file_path.name}\n", style="bold")
    text.append(f"URL: {report.url}\n", style="cyan")
    text.append(f"Content SHA-256: {report.content_sha256}\n", style="dim")
    text.append(f"Signer Node Public Key: {report.node_pubkey}\n", style="bold")

    if is_valid and report.node_pubkey:
        signer_lower = report.node_pubkey.lower()
        signer_fp = signer_lower[:16]
        trusted_keys = {GENESIS_NODE_PUBLIC_KEY_HEX.lower(), NETWORK_ROOT_PUBLIC_KEY_HEX.lower()}
        if signer_lower in trusted_keys:
            text.append(
                f"\n✅ VERIFICATION RESULT: TRUSTED (Genesis Node {signer_fp}) — Ed25519 & RFC 8785 Verified\n",
                style="bold green",
            )
            text.append(f"Score: {report.suspicion_score:.1f}/100.0 ({report.classification})\n", style="green")
            border_style = "green"
        else:
            text.append(
                f"\n⚠️  VERIFICATION RESULT: VALID SIGNATURE — UNKNOWN / SOVEREIGN SIGNER ({signer_fp})\n",
                style="bold yellow",
            )
            text.append(f"Score: {report.suspicion_score:.1f}/100.0 ({report.classification})\n", style="yellow")
            border_style = "yellow"
        exit_code = 0
    else:
        reason = f" ({error_detail})" if error_detail else ""
        text.append(f"\n❌ VERIFICATION RESULT: FORGED OR TAMPERED SIGNATURE!{reason}\n", style="bold red")
        border_style = "red"
        exit_code = 1

    console.print(Panel(text, title="[bold]Credence Attestation Verifier[/bold]", border_style=border_style))
    return exit_code
