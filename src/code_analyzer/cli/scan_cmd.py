"""``code-analyzer scan`` command.

Runs the full scan stage against a Maven project:

  code-analyzer scan <project-path> [options]

Exit codes
----------
0  Scan completed; all modules compiled and scanned without failures.
1  Hard failure — Maven / jQAssistant binary missing, project path invalid,
   POM structure error, or an unexpected exception.
2  Partial failure — at least one module failed to compile or was skipped
   by jQAssistant; a partial graph was still written.

See contracts/cli-commands.md §1 for the full flag specification.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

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
from code_analyzer.graph.source_store import FilesystemSourceStore
from code_analyzer.logging_config import configure_logging, new_run_id
from code_analyzer.scanner.jqassistant import JqassistantBinaryNotFoundError
from code_analyzer.scanner.maven import (
    MavenBinaryNotFoundError,
    MavenStructureError,
    ProjectNotFoundError,
)
from code_analyzer.scanner.scanner import Scanner


def scan(
    project_path: Annotated[
        Path,
        typer.Argument(
            help="Path to the Maven project root (must contain a pom.xml).",
            metavar="PROJECT_PATH",
            exists=False,  # validated manually for a clean error message
        ),
    ],
    backend: BackendOption = "neo4j",
    reset: Annotated[
        bool,
        typer.Option(
            "--reset",
            help="Clear the GraphStore (and output/.backend) before scanning.",
            is_flag=True,
        ),
    ] = False,
    module: Annotated[
        str | None,
        typer.Option(
            "--module",
            help=(
                "Restrict scan to modules whose coordinate "
                "(groupId:artifactId:version) contains this substring."
            ),
            metavar="SUBSTRING",
        ),
    ] = None,
    output_dir: OutputDirOption = Path("output"),
    config_path: ConfigOption = Path("config.toml"),
    verbose: VerboseFlag = False,
    very_verbose: VVerboseFlag = False,
) -> None:
    """Scan a Java Spring Boot Maven project and build the structural graph."""
    # --- Logging ---
    configure_logging(
        level=verbosity_level(verbose, very_verbose),
        output_dir=output_dir,
    )
    from structlog.contextvars import bind_contextvars

    bind_contextvars(
        run_id=new_run_id(),
        project=str(project_path),
        stage="scan",
    )

    # --- Config + stores ---
    config = load_config(config_path)
    graph_store = load_graph_store(config, output_dir, backend_override=backend)
    write_backend_marker(output_dir, backend)
    source_store = FilesystemSourceStore(output_root=output_dir)

    # --- Run the scan ---
    scanner = Scanner(graph_store, source_store, config.scan)

    typer.echo(f"Scanning project : {project_path.resolve()}")
    typer.echo(f"  Backend        : {backend}")
    typer.echo(f"  Output dir     : {output_dir}")
    typer.echo("")

    try:
        report = scanner.scan(
            project_path.resolve(),
            reset=reset,
            module_filter=module,
        )
    except ProjectNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        typer.echo(
            "Hint: Make sure the path points to a directory containing a pom.xml.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except MavenStructureError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except MavenBinaryNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        typer.echo(
            "Hint: Install Apache Maven and make sure 'mvn' is on your PATH.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except JqassistantBinaryNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        typer.echo(
            "Hint: Install jQAssistant and make sure 'jqassistant.sh' is on your PATH.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001 -- CLI top-level handler; converts any untyped error to exit(1)
        typer.echo(f"Unexpected error during scan: {exc}", err=True)
        if very_verbose:
            import traceback

            traceback.print_exc()
        raise typer.Exit(code=1) from exc

    # --- Report summary ---
    has_failures = bool(report.compile_failures) or any(
        f.kind == "jqassistant_scan_failure" for f in report.findings
    )

    typer.echo(
        f"Scan complete — "
        f"{report.total_modules} modules, "
        f"{report.total_classes} classes, "
        f"{report.total_methods} methods, "
        f"{report.total_edges} edges."
    )
    if report.report_path:
        typer.echo(f"Verification report: {report.report_path}")

    if has_failures:
        failed_ids = [f.module_id for f in report.compile_failures]
        failed_ids += [
            f.module_id or f.entity or "?"
            for f in report.findings
            if f.kind == "jqassistant_scan_failure"
        ]
        typer.echo(
            f"Warning: {len(failed_ids)} module(s) had failures: "
            f"{', '.join(str(m) for m in failed_ids)}",
            err=True,
        )
        raise typer.Exit(code=2)

    raise typer.Exit(code=0)
