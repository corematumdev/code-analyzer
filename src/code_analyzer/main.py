"""CLI entry point — individual commands are registered by per-command modules."""

from importlib.metadata import version

import typer

from code_analyzer.cli.audit_cmd import audit
from code_analyzer.cli.cost_cmd import cost
from code_analyzer.cli.enrich_cmd import enrich
from code_analyzer.cli.export_cmd import export_graph
from code_analyzer.cli.import_cmd import import_graph
from code_analyzer.cli.run_all_cmd import run_all
from code_analyzer.cli.scan_cmd import scan
from code_analyzer.cli.synthesize_cmd import synthesize

app = typer.Typer(
    name="code-analyzer",
    help="Scan, enrich, and synthesize Java Spring Boot Maven repositories.",
    no_args_is_help=True,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"code-analyzer {version('code-analyzer')}")
        raise typer.Exit()


@app.callback()
def _main(
    _version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Print version and exit.",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    """code-analyzer — Java Spring Boot documentation tool."""


# Register commands (T056, T057, T058, T069, T072, T094, T104, T105)
app.command("scan")(scan)
app.command("enrich")(enrich)
app.command("audit")(audit)
app.command("synthesize")(synthesize)
app.command("run-all")(run_all)
app.command("cost")(cost)
app.command("export-graph")(export_graph)
app.command("import-graph")(import_graph)


if __name__ == "__main__":
    app()
