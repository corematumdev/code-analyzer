"""``code-analyzer synthesize`` command — T094.

Runs the synthesis stage against an enriched graph, producing hierarchical
Markdown documentation under ``output/docs/``:

  code-analyzer synthesize [options]

Exit codes
----------
0  Synthesis completed successfully.
1  Hard failure — unexpected exception, missing stores, LLM authentication
   error, or persistent network failure.
2  Cost-budget abort — partial output preserved; re-run with a higher
   ``--max-cost`` or without the flag to continue.
4  Audit-failure block — the most-recent audit report is classified FAILED
   and ``--force`` was not supplied.  Run ``code-analyzer audit`` to review
   the report; re-run with ``--force`` to override.

See ``contracts/cli-commands.md §4`` for the full flag specification.
"""

from __future__ import annotations

import traceback
from pathlib import Path
from typing import Annotated

import typer

from code_analyzer.cli.common import (
    ConfigOption,
    OutputDirOption,
    VerboseFlag,
    VVerboseFlag,
    load_graph_store,
    verbosity_level,
)
from code_analyzer.config import load_config
from code_analyzer.graph.spec_store import FilesystemSpecStore
from code_analyzer.graph.summary_store import FilesystemSummaryStore
from code_analyzer.llm.client import LLMAuthError, LLMClient, LLMConnectionError
from code_analyzer.logging_config import configure_logging, new_run_id
from code_analyzer.reporting.cost_tracker import CostTracker
from code_analyzer.reporting.reports import write_synthesis_report
from code_analyzer.synthesis.synthesizer import (
    AuditFailureBlocksSynthesisError,
    SynthesisBudgetExceededError,
    Synthesizer,
)


