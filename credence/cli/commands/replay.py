"""CLI Longitudinal Audit Replay Command Handler for Credence.

Domain-agnostic entrypoint for `credence replay`, supporting archived snapshot
replay, live SSRF-safe re-fetch, local-first Antigravity execution (`--venue auto`),
profile-derived USD spend caps, and structured JSON/Markdown Delta Reports.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

from rich.console import Console
from rich.table import Table

from credence.pipeline.replay import (
    SpendCapExceededError,
    render_replay_markdown,
    run_longitudinal_replay,
)

console = Console()


async def run_replay_command(
    *,
    baseline: Optional[str] = None,
    domains: Optional[List[str]] = None,
    urls_file: Optional[str] = None,
    source: str = "auto",
    venue: str = "auto",
    profile: str = "balanced",
    model: Optional[str] = None,
    max_spend_usd: Optional[float] = None,
    limit: Optional[int] = None,
    include_synthetic: bool = False,
    dry_run: bool = False,
    output: Optional[str] = None,
    markdown_out: Optional[str] = None,
    snapshot_dir: Optional[str] = None,
    json_output: bool = False,
) -> int:
    """Execute `credence replay` and emit terminal summary plus optional JSON/Markdown reports."""
    baseline_path = Path(baseline) if baseline else None
    urls_path = Path(urls_file) if urls_file else None
    snap_path = Path(snapshot_dir) if snapshot_dir else None

    try:
        result = await run_longitudinal_replay(
            baseline_path=baseline_path,
            urls_file=urls_path,
            domains=domains,
            source_mode=source,
            venue=venue,
            profile=profile,
            model_override=model,
            max_spend_usd=max_spend_usd,
            limit=limit,
            include_synthetic=include_synthetic,
            dry_run=dry_run,
            snapshot_dir=snap_path,
        )
    except SpendCapExceededError as exc:
        if json_output:
            print(json.dumps({"error": "SPEND_CAP_EXCEEDED", "message": str(exc)}, indent=2))
        else:
            console.print(f"[bold red]🛑 Spend Cap Guard:[/bold red] {exc}")
        return 2
    except (FileNotFoundError, ValueError) as exc:
        if json_output:
            print(json.dumps({"error": "INVALID_REPLAY_ARGS", "message": str(exc)}, indent=2))
        else:
            console.print(f"[bold red]❌ Replay Error:[/bold red] {exc}")
        return 1

    payload = result.to_dict()
    markdown_text = render_replay_markdown(result)

    if output:
        out_path = Path(output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if markdown_out:
        md_path = Path(markdown_out)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(markdown_text, encoding="utf-8")

    if json_output:
        print(json.dumps(payload, indent=2))
        return 0

    mode_badge = "DRY-RUN" if result.dry_run else "LIVE REPLAY"
    console.print(f"\n[bold cyan]🔁 Credence Longitudinal Audit Replay ({mode_badge})[/bold cyan]")
    console.print(
        f"[dim]Profile: {result.profile.upper()} | Model: {result.resolved_model} | "
        f"Venue: {result.venue} -> {result.resolved_venue} | Source: {result.source_mode}[/dim]"
    )
    console.print(
        f"Cohort: [bold]{result.selected_count}[/bold] selected "
        f"({result.filtered_synthetic_count} synthetic filtered of {result.total_baseline_records}) | "
        f"Snapshot Hits: [bold]{result.snapshot_hit_count}/{result.selected_count}[/bold] | "
        f"Evaluated: [bold]{result.evaluated_count}[/bold] OK / [bold]{result.failed_count}[/bold] Failed"
    )
    est = result.cost_estimate
    console.print(
        f"Cost Estimate: [bold]${est.per_article_api_equivalent_usd:.4f}/art[/bold] "
        f"(API-eq: ${est.total_api_equivalent_est_usd:.4f}, Billable Est: ${est.billable_est_usd:.4f}, "
        f"Cap: ${est.max_spend_usd:.2f})"
    )
    if not result.dry_run:
        console.print(
            f"Actual Spend: [bold]${result.actual_billable_spend_usd:.4f}[/bold] billable "
            f"(${result.api_equivalent_spend_usd:.4f} API-eq) | "
            f"Grounding G: [bold]{result.overall_grounding_rate}[/bold] | "
            f"Spearman ρ: [bold]{result.overall_spearman_rho}[/bold] | "
            f"Mk1 Flagged: [bold]{result.flagged_count}[/bold]"
        )
        if result.budget_halted:
            console.print("[bold yellow]⚠️ Replay halted early upon reaching --max-spend-usd ceiling.[/bold yellow]")

    if result.domain_aggregates:
        dom_table = Table(title="Per-Domain Longitudinal Summary")
        dom_table.add_column("Domain", style="cyan")
        dom_table.add_column("N (OK/Fail)", justify="center")
        dom_table.add_column("Old DCI", justify="right")
        dom_table.add_column("New DCI", justify="right")
        dom_table.add_column("H_penalized (MATTR)", justify="right")
        dom_table.add_column("C_top3", justify="right")
        dom_table.add_column("Astroturf", justify="center")
        dom_table.add_column("Spearman ρ", justify="right")
        for dom in result.domain_aggregates:
            dom_table.add_row(
                dom.domain,
                f"{dom.article_count} ({dom.evaluated_count}/{dom.failed_count})",
                f"{dom.old_dci:.1f}" if dom.old_dci is not None else "—",
                f"{dom.new_dci:.1f}" if dom.new_dci is not None else "—",
                f"{dom.h_penalized:.3f} ({dom.mattr:.3f})",
                f"{dom.c_top3:.3f}",
                "[red]FLAGGED[/red]" if dom.is_astroturf_flagged else "[green]Clear[/green]",
                f"{dom.spearman_rho:.4f}" if dom.spearman_rho is not None else "—",
            )
        console.print(dom_table)

    if output:
        console.print(f"[green]✅ JSON delta report written to {output}[/green]")
    if markdown_out:
        console.print(f"[green]✅ Markdown delta report written to {markdown_out}[/green]")

    return 0


__all__ = ["run_replay_command"]
