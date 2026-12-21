"""Hermetic unit tests for docs_impact.py (Slices 2-3: impact routing, 4-tier reader_level, advisories)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from credence.cli.commands.docs_audit import cli_audit_docs
from credence.cli.commands.docs_impact import (
    analyze_docs_impact,
    build_staleness_report,
    compute_read_time_minutes,
    evaluate_eyeball_advisories,
    resolve_changed_files,
    resolve_reader_level,
)
from credence.identity import load_or_create_node_identity

pytestmark = pytest.mark.unit


def _make_doc(root: Path, rel_path: str, body: str, fm_extra: dict[str, str] | None = None) -> Path:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    fm = [
        "---",
        f"title: {path.stem}",
        "description: Test description",
        "since_version: v1.0.0",
        "verified_version: v2.30.0",
        "last_verified: 2026-12-01",
    ]
    if fm_extra:
        for k, v in fm_extra.items():
            fm.append(f"{k}: {v}")
    fm.append("---")
    path.write_text("\n".join(fm) + "\n\n" + body, encoding="utf-8")
    return path


def test_resolve_reader_level_4_tier_defaults_and_frontmatter_override():
    # domain-expert defaults
    assert resolve_reader_level("docs/mathematics/robust-consensus-proofs.md") == "domain-expert"
    assert resolve_reader_level("docs/mesh-engineering/watts-strogatz-dynamics.md") == "domain-expert"
    assert resolve_reader_level("docs/security/adversarial-attack-surface.md") == "domain-expert"
    assert resolve_reader_level("docs/protocols/scoring.md") == "domain-expert"

    # senior-engineer defaults
    assert resolve_reader_level("docs/architecture.md") == "senior-engineer"
    assert resolve_reader_level("docs/protocols/fastmcp.md") == "senior-engineer"
    assert resolve_reader_level("docs/operations/cost-governance-and-dashboard.md") == "senior-engineer"

    # junior-engineer defaults
    assert resolve_reader_level("docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md") == "junior-engineer"
    assert resolve_reader_level("docs/tutorials/01-clickbait-teardown.md") == "junior-engineer"
    assert resolve_reader_level("docs/cookbooks/local-dev-to-cloud-run-workflow.md") == "junior-engineer"
    assert resolve_reader_level("docs/quickstart-worker.md") == "junior-engineer"

    # vibe-coder defaults
    assert resolve_reader_level("docs/intro.md") == "vibe-coder"
    assert resolve_reader_level("docs/quickstart-mcp.md") == "vibe-coder"
    assert resolve_reader_level("blog/the-mock-data-trap.md") == "vibe-coder"

    # exempt structured logs
    assert resolve_reader_level("docs/changelog.md") == "exempt"
    assert resolve_reader_level("docs/roadmap.md") == "exempt"

    # explicit frontmatter override wins
    assert (
        resolve_reader_level("blog/the-pareto-frontier-of-truth.md", {"reader_level": "domain-expert"})
        == "domain-expert"
    )
    assert resolve_reader_level("docs/protocols/fastmcp.md", {"reader_level": "junior-engineer"}) == "junior-engineer"


def test_analyze_docs_impact_routing_map_reverse_scan_and_edited_separation(tmp_path):
    docs_root = tmp_path / "credence-docs"
    _make_doc(
        docs_root,
        "docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md",
        "# Walkthrough\n\nRun `credence audit-docs --verify-changed` to sign docs.\n",
    )
    _make_doc(
        docs_root,
        "blog/custom-symbol-story.md",
        "# Story\n\nInside `credence/pipeline/entropy_flux_guard.py`, we guard entropy.\n",
    )
    _make_doc(
        docs_root,
        "docs/operations/unrelated.md",
        "# Unrelated\n\nCompletely separate runbook.\n",
    )

    report = analyze_docs_impact(
        changed_code_files=[
            "credence/cli/commands/docs_audit.py",
            "credence/pipeline/entropy_flux_guard.py",
        ],
        changed_doc_files=["docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md"],
        docs_root=docs_root,
    )

    related_paths = {m.rel_path: m for m in report.related_docs}
    assert "docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md" in related_paths
    assert (
        related_paths["docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md"].reader_level
        == "junior-engineer"
    )
    assert "blog/custom-symbol-story.md" in related_paths
    assert related_paths["blog/custom-symbol-story.md"].reader_level == "vibe-coder"
    assert "docs/operations/unrelated.md" not in related_paths

    edited_paths = {e.rel_path: e for e in report.already_edited_docs}
    assert "docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md" in edited_paths
    assert (
        edited_paths["docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md"].reader_level
        == "junior-engineer"
    )


def test_resolve_changed_files_in_temp_git_repo(tmp_path):
    git_bin = shutil.which("git")
    assert git_bin is not None
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([git_bin, "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run([git_bin, "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run([git_bin, "config", "user.name", "Test User"], cwd=repo, check=True, capture_output=True)

    (repo / "docs").mkdir()
    (repo / "docs/a.md").write_text("v1\n", encoding="utf-8")
    (repo / "docs/b.md").write_text("v1\n", encoding="utf-8")
    subprocess.run([git_bin, "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run([git_bin, "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    subprocess.run([git_bin, "checkout", "-b", "feat/test"], cwd=repo, check=True, capture_output=True)
    (repo / "docs/a.md").write_text("v2 committed\n", encoding="utf-8")
    subprocess.run([git_bin, "add", "docs/a.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run([git_bin, "commit", "-m", "edit a"], cwd=repo, check=True, capture_output=True)
    (repo / "docs/b.md").write_text("v2 uncommitted\n", encoding="utf-8")
    (repo / "docs/new.md").write_text("brand new untracked\n", encoding="utf-8")

    changed = resolve_changed_files(repo, base="main")
    assert set(changed) == {"docs/a.md", "docs/b.md", "docs/new.md"}


def test_evaluate_eyeball_advisories_and_staleness_report_non_blocking(tmp_path):
    docs_root = tmp_path / "credence-docs"
    identity = load_or_create_node_identity(tmp_path / "node.key")

    bloated_body = (
        "# Noisy Doc\n\n"
        "We scored `5/6` articles at `93.7`, `$0.00`, `40 GB`, `8B`, and `v2.32.0` across `100.0` runs.\n\n"
        "> [!IMPORTANT]\n"
        "> " + " ".join(f"calloutword{i}" for i in range(90)) + "\n\n"
        "| C1 | C2 | C3 | C4 | C5 |\n"
        "| :--- | :--- | :--- | :--- | :--- |\n"
        "| a | b | c | d | " + ("x" * 160) + " |\n\n"
        "```bash\n$ credence migrate --check\n```\n\n"
        "Default active model is `gemini-3.7-flash`.\n\n"
        "## Diagnostic Verification & Invariant Enforcement\n\n"
        "By structuring verification across these four invariant gates, we pad word counts.\n"
        + " ".join(f"pad{i}" for i in range(120))
        + "\n"
    )
    _make_doc(docs_root, "docs/protocols/noisy.md", bloated_body)

    advisories = evaluate_eyeball_advisories("docs/protocols/noisy.md", bloated_body)
    joined = "\n".join(advisories)
    assert "zombie-boilerplate" in joined
    assert "wide-table" in joined
    assert "long-table-cell" in joined
    assert "bloated-callout" in joined
    assert "backtick-heavy" in joined
    assert "legacy-cli" in joined
    assert "retired-active-model" in joined

    # Sign initial doc at v2.30.0 and verify --staleness stays non-blocking (exit code 0) under v2.34.0
    assert (
        cli_audit_docs(
            docs_root=str(docs_root),
            verify_all=True,
            confirm_full_read=True,
            current_version="v2.30.0",
            today="2026-12-01",
            identity=identity,
        )
        == 0
    )

    report = build_staleness_report(docs_root, current_version="v2.34.0")
    assert len(report["entries"]) == 1
    entry = report["entries"][0]
    assert entry["rel_path"] == "docs/protocols/noisy.md"
    assert entry["reader_level"] == "senior-engineer"
    assert entry["minor_lag"] == 4
    assert len(entry["warnings"]) >= 5

    # CLI --staleness must ALWAYS exit 0 (advisory, never a rubber-stamp CI blocker)
    code = cli_audit_docs(
        docs_root=str(docs_root),
        staleness=True,
        current_version="v2.34.0",
        lens="forensic",
    )
    assert code == 0
    manifest = json.loads((docs_root / "assets/attestations.json").read_text(encoding="utf-8"))
    assert manifest["docs/protocols/noisy.md"]["verified_version"] == "v2.30.0"


def test_forensic_lens_emits_unwrapped_parseable_json(tmp_path, capsys):
    docs_root = tmp_path / "credence-docs"
    long_rel = "docs/protocols/very-long-subsystem-name-for-json-wrapping-regression-guard-test.md"
    _make_doc(
        docs_root,
        long_rel,
        "# Long Path Doc\n\n"
        + ("word " * 160)
        + "\n\n| A | B | C | D | E |\n|---|---|---|---|---|\n| 1 | 2 | 3 | 4 | "
        + ("x" * 160)
        + " |\n",
    )

    assert cli_audit_docs(docs_root=str(docs_root), staleness=True, current_version="v2.34.2", lens="forensic") == 0
    staleness_out = capsys.readouterr().out
    parsed_staleness = json.loads(staleness_out)
    assert parsed_staleness["total_files"] == 1
    assert parsed_staleness["entries"][0]["rel_path"] == long_rel

    assert cli_audit_docs(docs_root=str(docs_root), impact=True, base_ref="main", lens="forensic") == 0
    impact_out = capsys.readouterr().out
    parsed_impact = json.loads(impact_out)
    assert "related_docs" in parsed_impact
    assert "already_edited_docs" in parsed_impact


def test_compute_read_time_minutes_accounts_for_persona_and_density():
    light_prose = " ".join(f"story{i}" for i in range(600))
    dense_technical = (
        " ".join(f"proof{i}" for i in range(380))
        + "\n\n$$S = 100(1 - e^{-x/12})$$\n\n$$H = H_n (1 - C)$$\n\n"
        + "```python\n"
        + "\n".join(f"result_{i} = compute_metric(alpha_{i}, beta_{i})" for i in range(45))
        + "\n```\n\n| A | B |\n| :--- | :--- |\n| 1 | 2 |\n| 3 | 4 |\n"
    )
    vibe_minutes = compute_read_time_minutes(light_prose, "vibe-coder")
    expert_minutes = compute_read_time_minutes(dense_technical, "domain-expert")
    assert vibe_minutes >= 2
    assert expert_minutes > vibe_minutes
    assert compute_read_time_minutes(light_prose, "exempt") == 0


def test_upgraded_backtick_heavy_and_inline_formula_clutter_advisories():
    # Bullet list with >=5 code spans triggers backtick-heavy
    noisy_bullets = "# Guide\n\n- Configure `foo`, `bar`, `baz`, `qux`, and `quux` before startup.\n"
    assert any(
        w.startswith("backtick-heavy:") for w in evaluate_eyeball_advisories("docs/quickstart.md", noisy_bullets)
    )

    # Non-formal doc with >=8 inline formulas + LaTeX-wrapped plain units triggers inline-formula-clutter
    cluttered_guide = (
        "# Guide\n\n"
        "Check $Q_i$, $E_i$, $G=1.00$, $H_p$, $C_i$, $U_i$, $T_i$, $K_i$, and memory $<150\\text{MB}$ at $\\ge 30\\%$.\n"
    )
    guide_adv = evaluate_eyeball_advisories("docs/quickstart-worker.md", cluttered_guide)
    assert any(w.startswith("inline-formula-clutter:") for w in guide_adv)

    # Formal math doc is exempt from raw formula count, but still flags LaTeX-wrapped plain units
    formal_with_units = "# Proof\n\nLet $Q_i$, $E_i$, $G$, $H$, $C$, $U$, $T$, $K$, $N$ hold under $<150\\text{MB}$.\n"
    formal_adv = evaluate_eyeball_advisories("docs/mathematics/robust-consensus-proofs.md", formal_with_units)
    assert any("LaTeX-wrapped plain units" in w for w in formal_adv)

    # Clean formal math doc with >=8 symbols and NO LaTeX-wrapped plain units produces 0 formula clutter warnings
    formal_clean = "# Proof\n\nLet $Q_i$, $E_i$, $G$, $H$, $C$, $U$, $T$, $K$, and $N$ be real numbers under 150 MB.\n"
    assert not any(
        w.startswith("inline-formula-clutter:")
        for w in evaluate_eyeball_advisories("docs/mathematics/robust-consensus-proofs.md", formal_clean)
    )
