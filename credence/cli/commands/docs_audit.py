"""Documentation Self-Auditing and Attestation Engine for Credence.

Command: `credence audit-docs`
Practices what Credence preaches by evaluating and cryptographically signing
its own documentation portal and blog articles with honest, change-scoped
verification and merge-safe Ed25519 attestations.
"""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any, List, Optional

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from rich.console import Console
from rich.table import Table

from credence import __version__
from credence.identity import canonical_json_bytes, load_or_create_node_identity
from credence.ingestion.hasher import compute_content_sha256, compute_simhash

console = Console()

CURRENT_VERSION = f"v{__version__}"
VALID_READER_LEVELS = frozenset({"domain-expert", "junior-engineer", "senior-engineer", "vibe-coder"})
DOCS_RECEIPT_ALLOWED_KEYS = frozenset(
    {
        "audited_at",
        "classification",
        "content_sha256",
        "node_pubkey",
        "node_signature",
        "origin_url",
        "simhash_64",
        "suspicion_score",
        "verified_version",
    }
)
ANTI_STUB_MIN_WORDS_DOCS = 150
ANTI_STUB_MIN_WORDS_BLOG = 200

_HARDCODED_INVARIANT_COUNT_PATTERN = re.compile(r"\b(36|38|39|40)\s+core\s+invariants\b", re.IGNORECASE)
_SEMVER_PATTERN = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_STRICT_V_SEMVER_PATTERN = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HEX_64_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_128_PATTERN = re.compile(r"^[0-9a-fA-F]{128}$")
_FRONTMATTER_BLOCK_PATTERN = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)")


def parse_semver(version_str: str | None, *, require_v: bool = False) -> tuple[int, int, int] | None:
    """Parse a semantic version string ('v2.34.0' or optionally '2.34.0') into an integer 3-tuple."""
    if not version_str:
        return None
    pattern = _STRICT_V_SEMVER_PATTERN if require_v else _SEMVER_PATTERN
    match = pattern.fullmatch(version_str.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _clean_yaml_scalar(raw_val: str) -> str:
    """Strip matching quotes or trailing unquoted YAML inline comments."""
    val = raw_val.strip()
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"') and len(val) >= 2) or (
        val.startswith("'") and val.endswith("'") and len(val) >= 2
    ):
        return val[1:-1]
    if " #" in val:
        val = val.split(" #", 1)[0].strip()
    return val.strip("'\"")


def parse_markdown_frontmatter(content: str) -> tuple[dict[str, str], str]:
    """Parse line-anchored YAML frontmatter from markdown file content."""
    match = _FRONTMATTER_BLOCK_PATTERN.match(content)
    if not match:
        return {}, content

    frontmatter_str = match.group(1).strip()
    body = content[match.end() :].strip()

    frontmatter: dict[str, str] = {}
    for line in frontmatter_str.splitlines():
        stripped = line.strip()
        if ":" in stripped and not stripped.startswith("#"):
            key, val = stripped.split(":", 1)
            frontmatter[key.strip()] = _clean_yaml_scalar(val)

    return frontmatter, body


def update_markdown_frontmatter(
    content: str,
    updates: dict[str, str],
    today: str | None = None,
) -> str:
    """Update or inject YAML frontmatter keys using line-anchored frontmatter boundaries."""
    today_str = today or datetime.date.today().isoformat()
    default_updates: dict[str, str] = {
        "verified_version": CURRENT_VERSION,
        "last_verified": today_str,
    }
    merged_updates = {**default_updates, **updates}

    match = _FRONTMATTER_BLOCK_PATTERN.match(content)
    if not match:
        lines = ["---"]
        for k, v in merged_updates.items():
            lines.append(f"{k}: {v}")
        lines.append("---")
        lines.append("")
        lines.append(content)
        return "\n".join(lines)

    fm_lines = match.group(1).strip().splitlines()
    body_tail = content[match.end() :].lstrip("\r\n")
    existing_keys: set[str] = set()
    new_fm_lines: list[str] = []

    for line in fm_lines:
        s_line = line.strip()
        if ":" in s_line and not s_line.startswith("#"):
            key = s_line.split(":", 1)[0].strip()
            existing_keys.add(key)
            if key in merged_updates:
                new_fm_lines.append(f"{key}: {merged_updates[key]}")
            else:
                new_fm_lines.append(line)
        else:
            new_fm_lines.append(line)

    for k, v in merged_updates.items():
        if k not in existing_keys:
            new_fm_lines.append(f"{k}: {v}")

    return "---\n" + "\n".join(new_fm_lines) + "\n---\n\n" + body_tail


