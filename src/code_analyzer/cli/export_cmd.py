"""``code-analyzer export-graph`` command.

Export the active graph backend to a JGF v2 file:

  code-analyzer export-graph <output-file>

Reads from whichever backend the last ``scan`` used (recorded in
``output/.backend``), serialises all nodes and edges to a JGF v2 file at
*output-file*.  Useful for sharing graphs or switching backends mid-project.

Exit codes
----------
0  Export completed successfully.
1  Hard failure — backend unavailable, file write error.

See contracts/cli-commands.md §6 for the full specification.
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
from code_analyzer.graph.factory import build_jgf_graph_store
from code_analyzer.graph.store import BackendUnavailableError
from code_analyzer.logging_config import configure_logging, new_run_id

# Node kind strings used by GraphStore.get_nodes_by_kind().
_NODE_KINDS = ("ModuleNode", "PackageNode", "ClassNode", "MethodNode", "FieldNode")


def export_graph(
    output_file: Annotated[
        Path,
        typer.Argument(
            help="Destination JGF v2 file path (e.g. output/graph-export.jgf.json).",
            metavar="OUTPUT_FILE",
        ),
    ],
    output_dir: OutputDirOption = Path("output"),
    config_path: ConfigOption = Path("config.toml"),
    verbose: VerboseFlag = False,
    very_verbose: VVerboseFlag = False,
) -> None:
    """Export the structural graph to a JGF v2 file."""
    configure_logging(
        level=verbosity_level(verbose, very_verbose),
        output_dir=output_dir,
    )
    from structlog.contextvars import bind_contextvars

    bind_contextvars(run_id=new_run_id(), stage="export-graph")

    config = load_config(config_path)

    try:
        source_store = load_graph_store(config, output_dir)
    except (BackendUnavailableError, ValueError) as exc:
        typer.echo(f"Error loading source backend: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    # Build a fresh JGF store targeting the output file.
    dest_store = build_jgf_graph_store(output_file)

    try:
        node_count = 0
        for kind in _NODE_KINDS:
            for node in source_store.get_nodes_by_kind(kind):
                dest_store.write_node(node)
                node_count += 1

        edge_count = 0
        for edge in source_store.get_edges():
            dest_store.write_edge(edge)
            edge_count += 1

        dest_store.commit()
    except (BackendUnavailableError, OSError) as exc:
        typer.echo(f"Error during export: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"Exported {node_count} nodes and {edge_count} edges to {output_file}"
    )
    raise typer.Exit(code=0)
