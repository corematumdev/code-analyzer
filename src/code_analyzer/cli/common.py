"""Shared CLI utilities for code-analyzer commands.

Contains three groups of functionality used by every command module:

1. **Backend marker** — ``read_backend_marker`` / ``write_backend_marker``.
   The ``scan`` command writes the chosen backend name to
   ``{output_dir}/.backend``; all subsequent stage commands read this marker
   so the whole pipeline uses the same backend without the user having to
   repeat ``--backend`` on every invocation.

2. **Shared Typer option types** — ``ConfigOption``, ``OutputDirOption``,
   ``VerboseFlag``, ``VVerboseFlag``.  Import these ``Annotated`` type aliases
   into command module function signatures to get uniform flag names, help
   strings, and metavar labels across all commands.

3. **Graph-store factory** — ``load_graph_store``.  Resolves which backend to
   use (override → marker → config default) and returns the appropriate
   ``GraphStore`` instance ready for the pipeline to consume.

4. **Verbosity helper** — ``verbosity_level`` converts the two boolean flags
   into a log-level string for :func:`~code_analyzer.logging_config.configure_logging`.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

if TYPE_CHECKING:
    from code_analyzer.config import AppConfig
    from code_analyzer.graph.store import GraphStore

# ---------------------------------------------------------------------------
# Backend marker
# ---------------------------------------------------------------------------

_MARKER_FILENAME = ".backend"
_VALID_BACKENDS = frozenset({"neo4j", "jgf"})


def read_backend_marker(output_dir: Path) -> str | None:
    """Return the backend name stored in ``{output_dir}/.backend``, or ``None``.

    The file is written by ``scan`` when ``--backend`` is supplied.  If the
    file does not exist (e.g., first run before any scan), returns ``None`` so
    that callers fall back to the config default.

    Args:
        output_dir: The output root directory (``--output-dir``).

    Returns:
        The backend name (``"neo4j"`` or ``"jgf"``) or ``None`` if the marker
        is absent.
    """
    marker = output_dir / _MARKER_FILENAME
    if not marker.exists():
        return None
    name = marker.read_text(encoding="utf-8").strip()
    return name if name else None


def write_backend_marker(output_dir: Path, backend: str) -> None:
    """Persist *backend* to ``{output_dir}/.backend``.

    Creates ``output_dir`` if it does not already exist.  Subsequent stage
    commands call :func:`read_backend_marker` to ensure they use the same
    backend as the ``scan`` that populated the graph.

    Args:
        output_dir: The output root directory (``--output-dir``).
        backend: Backend name — ``"neo4j"`` or ``"jgf"``.

    Raises:
        ValueError: If *backend* is not one of the recognised values.
    """
    if backend not in _VALID_BACKENDS:
        msg = (
            f"Unknown backend {backend!r}. "
            f"Valid values are: {', '.join(sorted(_VALID_BACKENDS))}"
        )
        raise ValueError(msg)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / _MARKER_FILENAME).write_text(backend, encoding="utf-8")


# ---------------------------------------------------------------------------
# Shared Typer option type aliases
# ---------------------------------------------------------------------------

ConfigOption = Annotated[
    Path,
    typer.Option(
        "--config",
        help="Path to the TOML configuration file (FR-030).",
        metavar="PATH",
        show_default="./config.toml",
    ),
]
"""``--config <PATH>`` — Load TOML config. Env-var overrides still apply."""

OutputDirOption = Annotated[
    Path,
    typer.Option(
        "--output-dir",
        help="Root directory for all output (graph, reports, logs, docs).",
        metavar="PATH",
        show_default="./output",
    ),
]
"""``--output-dir <PATH>`` — All stage output is written under this directory."""

VerboseFlag = Annotated[
    bool,
    typer.Option(
        "-v",
        "--verbose",
        is_flag=True,
        help="Enable INFO-level logging (default is WARNING).",
    ),
]
"""``-v`` / ``--verbose`` — Raise logging to INFO."""

VVerboseFlag = Annotated[
    bool,
    typer.Option(
        "-vv",
        "--very-verbose",
        is_flag=True,
        help="Enable DEBUG-level logging (overrides -v).",
    ),
]
"""``-vv`` / ``--very-verbose`` — Raise logging to DEBUG."""

BackendOption = Annotated[
    str,
    typer.Option(
        "--backend",
        help="Graph-store backend to use. Written to output/.backend on scan.",
        metavar="neo4j|jgf",
        show_default="neo4j",
    ),
]
"""``--backend <neo4j|jgf>`` — Select the graph-store backend (``scan`` only)."""


# ---------------------------------------------------------------------------
# Verbosity helper
# ---------------------------------------------------------------------------


def verbosity_level(verbose: bool, very_verbose: bool) -> str:
    """Return a log-level string from the ``-v`` / ``-vv`` flag values.

    Resolution (highest priority first):
      * ``very_verbose`` → ``"DEBUG"``
      * ``verbose``      → ``"INFO"``
      * (neither)        → ``"WARNING"``

    Args:
        verbose: Value of the ``-v`` / ``--verbose`` flag.
        very_verbose: Value of the ``-vv`` / ``--very-verbose`` flag.

    Returns:
        A string suitable as the ``level`` argument of
        :func:`~code_analyzer.logging_config.configure_logging`.
    """
    if very_verbose:
        return "DEBUG"
    if verbose:
        return "INFO"
    return "WARNING"


# ---------------------------------------------------------------------------
# Graph-store factory
# ---------------------------------------------------------------------------


def load_graph_store(
    config: AppConfig,
    output_dir: Path,
    backend_override: str | None = None,
) -> GraphStore:
    """Return a :class:`~code_analyzer.graph.store.GraphStore` for the pipeline.

    Backend resolution (highest priority first):

    1. *backend_override* — an explicit ``--backend`` flag on the current
       command invocation (``scan`` only).
    2. ``{output_dir}/.backend`` marker file — written by the most recent
       ``scan`` invocation; guarantees ``enrich``/``synthesize`` use the
       same backend as the scan that built the graph.
    3. ``config.graph.backend`` — the configured default (``"neo4j"`` if
       not set in ``config.toml``).

    Args:
        config: Loaded :class:`~code_analyzer.config.AppConfig`.
        output_dir: The output root (``--output-dir``).
        backend_override: If not ``None``, skip the marker and use this
            backend name directly.  Intended for the ``scan`` command which
            accepts an explicit ``--backend`` flag.

    Returns:
        A fully constructed ``GraphStore`` instance.  For Neo4j the driver
        is opened lazily; for JGF the file is loaded on first access.

    Raises:
        ValueError: If the resolved backend name is not ``"neo4j"`` or
            ``"jgf"``.
    """
    # Resolve backend name
    if backend_override is not None:
        backend = backend_override
    else:
        marker = read_backend_marker(output_dir)
        backend = marker if marker is not None else config.graph.backend

    # Delegate construction to the factory inside graph/ — Hard Gate II:
    # cli/ must not import concrete backend classes directly.
    from code_analyzer.graph.factory import build_graph_store

    return build_graph_store(config, backend)