def _min_words_for_path(rel_str: str) -> int:
    normalized = rel_str.replace("\\", "/").lstrip("./")
    if normalized.startswith("blog/"):
        return ANTI_STUB_MIN_WORDS_BLOG
    if normalized.startswith("docs/"):
        return ANTI_STUB_MIN_WORDS_DOCS
    return 0


def _manifest_sort_key(rel_key: str) -> tuple[int, str]:
    if rel_key.startswith("docs/"):
        return (0, rel_key)
    if rel_key.startswith("blog/"):
        return (1, rel_key)
    return (2, rel_key)


def load_attestations_manifest(docs_root: Path) -> dict[str, dict[str, Any]]:
    """Load existing assets/attestations.json if present."""
    manifest_path = docs_root / "assets" / "attestations.json"
    if not manifest_path.is_file():
        return {}
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def save_attestations_manifest(docs_root: Path, manifest: dict[str, dict[str, Any]]) -> Path:
    """Persist assets/attestations.json in stable docs-then-blog sorted key order."""
    assets_dir = docs_root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = assets_dir / "attestations.json"
    ordered = {k: manifest[k] for k in sorted(manifest.keys(), key=_manifest_sort_key)}
    manifest_path.write_text(json.dumps(ordered, indent=2), encoding="utf-8")
    return manifest_path


def verify_receipt_signature(receipt: dict[str, Any]) -> bool:
    """Verify receipt schema strictness (matching browser WebCrypto) and Ed25519 signature."""
    required = (
        "origin_url",
        "content_sha256",
        "simhash_64",
        "audited_at",
        "suspicion_score",
        "classification",
        "node_pubkey",
        "node_signature",
    )
    if any(k not in receipt for k in required):
        return False
    if not set(receipt.keys()).issubset(DOCS_RECEIPT_ALLOWED_KEYS):
        return False

    pubkey_hex = str(receipt["node_pubkey"])
    sig_hex = str(receipt["node_signature"])
    if not _HEX_64_PATTERN.fullmatch(pubkey_hex) or not _HEX_128_PATTERN.fullmatch(sig_hex):
        return False

    try:
        pubkey = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
        signable = {
            "origin_url": receipt["origin_url"],
            "content_sha256": receipt["content_sha256"],
            "simhash_64": receipt["simhash_64"],
            "audited_at": receipt["audited_at"],
            "suspicion_score": receipt["suspicion_score"],
            "classification": receipt["classification"],
        }
        pubkey.verify(bytes.fromhex(sig_hex), canonical_json_bytes(signable))
        return True
    except Exception:
        return False


def _evaluate_doc_heuristics(rel_key: str, fm: dict[str, str], body: str) -> list[str]:
    """Run objective frontmatter and anti-stub structural checks on a single markdown file."""
    issues: list[str] = []

    for match in _HARDCODED_INVARIANT_COUNT_PATTERN.finditer(body):
        issues.append(f"Hardcoded invariant count violation: '{match.group(0)}'. Must reference 'The Invariant Bible'.")

    if not fm.get("title"):
        issues.append("Missing required 'title' in frontmatter.")
    if not fm.get("description"):
        issues.append("Missing required 'description' in frontmatter.")

    reader_level = fm.get("reader_level")
    if reader_level and reader_level not in VALID_READER_LEVELS:
        valid_str = ", ".join(sorted(VALID_READER_LEVELS))
        issues.append(f"Invalid 'reader_level' '{reader_level}'. Expected one of: {valid_str}.")

    min_len = _min_words_for_path(rel_key)
    if min_len > 0:
        words = re.findall(r"\b\w+\b", body)
        if len(words) < min_len:
            issues.append(f"Under-length stub document: {len(words)} words (minimum {min_len} required).")

    return issues


