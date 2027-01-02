"""Governance unit tests for Tier 2 PR naming & version-bump parity enforcement."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
VALIDATE_PR_PATH = REPO_ROOT / "scripts" / "validate_pr.py"
MANAGE_PR_PATH = REPO_ROOT.parent / "credence-agent" / "scripts" / "manage_pr.py"


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_validate_pr_accepts_bumped_feat_and_fix_branches() -> None:
    mod = _load_module("validate_pr", VALIDATE_PR_PATH)

    assert (
        mod.validate_pr(
            branch="feat/gemini-4-support",
            title="[v2.24.0] feat(forensics): add Gemini 4 support",
            branch_version="2.24.0",
            main_version="2.23.0",
        )
        == []
    )
    assert (
        mod.validate_pr(
            branch="fix/v2231-learn-gates",
            title="[v2.23.1] fix(governance): enforce version-bump parity",
            branch_version="2.23.1",
            main_version="2.23.0",
        )
        == []
    )
    assert (
        mod.validate_pr(
            branch="docs/guide-polish",
            title="docs(governance): polish guide 08 prose",
            branch_version="2.23.1",
            main_version="2.23.0",
        )
        == []
    )


@pytest.mark.parametrize(
    ("branch", "title"),
    [
        ("feat/unbumped-feature", "feat(ops): forgot to bump version"),
        ("fix/unbumped-bugfix", "fix(forensics): forgot to bump patch version"),
        ("docs/unbumped-docs", "docs(governance): forgot to bump version"),
        ("ci/unbumped-workflow", "ci(ops): forgot to bump version"),
        ("hotfix/unbumped-hotfix", "fix(ops): urgent hotfix without bump"),
        ("release/v2.23.0", "[v2.23.0] feat(ops): release v2.23.0"),
    ],
)
def test_validate_pr_hard_fails_when_branch_version_equals_main_on_all_branch_types(branch: str, title: str) -> None:
    mod = _load_module("validate_pr", VALIDATE_PR_PATH)

    errors = mod.validate_pr(
        branch=branch,
        title=title,
        branch_version="2.23.0",
        main_version="2.23.0",
    )
    assert any("not bumped above main release version" in err for err in errors)


def test_validate_pr_hard_fails_on_pr_title_manifest_mismatch() -> None:
    mod = _load_module("validate_pr", VALIDATE_PR_PATH)

    errors = mod.validate_pr(
        branch="feat/agy-v234",
        title="[v2.23.0] feat(governance): adopt overlays",
        branch_version="2.22.1",
        main_version="2.22.1",
    )
    assert any("PR title declares v2.23.0, but branch pyproject.toml is at v2.22.1" in err for err in errors)
    assert any("not bumped above main release version" in err for err in errors)


def test_validate_pr_rejects_invalid_branch_and_title_formats() -> None:
    mod = _load_module("validate_pr", VALIDATE_PR_PATH)

    errors = mod.validate_pr(
        branch="random-branch",
        title="wip: bad commit style",
        branch_version="2.23.1",
        main_version="2.23.0",
    )
    assert any("violates naming conventions" in err for err in errors)
    assert any("violates conventional format" in err for err in errors)


def test_validate_pr_cli_main_entrypoint(tmp_path: Path) -> None:
    mod = _load_module("validate_pr", VALIDATE_PR_PATH)
    (tmp_path / "pyproject.toml").write_text('[tool.poetry]\nversion = "2.23.1"\n', encoding="utf-8")

    rc_ok = mod.main(
        [
            "--branch",
            "fix/v2231-learn-gates",
            "--title",
            "[v2.23.1] fix(governance): enforce version-bump parity",
            "--repo-root",
            str(tmp_path),
            "--main-version",
            "2.23.0",
        ]
    )
    assert rc_ok == 0

    rc_fail = mod.main(
        [
            "--branch",
            "fix/v2231-learn-gates",
            "--title",
            "[v2.23.1] fix(governance): enforce version-bump parity",
            "--repo-root",
            str(tmp_path),
            "--main-version",
            "2.23.1",
        ]
    )
    assert rc_fail == 1


def test_manage_pr_triad_version_parity_gate() -> None:
    if not MANAGE_PR_PATH.exists():
        pytest.skip("credence-agent not present in standalone repository CI runner")

    mod = _load_module("manage_pr", MANAGE_PR_PATH)

    # Clean bumped triad passes
    assert (
        mod.validate_triad_version_parity(
            "[v2.23.1] fix(governance): patch gates",
            triad_versions={"credence": "2.23.1", "credence-docs": "2.23.1", "credence-agent": "2.23.1"},
            main_version="2.23.0",
        )
        == []
    )

    # Unbumped triad hard fails
    unbumped = mod.validate_triad_version_parity(
        "fix(governance): forgot bump",
        triad_versions={"credence": "2.23.0", "credence-docs": "2.23.0", "credence-agent": "2.23.0"},
        main_version="2.23.0",
    )
    assert any("not bumped above main release version" in err for err in unbumped)

    # Cross-repo manifest drift hard fails
    drifted = mod.validate_triad_version_parity(
        "[v2.23.1] fix(governance): partial bump",
        triad_versions={"credence": "2.23.1", "credence-docs": "2.23.0", "credence-agent": "2.23.1"},
        main_version="2.23.0",
    )
    assert any("Triad manifest version drift detected" in err for err in drifted)


def test_manage_pr_mk1_eyeball_checklist_gate() -> None:
    if not MANAGE_PR_PATH.exists():
        pytest.skip("credence-agent not present in standalone repository CI runner")

    mod = _load_module("manage_pr", MANAGE_PR_PATH)

    all_checked = """<!-- mk1-eyeball-gate -->
