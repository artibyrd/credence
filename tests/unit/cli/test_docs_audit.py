"""Hermetic unit tests for credence audit-docs command (Slice 1: differential verification & parity)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from credence import __version__
from credence.cli.commands.docs_audit import (
    CURRENT_VERSION,
    audit_single_doc,
    cli_audit_docs,
    parse_markdown_frontmatter,
    update_markdown_frontmatter,
)
from credence.identity import load_or_create_node_identity

pytestmark = pytest.mark.unit


def _make_prose(n_words: int = 180, prefix: str = "Credence epistemic verification prose") -> str:
    words = [f"word{i}" for i in range(n_words)]
    return f"# Sample Heading\n\n{prefix} " + " ".join(words) + ".\n"


def _write_doc(
    root: Path,
    rel_path: str,
    *,
    title: str = "Sample Doc",
    description: str = "Sample description",
    verified_version: str = "v2.30.0",
    last_verified: str = "2026-12-01",
    extra_fm: dict[str, str] | None = None,
    body_words: int = 180,
    body_prefix: str = "Credence epistemic verification prose",
) -> Path:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    fm_lines = [
        "---",
        f"title: {title}",
        f"description: {description}",
        "since_version: v1.0.0",
        f"verified_version: {verified_version}",
        f"last_verified: {last_verified}",
    ]
    if extra_fm:
        for k, v in extra_fm.items():
            fm_lines.append(f"{k}: {v}")
    fm_lines.append("---")
    content = "\n".join(fm_lines) + "\n\n" + _make_prose(body_words, body_prefix)
    path.write_text(content, encoding="utf-8")
    return path


def _seed_workspace(tmp_path: Path, version: str = "v2.30.0", today: str = "2026-12-01"):
    docs_root = tmp_path / "credence-docs"
    identity = load_or_create_node_identity(tmp_path / "node.key")
    _write_doc(
        docs_root,
        "docs/alpha.md",
        title="Alpha Spec",
        verified_version=version,
        last_verified=today,
        body_words=170,
    )
    _write_doc(
        docs_root,
        "docs/beta.md",
        title="Beta Spec",
        verified_version=version,
        last_verified=today,
        body_words=170,
    )
    _write_doc(
        docs_root,
        "blog/living-essay.md",
        title="Living Essay",
        verified_version=version,
        last_verified=today,
        extra_fm={"date": "'2026-08-22'"},
        body_words=220,
    )
    code = cli_audit_docs(
        docs_root=str(docs_root),
        verify_all=True,
        confirm_full_read=True,
        current_version=version,
        today=today,
        identity=identity,
    )
    assert code == 0
    return docs_root, identity


def test_parse_frontmatter():
    md = """---
title: Sample Page
description: A sample description
verified_version: v2.0.0
---

# Headline
Prose body.
"""
    fm, body = parse_markdown_frontmatter(md)
    assert fm["title"] == "Sample Page"
    assert fm["description"] == "A sample description"
    assert "Headline" in body


def test_update_frontmatter():
    md = """---
title: Sample Page
---
Body text."""
    updated = update_markdown_frontmatter(md, {"verified_version": "v2.14.0"})
    assert "verified_version: v2.14.0" in updated
    assert "last_verified:" in updated


def test_docs_audit_dynamic_version():
    assert CURRENT_VERSION == f"v{__version__}"


def test_audit_single_doc_receipt_generation(tmp_path):
    test_md = tmp_path / "test_page.md"
    test_md.write_text(
        """---
title: Test Page Title
description: Test Page Description
---

# Test Page