def audit_single_doc(
    file_path: Path,
    identity: Any,
    update_frontmatter: bool = False,
    *,
    current_version: str | None = None,
    prior_receipt: dict[str, Any] | None = None,
    today: str | None = None,
    rel_key: str | None = None,
) -> dict[str, Any]:
    """Audit, score, and sign attestation for a single markdown documentation file."""
    active_version = current_version or CURRENT_VERSION
    today_str = today or datetime.date.today().isoformat()

    content = file_path.read_text(encoding="utf-8")
    fm, body = parse_markdown_frontmatter(content)

    effective_rel = rel_key or file_path.name
    issues = _evaluate_doc_heuristics(effective_rel, fm, body)
    title = fm.get("title") or file_path.stem.replace("-", " ").title()

    content_sha = compute_content_sha256(body)
    simhash = compute_simhash(body)
    body_changed = prior_receipt is not None and prior_receipt.get("content_sha256") != content_sha

    suspicion_score = 0.0 if not issues else min(len(issues) * 25.0, 100.0)
    classification = (
        "PRISTINE" if suspicion_score == 0.0 else ("NOTABLE_FLAGS" if suspicion_score <= 50.0 else "SUSPICIOUS")
    )

    doc_url = f"https://docs.credence.run#{file_path.stem}"
    audited_at_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    receipt_signable = {
        "origin_url": doc_url,
        "content_sha256": content_sha,
        "simhash_64": simhash,
        "audited_at": audited_at_iso,
        "suspicion_score": suspicion_score,
        "classification": classification,
    }
    canonical_bytes = canonical_json_bytes(receipt_signable)
    sig_bytes = identity.private_key.sign(canonical_bytes)

    if update_frontmatter:
        fm_updates: dict[str, str] = {
            "verified_version": active_version,
            "last_verified": today_str,
        }
        if body_changed:
            fm_updates["last_edited"] = today_str
        new_content = update_markdown_frontmatter(content, fm_updates, today=today_str)
        file_path.write_text(new_content, encoding="utf-8")

    return {
        "file": str(file_path),
        "url": doc_url,
        "title": title,
        "content_sha256": content_sha,
        "simhash_64": simhash,
        "body_changed": body_changed,
        "suspicion_score": suspicion_score,
        "classification": classification,
        "issues": issues,
        "receipt": {
            "origin_url": doc_url,
            "content_sha256": content_sha,
            "simhash_64": simhash,
            "audited_at": audited_at_iso,
            "suspicion_score": suspicion_score,
            "classification": classification,
            "node_pubkey": identity.public_key_hex,
            "node_signature": sig_bytes.hex(),
            "verified_version": active_version,
        },
    }


def _discover_all_docs(root: Path) -> list[Path]:
    found: list[Path] = []
    for sub in ("docs", "blog"):
        sub_dir = root / sub
        if sub_dir.exists():
            found.extend(sorted(sub_dir.rglob("*.md")))
    return found