## 👥 Review & Approval Gate ("Mk1 Eyeball")
- [x] **Human Architecture Review**: Verify semantic versioning.
- [X] **Dev Staging Verification**: Verify live /health telemetry.
- [x] **Authorized Code Owner Sign-off**: Sovereign human sign-off.
"""
    assert mod.validate_mk1_eyeball_comments([{"body": "Unrelated comment"}, {"body": all_checked}]) == []

    partial_unchecked = """<!-- mk1-eyeball-gate -->
## 👥 Review & Approval Gate ("Mk1 Eyeball")
- [x] **Human Architecture Review**: Verify semantic versioning.
- [ ] **Dev Staging Verification**: Verify live /health telemetry.
- [ ] **Authorized Code Owner Sign-off**: Sovereign human sign-off.
"""
    errs = mod.validate_mk1_eyeball_comments([{"body": partial_unchecked}])
    assert len(errs) == 2
    assert any("Dev Staging Verification" in e for e in errs)
    assert any("Authorized Code Owner Sign-off" in e for e in errs)

    missing_comment_errs = mod.validate_mk1_eyeball_comments([{"body": "Just a normal review note"}])
    assert any("Missing action-owned Mk1 Eyeball gate comment" in e for e in missing_comment_errs)

    empty_section = '<!-- mk1-eyeball-gate -->\n## 👥 Review & Approval Gate ("Mk1 Eyeball")\nNo boxes here.\n'
    empty_errs = mod.validate_mk1_eyeball_comments([{"body": empty_section}])
    assert any("zero review checkboxes" in e.lower() for e in empty_errs)


def test_manage_pr_merge_all_or_nothing_blocks_before_merging_any_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    if not MANAGE_PR_PATH.exists():
        pytest.skip("credence-agent not present in standalone repository CI runner")

    mod = _load_module("manage_pr", MANAGE_PR_PATH)

    checked_comment = (
        '<!-- mk1-eyeball-gate -->\n## 👥 Review & Approval Gate ("Mk1 Eyeball")\n- [x] **Human Architecture Review**\n'
    )
    unchecked_comment = (
        '<!-- mk1-eyeball-gate -->\n## 👥 Review & Approval Gate ("Mk1 Eyeball")\n- [ ] **Human Architecture Review**\n'
    )
    merge_calls: list[list[str]] = []

    monkeypatch.setattr(mod, "get_branch_name", lambda _p: "fix/v2251-test")
    monkeypatch.setattr(mod, "get_authorized_codeowners", lambda _p: {"artibyrd"})

    def fake_run_cmd(args: list[str], cwd: Path | None = None) -> tuple[int, str, str]:
        if args[:3] == ["gh", "pr", "merge"]:
            merge_calls.append(args)
            return (0, "", "")
        if args[:3] == ["gh", "pr", "view"]:
            repo_name = cwd.name if cwd else ""
            comment_body = checked_comment if repo_name == "credence-docs" else unchecked_comment
            payload = json.dumps(
                {
                    "number": 99,
                    "title": "[v2.25.1] fix(ops): test",
                    "author": {"login": "artibyrd"},
                    "reviewDecision": "REVIEW_REQUIRED",
                    "latestReviews": [],
                    "url": "https://example.com/pr/99",
                    "comments": [{"body": comment_body}],
                }
            )
            return (0, payload, "")
        return (0, "", "")

    monkeypatch.setattr(mod, "run_cmd", fake_run_cmd)

    with pytest.raises(SystemExit) as exc:
        mod.merge_pr("", force=False)
    assert exc.value.code == 1
    assert merge_calls == [], "All-or-nothing preflight must block before merging credence-docs!"


def test_release_and_vcs_recipes_normalize_optional_v_prefix_and_expose_tag_push() -> None:
    """P1 & P4: sync-version, git-tag, tag-push, and release strip optional leading 'v' and validate X.Y.Z."""
    release_just = (REPO_ROOT / "just" / "release.just").read_text(encoding="utf-8")
    vcs_just = (REPO_ROOT / "just" / "vcs.just").read_text(encoding="utf-8")
    quality_just = (REPO_ROOT / "just" / "quality.just").read_text(encoding="utf-8")

    # Leading-v normalization present in sync-version, tag-push, release, and git-tag
    assert release_just.count("#v}") >= 3, "sync-version, tag-push, and release must strip optional leading 'v'"
    assert "#v}" in vcs_just, "git-tag in just/vcs.just must strip optional leading 'v'"
    assert "tag-push version:" in release_just, "just/release.just must expose sandbox-clean 'tag-push' recipe"
    assert "just tag-push" in release_just, "release recipe must delegate topological tag push to 'just tag-push'"
    assert "just sync-version <vX.Y.Z>" not in quality_just, "quality.just hint must not suggest '<vX.Y.Z>'"

    # P1 Demotion Highway check: manual Bare Semver Argument Format warning pruned from overlay
    overlay_path = REPO_ROOT / ".agents" / "overrides" / "release-lifecycle.md"
    assert "Bare Semver Argument Format" not in overlay_path.read_text(encoding="utf-8")


def test_manage_pr_body_file_passthrough_and_zero_repo_tempfiles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2: manage_pr supports --body-file, uses tempfile outside tracked repos, and replaces stale FastAPI label."""
    if not MANAGE_PR_PATH.exists():
        pytest.skip("credence-agent not present in standalone repository CI runner")

    mod = _load_module("manage_pr", MANAGE_PR_PATH)
    assert "FastAPI" not in mod.REPO_DESCRIPTIONS["credence"]
    assert "Starlette" in mod.REPO_DESCRIPTIONS["credence"]

    fake_repos = {name: tmp_path / name for name in mod.MERGE_ORDER}
    for path in fake_repos.values():
        path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mod, "REPOS", fake_repos)
    monkeypatch.setattr(mod, "validate_triad_version_parity", lambda _title: [])
    monkeypatch.setattr(mod, "get_branch_name", lambda _p: "fix/v2-35-3-test")
    monkeypatch.setattr(mod, "get_commits_for_branch", lambda _p, _b: [("abc1234", "fix(ops): sample")])
    monkeypatch.setattr(mod, "get_authorized_codeowners", lambda _p: {"artibyrd"})

    observed_bodies: list[str] = []
    observed_body_paths: list[Path] = []

    def fake_run_cmd(args: list[str], cwd: Path | None = None) -> tuple[int, str, str]:
        if args[:3] == ["gh", "pr", "view"]:
            return (1, "", "no pr")
        if args[:3] == ["gh", "pr", "create"]:
            bf_idx = args.index("--body-file") + 1
            bf_path = Path(args[bf_idx])
            observed_body_paths.append(bf_path)
            observed_bodies.append(bf_path.read_text(encoding="utf-8"))
            return (0, "https://example.com/pr/1", "")
        return (0, "", "")

    monkeypatch.setattr(mod, "run_cmd", fake_run_cmd)

    # 1. Explicit --body-file passthrough
    custom_body = tmp_path / "custom_pr_brief.md"
    custom_body.write_text("## Summary\nCustom PR Brief Body\n", encoding="utf-8")
    mod.create_or_update_prs("[v2.35.3] fix(ops): test body file", body_file=str(custom_body))
    assert len(observed_bodies) == 3
    assert all("Custom PR Brief Body" in body for body in observed_bodies)

    # 2. Fallback generated body MUST NOT create .pr_body_tmp.md inside any tracked repo directory
    observed_bodies.clear()
    observed_body_paths.clear()
    mod.create_or_update_prs("[v2.35.3] fix(ops): test fallback tempfile")
    assert len(observed_body_paths) == 3
    for bf_path in observed_body_paths:
        for repo_dir in fake_repos.values():
            assert not bf_path.resolve().is_relative_to(repo_dir.resolve()), (
                f"Temporary PR body must live outside tracked repo, got {bf_path}"
            )
            assert not (repo_dir / ".pr_body_tmp.md").exists()
