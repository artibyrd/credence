"""CLI Command Dispatcher for Credence.

Executes parsed CLI subcommands and dispatches to subsystem operations.
Adheres to the 1,000-LOC anti-god-file safety rail (~500 LOC soft decomposition trigger).
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from rich.console import Console

from credence.cli.commands.analytics import (
    cli_badge_export,
    cli_merit,
    run_rankings_command,
)
from credence.cli.commands.audit import (
    cli_audit,
    cli_browse_audits,
    cli_export_report,
    cli_report_view,
)
from credence.cli.commands.boredom import run_boredom_command
from credence.cli.commands.db import (
    run_db_backup_command,
    run_db_export_pack_command,
    run_db_import_pack_command,
    run_db_init_command,
    run_db_migrate_command,
    run_db_restore_command,
    run_db_status_command,
)
from credence.cli.commands.docs_audit import cli_audit_docs
from credence.cli.commands.feeds import run_feeds_list_command, run_sifter_command
from credence.cli.commands.quota import run_quota_command
from credence.cli.commands.roots import run_roots_command
from credence.cli.commands.server import run_server_command
from credence.cli.commands.taxonomies import run_taxonomy_list_command
from credence.cli.commands.verify import run_verify_command
from credence.cli.helpers import (
    cli_germinate,
    cli_identity,
    cli_init_org,
    cli_seeds,
    cli_stats,
)
from credence.pipeline.benchmark import run_benchmark as cli_benchmark

console = Console()


def dispatch_command(args: argparse.Namespace) -> None:
    """Execute the parsed CLI command."""
    if args.command in ("check", "audit"):
        res = asyncio.run(cli_audit(args.url, profile=args.profile, output_format=args.format))
        sys.exit(0 if res is not None else 1)
    elif args.command == "evaluate":
        eval_text = args.text
        if eval_text is None or eval_text == "-":
            eval_text = "" if sys.stdin.isatty() else sys.stdin.read().strip()
        if not eval_text:
            console.print("[bold red]❌ Error:[/bold red] Provide text as an argument or pipe content via stdin.")
            sys.exit(2)
        asyncio.run(cli_audit(eval_text, profile=args.profile, output_format=args.format))
    elif args.command in ("report", "lookup"):
        asyncio.run(cli_report_view(args.identifier, output_format=args.format))
    elif args.command == "browse":
        asyncio.run(cli_browse_audits(limit=args.limit, output_format=args.format))
    elif args.command in ("export", "export-report", "export-analytics"):
        asyncio.run(cli_export_report(args.identifier, output_path=args.output))
    elif args.command == "badge":
        target_badge = (
            args.badge_id if args.badge_id else args.action if args.action != "export" else "verified_auditor"
        )
        cli_badge_export(
            badge_id=target_badge,
            output_path=args.output,
            node=args.node,
            score=args.score,
            style=args.style,
            theme=args.theme,
            modality=getattr(args, "modality", "node"),
            format_type=getattr(args, "format", "svg"),
        )
    elif args.command in ("merit", "leaderboard", "bounties"):
        asyncio.run(
            cli_merit(
                export_svg=args.export_svg,
                category=args.category,
                mesh=getattr(args, "mesh", False),
            )
        )
    elif args.command == "verify":
        sys.exit(run_verify_command([args.file]))
    elif args.command == "identity":
        cli_identity(action=args.action, key_path=args.key_path)
    elif args.command == "key":
        from credence.cli.commands.identity import (
            run_key_export_command,
            run_key_generate_command,
            run_key_import_command,
            run_key_show_command,
        )

        if args.action == "show":
            sys.exit(run_key_show_command(getattr(args, "key_file", None)))
        elif args.action == "export":
            out_path = getattr(args, "out", None) or getattr(args, "file", None)
            sys.exit(run_key_export_command(out_path, getattr(args, "key_file", None)))
        elif args.action == "import":
            in_path = getattr(args, "in_file", None) or getattr(args, "file", None)
            sys.exit(run_key_import_command(in_path, getattr(args, "key_file", None)))
        elif args.action == "generate":
            sys.exit(run_key_generate_command(getattr(args, "force", False), getattr(args, "key_file", None)))
        else:
            sys.exit(run_key_show_command(getattr(args, "key_file", None)))
    elif args.command == "worker":
        from credence.worker.daemon import run_worker_daemon

        run_continuous = False if getattr(args, "once", False) else args.continuous
        asyncio.run(
            run_worker_daemon(
                node_url=args.node,
                model=args.model,
                api_base=args.api_base,
                api_key=args.api_key,
                affinity=args.affinity,
                concurrency=args.concurrency,
                continuous=run_continuous,
                max_jobs=getattr(args, "max_jobs", None),
                key_file=getattr(args, "key_file", None),
                no_fetch=getattr(args, "no_fetch", False),
            )
        )
    elif args.command in ("serve", "server"):
        effective_transport = "stdio" if getattr(args, "mcp", False) else args.transport
        run_server_command(
            transport=effective_transport,
            host=args.host,
            port=args.port,
            name=getattr(args, "name", None),
        )
    elif args.command in ("quota", "cost", "profile", "governor"):
        asyncio.run(run_quota_command()) if asyncio.iscoroutinefunction(run_quota_command) else run_quota_command()
    elif args.command == "db":
        if args.action == "init":
            code = asyncio.run(run_db_init_command())
        elif args.action == "migrate":
            code = asyncio.run(run_db_migrate_command())
        elif args.action == "backup":
            code = asyncio.run(run_db_backup_command(output_path=args.output))
        elif args.action == "restore":
            if not args.source:
                print("❌ --source required for db restore")
                sys.exit(1)
            code = asyncio.run(run_db_restore_command(source_path=args.source, force=args.force))
        elif args.action == "export-pack":
            code = asyncio.run(run_db_export_pack_command(output_path=args.output))
        elif args.action == "import-pack":
            if not args.source:
                print("❌ --source required for db import-pack")
                sys.exit(1)
            code = asyncio.run(run_db_import_pack_command(input_source=args.source))
        else:
            code = run_db_status_command()
        sys.exit(code if isinstance(code, int) else 0)
    elif args.command == "taxonomies":
        run_taxonomy_list_command(domain=args.domain)
    elif args.command == "roots":
        run_roots_command(action=args.action)
    elif args.command == "sifter":
        asyncio.run(run_sifter_command(burst=args.burst))
    elif args.command == "boredom":
        asyncio.run(run_boredom_command(force=args.force))
    elif args.command == "rankings":
        asyncio.run(run_rankings_command(category=args.category))
    elif args.command in ("feeds", "feed"):
        if args.action == "sentinel":
            from credence.cli.commands.feeds import run_feeds_sentinel_command

            act = args.subaction or "list"
            tgt = args.target if args.target else None
            asyncio.run(
                run_feeds_sentinel_command(
                    action=act,
                    target=tgt,
                    interval=getattr(args, "interval", 300),
                )
            )
        else:
            asyncio.run(run_feeds_list_command())
    elif args.command == "seeds":
        asyncio.run(cli_seeds(action=args.action, output_path=args.output))
    elif args.command == "audit-docs":
        code = cli_audit_docs(
            files=args.files,
            check_only=args.check,
            update=args.update,
            verify=args.verify,
            verify_changed=args.verify_changed,
            verify_all=args.verify_all,
            confirm_full_read=args.confirm_full_read,
            impact=args.impact,
            staleness=args.staleness,
            base_ref=args.base,
            lens=args.lens,
        )
        sys.exit(code)
    elif args.command == "history":

        async def _run_hist() -> None:
            from credence.db import get_async_session, init_db
            from credence.ingestion.temporal import get_url_revision_history

            await init_db()
            async with get_async_session() as s:
                snaps = await get_url_revision_history(s, args.url)
                if not snaps:
                    console.print(f"[yellow]No historical snapshots recorded for: {args.url}[/yellow]")
                    return
                console.print(f"[bold cyan]Snapshot Revision History for {args.url}:[/bold cyan]")
                for snap in snaps:
                    console.print(f"  • {snap.captured_at.isoformat()} | SHA: {snap.content_sha256[:12]}...")

        asyncio.run(_run_hist())
    elif args.command == "tui":
        from credence.tui.app import run_tui

        run_tui()
    elif args.command == "germinate":
        asyncio.run(cli_germinate(burst=args.burst, no_mesh=args.no_mesh, profile=args.profile))
    elif args.command == "init-org":
        cli_init_org(name=args.name, domain=args.domain, cloud=args.cloud, output_dir=args.output)
    elif args.command == "stats":
        cli_stats(mesh=args.mesh)
    elif args.command == "domain":
        from credence.cli.helpers import cli_domain

        asyncio.run(cli_domain(action=args.action, domain=args.domain))
    elif args.command == "benchmark":
        asyncio.run(cli_benchmark())
    elif args.command == "replay":
        from credence.cli.commands.replay import run_replay_command

        code = asyncio.run(
            run_replay_command(
                baseline=getattr(args, "baseline", None),
                domains=getattr(args, "domains", None),
                urls_file=getattr(args, "urls_file", None),
                source=getattr(args, "source", "auto"),
                venue=getattr(args, "venue", "auto"),
                profile=getattr(args, "profile", "balanced"),
                model=getattr(args, "model", None),
                max_spend_usd=getattr(args, "max_spend_usd", None),
                limit=getattr(args, "limit", None),
                include_synthetic=getattr(args, "include_synthetic", False),
                dry_run=getattr(args, "dry_run", False),
                output=getattr(args, "output", None),
                markdown_out=getattr(args, "markdown_out", None),
                snapshot_dir=getattr(args, "snapshot_dir", None),
                json_output=getattr(args, "json", False),
            )
        )
        sys.exit(code)
    elif args.command == "mesh":
        if args.action == "submit":
            from credence.cli.commands.mesh import run_mesh_submit_command

            code = asyncio.run(
                run_mesh_submit_command(
                    target=args.target,
                    node=getattr(args, "node", None),
                    batch=getattr(args, "batch", False),
                    json_output=getattr(args, "json", False),
                )
            )
            sys.exit(code)
        elif args.action in ("audit-feed", "feed"):
            from credence.cli.commands.mesh import run_mesh_audit_feed_command

            code = asyncio.run(
                run_mesh_audit_feed_command(
                    feed_or_domain=args.target,
                    node=getattr(args, "node", None),
                    limit=getattr(args, "limit", 10),
                    profile=getattr(args, "profile", "balanced"),
                    json_output=getattr(args, "json", False),
                )
            )
            sys.exit(code)
        elif args.action in ("peers", "health", "status"):
            cli_stats(mesh=True)
        else:
            console.print(f"[bold cyan]🌐 Starting Credence Mesh Node on port {args.port}...[/bold cyan]")
    elif args.command == "compare":
        from credence.cli.commands.compare import run_model_compare_command

        code = asyncio.run(run_model_compare_command(url=args.url, json_output=getattr(args, "json", False)))
        sys.exit(code)
    elif args.command == "models":
        action = getattr(args, "action", "check") or "check"
        if action == "check":
            from credence.cli.commands.models import run_models_check_command

            code = asyncio.run(
                run_models_check_command(
                    live=getattr(args, "live", False),
                    horizon_days=getattr(args, "horizon_days", 30),
                    json_output=getattr(args, "json", False),
                )
            )
        elif action == "list":
            from credence.cli.commands.models import run_models_list_command

            code = run_models_list_command(json_output=getattr(args, "json", False))
        else:
            from credence.cli.commands.compare import run_model_compare_command

            code = asyncio.run(run_model_compare_command(url=action, json_output=getattr(args, "json", False)))
        sys.exit(code)
    elif args.command == "heuristics":
        from credence.cli.commands.heuristics import (
            run_heuristics_add_sample_command,
            run_heuristics_benchmark_command,
        )

        if args.action in ("add-corpus-sample", "add-sample"):
            code = asyncio.run(
                run_heuristics_add_sample_command(
                    url=args.target,
                    json_output=getattr(args, "json", False),
                )
            )
        else:
            code = asyncio.run(
                run_heuristics_benchmark_command(
                    corpus=getattr(args, "corpus", None),
                    json_output=getattr(args, "json", False),
                )
            )
        sys.exit(code)
    elif args.command == "node":
        from credence.cli.commands.node import (
            run_node_rescore_command,
            run_node_role_command,
        )

        if args.action in ("rescore", "sweep"):
            code = asyncio.run(
                run_node_rescore_command(
                    limit=getattr(args, "limit", 20),
                    force=getattr(args, "force", False),
                    json_output=getattr(args, "json", False),
                )
            )
        else:
            code = asyncio.run(
                run_node_role_command(
                    role=getattr(args, "role", None),
                    strategy=getattr(args, "strategy", None),
                    auto_rescore=getattr(args, "auto_rescore", None),
                    json_output=getattr(args, "json", False),
                )
            )
        sys.exit(code)
    elif args.command in ("import", "import-pack"):
        code = asyncio.run(run_db_import_pack_command(input_source=args.source))
        sys.exit(code if isinstance(code, int) else 0)
    elif args.command in ("export-pack", "export-catalog"):
        code = asyncio.run(run_db_export_pack_command(output_path=args.output))
        sys.exit(code if isinstance(code, int) else 0)
    elif args.command == "digest":

        async def _run_digest() -> None:
            from credence.db import get_async_session, init_db
            from credence.feeds.digest import generate_morning_digest, render_digest_terminal

            await init_db()
            async with get_async_session() as s:
                d = await generate_morning_digest(s, timeframe_hours=getattr(args, "hours", 24))
                render_digest_terminal(d)

        asyncio.run(_run_digest())
    elif args.command in ("bundle", "pack"):
        if args.action == "import":
            code = asyncio.run(run_db_import_pack_command(input_source=args.file or args.source))
        else:
            code = asyncio.run(run_db_export_pack_command(output_path=args.output or args.file))
        sys.exit(code if isinstance(code, int) else 0)
    elif args.command == "rfc":
        from credence.cli.commands.rfc import (
            run_rfc_benchmark_command,
            run_rfc_hash_command,
            run_rfc_list_command,
            run_rfc_show_command,
            run_rfc_validate_command,
            run_rfc_vote_command,
        )

        if args.action == "show":
            code = run_rfc_show_command(rfc_id=args.target or "RFC-001")
        elif args.action == "validate":
            code = run_rfc_validate_command(yaml_path=args.target)
        elif args.action == "hash":
            code = run_rfc_hash_command(yaml_path=args.target)
        elif args.action == "benchmark":
            code = run_rfc_benchmark_command(yaml_path=args.target, fixtures_path=args.fixtures)
        elif args.action == "vote":
            code = run_rfc_vote_command(rfc_id=args.target or "RFC-001", approve=args.approve)
        else:
            code = run_rfc_list_command(tier=args.tier, stage=args.stage)
        sys.exit(code)
    elif args.command == "subjects":
        console.print(
            "[bold cyan]🧠 Registered Domain Subjects:[/bold cyan] technology, politics, health, finance, science, culture"
        )