def _resolve_target_files(root: Path, files: list[str]) -> tuple[list[Path], list[str]]:
    """Resolve user-supplied paths strictly inside {root}/docs or {root}/blog, returning (paths, errors)."""
    resolved: list[Path] = []
    errors: list[str] = []
    seen: set[Path] = set()
    allowed_roots = ((root / "docs").resolve(), (root / "blog").resolve())

    for f in files:
        candidate = Path(f) if Path(f).is_absolute() else (root / f)
        p_abs = candidate.resolve()
        if not p_abs.is_file() or p_abs.suffix != ".md":
            errors.append(f"Target markdown file not found: '{f}'")
            continue
        if not any(p_abs.is_relative_to(ar) for ar in allowed_roots):
            errors.append(f"Target file outside docs/ or blog/ root: '{f}'")
            continue
        if p_abs not in seen:
            seen.add(p_abs)
            resolved.append(p_abs)

    return resolved, errors


def _run_read_only_check(
    root: Path,
    target_files: list[Path],
    all_files: list[Path],
    active_version: str,
    lens: str,
    *,
    check_orphans: bool = True,
) -> int:
    """Verify heuristics and honest cryptographic content/version parity without mutating disk."""
    manifest = load_attestations_manifest(root)
    current_tuple = parse_semver(active_version)
    expected_keys = {str(p.relative_to(root)).replace("\\", "/") for p in all_files}
    errors: list[str] = []

    for file_path in target_files:
        rel_key = str(file_path.relative_to(root)).replace("\\", "/")
        content = file_path.read_text(encoding="utf-8")
        fm, body = parse_markdown_frontmatter(content)

        for issue in _evaluate_doc_heuristics(rel_key, fm, body):
            errors.append(f"{rel_key}: {issue}")

        fm_ver = fm.get("verified_version")
        fm_tuple = parse_semver(fm_ver, require_v=True)
        if not fm_ver or fm_tuple is None:
            errors.append(f"{rel_key}: Missing or malformed 'verified_version' ('{fm_ver}', expected vX.Y.Z).")
        elif current_tuple is not None and fm_tuple > current_tuple:
            errors.append(f"{rel_key}: Future verified_version '{fm_ver}' exceeds current version '{active_version}'.")

        last_ver = fm.get("last_verified")
        if last_ver and not _ISO_DATE_PATTERN.fullmatch(last_ver):
            errors.append(f"{rel_key}: Malformed 'last_verified' date '{last_ver}' (expected YYYY-MM-DD).")

        receipt = manifest.get(rel_key)
        if not receipt:
            errors.append(f"{rel_key}: Missing attestation receipt in assets/attestations.json.")
            continue

        expected_url = f"https://docs.credence.run#{file_path.stem}"
        if receipt.get("origin_url") != expected_url:
            errors.append(f"{rel_key}: origin_url mismatch ('{receipt.get('origin_url')}' != '{expected_url}').")

        body_sha = compute_content_sha256(body)
        if receipt.get("content_sha256") != body_sha:
            errors.append(f"{rel_key}: content_sha256 drift (body edited without re-signing via credence audit-docs).")

        body_simhash = compute_simhash(body)
        if receipt.get("simhash_64") != body_simhash:
            errors.append(f"{rel_key}: simhash_64 drift (re-sign via credence audit-docs --verify-changed).")

        if fm_ver and receipt.get("verified_version") != fm_ver:
            errors.append(
                f"{rel_key}: Frontmatter verified_version '{fm_ver}' != receipt '{receipt.get('verified_version')}'."
            )

        if not verify_receipt_signature(receipt):
            errors.append(f"{rel_key}: Invalid Ed25519 signature or receipt schema in assets/attestations.json.")

    if check_orphans:
        orphans = sorted(set(manifest.keys()) - expected_keys)
        for orphan in orphans:
            errors.append(f"{orphan}: Orphaned receipt in assets/attestations.json (file no longer exists).")

    if lens == "forensic":
        console.print(json.dumps({"ok": not errors, "checked": len(target_files), "errors": errors}, indent=2))
    elif errors:
        console.print(f"[bold red]✗ Docs parity check failed with {len(errors)} error(s):[/bold red]")
        for err in errors:
            console.print(f"  • {err}")
    else:
        console.print(
            f"[bold green]✓ Verified {len(target_files)} docs/essays (content SHA-256, Ed25519, and semver parity clean).[/bold green]"
        )

    return 1 if errors else 0