def synthesize(
    max_cost: Annotated[
        float | None,
        typer.Option(
            "--max-cost",
            help=(
                "Abort cleanly when running USD cost would exceed this value "
                "(FR-025). Partial output is preserved on disk; re-run to continue."
            ),
            metavar="USD",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help=(
                "Project synthesis cost without making LLM calls (FR-024). "
                "No summaries or documents are written."
            ),
            is_flag=True,
        ),
    ] = False,
    module: Annotated[
        str | None,
        typer.Option(
            "--module",
            help=(
                "Restrict synthesis to modules whose Maven coordinate contains "
                "this substring. The system overview is always regenerated."
            ),
            metavar="SUBSTRING",
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help=(
                "Two effects: (a) regenerate all summaries ignoring the cache; "
                "(b) override an audit-failure block (FR-010)."
            ),
            is_flag=True,
        ),
    ] = False,
    output_dir: OutputDirOption = Path("output"),
    config_path: ConfigOption = Path("config.toml"),
    verbose: VerboseFlag = False,
    very_verbose: VVerboseFlag = False,
) -> None:
    """Synthesise hierarchical Markdown documentation from enriched specs."""

    # --- Logging setup ---
    configure_logging(
        level=verbosity_level(verbose, very_verbose),
        output_dir=output_dir,
    )
    from structlog.contextvars import bind_contextvars

    bind_contextvars(
        run_id=new_run_id(),
        stage="synthesize",
        dry_run=dry_run,
    )

    # --- Config + stores ---
    config = load_config(config_path)
    graph_store = load_graph_store(config, output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)
    summary_store = FilesystemSummaryStore(output_root=output_dir)

    pricing = config.cost.pricing_for(config.llm.anthropic.model)
    llm_client = LLMClient(config=config.llm, cost_pricing=pricing)
    cost_tracker = CostTracker(max_cost_usd=max_cost)

    synthesizer = Synthesizer(
        graph_store=graph_store,
        spec_store=spec_store,
        summary_store=summary_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=config.synthesis,
        output_root=output_dir,
    )

    # --- Run synthesis ---
    action = "dry-run synthesis" if dry_run else "synthesis"
    typer.echo(f"Starting {action} — reading enriched specs from graph ...")
    typer.echo(f"  Output dir: {output_dir}  |  Model: {config.llm.anthropic.model}")
    typer.echo("")

    report = None
    try:
        report = synthesizer.synthesize(
            dry_run=dry_run,
            max_cost=max_cost,
            module_filter=module,
            force=force,
            ignore_audit_failure=force,
        )

    except AuditFailureBlocksSynthesisError as exc:
        typer.echo(
            "Synthesis blocked: the most recent audit report is classified FAILED.",
            err=True,
        )
        typer.echo(
            f"  Report: {exc}",
            err=True,
        )
        typer.echo(
            "  Run 'code-analyzer audit' to review the findings. "
            "Use --force to override the block.",
            err=True,
        )
        raise typer.Exit(code=4) from exc

    except SynthesisBudgetExceededError as exc:
        report = exc.partial_report
        if report is not None:
            _print_summary(report, dry_run=False)
        typer.echo(
            f"\nCost budget ${max_cost:.4f} reached after "
            f"${cost_tracker.total_usd():.4f} spent.",
            err=True,
        )
        typer.echo(
            "  Partial output has been preserved on disk.",
            err=True,
        )
        typer.echo(
            "  Re-run with a higher --max-cost or without the flag to continue.",
            err=True,
        )
        raise typer.Exit(code=2) from exc

    except LLMAuthError as exc:
        typer.echo(f"Authentication error: {exc}", err=True)
        typer.echo(
            "Hint: Check that the ANTHROPIC_API_KEY environment variable is set correctly.",
            err=True,
        )
        raise typer.Exit(code=1) from exc

    except LLMConnectionError as exc:
        typer.echo(
            f"Persistent network error after retries: {exc}",
            err=True,
        )
        typer.echo(
            "Hint: Check your internet connection and Anthropic API status.",
            err=True,
        )
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc

    except Exception as exc:  # noqa: BLE001 -- CLI top-level handler; converts any untyped error to exit(1)
        typer.echo(f"Unexpected error during synthesis: {exc}", err=True)
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc

    # --- Write report and print summary ---
    if not dry_run and report is not None:
        report_path = write_synthesis_report(report, output_dir)
        _print_summary(report, dry_run=False)
        typer.echo(f"Synthesis report: {report_path}")
        if report.reference_lint_count > 0:
            typer.echo(
                f"  Warning: {report.reference_lint_count} unresolved FQN "
                "reference(s) found in generated documents (see report).",
                err=True,
            )
    elif dry_run and report is not None:
        _print_dry_run_summary(report)

    raise typer.Exit(code=0)


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _print_summary(report: object, *, dry_run: bool = False) -> None:
    """Print a one-line synthesis summary to stdout."""
    from code_analyzer.reporting.reports import SynthesisReportData

    if not isinstance(report, SynthesisReportData):
        return

    label = "Dry-run projection" if dry_run else "Synthesis complete"
    total_summaries = sum(ls.count for ls in report.level_summaries)
    typer.echo(
        f"{label} — "
        f"{total_summaries} synthesis unit(s) across "
        f"{len(report.level_summaries)} level(s)."
    )
    if report.total_cost_usd > 0:
        typer.echo(
            f"  Cost: ${report.total_cost_usd:.4f} USD  "
            f"({report.total_tokens_prompt + report.total_tokens_response:,} tokens)"
        )
    if report.subsystem_level_active:
        typer.echo("  Subsystem-level synthesis was active.")


def _print_dry_run_summary(report: object) -> None:
    """Print a dry-run cost projection summary."""
    from code_analyzer.reporting.reports import SynthesisReportData

    if not isinstance(report, SynthesisReportData):
        return

    total_summaries = sum(ls.count for ls in report.level_summaries)
    typer.echo(
        f"Dry-run complete — {total_summaries} synthesis unit(s) classified."
    )
    if report.projected_cost_usd is not None:
        typer.echo(
            f"  Projected cost: ${report.projected_cost_usd:.4f} USD"
        )
    typer.echo("  No summaries or documents were written (dry run).")
