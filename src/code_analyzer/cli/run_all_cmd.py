"""``code-analyzer run-all`` command — T104.

Runs the full pipeline in sequence: scan → enrich (with embedded audit) → synthesize.
Each stage's output feeds the next.  Aborts early on any hard failure or cost breach.

Exit codes
----------
0  All three stages completed successfully.
1  Hard failure in any stage (bad config, binary missing, unexpected exception).
2  Cost-budget abort during enrich or synthesize.  Partial work preserved.
3  Audit classification FAILED — synthesize was skipped.  Run
   ``code-analyzer audit`` to inspect the report; re-run with ``--force`` to override.
4  Should not occur in run-all: synthesize audit-gate is surfaced as exit 3 above.

See ``contracts/cli-commands.md §5`` for the full flag specification.
"""

from __future__ import annotations

import traceback
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from code_analyzer.cli.common import (
    BackendOption,
    ConfigOption,
    OutputDirOption,
    VerboseFlag,
    VVerboseFlag,
    load_graph_store,
    verbosity_level,
    write_backend_marker,
)
from code_analyzer.config import load_config
from code_analyzer.enrichment.enricher import BudgetExceededError, Enricher
from code_analyzer.graph.source_store import FilesystemSourceStore
from code_analyzer.graph.spec_store import FilesystemSpecStore
from code_analyzer.graph.summary_store import FilesystemSummaryStore
from code_analyzer.llm.client import LLMAuthError, LLMClient, LLMConnectionError
from code_analyzer.logging_config import configure_logging, new_run_id
from code_analyzer.reporting.cost_tracker import CostTracker
from code_analyzer.reporting.reports import (
    write_enrichment_report,
    write_synthesis_report,
)
from code_analyzer.scanner.jqassistant import JqassistantBinaryNotFoundError
from code_analyzer.scanner.maven import (
    MavenBinaryNotFoundError,
    MavenStructureError,
    ProjectNotFoundError,
)
from code_analyzer.scanner.scanner import Scanner
from code_analyzer.synthesis.synthesizer import (
    AuditFailureBlocksSynthesisError,
    SynthesisBudgetExceededError,
    Synthesizer,
)

if TYPE_CHECKING:
    from code_analyzer.config import AppConfig
    from code_analyzer.graph.source_store import SourceStore
    from code_analyzer.graph.spec_store import SpecStore
    from code_analyzer.graph.store import GraphStore
    from code_analyzer.reporting.reports import EnrichmentReportData