def _collect_changed_targets(
    root: Path,
    all_files: list[Path],
    existing_manifest: dict[str, dict[str, Any]],
    changed_files: list[str] | None,
    base_ref: str,
) -> list[Path]:
    """Identify markdown files modified on branch, missing receipts, or drifted in SHA-256/version."""
    changed_set: set[str] = set()
    if changed_files is not None:
        for cf in changed_files:
            norm = cf.replace("\\", "/").lstrip("./")
            if norm.startswith(("docs/", "blog/")) and norm.endswith(".md"):
                changed_set.add(norm)
    else:
        from credence.cli.commands.docs_impact import resolve_changed_files

        for cf in resolve_changed_files(root, base=base_ref):
            norm = cf.replace("\\", "/").lstrip("./")
            if norm.startswith(("docs/", "blog/")) and norm.endswith(".md"):
                changed_set.add(norm)

    targets: list[Path] = []
    for file_path in all_files:
        rel_key = str(file_path.relative_to(root)).replace("\\", "/")
        receipt = existing_manifest.get(rel_key)
        if rel_key in changed_set or receipt is None:
            targets.append(file_path)
            continue
        content = file_path.read_text(encoding="utf-8")
        fm, body = parse_markdown_frontmatter(content)
        body_sha = compute_content_sha256(body)
        if receipt.get("content_sha256") != body_sha or receipt.get("verified_version") != fm.get("verified_version"):
            targets.append(file_path)

    return targets


