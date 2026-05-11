"""``code-analyzer audit`` command — T072.

Standalone audit command.  Audits across the entire SpecStore rather
than just freshly-generated specs from the current enrichment run.

  code-analyzer audit [options]

Exit codes
----------
0  Audit PASSED (pass-rate >= warn_threshold), or no specs to audit (N/A).
2  Audit WARNED (pass-rate between fail_threshold and warn_threshold).
3  Audit FAILED (pass-rate < fail_threshold).
1  Hard failure — authentication error, persistent network failure,
   budget exceeded before any audit completed, or unexpected exception.

See ``contracts/cli-commands.md §3`` for the full flag specification.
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
from code_analyzer.enrichment.enricher import BudgetExceededError
from code_analyzer.graph.models import MethodNode
from code_analyzer.graph.source_store import FilesystemSourceStore
from code_analyzer.graph.spec_store import FilesystemSpecStore
from code_analyzer.llm.client import LLMAuthError, LLMClient, LLMConnectionError
from code_analyzer.logging_config import configure_logging, new_run_id
from code_analyzer.reporting.cost_tracker import CostTracker
from code_analyzer.reporting.reports import write_audit_report


def audit(
    ratio: Annotated[
        float,
        typer.Option(
            "--ratio",
            help=(
                "Fraction of the SpecStore to sample for auditing (FR-009). "
                "Applied to all specs with audit_status=None when --re-audit is not set."
            ),
            min=0.0,
            max=1.0,
            metavar="FLOAT",
            show_default="0.10",
        ),
    ] = 0.10,
    warn_threshold: Annotated[
        float,
        typer.Option(
            "--warn-threshold",
            help="Warn (exit 2) when audit pass-rate drops below this fraction (FR-010).",
            min=0.0,
            max=1.0,
            metavar="FLOAT",
            show_default="0.90",
        ),
    ] = 0.90,
    fail_threshold: Annotated[
        float,
        typer.Option(
            "--fail-threshold",
            help="Fail (exit 3) when audit pass-rate drops below this fraction (FR-010).",
            min=0.0,
            max=1.0,
            metavar="FLOAT",
            show_default="0.80",
        ),
    ] = 0.80,
    re_audit: Annotated[
        bool,
        typer.Option(
            "--re-audit",
            help=(
                "Include already-audited specs in the sample pool. "
                "Results overwrite previous audit_status values."
            ),
            is_flag=True,
        ),
    ] = False,
    module: Annotated[
        str | None,
        typer.Option(
            "--module",
            help=(
                "Restrict audit to methods whose Maven module coordinate "
                "(groupId:artifactId:version) contains this substring."
            ),
            metavar="SUBSTRING",
        ),
    ] = None,
    max_cost: Annotated[
        float | None,
        typer.Option(
            "--max-cost",
            help=(
                "Abort cleanly when running USD cost would exceed this value (FR-025). "
                "Exit code 1."
            ),
            metavar="USD",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help=(
                "Report the sample size and projected cost without making LLM calls "
                "(FR-024). No audit_status fields are written."
            ),
            is_flag=True,
        ),
    ] = False,
    output_dir: OutputDirOption = Path("output"),
    config_path: ConfigOption = Path("config.toml"),
    verbose: VerboseFlag = False,
    very_verbose: VVerboseFlag = False,
) -> None:
    """Audit MethodSpecs against their source code (standalone mode)."""

    # --- Logging setup -------------------------------------------------------
    configure_logging(
        level=verbosity_level(verbose, very_verbose),
        output_dir=output_dir,
    )
    from structlog.contextvars import bind_contextvars

    bind_contextvars(
        run_id=new_run_id(),
        stage="audit",
        dry_run=dry_run,
    )

    # --- Config + stores -----------------------------------------------------
    config = load_config(config_path)
    graph_store = load_graph_store(config, output_dir)
    source_store = FilesystemSourceStore(output_root=output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)

    pricing = config.cost.pricing_for(config.llm.anthropic.model)
    llm_client = LLMClient(config=config.llm, cost_pricing=pricing)
    cost_tracker = CostTracker(max_cost_usd=max_cost)

    # --- Build sample pool (standalone mode) ---------------------------------
    # When --module is given we pre-filter the pool and pass it explicitly so
    # the Auditor samples only from matching methods.  Without --module we pass
    # sample_pool=None (pure standalone: Auditor queries the graph itself).
    sample_pool_arg = _build_pool(graph_store, module) if module else None

    # --- Instantiate Auditor (output_dir=None — we write the report below) ---
    from code_analyzer.enrichment.auditor import Auditor

    auditor = Auditor(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=config.audit,
        output_dir=None,  # report written by the CLI layer (see below)
    )

    # --- Run audit -----------------------------------------------------------
    report = None
    try:
        report = auditor.audit(
            sample_pool=iter(sample_pool_arg) if sample_pool_arg is not None else None,
            ratio=ratio,
            warn_threshold=warn_threshold,
            fail_threshold=fail_threshold,
            re_audit=re_audit,
            dry_run=dry_run,
            max_cost=max_cost,
        )
    except BudgetExceededError as exc:
        typer.echo(
            f"\nCost budget ${max_cost:.4f} reached after "
            f"${cost_tracker.total_usd():.4f} spent.",
            err=True,
        )
        typer.echo(
            "  Partial audit aborted. Re-run with a higher --max-cost or without the flag.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except LLMAuthError as exc:
        typer.echo(f"Authentication error: {exc}", err=True)
        typer.echo(
            "Hint: Check that the ANTHROPIC_API_KEY environment variable is set correctly.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except LLMConnectionError as exc:
        typer.echo(f"Persistent network error: {exc}", err=True)
        typer.echo(
            "Hint: Check your internet connection and Anthropic API status.",
            err=True,
        )
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001 -- CLI top-level handler; converts any untyped error to exit(1)
        typer.echo(f"Unexpected error during audit: {exc}", err=True)
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc

    # --- Write report + print summary ----------------------------------------
    if not dry_run and report is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        report_path = write_audit_report(report, output_dir)
        typer.echo(f"Audit report: {report_path}")

    _print_summary(report, dry_run=dry_run, module=module)

    # --- Exit code from classification ---------------------------------------
    classification = report.classification if report else "N/A"

    if classification == "FAILED":
        typer.echo(
            "Audit FAILED: pass-rate below fail threshold. See the report for details.",
            err=True,
        )
        raise typer.Exit(code=3)

    if classification == "WARNED":
        typer.echo(
            "Audit WARNED: pass-rate below warn threshold. See the report for details.",
            err=True,
        )
        raise typer.Exit(code=2)

    # PASSED or N/A
    raise typer.Exit(code=0)


# ---------------------------------------------------------------------------
# Module filter helper
# ---------------------------------------------------------------------------


def _build_pool(graph_store: object, module: str) -> list[MethodNode]:
    """Return all MethodNodes with spec_hash set whose artifact matches *module*."""
    pool: list[MethodNode] = []
    for node in graph_store.get_nodes_by_kind("MethodNode"):  # type: ignore[attr-defined]
        if (
            isinstance(node, MethodNode)
            and node.spec_hash is not None
            and module in node.artifact
        ):
            pool.append(node)
    return pool


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _print_summary(
    report: object,
    *,
    dry_run: bool,
    module: str | None,
) -> None:
    """Print a one-line audit summary to stdout."""
    from code_analyzer.reporting.reports import AuditReportData

    if not isinstance(report, AuditReportData):
        return

    if dry_run:
        typer.echo(
            f"Dry-run — pool: {report.sample_pool_size} specs, "
            f"would sample: {_ceil_sample(report.sample_pool_size, report.sampling_ratio)} "
            f"(ratio={report.sampling_ratio:.0%}, seed={report.sampling_seed})."
        )
        return

    pass_rate_str = (
        "N/A" if report.pass_rate < 0 else f"{report.pass_rate:.1%}"
    )
    module_note = f"  [module filter: {module!r}]" if module else ""

    typer.echo(
        f"Audit {report.classification} — "
        f"{report.total_audited} audited "
        f"({report.passed_count} passed, {report.failed_count} failed), "
        f"pass rate: {pass_rate_str}.{module_note}"
    )
    if report.total_cost_usd if hasattr(report, "total_cost_usd") else False:  # noqa: SIM102
        pass  # AuditReportData doesn't carry cost — CostTracker does

    if report.failure_details:
        typer.echo(
            f"\n{len(report.failure_details)} spec(s) failed audit:",
            err=True,
        )
        for detail in report.failure_details[:10]:
            typer.echo(f"  • {detail.method_fqn}: {detail.overall_rationale}", err=True)
        if len(report.failure_details) > 10:
            typer.echo(
                f"  … and {len(report.failure_details) - 10} more. See the report for details.",
                err=True,
            )


def _ceil_sample(pool_size: int, ratio: float) -> int:
    import math

    return min(math.ceil(ratio * pool_size), pool_size)