def run_all(
    project_path: Annotated[
        Path,
        typer.Argument(
            help="Path to the Maven project root (must contain a pom.xml).",
            metavar="PROJECT_PATH",
            exists=False,
        ),
    ],
    backend: BackendOption = "neo4j",
    reset: Annotated[
        bool,
        typer.Option(
            "--reset",
            help="Drop the existing graph before scanning (idempotent re-scan).",
            is_flag=True,
        ),
    ] = False,
    max_cost: Annotated[
        float | None,
        typer.Option(
            "--max-cost",
            help=(
                "Total cost ceiling (USD) across all stages (FR-025). "
                "Aborts cleanly when reached; partial work is preserved."
            ),
            metavar="USD",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help=(
                "Project total pipeline cost without making LLM calls (FR-024). "
                "No specs or documents are written."
            ),
            is_flag=True,
        ),
    ] = False,
    audit_ratio: Annotated[
        float,
        typer.Option(
            "--audit-ratio",
            help="Fraction of fresh specs to audit after enrichment (FR-009).",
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
            help="Fail when audit pass-rate drops below this fraction (FR-010).",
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
            help="Skip the embedded post-enrichment audit phase entirely.",
            is_flag=True,
        ),
    ] = False,
    module: Annotated[
        str | None,
        typer.Option(
            "--module",
            help=(
                "Restrict enrichment and synthesis to modules whose Maven coordinate "
                "contains this substring."
            ),
            metavar="SUBSTRING",
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help=(
                "In synthesize: bypass the audit-failure gate. "
                "In enrich: regenerate all specs ignoring the cache."
            ),
            is_flag=True,
        ),
    ] = False,
    output_dir: OutputDirOption = Path("output"),
    config_path: ConfigOption = Path("config.toml"),
    verbose: VerboseFlag = False,
    very_verbose: VVerboseFlag = False,
) -> None:
    """Run the full pipeline: scan → enrich (+ audit) → synthesize."""

    configure_logging(
        level=verbosity_level(verbose, very_verbose),
        output_dir=output_dir,
    )
    from structlog.contextvars import bind_contextvars

    bind_contextvars(
        run_id=new_run_id(),
        stage="run-all",
        dry_run=dry_run,
    )

    config = load_config(config_path)
    pricing = config.cost.pricing_for(config.llm.anthropic.model)
    cost_tracker = CostTracker(max_cost_usd=max_cost)

    # -------------------------------------------------------------------------
    # Stage 1 — Scan
    # -------------------------------------------------------------------------
    typer.echo("=" * 60)
    typer.echo("Stage 1/3 — Scan")
    typer.echo("=" * 60)

    graph_store = _run_scan(
        project_path=project_path,
        backend=backend,
        reset=reset,
        output_dir=output_dir,
        config=config,
        very_verbose=very_verbose,
    )

    # -------------------------------------------------------------------------
    # Stage 2 — Enrich (+ embedded audit)
    # -------------------------------------------------------------------------
    typer.echo("")
    typer.echo("=" * 60)
    typer.echo("Stage 2/3 — Enrich")
    typer.echo("=" * 60)

    source_store = FilesystemSourceStore(output_root=output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)
    llm_client = LLMClient(config=config.llm, cost_pricing=pricing)

    enrich_report = _run_enrich(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=config,
        output_dir=output_dir,
        dry_run=dry_run,
        max_cost=max_cost,
        module_filter=module,
        force=force,
        very_verbose=very_verbose,
    )
    if enrich_report is None:
        raise typer.Exit(code=1)

    # --- Embedded audit ---
    audit_exit = 0
    if not dry_run and not no_audit and audit_ratio > 0.0 and enrich_report.fresh > 0:
        from code_analyzer.cli.enrich_cmd import _run_embedded_audit

        typer.echo("")
        typer.echo("Stage 2/3 — Audit (embedded)")
        audit_exit = _run_embedded_audit(
            config=config,
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=llm_client,
            cost_tracker=cost_tracker,
            output_dir=output_dir,
            fresh_method_ids=enrich_report.fresh_method_ids,
            audit_ratio=audit_ratio,
            warn_threshold=audit_warn_threshold,
            fail_threshold=audit_fail_threshold,
            very_verbose=very_verbose,
        )

    if audit_exit == 3 and not force:
        typer.echo(
            "\nPipeline aborted: audit FAILED.  Synthesize was skipped.",
            err=True,
        )
        typer.echo(
            "  Re-run 'code-analyzer run-all' with --force to bypass the audit gate,",
            err=True,
        )
        typer.echo(
            "  or run 'code-analyzer audit' to inspect the report first.",
            err=True,
        )
        raise typer.Exit(code=3)
    if audit_exit == 3 and force:
        typer.echo(
            "\nAudit FAILED but --force given — proceeding to synthesize.",
            err=True,
        )

    # -------------------------------------------------------------------------
    # Stage 3 — Synthesize
    # -------------------------------------------------------------------------
    typer.echo("")
    typer.echo("=" * 60)
    typer.echo("Stage 3/3 — Synthesize")
    typer.echo("=" * 60)

    summary_store = FilesystemSummaryStore(output_root=output_dir)
    synthesizer = Synthesizer(
        graph_store=graph_store,
        spec_store=spec_store,
        summary_store=summary_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        output_root=output_dir,
        config=config.synthesis,
    )

    synth_report = None
    try:
        synth_report = synthesizer.synthesize(
            dry_run=dry_run,
            max_cost=max_cost,
            module_filter=module,
            ignore_audit_failure=force,
        )
    except AuditFailureBlocksSynthesisError as exc:
        # This path should not be reached in run-all (audit gate already handled),
        # but we guard it defensively: surface as exit 3.
        typer.echo(
            f"\nSynthesis blocked by audit failure: {exc}",
            err=True,
        )
        raise typer.Exit(code=3) from exc
    except SynthesisBudgetExceededError as exc:
        synth_report = exc.partial_report
        if synth_report is not None:
            synth_path = write_synthesis_report(synth_report, output_dir)
            typer.echo(f"Synthesis report (partial): {synth_path}")
        typer.echo(
            f"\nCost budget ${max_cost:.4f} reached during synthesis "
            f"after ${cost_tracker.total_usd():.4f} total spent.",
            err=True,
        )
        typer.echo(
            "  Partial output preserved.  "
            "Re-run 'code-analyzer synthesize' to continue.",
            err=True,
        )
        raise typer.Exit(code=2) from exc
    except LLMAuthError as exc:
        typer.echo(f"Authentication error during synthesis: {exc}", err=True)
        typer.echo(
            "Hint: Check that ANTHROPIC_API_KEY is set correctly.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except LLMConnectionError as exc:
        typer.echo(f"Persistent network error during synthesis: {exc}", err=True)
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001 -- CLI top-level handler; converts any untyped error to exit(1)
        typer.echo(f"Unexpected error during synthesis: {exc}", err=True)
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc

    if synth_report is not None:
        synth_path = write_synthesis_report(synth_report, output_dir)
        _print_synth_summary(synth_report, dry_run=dry_run)
        typer.echo(f"Synthesis report: {synth_path}")

    typer.echo("")
    typer.echo("=" * 60)
    typer.echo("Pipeline complete — all stages succeeded.")
    typer.echo("=" * 60)
    raise typer.Exit(code=0)


# ---------------------------------------------------------------------------
# Stage helpers
# ---------------------------------------------------------------------------


def _run_scan(
    *,
    project_path: Path,
    backend: str,
    reset: bool,
    output_dir: Path,
    config: AppConfig,
    very_verbose: bool,
) -> GraphStore:
    """Run the scan stage; returns an open GraphStore or raises typer.Exit."""
    graph_store = load_graph_store(config, output_dir, backend_override=backend)
    write_backend_marker(output_dir, backend)
    source_store = FilesystemSourceStore(output_root=output_dir)

    scanner = Scanner(graph_store, source_store, config.scan)
    try:
        scan_report = scanner.scan(
            project_path.resolve(),
            reset=reset,
        )
    except ProjectNotFoundError as exc:
        typer.echo(f"Scan failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except MavenBinaryNotFoundError as exc:
        typer.echo(f"Scan failed — Maven not found: {exc}", err=True)
        typer.echo(
            "Hint: Install Maven (https://maven.apache.org/) and ensure 'mvn' is on PATH.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except JqassistantBinaryNotFoundError as exc:
        typer.echo(f"Scan failed — jQAssistant not found: {exc}", err=True)
        typer.echo(
            "Hint: Install jQAssistant at ~/tools/jqassistant or set JQA_HOME.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except MavenStructureError as exc:
        typer.echo(f"Scan failed — invalid Maven structure: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001 -- CLI top-level handler; converts any untyped error to exit(1)
        typer.echo(f"Unexpected scan error: {exc}", err=True)
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc

    compile_failures = len(scan_report.compile_failures) if scan_report else 0
    typer.echo(
        f"Scan complete — {scan_report.total_modules} module(s), "
        f"{scan_report.total_classes} classes, "
        f"{scan_report.total_methods} methods, "
        f"{compile_failures} compile failure(s)."
    )

    return graph_store


def _run_enrich(
    *,
    graph_store: GraphStore,
    source_store: SourceStore,
    spec_store: SpecStore,
    llm_client: LLMClient,
    cost_tracker: CostTracker,
    config: AppConfig,
    output_dir: Path,
    dry_run: bool,
    max_cost: float | None,
    module_filter: str | None,
    force: bool,
    very_verbose: bool,
) -> EnrichmentReportData | None:
    """Run the enrich stage; returns EnrichmentReportData or None on hard failure."""
    enricher = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=config.enrichment,
        cost_config=config.cost,
    )

    report = None
    try:
        report = enricher.enrich(
            dry_run=dry_run,
            max_cost=max_cost,
            module_filter=module_filter,
            force=force,
        )
    except BudgetExceededError as exc:
        report = exc.partial_report
        if report is not None:
            write_enrichment_report(report, output_dir)
        typer.echo(
            f"\nCost budget ${max_cost:.4f} reached during enrichment "
            f"after ${cost_tracker.total_usd():.4f} spent.",
            err=True,
        )
        typer.echo(
            f"  {exc.methods_remaining} method(s) remain unenriched.  "
            "Partial work preserved.",
            err=True,
        )
        raise typer.Exit(code=2) from exc
    except LLMAuthError as exc:
        typer.echo(f"Authentication error during enrichment: {exc}", err=True)
        typer.echo("Hint: Check that ANTHROPIC_API_KEY is set correctly.", err=True)
        raise typer.Exit(code=1) from exc
    except LLMConnectionError as exc:
        typer.echo(f"Persistent network error during enrichment: {exc}", err=True)
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001 -- CLI top-level handler; converts any untyped error to exit(1)
        typer.echo(f"Unexpected error during enrichment: {exc}", err=True)
        if very_verbose:
            traceback.print_exc()
        raise typer.Exit(code=1) from exc

    if not dry_run and report is not None:
        report_path = write_enrichment_report(report, output_dir)
        typer.echo(f"Enrichment report: {report_path}")

    if report is not None and hasattr(report, "total_methods"):
        typer.echo(
            f"Enrich complete — {report.total_methods} methods "
            f"({report.fresh} fresh, {report.rebound} rebound, {report.cached} cached), "
            f"{len(report.failures)} failure(s)."
        )

    return report


def _print_synth_summary(report: object, *, dry_run: bool) -> None:
    """Print a one-line synthesis summary."""
    from code_analyzer.reporting.reports import SynthesisReportData

    if not isinstance(report, SynthesisReportData):
        return

    label = "Dry-run projection" if dry_run else "Synthesis complete"
    class_lvl = next(
        (lvl for lvl in report.level_summaries if lvl.level == "class"), None
    )
    module_lvl = next(
        (lvl for lvl in report.level_summaries if lvl.level == "module"), None
    )
    parts = []
    if class_lvl:
        parts.append(f"{class_lvl.count} class summaries")
    if module_lvl:
        parts.append(f"{module_lvl.count} module docs")
    typer.echo(f"{label} — {', '.join(parts)}.")
    if report.total_cost_usd > 0:
        typer.echo(f"  Synthesis cost: ${report.total_cost_usd:.4f} USD")
    if dry_run and report.projected_cost_usd is not None:
        typer.echo(f"  Projected synthesis cost: ${report.projected_cost_usd:.4f} USD")
