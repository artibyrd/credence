"""Root CLI Entrypoint & Argument Dispatcher for Credence.

Governed by Invariant 8: Universal 4-Way Feature Parity.
Architecture: Lean Argument Parser & Dispatcher (<250 LOC).
"""

from __future__ import annotations

import argparse
import sys

from rich.console import Console

from credence.cli.commands.analytics import (
    cli_badge_export,
    cli_leaderboard,
    cli_merit,
    cli_rankings,
)
from credence.cli.commands.audit import (
    cli_audit,
    cli_browse_audits,
    cli_export_report,
    cli_lookup,
    cli_report_view,
    cli_verify_file,
)
from credence.cli.commands.docs_audit import cli_audit_docs
from credence.cli.formatting.summaries import render_audit_report, report_to_markdown
from credence.cli.helpers import (
    cli_boredom,
    cli_db_clean,
    cli_domain,
    cli_expand_roots,
    cli_export_catalog,
    cli_feeds,
    cli_germinate,
    cli_health,
    cli_identity,
    cli_init_org,
    cli_org_init,
    cli_profile,
    cli_quota,
    cli_rank,
    cli_roots,
    cli_seeds,
    cli_stats,
    cli_subjects,
    cli_taxonomy,
)
from credence.pipeline.benchmark import run_benchmark as cli_benchmark

