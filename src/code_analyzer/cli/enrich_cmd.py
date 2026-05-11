"""``code-analyzer enrich`` command — T069.

Runs the enrichment stage against a previously-scanned graph:

  code-analyzer enrich [options]

Exit codes
----------
0  Enrichment completed successfully; embedded audit passed (or was skipped).
1  Hard failure — authentication error, persistent network failure,
   malformed graph, or unexpected exception.
2  Cost-budget abort — partial work preserved; some methods remain unenriched.
   Re-run with the same flags after raising ``--max-cost`` or without the flag.
3  Audit failed — one or more confidence thresholds not met (FR-010).
   Re-run ``code-analyzer audit`` to inspect the audit report.

See ``contracts/cli-commands.md §2`` for the full flag specification.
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
from code_analyzer.enrichment.enricher import BudgetExceededError, Enricher
from code_analyzer.graph.source_store import FilesystemSourceStore
from code_analyzer.graph.spec_store import FilesystemSpecStore
from code_analyzer.llm.client import LLMAuthError, LLMClient, LLMConnectionError
from code_analyzer.logging_config import configure_logging, new_run_id
from code_analyzer.reporting.cost_tracker import CostTracker
from code_analyzer.reporting.reports import write_enrichment_report


def enrich(
    audit_ratio: Annotated[
        float,
        typer.Option(
            "--audit-ratio",
            help=(
                "Fraction of fresh specs to audit after enrichment (FR-009). "
                "Set to 0.0 to disable the embedded audit."
            ),
            min=0.0,
            max=1.0,
            metavar="FLOAT",
            show_default="0.10",
        ),
    ] = 0.10,
    audit_warn_threshold: Annotated[
        float,
        typer.Option(
            "--audit-warn-threshold",
            help="Warn when audit pass-rate drops below this fraction (FR-010).",
            min=0.0,
            max=1.0,
            metavar="FLOAT",
            show_default="0.90",
        ),
    ] = 0.90,
    audit_fail_threshold: Annotated[
        float,
        typer.Option(
            "--audit-fail-threshold",
            help="Fail (exit 3) when audit pass-rate drops below this fraction (FR-010).",
            min=0.0,
            max=1.0,
            metavar="FLOAT",
            show_default="0.80",
        ),
    ] = 0.80,
    no_audit: Annotated[
        bool,
        typer.Option(
            "--no-audit",
            help="Skip the embedded audit phase entirely.",
            is_flag=True,
        ),
    ] = False,
    max_cost: Annotated[
        float | None,
        typer.Option(
            "--max-cost",
            help=(
                "Abort cleanly when running USD cost would exceed this value "
                "(FR-025). Partial work is preserved; re-run to continue."
            ),
            metavar="USD",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help=(
                "Classify all methods and project cost without making LLM calls "
                "(FR-024). No specs are written."
            ),
            is_flag=True,
        ),
    ] = False,
    module: Annotated[
        str | None,
        typer.Option(
            "--module",
            help=(
                "Restrict enrichment to modules whose Maven coordinate "
                "(groupId:artifactId:version) contains this substring. "
                "Cross-module callees are still included in prompts."
            ),
            metavar="SUBSTRING",
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help=(
                "Regenerate all specs ignoring the cache. "
                "Use after bumping the prompt template version."
            ),
            is_flag=True,
        ),
    ] = False,
    output_dir: OutputDirOption = Path("output"),
    config_path: ConfigOption = Path("config.toml"),
    verbose: VerboseFlag = False,
    very_verbose: VVerboseFlag = False,
) -> None:
    """Enrich method nodes with grounded MethodSpecs via the Anthropic API."""

    # --- Logging setup ---
    configure_logging(
        level=verbosity_level(verbose, very_verbose),
        output_dir=output_dir,
    )
    from structlog.contextvars import bind_contextvars

    bind_contextvars(
        run_id=new_run_id(),
        stage="enrich",
        dry_run=dry_run,
    )

    # --- Config + stores ---
    config = load_config(config_path)
    graph_store = load_graph_store(config, output_dir)
    source_store = FilesystemSourceStore(output_root=output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)

    pricing = config.cost.pricing_for(config.llm.anthropic.model)
    llm_client = LLMClient(config=config.llm, cost_pricing=pricing)
    cost_tracker = CostTracker(max_cost_usd=max_cost)

    enricher = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=config.enrichment,
        cost_config=config.cost,
    )

    # --- Run enrichment ---
    action = "dry-run enrichment" if dry_run else "enrichment"
    typer.echo(f"Starting {action} — loading methods from graph ...")
    typer.echo(f"  Output dir: {output_dir}  |  Model: {config.llm.anthropic.model}")
    typer.echo("")

    report = None
    try:
        report = enricher.enrich(
            dry_run=dry_run,
            max_cost=max_cost,
            module_filter=module,
            force=force,
        )
    except BudgetExceededError as exc:
        report = exc.partial_report
        _print_summary(report, dry_run=dry_run, output_dir=output_dir)
        typer.echo(
            f"\nCost budget ${max_cost:.4f} reached after ${cost_tracker.total_usd():.4f} spent.",
            err=True,
        )
        typer.echo(
            f"  {exc.methods_remaining} method(s) remain unenriched. "
            "Partial work has been preserved.",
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
            f"Persistent network error after {3} retries: {exc}",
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
        typer.echo(f"Unexpected error during enrichment: {exc}", err=True)
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc

    # --- Write enrichment report ---
    if not dry_run and report is not None:
        report_path = write_enrichment_report(report, output_dir)
        _print_summary(report, dry_run=False, output_dir=output_dir)
        typer.echo(f"Enrichment report: {report_path}")
    else:
        _print_dry_run_summary(report)

    # --- Failures summary ---
    if report and report.failures:
        typer.echo(
            f"\nWarning: {len(report.failures)} method(s) failed enrichment:",
            err=True,
        )
        for failure in report.failures[:10]:
            typer.echo(f"  • {failure.method_fqn}: {failure.reason}", err=True)
        if len(report.failures) > 10:
            typer.echo(
                f"  … and {len(report.failures) - 10} more. See the report for details.",
                err=True,
            )

    # --- Embedded audit phase ---
    if not dry_run and not no_audit and audit_ratio > 0.0 and report and report.fresh > 0:
        audit_exit_code = _run_embedded_audit(
            config=config,
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=llm_client,
            cost_tracker=cost_tracker,
            output_dir=output_dir,
            fresh_method_ids=report.fresh_method_ids,
            audit_ratio=audit_ratio,
            warn_threshold=audit_warn_threshold,
            fail_threshold=audit_fail_threshold,
            very_verbose=very_verbose,
        )
        if audit_exit_code != 0:
            raise typer.Exit(code=audit_exit_code)

    raise typer.Exit(code=0)


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _print_summary(report: object, *, dry_run: bool, output_dir: Path) -> None:  # noqa: ARG001
    """Print the single-line enrichment summary to stdout."""
    from code_analyzer.reporting.reports import EnrichmentReportData

    if not isinstance(report, EnrichmentReportData):
        return

    label = "Dry-run projection" if dry_run else "Enrichment complete"
    typer.echo(
        f"{label} — "
        f"{report.total_methods} methods "
        f"({report.fresh} fresh, {report.rebound} rebound, {report.cached} cached), "
        f"{len(report.failures)} failure(s)."
    )
    if report.total_cost_usd > 0:
        typer.echo(
            f"  Cost: ${report.total_cost_usd:.4f} USD  "
            f"({report.total_tokens_prompt + report.total_tokens_response:,} tokens)"
        )


def _print_dry_run_summary(report: object) -> None:
    """Print dry-run results (cost projection)."""
    from code_analyzer.reporting.reports import EnrichmentReportData

    if not isinstance(report, EnrichmentReportData):
        return

    typer.echo(
        f"Dry-run complete — "
        f"{report.total_methods} methods classified: "
        f"{report.fresh} FRESH, {report.rebound} REBOUND, {report.cached} CACHED."
    )
    if report.projected_cost_usd is not None:
        typer.echo(
            f"  Projected cost for FRESH calls: "
            f"${report.projected_cost_usd:.4f} USD"
        )
    typer.echo("  No specs were written (dry run).")


# ---------------------------------------------------------------------------
# Embedded audit
# ---------------------------------------------------------------------------


def _run_embedded_audit(
    *,
    config: object,
    graph_store: object,
    spec_store: object,
    source_store: object,
    llm_client: object,
    cost_tracker: object,
    output_dir: Path,
    fresh_method_ids: list[str],
    audit_ratio: float,
    warn_threshold: float,
    fail_threshold: float,
    very_verbose: bool,
) -> int:
    """Run the embedded post-enrichment audit phase.

    Returns 0 on PASSED or WARNED, 3 on FAILED (FR-010 / SC-013).
    """
    from code_analyzer.enrichment.auditor import Auditor
    from code_analyzer.graph.models import MethodNode

    # Resolve fresh MethodNode objects from graph
    sample_pool: list[MethodNode] = []
    for method_id in fresh_method_ids:
        try:
            node = graph_store.get_node(method_id)  # type: ignore[attr-defined]
            if isinstance(node, MethodNode):
                sample_pool.append(node)
        except KeyError:
            pass

    if not sample_pool:
        typer.echo("Audit skipped — no fresh methods to audit.", err=False)
        return 0


    app_cfg = config
    auditor = Auditor(
        graph_store=graph_store,  # type: ignore[arg-type]
        source_store=source_store,  # type: ignore[arg-type]
        spec_store=spec_store,  # type: ignore[arg-type]
        llm_client=llm_client,  # type: ignore[arg-type]
        cost_tracker=cost_tracker,  # type: ignore[arg-type]
        config=app_cfg.audit,  # type: ignore[attr-defined]
        output_dir=output_dir,
    )

    try:
        audit_report = auditor.audit(
            sample_pool=iter(sample_pool),
            ratio=audit_ratio,
            warn_threshold=warn_threshold,
            fail_threshold=fail_threshold,
        )
    except Exception as exc:  # noqa: BLE001 -- audit errors are non-fatal; enrich result is still valid
        typer.echo(f"Audit error: {exc}", err=True)
        if very_verbose:
            import traceback as _tb
            _tb.print_exc()
        return 0  # Audit errors don't fail the enrich run; report separately

    classification = audit_report.classification
    pass_rate_str = (
        "N/A"
        if audit_report.pass_rate < 0
        else f"{audit_report.pass_rate:.1%}"
    )
    typer.echo(
        f"Audit complete — {audit_report.total_audited} sampled, "
        f"pass rate: {pass_rate_str}, classification: {classification}."
    )

    if classification == "FAILED":
        typer.echo(
            "Audit FAILED: pass-rate below fail threshold. "
            "Run `code-analyzer audit` for details.",
            err=True,
        )
        return 3

    if classification == "WARNED":
        typer.echo(
            "Audit WARNED: pass-rate below warn threshold. "
            "Run `code-analyzer audit` for details.",
            err=True,
        )

    return 0
