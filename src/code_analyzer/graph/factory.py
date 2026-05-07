"""GraphStore factory — single function that constructs the correct backend.

Lives inside ``graph/`` so it is permitted to import concrete backend classes
(``json_store``, ``neo4j_store``).  Pipeline code outside ``graph/`` (CLI,
scanner, enricher, synthesizer) **must** use this factory rather than
importing the backends directly — Constitution Hard Gate II enforcement.

Usage example::

    from code_analyzer.graph.factory import build_graph_store
    store = build_graph_store(config, backend="jgf")
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from code_analyzer.config import AppConfig
    from code_analyzer.graph.store import GraphStore

_VALID_BACKENDS = frozenset({"neo4j", "jgf"})


def build_graph_store(config: AppConfig, backend: str) -> GraphStore:
    """Construct and return the appropriate ``GraphStore`` implementation.

    Args:
        config: Loaded :class:`~code_analyzer.config.AppConfig`.
        backend: Backend name — ``"neo4j"`` or ``"jgf"``.

    Returns:
        A fully constructed :class:`~code_analyzer.graph.store.GraphStore`
        instance.  For ``"neo4j"`` the Neo4j driver is opened and
        connectivity verified immediately.  For ``"jgf"`` the store starts
        in-memory; data is loaded from disk on first read operation and
        flushed to disk on ``commit()``.

    Raises:
        ValueError: If *backend* is not a recognised value.
        :class:`~code_analyzer.graph.store.BackendUnavailableError`: If the
            Neo4j instance is unreachable or authentication fails.
    """
    if backend not in _VALID_BACKENDS:
        msg = (
            f"Unknown graph backend {backend!r}. "
            f"Valid values are: {', '.join(sorted(_VALID_BACKENDS))}"
        )
        raise ValueError(msg)

    if backend == "jgf":
        from code_analyzer.graph.json_store import JsonGraphStore

        output_path = config.graph.jgf.output_path
        if output_path.exists():
            return JsonGraphStore.load(output_path)
        return JsonGraphStore(output_path=output_path)

    # "neo4j"
    from code_analyzer.graph.neo4j_store import Neo4jGraphStore

    return Neo4jGraphStore(config=config.graph.neo4j)


def build_jgf_graph_store(output_path: Path) -> GraphStore:
    """Create a fresh ``JsonGraphStore`` targeting *output_path*.

    Used by ``export_cmd`` to write a JGF file at an arbitrary path without
    touching the active backend configuration.

    Args:
        output_path: Destination ``.jgf.json`` file path.

    Returns:
        An empty ``JsonGraphStore`` ready for writes.  Call ``commit()``
        to flush to disk.
    """
    from code_analyzer.graph.json_store import JsonGraphStore

    return JsonGraphStore(output_path=output_path)


def load_jgf_graph_store(input_path: Path) -> GraphStore:
    """Load an existing JGF v2 file into a ``JsonGraphStore``.

    Used by ``import_cmd`` to read an exported graph file and copy its
    contents into the active backend.

    Args:
        input_path: Source ``.jgf.json`` file path.

    Returns:
        A ``JsonGraphStore`` populated with all nodes and edges from the file.

    Raises:
        :class:`~code_analyzer.graph.store.BackendUnavailableError`: The file
            cannot be read, is not valid JSON, or has an unknown node kind.
    """
    from code_analyzer.graph.json_store import JsonGraphStore

    return JsonGraphStore.load(input_path)