"""
        + _make_prose(180),
        encoding="utf-8",
    )

    identity = load_or_create_node_identity(tmp_path / "node.key")
    result = audit_single_doc(test_md, identity, update_frontmatter=True)

    assert result["title"] == "Test Page Title"
    assert result["suspicion_score"] == 0.0
    assert result["classification"] == "PRISTINE"
    assert "receipt" in result
    assert result["receipt"]["verified_version"] == f"v{__version__}"
    assert result["receipt"]["node_pubkey"] == identity.public_key_hex
    assert len(result["receipt"]["node_signature"]) == 128


def test_verify_single_file_merges_manifest_and_preserves_untouched_docs(tmp_path):
    docs_root, identity = _seed_workspace(tmp_path, version="v2.30.0", today="2026-12-01")
    beta_before = (docs_root / "docs/beta.md").read_text(encoding="utf-8")
    blog_before = (docs_root / "blog/living-essay.md").read_text(encoding="utf-8")
    manifest_before = json.loads((docs_root / "assets/attestations.json").read_text(encoding="utf-8"))

    # Verify ONLY docs/alpha.md (body unchanged) at v2.34.0
    code = cli_audit_docs(
        docs_root=str(docs_root),
        verify=True,
        files=["docs/alpha.md"],
        current_version="v2.34.0",
        today="2026-12-20",
        identity=identity,
    )
    assert code == 0

    # Untouched docs/beta.md and blog/living-essay.md MUST be byte-for-byte unchanged
    assert (docs_root / "docs/beta.md").read_text(encoding="utf-8") == beta_before
    assert (docs_root / "blog/living-essay.md").read_text(encoding="utf-8") == blog_before

    manifest_after = json.loads((docs_root / "assets/attestations.json").read_text(encoding="utf-8"))
    assert set(manifest_after.keys()) == {"docs/alpha.md", "docs/beta.md", "blog/living-essay.md"}
    assert manifest_after["docs/beta.md"] == manifest_before["docs/beta.md"]
    assert manifest_after["blog/living-essay.md"] == manifest_before["blog/living-essay.md"]
    assert manifest_after["docs/alpha.md"]["verified_version"] == "v2.34.0"

    # Body did NOT change, so last_edited must NOT be fabricated on docs/alpha.md
    alpha_fm, _ = parse_markdown_frontmatter((docs_root / "docs/alpha.md").read_text(encoding="utf-8"))
    assert alpha_fm["verified_version"] == "v2.34.0"
    assert alpha_fm["last_verified"] == "2026-12-20"
    assert "last_edited" not in alpha_fm


def test_last_edited_set_only_when_body_hash_actually_changes(tmp_path):
    docs_root, identity = _seed_workspace(tmp_path, version="v2.30.0", today="2026-12-01")

    # Edit blog/living-essay.md body substantively
    essay_path = docs_root / "blog/living-essay.md"
    essay_path.write_text(
        essay_path.read_text(encoding="utf-8") + "\nUpdated empirical measurement paragraph.\n",
        encoding="utf-8",
    )

    code = cli_audit_docs(
        docs_root=str(docs_root),
        verify_changed=True,
        changed_files=["blog/living-essay.md"],
        current_version="v2.34.0",
        today="2026-12-20",
        identity=identity,
    )
    assert code == 0

    essay_fm, _ = parse_markdown_frontmatter(essay_path.read_text(encoding="utf-8"))
    assert essay_fm["date"] == "2026-08-22"
    assert essay_fm["last_edited"] == "2026-12-20"
    assert essay_fm["verified_version"] == "v2.34.0"
    assert essay_fm["last_verified"] == "2026-12-20"

    # Subsequent review with NO body change must NOT overwrite last_edited
    code2 = cli_audit_docs(
        docs_root=str(docs_root),
        verify=True,
        files=["blog/living-essay.md"],
        current_version="v2.35.0",
        today="2026-12-28",
        identity=identity,
    )
    assert code2 == 0
    essay_fm2, _ = parse_markdown_frontmatter(essay_path.read_text(encoding="utf-8"))
    assert essay_fm2["date"] == "2026-08-22"
    assert essay_fm2["last_edited"] == "2026-12-20"
    assert essay_fm2["verified_version"] == "v2.35.0"
    assert essay_fm2["last_verified"] == "2026-12-28"


def test_deleted_doc_prunes_orphan_receipt_from_manifest(tmp_path):
    docs_root, identity = _seed_workspace(tmp_path, version="v2.30.0", today="2026-12-01")
    (docs_root / "docs/beta.md").unlink()

    code = cli_audit_docs(
        docs_root=str(docs_root),
        verify_changed=True,
        changed_files=[],
        current_version="v2.34.0",
        today="2026-12-20",
        identity=identity,
    )
    assert code == 0
    manifest = json.loads((docs_root / "assets/attestations.json").read_text(encoding="utf-8"))
    assert "docs/beta.md" not in manifest
    assert set(manifest.keys()) == {"docs/alpha.md", "blog/living-essay.md"}


def test_check_mode_is_read_only_and_enforces_honest_parity(tmp_path):
    docs_root, identity = _seed_workspace(tmp_path, version="v2.30.0", today="2026-12-01")
    manifest_path = docs_root / "assets/attestations.json"
    manifest_bytes_before = manifest_path.read_bytes()

    # 1. Untouched docs at older v2.30.0 MUST PASS --check under v2.34.0 (not a blind-bump blocker)
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            check_only=True,
            current_version="v2.34.0",
            identity=identity,
        )
        == 0
    )
    assert manifest_path.read_bytes() == manifest_bytes_before

    # 2. Editing a doc body without re-signing MUST FAIL --check (content_sha256 mismatch)
    alpha_path = docs_root / "docs/alpha.md"
    alpha_orig = alpha_path.read_text(encoding="utf-8")
    alpha_path.write_text(alpha_orig + "\nUnattested body drift.\n", encoding="utf-8")
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            check_only=True,
            current_version="v2.34.0",
            identity=identity,
        )
        == 1
    )
    assert manifest_path.read_bytes() == manifest_bytes_before
    alpha_path.write_text(alpha_orig, encoding="utf-8")

    # 3. Frontmatter verified_version != receipt verified_version MUST FAIL --check
    alpha_path.write_text(
        alpha_orig.replace("verified_version: v2.30.0", "verified_version: v2.34.0"), encoding="utf-8"
    )
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            check_only=True,
            current_version="v2.34.0",
            identity=identity,
        )
        == 1
    )
    alpha_path.write_text(alpha_orig, encoding="utf-8")

    # 4. Future verified_version (> current_version) MUST FAIL --check
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            check_only=True,
            current_version="v2.29.0",
            identity=identity,
        )
        == 1
    )

    # 5. Invalid reader_level frontmatter MUST FAIL --check
    alpha_path.write_text(
        alpha_orig.replace("last_verified: 2026-12-01", "last_verified: 2026-12-01\nreader_level: wizard-king"),
        encoding="utf-8",
    )
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            check_only=True,
            current_version="v2.34.0",
            identity=identity,
        )
        == 1
    )
    alpha_path.write_text(alpha_orig, encoding="utf-8")

    # 6. Anti-stub floor: concise 170-word doc passes, true <150-word stub fails
    _write_doc(
        docs_root,
        "docs/stub.md",
        title="Tiny Stub",
        verified_version="v2.34.0",
        last_verified="2026-12-20",
        body_words=40,
    )
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            check_only=True,
            current_version="v2.34.0",
            identity=identity,
        )
        == 1
    )


def test_verify_all_requires_confirm_full_read_and_legacy_update_fails_loudly(tmp_path):
    docs_root, identity = _seed_workspace(tmp_path, version="v2.30.0", today="2026-12-01")

    # Bare --verify-all without --confirm-full-read MUST refuse (exit 1)
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            verify_all=True,
            confirm_full_read=False,
            current_version="v2.34.0",
            today="2026-12-20",
            identity=identity,
        )
        == 1
    )

    # Bare legacy --update MUST fail loudly (exit 2)
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            update=True,
            current_version="v2.34.0",
            today="2026-12-20",
            identity=identity,
        )
        == 2
    )

    # With --confirm-full-read, --verify-all updates both docs/ and blog/
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            verify_all=True,
            confirm_full_read=True,
            current_version="v2.34.0",
            today="2026-12-20",
            identity=identity,
        )
        == 0
    )
    manifest = json.loads((docs_root / "assets/attestations.json").read_text(encoding="utf-8"))
    for key in ("docs/alpha.md", "docs/beta.md", "blog/living-essay.md"):
        assert manifest[key]["verified_version"] == "v2.34.0"


def test_bare_files_is_read_only_and_invalid_or_out_of_root_paths_fail(tmp_path):
    docs_root, identity = _seed_workspace(tmp_path, version="v2.30.0", today="2026-12-01")
    manifest_path = docs_root / "assets/attestations.json"
    manifest_before = manifest_path.read_bytes()

    # Bare --files (without --verify) MUST NOT mutate assets/attestations.json
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            files=["docs/alpha.md"],
            current_version="v2.34.0",
            today="2026-12-20",
            identity=identity,
        )
        == 0
    )
    assert manifest_path.read_bytes() == manifest_before

    # Typo / nonexistent path MUST fail loudly (exit 1), never silently exit 0
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            verify=True,
            files=["docs/does-not-exist.md"],
            current_version="v2.34.0",
            today="2026-12-20",
            identity=identity,
        )
        == 1
    )

    # Out-of-root path MUST be rejected (exit 1) and never mutated
    outside = tmp_path / "outside.md"
    outside.write_text("---\ntitle: Outside\ndescription: Outside\n---\n\n" + _make_prose(180), encoding="utf-8")
    outside_before = outside.read_text(encoding="utf-8")
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            verify=True,
            files=[str(outside)],
            current_version="v2.34.0",
            today="2026-12-20",
            identity=identity,
        )
        == 1
    )
    assert outside.read_text(encoding="utf-8") == outside_before
    assert manifest_path.read_bytes() == manifest_before


def test_frontmatter_handles_inline_comments_and_embedded_dashes_and_strict_receipt_keys(tmp_path):
    from credence.cli.commands.docs_audit import verify_receipt_signature

    md = (
        "---\n"
        'title: "Alpha --- Beta"\n'
        "description: Handles dashes safely\n"
        "reader_level: junior-engineer # inline comment\n"
        "verified_version: v2.34.0\n"
        "---\n\n"
        "# Body\n\n"
        "Safe body text.\n"
    )
    fm, body = parse_markdown_frontmatter(md)
    assert fm["title"] == "Alpha --- Beta"
    assert fm["reader_level"] == "junior-engineer"
    assert "Safe body text." in body

    updated = update_markdown_frontmatter(md, {"verified_version": "v2.35.0", "last_verified": "2026-12-21"})
    fm2, body2 = parse_markdown_frontmatter(updated)
    assert fm2["title"] == "Alpha --- Beta"
    assert fm2["verified_version"] == "v2.35.0"
    assert "Safe body text." in body2

    # Strict receipt verification rejects unknown extra keys and whitespace in hex
    docs_root, identity = _seed_workspace(tmp_path, version="v2.34.0", today="2026-12-20")
    manifest = json.loads((docs_root / "assets/attestations.json").read_text(encoding="utf-8"))
    valid_receipt = dict(manifest["docs/alpha.md"])
    assert verify_receipt_signature(valid_receipt) is True

    extra_key_receipt = {**valid_receipt, "extra_untrusted_field": "x"}
    assert verify_receipt_signature(extra_key_receipt) is False

    spaced_hex_receipt = {
        **valid_receipt,
        "node_pubkey": valid_receipt["node_pubkey"][:32] + " " + valid_receipt["node_pubkey"][32:],
    }
    assert verify_receipt_signature(spaced_hex_receipt) is False
