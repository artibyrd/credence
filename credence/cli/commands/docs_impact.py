"""Branch-scoped documentation impact discovery, 4-tier persona resolution, and Mk.1 Eyeball advisories.

Supports `credence audit-docs --impact` and `credence audit-docs --staleness`.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from credence.cli.commands.docs_audit import (
    CURRENT_VERSION,
    VALID_READER_LEVELS,
    load_attestations_manifest,
    parse_markdown_frontmatter,
    parse_semver,
)
from credence.pipeline.model_registry import MODEL_REGISTRY

console = Console()

# Declarative subsystem prefix -> canonical docs routing map.
# Every listed doc path is verified to exist on disk by test_docs_integrity.py.
SUBSYSTEM_DOCS_MAP: dict[str, tuple[str, ...]] = {
    "credence/cli/commands/docs_audit.py": ("docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md",),
    "credence/cli/commands/docs_impact.py": ("docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md",),
    "credence/cli/commands/verify.py": (
        "docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md",
        "docs/security/adversarial-attack-surface.md",
    ),
    "credence/cli/commands/org.py": ("docs/protocols/white-label.md",),
    "credence/cli/commands/boredom.py": ("docs/protocols/boredom-and-root-expansion.md",),
    "credence/cli/commands/mesh.py": ("docs/protocols/mesh-protocol.md",),
    "credence/cli/commands/models.py": (
        "docs/portability/multi-model-adapters.md",
        "docs/protocols/cross-model-pareto-benchmark.md",
    ),
    "credence/cli/commands/quota.py": (
        "docs/protocols/token-governor.md",
        "docs/operations/cost-governance-and-dashboard.md",
    ),
    "credence/cli/commands/server.py": (
        "docs/protocols/fastmcp.md",
        "docs/quickstart-mcp.md",
    ),
    "credence/cli/commands/db.py": ("docs/operations/database-pruning-wal.md",),
    "credence/config.py": (
        "docs/protocols/token-governor.md",
        "docs/operations/cost-governance-and-dashboard.md",
        "docs/portability/multi-model-adapters.md",
    ),
    "credence/identity.py": (
        "docs/security/adversarial-attack-surface.md",
        "docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md",
    ),
    "credence/germinate.py": (
        "docs/protocols/node-germination-lifecycle.md",
        "docs/protocols/zero-touch-germination-and-swarm-ignition.md",
    ),
    "credence/db.py": ("docs/operations/database-pruning-wal.md",),
    "credence/server/": (
        "docs/protocols/fastmcp.md",
        "docs/quickstart-mcp.md",
        "docs/quickstart-node.md",
    ),
    "credence/mesh/": (
        "docs/protocols/mesh-protocol.md",
        "docs/protocols/open-epistemic-mempool.md",
    ),
    "credence/worker/": (
        "docs/quickstart-worker.md",
        "docs/protocols/open-epistemic-mempool.md",
        "docs/tutorials/15-volunteer-compute-and-worker-guide.md",
    ),
    "credence/pipeline/": (
        "docs/protocols/scoring.md",
        "docs/security/grounding-mechanics.md",
        "docs/security/satire-cloaking-defense.md",
        "docs/portability/local-llm-airgap.md",
    ),
    "credence/ingestion/": (
        "docs/security/adversarial-attack-surface.md",
        "docs/security/grounding-mechanics.md",
    ),
    "credence/feeds/": ("docs/protocols/boredom-and-root-expansion.md",),
    "credence/storage/": ("docs/operations/blob-storage-r2.md",),
    "credence/tui/": ("docs/operator-guide.md",),
    "credence/experiments/": (
        "docs/protocols/benchmark-suite.md",
        "docs/protocols/cross-model-pareto-benchmark.md",
    ),
    "web/": (
        "docs/frontend-architecture.md",
        "docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md",
    ),
    "terraform/": (
        "docs/deployment-cloudrun.md",
        "docs/protocols/white-label.md",
    ),
    "just/": (
        "docs/operator-guide.md",
        "docs/architecture.md",
    ),
    "tests/governance/test_docs_integrity.py": (
        "docs/walkthroughs/06-embeddable-badges-and-docs-self-auditing.md",
        "docs/invariants.md",
    ),
}

_DOMAIN_EXPERT_DOCS = frozenset(
    {
        "docs/protocols/adversarial-defense.md",
        "docs/protocols/cross-model-pareto-benchmark.md",
        "docs/protocols/mesh-protocol.md",
        "docs/protocols/scoring.md",
    }
)
_VIBE_CODER_DOCS = frozenset(
    {
        "docs/intro.md",
        "docs/playground.md",
        "docs/quickstart-mcp.md",
        "docs/quickstart.md",
        "docs/sitemap.md",
        "docs/topic-index.md",
    }
)
_JUNIOR_ENGINEER_DOCS = frozenset(
    {
        "docs/feature-parity.md",
        "docs/operator-guide.md",
        "docs/quickstart-node.md",
        "docs/quickstart-worker.md",
    }
)
_EXEMPT_DOCS = frozenset({"docs/changelog.md", "docs/roadmap.md"})
_FORMAL_MATH_DOCS = frozenset({"docs/protocols/scoring.md"})
_READER_LEVEL_WPM: dict[str, int] = {
    "domain-expert": 135,
    "junior-engineer": 195,
    "senior-engineer": 165,
    "vibe-coder": 230,
}
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CURRENCY_INNER_RE = re.compile(
    r"^\d+(?:[.,]\d+)?(?:\s*(?:/[A-Za-z]+|k|M|B|USD|mo|yr|month|year|per|tokens?|spend|cost|audits?))?$",
    re.IGNORECASE,
)
_CURRENCY_TOKEN_RE = re.compile(r"\$\d+(?:[.,]\d+)?(?:/[A-Za-z0-9]+|[kMB])?")
_LATEX_PLAIN_UNIT_RE = re.compile(
    r"\$\s*(?:\\le|\\ge|\\approx|<|>|=)?\s*\d[\d.,]*\s*"
    r"(?:\\text\{(?:MB|GB|KB|ms|s|Hz|USD|min|hr|days?|tokens?|nodes?|%)\}|\\?%|MB|GB|KB|ms)\s*\$",
    re.IGNORECASE,
)

_ZOMBIE_BOILERPLATE_MARKERS = (
    "## Diagnostic Verification & Invariant Enforcement",
    "## Summary Verification Checklist & Command Reference",
    "By structuring verification across these four invariant gates",
)
_LEGACY_CLI_PATTERN = re.compile(r"\bcredence\s+(consensus|ignite|migrate|notify|org|service|storage)\b")
_RETIRED_MODEL_IDS = tuple(sorted(mid for mid, spec in MODEL_REGISTRY.items() if spec.status != "active"))
_RETIRED_MODEL_PATTERN = re.compile(r"\b(" + "|".join(re.escape(mid) for mid in _RETIRED_MODEL_IDS) + r")\b")
_BACKTICK_PLAIN_METRIC_PATTERN = re.compile(
    r"`(?:\$?\d[\d.,]*(?:\s*(?:GB|MB|KB|B|s|ms|min|%|x|×))?|v\d+\.\d+\.\d+|\d+/\d+)`"
)
_IGNORED_SYMBOL_STEMS = frozenset(
    {
        "__init__",
        "base",
        "helpers",
        "index",
        "main",
        "models",
        "package",
        "pyproject",
        "readme",
        "test",
        "types",
        "utils",
    }
)


@dataclass(frozen=True)
class ImpactMatch:
    """A doc or blog file predicted to be impacted by branch code changes."""

    rel_path: str
    reader_level: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class EditedDoc:
    """A doc or blog file already modified on the current branch."""

    rel_path: str
    reader_level: str


@dataclass(frozen=True)
class ImpactReport:
    """Structured branch-scoped documentation impact analysis result."""

    related_docs: list[ImpactMatch]
    already_edited_docs: list[EditedDoc]
    unmapped_code_paths: list[str]


def resolve_reader_level(rel_path: str, frontmatter: dict[str, str] | None = None) -> str:
    """Resolve the calibrated 4-tier fresh-reader persona for a doc/blog file."""
    if frontmatter:
        override = frontmatter.get("reader_level", "").strip()
        if override in VALID_READER_LEVELS:
            return override

    norm = rel_path.replace("\\", "/").lstrip("./")
    if norm in _EXEMPT_DOCS:
        return "exempt"
    if (
        norm.startswith(("docs/mathematics/", "docs/mesh-engineering/", "docs/security/"))
        or norm in _DOMAIN_EXPERT_DOCS
    ):
        return "domain-expert"
    if norm in _VIBE_CODER_DOCS or norm.startswith("docs/lab-") or norm.startswith("blog/"):
        return "vibe-coder"
    if norm in _JUNIOR_ENGINEER_DOCS or norm.startswith(
        ("docs/tutorials/", "docs/walkthroughs/", "docs/cookbooks/", "docs/integrations/")
    ):
        return "junior-engineer"
    return "senior-engineer"


def compute_read_time_minutes(body: str, reader_level: str) -> int:
    """Compute density-aware read time in minutes (exact parity with modules/read-time.js)."""
    if reader_level == "exempt":
        return 0

    base_wpm = _READER_LEVEL_WPM.get(reader_level, 165)
    lines = (body or "").splitlines()

    in_fence = False
    fence_char = ""
    fence_len = 0
    in_math_block = False

    prose_words = 0
    code_words = 0
    math_blocks = 0
    inline_math_count = 0
    table_rows = 0
    images = 0

    for raw_line in lines:
        trimmed = raw_line.strip()

        if not in_fence:
            fm_match = re.match(r"^(`{3,}|~{3,})", trimmed)
            if fm_match:
                in_fence = True
                fence_char = fm_match.group(1)[0]
                fence_len = len(fm_match.group(1))
                continue
        else:
            if len(trimmed) >= fence_len and trimmed[0] == fence_char and all(ch == fence_char for ch in trimmed):
                in_fence = False
                fence_char = ""
                fence_len = 0
            else:
                code_words += len(_ASCII_WORD_RE.findall(raw_line))
            continue

        if in_math_block:
            if trimmed.endswith("$$"):
                in_math_block = False
            continue
        if trimmed.startswith("$$"):
            math_blocks += 1
            if len(trimmed) == 2 or not trimmed.endswith("$$"):
                in_math_block = True
            continue
        if trimmed.startswith("\\[") and trimmed.endswith("\\]") and len(trimmed) > 2:
            math_blocks += 1
            continue

        images += len(re.findall(r"!\[[^\]]*\]\([^)]+\)", raw_line))
        images += len(re.findall(r"<img\b", raw_line, re.IGNORECASE))

        if trimmed.startswith("|") and trimmed.endswith("|"):
            cells = [c.strip() for c in trimmed[1:-1].split("|")]
            is_separator = bool(cells) and all(re.fullmatch(r":?-+:?", c) for c in cells)
            if not is_separator:
                table_rows += 1
            continue

        without_code_spans = re.sub(r"`[^`]+`", " ", raw_line)
        for m in re.finditer(r"\$([^$\n]+?)\$", without_code_spans):
            inner = m.group(1).strip()
            if inner and not _CURRENCY_INNER_RE.fullmatch(inner):
                inline_math_count += 1

        cleaned_prose = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", raw_line)
        cleaned_prose = re.sub(r"<[^>]+>", " ", cleaned_prose)
        cleaned_prose = re.sub(r"https?://\S+", " ", cleaned_prose)
        prose_words += len(_ASCII_WORD_RE.findall(cleaned_prose))

    total_minutes = (
        prose_words / base_wpm
        + code_words / 95.0
        + math_blocks * 0.2
        + inline_math_count * 0.033
        + table_rows * 0.05
        + images * 0.167
    )
    return max(1, math.floor(total_minutes + 0.5))


def resolve_changed_files(repo_root: Path, base: str = "main") -> list[str]:
    """Return committed branch diff + staged + unstaged + untracked files for a git repository."""
    git_bin = shutil.which("git")
    if not git_bin or not (repo_root / ".git").exists():
        return []

    changed: set[str] = set()

    def _run_lines(args: list[str]) -> list[str]:
        proc = subprocess.run([git_bin, *args], cwd=repo_root, capture_output=True, text=True, check=False)  # noqa: S603
        if proc.returncode != 0:
            return []
        return [line.strip() for line in proc.stdout.splitlines() if line.strip()]

    # Committed diff relative to base (if base ref is safe and exists)
    if base and not base.startswith("-") and re.fullmatch(r"[A-Za-z0-9._/@~^-]+", base):
        base_check = subprocess.run(  # noqa: S603
            [git_bin, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{base}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if base_check.returncode == 0:
            changed.update(_run_lines(["diff", "--name-only", "--end-of-options", f"{base}...HEAD", "--"]))

    changed.update(_run_lines(["diff", "--name-only"]))
    changed.update(_run_lines(["diff", "--name-only", "--cached"]))
    changed.update(_run_lines(["ls-files", "--others", "--exclude-standard"]))
    return sorted(changed)


def _extract_reverse_tokens(changed_code_files: list[str]) -> dict[str, set[str]]:
    """Map high-signal search tokens (file paths / non-generic stems) back to originating code files."""
    token_sources: dict[str, set[str]] = {}
    for code_path in changed_code_files:
        norm = code_path.replace("\\", "/").lstrip("./")
        p = Path(norm)
        token_sources.setdefault(norm, set()).add(norm)
        if p.name and p.stem not in _IGNORED_SYMBOL_STEMS and len(p.stem) >= 5:
            token_sources.setdefault(p.name, set()).add(norm)
            if "_" in p.stem or "-" in p.stem:
                token_sources.setdefault(p.stem, set()).add(norm)
    return token_sources


def analyze_docs_impact(
    changed_code_files: list[str],
    changed_doc_files: list[str],
    docs_root: Path,
) -> ImpactReport:
    """Identify docs/blogs impacted by branch code changes via routing map + reverse reference scan."""
    all_docs: list[Path] = []
    for sub in ("docs", "blog"):
        sub_dir = docs_root / sub
        if sub_dir.exists():
            all_docs.extend(sorted(sub_dir.rglob("*.md")))

    doc_meta: dict[str, tuple[str, str]] = {}
    for md_path in all_docs:
        rel = str(md_path.relative_to(docs_root)).replace("\\", "/")
        raw = md_path.read_text(encoding="utf-8", errors="ignore")
        fm, body = parse_markdown_frontmatter(raw)
        doc_meta[rel] = (resolve_reader_level(rel, fm), body)

    reasons_by_doc: dict[str, set[str]] = {}
    mapped_code: set[str] = set()

    # 1. Declarative subsystem routing map
    for code_file in changed_code_files:
        norm = code_file.replace("\\", "/").lstrip("./")
        for prefix, targets in SUBSYSTEM_DOCS_MAP.items():
            if norm == prefix or norm.startswith(prefix):
                mapped_code.add(norm)
                for target in targets:
                    if target in doc_meta:
                        reasons_by_doc.setdefault(target, set()).add(f"routing-map:{prefix}")

    # 2. Reverse reference scan across docs/ and blog/
    token_sources = _extract_reverse_tokens(changed_code_files)
    compiled_tokens = [
        (token, re.compile(rf"(?<![A-Za-z0-9_/-]){re.escape(token)}(?![A-Za-z0-9_/-])"), sources)
        for token, sources in token_sources.items()
    ]
    for rel, (_, body) in doc_meta.items():
        if rel in _EXEMPT_DOCS:
            continue
        for token, pattern, sources in compiled_tokens:
            if pattern.search(body):
                for src in sources:
                    mapped_code.add(src)
                reasons_by_doc.setdefault(rel, set()).add(f"code-ref:{token}")

    related_docs = [
        ImpactMatch(
            rel_path=rel,
            reader_level=doc_meta[rel][0],
            reasons=tuple(sorted(reasons)),
        )
        for rel, reasons in sorted(reasons_by_doc.items())
    ]

    edited_docs: list[EditedDoc] = []
    for df in sorted(set(changed_doc_files)):
        norm = df.replace("\\", "/").lstrip("./")
        if norm in doc_meta:
            edited_docs.append(EditedDoc(rel_path=norm, reader_level=doc_meta[norm][0]))

    unmapped = sorted({cf.replace("\\", "/").lstrip("./") for cf in changed_code_files} - mapped_code)
    return ImpactReport(
        related_docs=related_docs,
        already_edited_docs=edited_docs,
        unmapped_code_paths=unmapped,
    )


def evaluate_eyeball_advisories(rel_path: str, body: str) -> list[str]:
    """Return non-blocking Mk.1 Eyeball readability and technical-drift advisories for a markdown body."""
    advisories: list[str] = []
    norm = rel_path.replace("\\", "/")

    if any(marker in body for marker in _ZOMBIE_BOILERPLATE_MARKERS):
        advisories.append("zombie-boilerplate: synthetic verification/checklist tail detected")

    if norm != "docs/changelog.md":
        for match in _RETIRED_MODEL_PATTERN.finditer(body):
            window = body[max(0, match.start() - 80) : match.end() + 80].lower()
            if not any(word in window for word in ("legacy", "retired", "deprecated", "historical")):
                advisories.append(f"retired-active-model: cites '{match.group(1)}' as active")
                break

    # Split prose vs fenced code blocks (tracking fence char/length cleanly)
    in_fence = False
    fence_marker = ""
    fence_lang = ""
    prose_lines: list[str] = []
    shell_code_lines: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if not in_fence:
            fm_match = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
            if fm_match:
                in_fence = True
                fence_marker = fm_match.group(1)
                fence_lang = fm_match.group(2).strip().lower()
                continue
            prose_lines.append(line)
        else:
            if (
                stripped.startswith(fence_marker)
                and len(stripped.rstrip()) >= len(fence_marker)
                and set(stripped) == {fence_marker[0]}
            ):
                in_fence = False
                fence_marker = ""
                fence_lang = ""
                continue
            if fence_lang in {"", "bash", "sh", "shell", "console"}:
                shell_code_lines.append(line)

    if norm != "docs/changelog.md" and any(_LEGACY_CLI_PATTERN.search(cl) for cl in shell_code_lines):
        advisories.append("legacy-cli: references nonexistent pre-v2.22 CLI subcommand")

    # Tables check (wide >=5 cols, long cells >140 chars)
    cur_table: list[str] = []
    wide_found = False
    long_cell_max = 0

    def _flush_table(tbl: list[str]) -> None:
        nonlocal wide_found, long_cell_max
        if len(tbl) < 2:
            return
        cols = len(tbl[0].strip("|").split("|"))
        if cols >= 5:
            wide_found = True
        for row in tbl[2:]:
            for cell in row.strip("|").split("|"):
                long_cell_max = max(long_cell_max, len(cell.strip()))

    for line in prose_lines:
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cur_table.append(s)
        else:
            _flush_table(cur_table)
            cur_table = []
    _flush_table(cur_table)

    if wide_found:
        advisories.append("wide-table: markdown table has >=5 columns")
    if long_cell_max > 140:
        advisories.append(f"long-table-cell: table cell reaches {long_cell_max} chars (>140)")

    # Callout boxes >80 words
    callout_words = 0
    in_callout = False
    bloated_callout = False
    for line in prose_lines:
        s = line.strip()
        if re.match(r"^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]", s):
            if in_callout and callout_words > 80:
                bloated_callout = True
            in_callout = True
            callout_words = 0
        elif in_callout and s.startswith(">"):
            callout_words += len(re.findall(r"\b\w+\b", s[1:]))
        else:
            if in_callout and callout_words > 80:
                bloated_callout = True
            in_callout = False
            callout_words = 0
    if in_callout and callout_words > 80:
        bloated_callout = True
    if bloated_callout:
        advisories.append("bloated-callout: alert box exceeds 80 words")

    # Paragraphs & bullet lists (>100 words, dense inline code spans, or whole-doc inline-code confetti)
    paragraphs: list[str] = []
    bullet_lines: list[str] = []
    prose_and_list_lines: list[str] = []
    cur_para: list[str] = []
    for line in prose_lines:
        s = line.strip()
        is_bullet = bool(re.match(r"^(?:[-*]|\d+\.)\s+", s))
        if not s or s.startswith(("#", "|", ">", "---", "<")) or is_bullet:
            if cur_para:
                paragraphs.append(" ".join(cur_para))
                cur_para = []
            if is_bullet:
                bullet_lines.append(s)
                prose_and_list_lines.append(s)
        else:
            cur_para.append(s)
            prose_and_list_lines.append(s)
    if cur_para:
        paragraphs.append(" ".join(cur_para))

    if any(len(p.split()) > 100 for p in paragraphs):
        advisories.append("long-paragraph: prose paragraph exceeds 100 words")

    if norm != "docs/changelog.md":
        heavy_para = any(
            len(re.findall(r"`[^`]+`", p)) >= 6 or len(_BACKTICK_PLAIN_METRIC_PATTERN.findall(p)) >= 3
            for p in paragraphs
        )
        heavy_bullet = any(
            len(re.findall(r"`[^`]+`", b)) >= 5 or len(_BACKTICK_PLAIN_METRIC_PATTERN.findall(b)) >= 3
            for b in bullet_lines
        )
        joined_prose = "\n".join(prose_and_list_lines)
        all_code_spans = re.findall(r"`([^`]+)`", joined_prose)
        total_prose_words = len(_ASCII_WORD_RE.findall(joined_prose))
        code_span_words = sum(len(_ASCII_WORD_RE.findall(sp)) for sp in all_code_spans)
        density_pct = (code_span_words / total_prose_words * 100.0) if total_prose_words > 0 else 0.0
        high_doc_density = total_prose_words >= 120 and len(all_code_spans) >= 15 and density_pct >= 12.0

        if heavy_para or heavy_bullet or high_doc_density:
            advisories.append(
                f"backtick-heavy: dense inline code spans ({density_pct:.1f}% prose/list density, {len(all_code_spans)} spans)"
            )

        # Inline formula clutter & broken $ delimiter checks
        is_formal_math = norm.startswith(("docs/mathematics/", "docs/mesh-engineering/")) or norm in _FORMAL_MATH_DOCS
        in_display_math = False
        inline_math_total = 0
        latex_unit_hits = 0
        unmatched_dollar_lines = 0

        for line in prose_lines:
            s = line.strip()
            if in_display_math:
                if s.endswith("$$"):
                    in_display_math = False
                continue
            if s.startswith("$$"):
                if len(s) == 2 or not s.endswith("$$"):
                    in_display_math = True
                continue
            if s.startswith("\\[") and s.endswith("\\]"):
                continue

            cleaned = re.sub(r"`[^`]+`", " ", line)
            cleaned = re.sub(r"\$\$[^$\n]+?\$\$", " ", cleaned)
            cleaned = cleaned.replace(r"\$", " ")

            latex_unit_hits += len(_LATEX_PLAIN_UNIT_RE.findall(cleaned))

            for m in re.finditer(r"\$([^$\n]+?)\$", cleaned):
                inner = m.group(1).strip()
                if inner and not _CURRENCY_INNER_RE.fullmatch(inner):
                    inline_math_total += 1

            # Check unmatched $ delimiters on prose/list lines after removing valid pairs and currency
            if not s.startswith(("|", "<")):
                stripped_valid = re.sub(r"\$[^$\n]+?\$", " ", cleaned)
                stripped_valid = _CURRENCY_TOKEN_RE.sub(" ", stripped_valid)
                if "$" in stripped_valid:
                    unmatched_dollar_lines += 1

        formula_reasons: list[str] = []
        if not is_formal_math and inline_math_total >= 8:
            formula_reasons.append(f"{inline_math_total} inline formulas (link to Formula Reference)")
        if latex_unit_hits > 0:
            formula_reasons.append(f"{latex_unit_hits} LaTeX-wrapped plain units/percentages")
        if unmatched_dollar_lines > 0:
            formula_reasons.append(f"{unmatched_dollar_lines} line(s) with unmatched $ delimiters")
        if formula_reasons:
            advisories.append("inline-formula-clutter: " + "; ".join(formula_reasons))

    return advisories


def build_staleness_report(docs_root: Path, current_version: str | None = None) -> dict[str, Any]:
    """Compute per-file version lag, resolved reader_level, and non-blocking Mk.1 Eyeball advisories."""
    active_version = current_version or CURRENT_VERSION
    cur_tuple = parse_semver(active_version) or (0, 0, 0)
    manifest = load_attestations_manifest(docs_root)

    entries: list[dict[str, Any]] = []
    warning_counts: Counter[str] = Counter()
    version_counts: Counter[str] = Counter()

    for sub in ("docs", "blog"):
        sub_dir = docs_root / sub
        if not sub_dir.exists():
            continue
        for md_path in sorted(sub_dir.rglob("*.md")):
            rel = str(md_path.relative_to(docs_root)).replace("\\", "/")
            raw = md_path.read_text(encoding="utf-8", errors="ignore")
            fm, body = parse_markdown_frontmatter(raw)
            ver = fm.get("verified_version", "unknown")
            ver_tuple = parse_semver(ver)
            if ver_tuple is None:
                minor_lag = 0
            elif cur_tuple[0] > ver_tuple[0]:
                minor_lag = (cur_tuple[0] - ver_tuple[0]) * 100 + cur_tuple[1]
            elif cur_tuple[0] == ver_tuple[0]:
                minor_lag = max(cur_tuple[1] - ver_tuple[1], 0)
            else:
                minor_lag = 0
            reader_level = resolve_reader_level(rel, fm)
            read_time_minutes = compute_read_time_minutes(body, reader_level)
            warnings = evaluate_eyeball_advisories(rel, body)
            for w in warnings:
                warning_counts[w.split(":", 1)[0]] += 1
            version_counts[ver] += 1

            entries.append(
                {
                    "rel_path": rel,
                    "reader_level": reader_level,
                    "read_time_minutes": read_time_minutes,
                    "verified_version": ver,
                    "minor_lag": max(minor_lag, 0),
                    "last_verified": fm.get("last_verified", ""),
                    "originally_posted": fm.get("originally_posted") or fm.get("date", ""),
                    "last_edited": fm.get("last_edited", ""),
                    "has_receipt": rel in manifest,
                    "warnings": warnings,
                }
            )

    return {
        "current_version": active_version,
        "total_files": len(entries),
        "version_distribution": dict(sorted(version_counts.items())),
        "advisory_counts": dict(sorted(warning_counts.items())),
        "entries": entries,
    }


def render_impact_report(
    docs_root: Path,
    base_ref: str = "main",
    lens: str = "surface",
    changed_doc_files: list[str] | None = None,
) -> int:
    """CLI renderer for `credence audit-docs --impact` (always read-only, exit 0)."""
    ecosystem_root = docs_root.parent
    credence_repo = ecosystem_root / "credence"
    code_changes = resolve_changed_files(credence_repo, base=base_ref) if credence_repo.exists() else []
    doc_changes = (
        changed_doc_files if changed_doc_files is not None else resolve_changed_files(docs_root, base=base_ref)
    )

    report = analyze_docs_impact(code_changes, doc_changes, docs_root)

    if lens == "forensic":
        print(json.dumps(asdict(report), indent=2))
        return 0

    table = Table(title=f"Branch-Scoped Documentation Impact (base: {base_ref})")
    table.add_column("Target File", style="cyan")
    table.add_column("Target Persona", style="magenta")
    table.add_column("Match Reasons", style="green")

    for item in report.related_docs:
        table.add_row(item.rel_path, item.reader_level, ", ".join(item.reasons))

    if report.related_docs:
        console.print(table)
    else:
        console.print("[green]No code-driven doc impacts detected relative to base.[/green]")

    if report.already_edited_docs:
        console.print("\n[bold cyan]Modified on Branch (will be verified/re-signed by --verify-changed):[/bold cyan]")
        for ed in report.already_edited_docs:
            console.print(f"  • {ed.rel_path}  [dim](reader_level: {ed.reader_level})[/dim]")

    return 0


def render_staleness_report(
    docs_root: Path,
    current_version: str | None = None,
    lens: str = "surface",
) -> int:
    """CLI renderer for `credence audit-docs --staleness` (advisory only, always exit 0)."""
    report = build_staleness_report(docs_root, current_version=current_version)

    if lens == "forensic":
        print(json.dumps(report, indent=2))
        return 0

    if lens == "focus":
        for entry in report["entries"]:
            if entry["minor_lag"] > 0 or entry["warnings"]:
                warn_str = "; ".join(entry["warnings"]) if entry["warnings"] else "clean"
                console.print(
                    f"[cyan]{entry['rel_path']}[/cyan] | {entry['verified_version']} "
                    f"(lag {entry['minor_lag']}) | {entry['reader_level']} | {warn_str}"
                )
        return 0

    table = Table(title=f"Docs Freshness & Non-Blocking Mk.1 Eyeball Advisories ({report['current_version']})")
    table.add_column("Metric / Advisory", style="cyan")
    table.add_column("Count", justify="right", style="bold")
    table.add_row("Total tracked docs & blog essays", str(report["total_files"]))
    for ver, count in report["version_distribution"].items():
        table.add_row(f"verified_version = {ver}", str(count))
    for adv, count in report["advisory_counts"].items():
        table.add_row(f"advisory: {adv}", str(count))
    console.print(table)
    console.print(
        "[dim]Note: Mk.1 Eyeball & drift items above are non-blocking advisories (exit 0) for selective Full-Read sweeps.[/dim]"
    )
    return 0