console = Console()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="credence",
        description="Credence: Autonomous Epistemic Trust & Deception Detection Protocol",
    )
    subparsers = parser.add_subparsers(dest="command", help="Available subcommands")

    # check (alias: audit)
    p_check = subparsers.add_parser("check", aliases=["audit"], help="Run comprehensive epistemic audit on target URL")
    p_check.add_argument("url", help="Target webpage URL")
    p_check.add_argument("--profile", default="free", choices=["offline", "free", "economy", "balanced", "ultra"])
    p_check.add_argument("--format", default="human", choices=["human", "json", "compact", "ndjson", "tsv"])

    # evaluate
    p_eval = subparsers.add_parser("evaluate", help="Audit standalone text from argument or stdin")
    p_eval.add_argument("text", nargs="?", help="Text to audit")
    p_eval.add_argument("--profile", default="free", choices=["offline", "free", "economy", "balanced", "ultra"])
    p_eval.add_argument("--format", default="human", choices=["human", "json"])

    # report (alias: lookup)
    p_rep = subparsers.add_parser("report", aliases=["lookup"], help="Retrieve cached audit report by SHA-256 or URL")
    p_rep.add_argument("identifier", help="SHA-256 hash or exact URL")
    p_rep.add_argument("--format", default="human", choices=["human", "json", "compact", "ndjson", "tsv"])

    # browse
    p_browse = subparsers.add_parser("browse", help="Browse historical audit reports")
    p_browse.add_argument("--limit", type=int, default=20, help="Maximum records to display")
    p_browse.add_argument("--format", default="human", choices=["human", "json", "compact", "ndjson", "tsv"])

    # export (aliases: export-report, export-analytics)
    p_exp = subparsers.add_parser(
        "export", aliases=["export-report", "export-analytics"], help="Export audit report or analytics"
    )
    p_exp.add_argument("identifier", help="SHA-256 hash, URL, or domain")
    p_exp.add_argument("--format", default="human", choices=["human", "json", "csv", "compact"])
    p_exp.add_argument("--output", "-o", help="Output file path (default stdout)")

    # verify
    p_ver = subparsers.add_parser("verify", help="Verify cryptographic Ed25519 signature of an audit report")
    p_ver.add_argument("file", help="Path to signed audit JSON file")

    # identity
    p_ident = subparsers.add_parser("identity", help="Manage cryptographic Node Ed25519 identity")
    p_ident.add_argument("action", default="show", nargs="?", choices=["show", "generate"])
    p_ident.add_argument("--key-path", help="Custom path to node private key")

    # serve (alias: server)
    p_serve = subparsers.add_parser("serve", aliases=["server"], help="Launch FastAPI + FastMCP 2.0 server")
    p_serve.add_argument("--mcp", action="store_true", help="Launch FastMCP 2.0 server over stdio transport")
    p_serve.add_argument("--transport", default="sse", choices=["sse", "stdio", "web"], help="Transport mode")
    p_serve.add_argument("--port", type=int, default=8000, help="Server bind port")
    p_serve.add_argument("--host", default="0.0.0.0", help="Server bind host")  # noqa: S104
    p_serve.add_argument("--name", "--alias", dest="name", default=None, help="Authoritative node alias / server name")

    # quota (aliases: cost, profile, governor)
    p_quota = subparsers.add_parser(
        "quota", aliases=["cost", "profile", "governor"], help="Token headroom, cost governance, spend status"
    )
    p_quota.add_argument(
        "action", default="status", nargs="?", choices=["status", "stop", "resume", "optimize", "list"]
    )
    p_quota.add_argument("--reason", help="Reason for cost stop")
    p_quota.add_argument("--apply", action="store_true", help="Apply cost optimization")

    # db
    p_db = subparsers.add_parser("db", aliases=["backup"], help="Database backup, recovery, and migration operations")
    p_db.add_argument(
        "action",
        default="status",
        nargs="?",
        choices=["status", "backup", "restore", "export-pack", "import-pack", "init", "migrate"],
    )
    p_db.add_argument("--source", "-s", help="Source file for restore or import-pack")
    p_db.add_argument("--output", "-o", help="Target output file for backup or export-pack")
    p_db.add_argument("--force", "-f", action="store_true", help="Force overwrite on restore")

    # taxonomies
    p_tax = subparsers.add_parser("taxonomies", help="List registered epistemic taxonomies and rules")
    p_tax.add_argument("--domain", help="Filter by subject domain")

    # roots
    p_roots = subparsers.add_parser("roots", help="Inspect and expand Trust Anchor Root nodes")
    p_roots.add_argument("action", default="tree", nargs="?", choices=["tree", "expand", "candidates"])

    # sifter
    p_sift = subparsers.add_parser("sifter", help="Run Feed Sifter discovery cycle")
    p_sift.add_argument("--burst", action="store_true", help="Run aggressive burst discovery")

    # boredom
    p_bore = subparsers.add_parser("boredom", help="Trigger Autonomous Curiosity Loop (Boredom Engine) cycle")
    p_bore.add_argument("--force", action="store_true", help="Bypass token budget threshold")

    # rankings
    p_rank = subparsers.add_parser("rankings", help="Display domain and node merit rankings")
    p_rank.add_argument("category", default="best", nargs="?", choices=["best", "worst", "quality", "uptime"])

    # feeds (alias: feed)
    p_feed = subparsers.add_parser("feeds", aliases=["feed"], help="Manage RSS/Atom feed subscriptions")
    p_feed.add_argument(
        "action", default="list", nargs="?", choices=["list", "discover", "inspect", "status", "sentinel"]
    )
    p_feed.add_argument(
        "subaction",
        nargs="?",
        default="list",
        help="Sentinel action (list, enable, disable, set-interval) or target parameter",
    )
    p_feed.add_argument("target", nargs="?", default="", help="Target feed URL, domain, or candidate URL")
    p_feed.add_argument("--interval", type=int, default=300, help="Sentinel polling interval in seconds")

    # seeds
    p_seeds = subparsers.add_parser("seeds", help="Manage and export bootstrap seed nodes")
    p_seeds.add_argument("action", default="list", nargs="?", choices=["list", "generate", "sync"])
    p_seeds.add_argument("--output", "-o", help="Target output file for seeds export")

    # audit-docs
    p_ad = subparsers.add_parser("audit-docs", help="Self-audit documentation and blog articles, minting attestations")
    p_ad.add_argument("--files", nargs="*", help="Specific markdown files to audit or verify differentially")
    p_ad.add_argument(
        "--check",
        action="store_true",
        help="Read-only CI parity gate (content SHA-256, Ed25519 signature, semver & anti-stub checks)",
    )
    p_ad.add_argument(
        "--verify",
        action="store_true",
        help="Explicitly stamp verified_version/last_verified and merge receipts for --files only",
    )
    p_ad.add_argument(
        "--verify-changed",
        action="store_true",
        help="Stamp & re-sign only docs/blogs modified relative to --base or drifted from attestations.json",
    )
    p_ad.add_argument(
        "--verify-all",
        action="store_true",
        help="Full-corpus stamp across all docs/ and blog/ (requires --confirm-full-read)",
    )
    p_ad.add_argument(
        "--confirm-full-read",
        action="store_true",
        help="Explicit safeguard confirming a genuine Full-Read sweep was completed before --verify-all",
    )
    p_ad.add_argument(
        "--impact",
        action="store_true",
        help="List docs/blogs impacted by branch code changes with resolved 4-tier fresh-reader persona",
    )
    p_ad.add_argument(
        "--staleness",
        action="store_true",
        help="Report doc/blog version lag, resolved reader_level, and non-blocking Mk.1 Eyeball advisories",
    )
    p_ad.add_argument(
        "--base",
        default="main",
        help="Git base ref for --impact and --verify-changed diff discovery (default: main)",
    )
    p_ad.add_argument(
        "--update",
        action="store_true",
        help="Deprecated (fails loudly); use --verify --files, --verify-changed, or --verify-all --confirm-full-read",
    )
    p_ad.add_argument(
        "--lens", default="surface", choices=["surface", "focus", "forensic"], help="Information pyramid lens"
    )

    # history
    p_hist = subparsers.add_parser("history", help="Inspect snapshot revision history and score trajectory")
    p_hist.add_argument("url", help="Target URL or SHA-256 hash")
    p_hist.add_argument(
        "--lens", default="surface", choices=["surface", "focus", "forensic"], help="Information pyramid lens"
    )

    # badge
    p_badge = subparsers.add_parser("badge", help="Generate or export SVG and Web Component badges")
    p_badge.add_argument("action", default="export", nargs="?", help="Action ('export') or target badge ID")
    p_badge.add_argument("badge_id", default="", nargs="?", help="Badge ID, domain, or article URL")
    p_badge.add_argument("--output", "-o", help="Target output file path (default stdout)")
    p_badge.add_argument(
        "--modality", "-m", default="node", choices=["node", "publisher", "attestation"], help="Attestation modality"
    )
    p_badge.add_argument(
        "--format", "-f", dest="format", default="svg", choices=["svg", "component", "html"], help="Output format"
    )
    p_badge.add_argument("--node", default="credence-node", help="Node alias or label")
    p_badge.add_argument("--score", default="VERIFIED", help="Metric score or value")
    p_badge.add_argument(
        "--style", default="shield", choices=["glass", "pill", "shield", "meta", "compact"], help="Visual style variant"
    )
    p_badge.add_argument("--theme", default="dark", choices=["dark", "midnight", "light"], help="Theme palette")

    # merit (aliases: leaderboard, bounties)
    p_merit = subparsers.add_parser(
        "merit", aliases=["leaderboard", "bounties"], help="Display node epistemic merit and leaderboards"
    )
    p_merit.add_argument("--category", default="best", choices=["best", "worst", "quality", "uptime"])
    p_merit.add_argument("--export-svg", help="Export merit badge SVG to file path")
    p_merit.add_argument("--mesh", action="store_true", help="Display live Byzantine quorum capacity")

    # tui
    subparsers.add_parser("tui", help="Launch interactive Textual Terminal Dashboard")

    # germinate
    p_germ = subparsers.add_parser("germinate", help="Trigger autonomous node germination")
    p_germ.add_argument("--burst", type=int, default=1, help="Number of items to evaluate")
    p_germ.add_argument("--no-mesh", action="store_true", help="Skip peer mesh synchronization")
    p_germ.add_argument("--profile", default="free", choices=["free", "balanced", "ultra"])

    # init-org
    p_org = subparsers.add_parser("init-org", help="Scaffold new sovereign federation organization")
    p_org.add_argument("name", help="Organization name")
    p_org.add_argument("domain", help="Apex domain name")
    p_org.add_argument("--cloud", default="gcp", choices=["gcp", "cloudflare", "multi-cloud"])
    p_org.add_argument("--output", "-o", help="Target output directory")

    # stats
    p_stats = subparsers.add_parser("stats", help="Display local node and P2P mesh telemetry")
    p_stats.add_argument("--mesh", action="store_true", help="Display whole-mesh topology")

    # domain
    p_dom = subparsers.add_parser("domain", help="Inspect domain intelligence, reputation, and quarantine status")
    p_dom.add_argument(
        "action",
        default="status",
        nargs="?",
        choices=["intel", "status", "history", "entropy", "quarantine", "probe", "appeal", "blacklist"],
        help="Domain action",
    )
    p_dom.add_argument("domain", nargs="?", help="Domain FQDN")
    p_dom.add_argument("--window", help="Historical window")
    p_dom.add_argument("--probation", action="store_true", help="Include probation status")

    # benchmark
    subparsers.add_parser("benchmark", help="Run epistemic benchmark evaluation")

    # replay
    p_replay = subparsers.add_parser(
        "replay",
        help="Replay archived or live cohorts against historical baselines and emit Before/After Delta Reports",
    )
    p_replay.add_argument(
        "--baseline",
        default="web/credence.report/reports.json",
        help="Path to historical baseline JSON (reports.json) or SQLite DB",
    )
    p_replay.add_argument(
        "--domain",
        action="append",
        dest="domains",
        help="Filter replay cohort by domain FQDN (repeatable; omit for all authentic domains)",
    )
    p_replay.add_argument("--urls-file", dest="urls_file", help="Optional newline-delimited cohort URLs file")
    p_replay.add_argument(
        "--source",
        default="auto",
        choices=["snapshots", "live", "auto"],
        help="Snapshot source mode: archived snapshots, live fetch, or auto fallback (default: auto)",
    )
    p_replay.add_argument(
        "--venue",
        default="auto",
        choices=["auto", "agy", "api"],
        help="Execution venue: local Antigravity CLI first (auto), local agy only, or paid API (default: auto)",
    )
    p_replay.add_argument(
        "--profile",
        default="balanced",
        choices=["offline", "free", "economy", "balanced", "ultra"],
        help="Operational cost profile (default: balanced)",
    )
    p_replay.add_argument("--model", default=None, help="Explicit model slug override (e.g. gemini-4-neon)")
    p_replay.add_argument(
        "--max-spend-usd",
        dest="max_spend_usd",
        type=float,
        default=None,
        help="Hard billable USD spend cap (defaults to COST_PROFILES[profile].max_daily_budget_usd)",
    )
    p_replay.add_argument("--limit", type=int, default=None, help="Maximum number of cohort articles to evaluate")
    p_replay.add_argument(
        "--include-synthetic",
        dest="include_synthetic",
        action="store_true",
        help="Opt-in to include synthetic/test fixture URLs and dummy hashes",
    )
    p_replay.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        help="Preview cohort selection, snapshot hit rate, and estimated cost without invoking LLMs ($0.00)",
    )
    p_replay.add_argument("--output", "-o", default=None, help="Path to write structured JSON delta report")
    p_replay.add_argument(
        "--markdown-out", dest="markdown_out", default=None, help="Path to write Markdown delta report"
    )
    p_replay.add_argument(
        "--snapshot-dir", dest="snapshot_dir", default=None, help="Override archived snapshot directory"
    )
    p_replay.add_argument("--json", action="store_true", help="Emit raw JSON report to stdout")

    # mesh
    p_mesh = subparsers.add_parser("mesh", help="Manage P2P mesh peering, gossip, and decentralized submission")
    p_mesh.add_argument(
        "action",
        default="start",
        nargs="?",
        choices=["start", "peers", "health", "discover", "status", "submit", "audit-feed", "feed"],
    )
    p_mesh.add_argument("target", nargs="?", default="", help="Target URL or report JSON file (for submit/feed)")
    p_mesh.add_argument("--port", type=int, default=8765, help="Mesh listen port")
    p_mesh.add_argument("--host", default="0.0.0.0", help="Mesh listen host")  # noqa: S104
    p_mesh.add_argument("--peer", nargs="*", help="Initial peer websocket URL")
    p_mesh.add_argument("--node", help="Target remote mesh node URL (for submit/feed)")
    p_mesh.add_argument("--batch", action="store_true", help="Submit in batch format")
    p_mesh.add_argument("--json", action="store_true", help="Output raw JSON response")
    p_mesh.add_argument("--node-id", "--node-name", dest="node_id", default=None, help="Node alias")
    p_mesh.add_argument("--tier", default="dns-srv", help="Discovery tier")
    p_mesh.add_argument("--org-manifest", help="Path to organization manifest")
    p_mesh.add_argument("--limit", type=int, default=10, help="Maximum articles to audit from feed")
    p_mesh.add_argument("--profile", default="balanced", help="Cost / evaluation profile (balanced, ultra, free)")

    # compare
    p_comp = subparsers.add_parser(
        "compare", help="Compare multi-model evaluation passes and score discrepancies for a URL"
    )
    p_comp.add_argument("url", help="Target URL or content SHA-256")
    p_comp.add_argument("--json", action="store_true", help="Output raw JSON matrix")

    # models
    p_models = subparsers.add_parser(
        "models",
        help="Audit model catalog freshness, sunset dates, pricing parity, or compare passes",
    )
    p_models.add_argument(
        "action",
        default="check",
        nargs="?",
        help="Action: check, list, or a target URL / SHA-256 to compare",
    )
    p_models.add_argument(
        "--live",
        action="store_true",
        help="Query live Gemini API and Antigravity (`agy models`) catalogs to surface newly released or missing models",
    )
    p_models.add_argument(
        "--horizon-days",
        type=int,
        default=30,
        help="Sunset warning horizon in days (default: 30)",
    )
    p_models.add_argument("--json", action="store_true", help="Output raw JSON report")

    # heuristics
    p_heur = subparsers.add_parser("heuristics", help="Manage heuristic calibration benchmark and anchor corpus")
    p_heur.add_argument(
        "action", default="benchmark", nargs="?", choices=["benchmark", "add-corpus-sample", "add-sample"]
    )
    p_heur.add_argument("target", nargs="?", default="", help="Target URL (for add-corpus-sample) or corpus JSON file")
    p_heur.add_argument("--corpus", help="Path to calibration corpus JSON")
    p_heur.add_argument("--json", action="store_true", help="Output raw JSON report")

    # node
    p_node = subparsers.add_parser("node", help="Configure node operational role, exhaustion strategy, and re-scoring")
    p_node.add_argument("action", default="status", nargs="?", choices=["status", "role", "rescore", "sweep"])
    p_node.add_argument("--role", choices=["evaluator", "serving", "hybrid"], help="Node operational role")
    p_node.add_argument(
        "--strategy", choices=["heuristic_fallback", "serving_mode", "defer"], help="Exhaustion strategy"
    )
    p_node.add_argument("--auto-rescore", action="store_true", default=None, help="Enable automatic re-scoring")
    p_node.add_argument("--limit", type=int, default=20, help="Maximum audits to rescore")
    p_node.add_argument("--force", action="store_true", help="Force re-scoring disregarding governor")
    p_node.add_argument("--json", action="store_true", help="Output raw JSON")

    # import
    p_imp = subparsers.add_parser("import", aliases=["import-pack"], help="Import truth attestation pack")
    p_imp.add_argument("source", help="Source JSON pack file path")

    # export-pack
    p_exp_pack = subparsers.add_parser("export-pack", aliases=["export-catalog"], help="Export truth attestation pack")
    p_exp_pack.add_argument("--output", "-o", help="Target output pack file path")

    # digest
    p_dig = subparsers.add_parser("digest", help="Generate or display Morning Epistemic Digest")
    p_dig.add_argument("--hours", type=int, default=24, help="Historical window in hours")

    # rfc
    p_rfc = subparsers.add_parser("rfc", help="Manage standards RFC proposals, synthetic benchmarks, and votes")
    p_rfc.add_argument(
        "action",
        default="list",
        nargs="?",
        choices=["list", "show", "validate", "benchmark", "shadow", "hash", "vote"],
        help="RFC action",
    )
    p_rfc.add_argument("target", nargs="?", default="", help="RFC ID or YAML file path")
    p_rfc.add_argument("--tier", choices=["general", "specialist", "niche"], help="Standard tier filter")
    p_rfc.add_argument("--stage", help="RFC lifecycle stage filter")
    p_rfc.add_argument("--fixtures", help="Path to synthetic benchmark fixtures JSON")
    p_rfc.add_argument("--approve", action="store_true", default=True, help="Vote approval")
    p_rfc.add_argument("--reject", action="store_false", dest="approve", help="Vote rejection")

    # subjects
    p_sub = subparsers.add_parser("subjects", help="List registered domain subjects")
    p_sub.add_argument("action", default="list", nargs="?", choices=["list", "tree", "inspect"])

    # bundle (alias: pack)
    p_bun = subparsers.add_parser("bundle", aliases=["pack"], help="Manage air-gapped truth bundles and packs")
    p_bun.add_argument("action", default="export", nargs="?", choices=["export", "import", "verify", "status"])
    p_bun.add_argument("file", nargs="?", help="Target pack file path")
    p_bun.add_argument("--output", "-o", help="Target output bundle path")
    p_bun.add_argument("--since", help="Export attestations since date")
    p_bun.add_argument("--source", "-s", help="Source bundle path")

    # key
    p_key = subparsers.add_parser("key", help="Manage Ed25519 identity keys, backup, export, and custody")
    p_key.add_argument("action", default="show", nargs="?", choices=["show", "export", "import", "generate"])
    p_key.add_argument("file", nargs="?", default=None, help="Optional positional PEM file path for import/export")
    p_key.add_argument("--key-file", dest="key_file", default=None, help="Target key file path")
    p_key.add_argument("--out", "-o", default=None, help="Output file for key export")
    p_key.add_argument("--in", "-i", dest="in_file", default=None, help="Input file for key import")
    p_key.add_argument("--force", "-f", action="store_true", help="Force overwrite on key generate")

    # worker
    p_worker = subparsers.add_parser("worker", help="Launch distributed volunteer worker daemon")
    p_worker.add_argument("--node", default="https://credence.run", help="Target coordinator node URL")
    p_worker.add_argument("--model", default="google/gemini-4-hydrogen", help="Model slug or URI")
    p_worker.add_argument("--api-base", default=None, help="Custom API base URL for OpenAI-compatible models")
    p_worker.add_argument("--api-key", default=None, help="Custom API key")
    p_worker.add_argument("--key-file", dest="key_file", default=None, help="Custom Ed25519 worker key file path")
    p_worker.add_argument("--affinity", default=None, help="Self-serve client affinity filter")
    p_worker.add_argument("--concurrency", type=int, default=1, help="Evaluation concurrency (1-3)")
    p_worker.add_argument("--continuous", action="store_true", default=True, help="Poll continuously")
    p_worker.add_argument("--once", action="store_true", default=False, help="Process a single poll cycle and exit")
    p_worker.add_argument("--max-jobs", type=int, default=None, help="Maximum jobs to complete before stopping")
    p_worker.add_argument(
        "--no-fetch",
        action="store_true",
        default=False,
        help="Skip URL-only jobs lacking coordinator-captured text instead of making direct outbound HTTP fetches",
    )

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    from credence.cli.dispatch import dispatch_command

    dispatch_command(args)


__all__ = [
    "cli_audit",
    "cli_audit_docs",
    "cli_badge_export",
    "cli_benchmark",
    "cli_boredom",
    "cli_browse_audits",
    "cli_db_clean",
    "cli_domain",
    "cli_expand_roots",
    "cli_export_catalog",
    "cli_export_report",
    "cli_feeds",
    "cli_germinate",
    "cli_health",
    "cli_identity",
    "cli_init_org",
    "cli_leaderboard",
    "cli_lookup",
    "cli_merit",
    "cli_org_init",
    "cli_profile",
    "cli_quota",
    "cli_rank",
    "cli_rankings",
    "cli_report_view",
    "cli_roots",
    "cli_seeds",
    "cli_stats",
    "cli_subjects",
    "cli_taxonomy",
    "cli_verify_file",
    "main",
    "render_audit_report",
    "report_to_markdown",
]


if __name__ == "__main__":
    main()
