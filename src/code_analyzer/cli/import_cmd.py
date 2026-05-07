"""``code-analyzer import-graph`` command.

Import a JGF v2 file into the active graph backend:

  code-analyzer import-graph <input-file> [--reset]

Reads the JGF file, validates it conforms to the analyzer node schema, and
writes its contents to the backend configured via ``output/.backend`` or
``--config``.  The companion of ``export-graph``.

Exit codes
----------
0  Import completed successfully.
1  Hard failure — input file missing / malformed, backend unavailable,
   unexpected error.

See contracts/cli-commands.md §7 for the full specification.
"""

from __future__ import annotations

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
from code_analyzer.graph.factory import load_jgf_graph_store
from code_analyzer.graph.store import (
    BackendUnavailableError,
    EdgeAlreadyExistsError,
    NodeAlreadyExistsError,
)
from code_analyzer.logging_config import configure_logging, new_run_id

_NODE_KINDS = ("ModuleNode", "PackageNode", "ClassNode", "MethodNode", "FieldNode")


def import_graph(
    input_file: Annotated[
        Path,
        typer.Argument(
            help="Source JGF v2 file to import.",
            metavar="INPUT_FILE",
        ),
    ],
    reset: Annotated[
        bool,
        typer.Option(
            "--reset",
            help="Clear the backend before importing.",
            is_flag=True,
        ),
    ] = False,
    output_dir: OutputDirOption = Path("output"),
    config_path: ConfigOption = Path("config.toml"),
    verbose: VerboseFlag = False,
    very_verbose: VVerboseFlag = False,
) -> None:
    """Import a JGF v2 graph file into the active backend."""
    configure_logging(
        level=verbosity_level(verbose, very_verbose),
        output_dir=output_dir,
    )
    from structlog.contextvars import bind_contextvars

    bind_contextvars(run_id=new_run_id(), stage="import-graph")

    if not input_file.exists():
        typer.echo(f"Error: Input file does not exist: {input_file}", err=True)
        raise typer.Exit(code=1)

    # Load the JGF file into an in-memory store.
    try:
        source_store = load_jgf_graph_store(input_file)
    except BackendUnavailableError as exc:
        typer.echo(f"Error reading JGF file: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    # Connect to the active backend.
    config = load_config(config_path)
    try:
        target_store = load_graph_store(config, output_dir)
    except (BackendUnavailableError, ValueError) as exc:
        typer.echo(f"Error loading target backend: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if reset:
        target_store.reset()

    # Copy all nodes and edges; skip duplicates (idempotent re-import).
    try:
        node_count = 0
        for kind in _NODE_KINDS:
            for node in source_store.get_nodes_by_kind(kind):
                try:
                    target_store.write_node(node)
                    node_count += 1
                except NodeAlreadyExistsError:
                    pass

        edge_count = 0
        for edge in source_store.get_edges():
            try:
                target_store.write_edge(edge)
                edge_count += 1
            except EdgeAlreadyExistsError:
                pass

        target_store.commit()
    except (BackendUnavailableError, OSError) as exc:
        typer.echo(f"Error during import: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"Imported {node_count} nodes and {edge_count} edges "
        f"from {input_file} into {type(target_store).__name__}"
    )
    raise typer.Exit(code=0)