def cli_audit_docs(
    docs_root: Optional[str] = None,
    files: Optional[List[str]] = None,
    check_only: bool = False,
    update: bool = False,
    verify: bool = False,
    verify_changed: bool = False,
    verify_all: bool = False,
    confirm_full_read: bool = False,
    impact: bool = False,
    staleness: bool = False,
    base_ref: str = "main",
    lens: str = "surface",
    changed_files: Optional[List[str]] = None,
    current_version: Optional[str] = None,
    today: Optional[str] = None,
    identity: Any = None,
) -> int:
    """Scan documentation files, evaluate integrity, and mint merge-safe Ed25519 attestations."""
    if update:
        console.print(
            "[bold red]✗ Error: '--update' is deprecated because it blindly stamps all docs.[/bold red]\n"
            "  Use one of the explicit honest verification modes instead:\n"
            "    • credence audit-docs --verify --files <doc1> [doc2 ...]   (stamp reviewed docs)\n"
            "    • credence audit-docs --verify-changed [--base main]       (stamp & re-sign branch-changed docs)\n"
            "    • credence audit-docs --verify-all --confirm-full-read     (after a genuine Full-Read sweep)"
        )
        return 2

    root = Path(docs_root).resolve() if docs_root else (Path(__file__).resolve().parents[4] / "credence-docs").resolve()
    if not root.exists():
        root = Path("docs").resolve()

    active_version = current_version or CURRENT_VERSION
    today_str = today or datetime.date.today().isoformat()
    all_files = _discover_all_docs(root)

    if impact:
        from credence.cli.commands.docs_impact import render_impact_report

        return render_impact_report(
            docs_root=root,
            base_ref=base_ref,
            lens=lens,
            changed_doc_files=changed_files,
        )

    if staleness:
        from credence.cli.commands.docs_impact import render_staleness_report

        return render_staleness_report(
            docs_root=root,
            current_version=active_version,
            lens=lens,
        )

    if check_only:
        if files:
            scoped, path_errors = _resolve_target_files(root, files)
            if path_errors:
                for pe in path_errors:
                    console.print(f"[bold red]✗ {pe}[/bold red]")
                return 1
            return _run_read_only_check(root, scoped, all_files, active_version, lens, check_orphans=False)
        return _run_read_only_check(root, all_files, all_files, active_version, lens, check_orphans=True)

    if verify_all and not confirm_full_read:
        console.print(
            "[bold red]✗ Refusing blanket --verify-all without --confirm-full-read.[/bold red]\n"
            "  Complete a genuine Full-Read sweep across docs/ and blog/ first, then pass --confirm-full-read."
        )
        return 1

    if verify and not files:
        console.print("[bold red]✗ Error: --verify requires --files <path1> [path2 ...].[/bold red]")
        return 1

    # Read-only default if no write flag (--verify / --verify-changed / --verify-all) was passed
    if not (verify or verify_changed or verify_all):
        if files:
            scoped, path_errors = _resolve_target_files(root, files)
            if path_errors:
                for pe in path_errors:
                    console.print(f"[bold red]✗ {pe}[/bold red]")
                return 1
            return _run_read_only_check(root, scoped, all_files, active_version, lens, check_orphans=False)
        return _run_read_only_check(root, all_files, all_files, active_version, lens, check_orphans=True)

    existing_manifest = load_attestations_manifest(root)
    existing_keys = {str(p.relative_to(root)).replace("\\", "/") for p in all_files}
    pruned_orphans = sorted(set(existing_manifest.keys()) - existing_keys)
    merged_manifest = {k: v for k, v in existing_manifest.items() if k in existing_keys}

    if verify_all:
        target_files = all_files
    elif verify_changed:
        target_files = _collect_changed_targets(root, all_files, existing_manifest, changed_files, base_ref)
    else:
        assert files is not None
        target_files, path_errors = _resolve_target_files(root, files)
        if path_errors:
            for pe in path_errors:
                console.print(f"[bold red]✗ {pe}[/bold red]")
            return 1

    if not target_files and not pruned_orphans:
        console.print("[green]✓ No changed or unattested docs found; assets/attestations.json is up to date.[/green]")
        return 0

    signer = identity if identity is not None else load_or_create_node_identity()
    results: list[dict[str, Any]] = []
    has_issues = False

    for file_path in target_files:
        rel_key = str(file_path.relative_to(root)).replace("\\", "/")
        prior_receipt = existing_manifest.get(rel_key)
        res = audit_single_doc(
            file_path,
            signer,
            update_frontmatter=True,
            current_version=active_version,
            prior_receipt=prior_receipt,
            today=today_str,
            rel_key=rel_key,
        )
        results.append(res)
        if res["issues"]:
            has_issues = True
        merged_manifest[rel_key] = res["receipt"]

    manifest_path = save_attestations_manifest(root, merged_manifest)

    if lens == "surface":
        table = Table(title=f"Credence Self-Auditing Dogfood Engine ({active_version})")
        table.add_column("Document", style="cyan")
        table.add_column("Verdict", style="bold")
        table.add_column("Score", justify="right")
        table.add_column("Status", style="green")

        for r in results:
            verdict_color = "green" if r["suspicion_score"] == 0.0 else "yellow"
            status_label = "Signed (body edited)" if r["body_changed"] else "Signed Ed25519"
            table.add_row(
                r["title"][:40],
                f"[{verdict_color}]{r['classification']}[/{verdict_color}]",
                f"{100.0 - r['suspicion_score']:.1f}",
                status_label,
            )
        console.print(table)
        console.print(
            f"\n[bold green]✓ Scored & signed {len(results)} doc(s) "
            f"(preserved {len(merged_manifest) - len(results)} untouched, pruned {len(pruned_orphans)} orphan(s)). "
            f"Saved to {manifest_path}.[/bold green]"
        )
    elif lens == "focus":
        for r in results:
            issues_str = "; ".join(r["issues"]) if r["issues"] else "Clean"
            console.print(
                f"[bold cyan]{r['title']}[/bold cyan] | Score: [green]{100.0 - r['suspicion_score']:.1f}[/green] | Issues: {issues_str}"
            )
    else:
        console.print(json.dumps({"results": results, "pruned_orphans": pruned_orphans}, indent=2))

    return 1 if has_issues else 0
