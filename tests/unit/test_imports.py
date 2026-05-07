"""Hard Gate II static import gate — T025.

AST-scans every Python file under src/code_analyzer/ **excluding**
src/code_analyzer/graph/ and asserts that:

  1. No file imports from ``code_analyzer.graph.json_store`` or
     ``code_analyzer.graph.neo4j_store`` (the concrete backends).

  2. No file calls ``isinstance(x, JsonGraphStore)``,
     ``isinstance(x, Neo4jGraphStore)``, or the combined tuple form
     ``isinstance(x, (JsonGraphStore, Neo4jGraphStore))``.

Pipeline code (scanner, enricher, synthesizer, CLI) must access the graph
exclusively through the ``GraphStore`` Protocol defined in
``code_analyzer.graph.store``.  This test is the CI-time enforcement of
Constitution Hard Gate II (Backend Abstraction).

Only files outside ``src/code_analyzer/graph/`` are scanned because the
``graph/`` sub-package itself is permitted to know about its own concrete
implementations.
"""

from __future__ import annotations

import ast
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_SRC_ROOT = Path(__file__).parent.parent.parent / "src" / "code_analyzer"
_GRAPH_DIR = _SRC_ROOT / "graph"

_FORBIDDEN_MODULES: frozenset[str] = frozenset(
    {
        "code_analyzer.graph.json_store",
        "code_analyzer.graph.neo4j_store",
    }
)

_FORBIDDEN_NAMES: frozenset[str] = frozenset({"JsonGraphStore", "Neo4jGraphStore"})


# ---------------------------------------------------------------------------
# AST helpers
# ---------------------------------------------------------------------------


def _collect_pipeline_files() -> list[Path]:
    """Return all .py files under src/code_analyzer/ except those in graph/."""
    return [
        p
        for p in _SRC_ROOT.rglob("*.py")
        if _GRAPH_DIR not in p.parents
    ]


def _check_imports(path: Path, tree: ast.Module) -> list[str]:
    """Return a list of violation messages for forbidden import statements."""
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module in _FORBIDDEN_MODULES:
                violations.append(
                    f"{path}:{node.lineno}: "
                    f"`from {module} import ...` is forbidden outside graph/"
                )
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _FORBIDDEN_MODULES:
                    violations.append(
                        f"{path}:{node.lineno}: "
                        f"`import {alias.name}` is forbidden outside graph/"
                    )
    return violations


def _check_isinstance_calls(path: Path, tree: ast.Module) -> list[str]:
    """Return violations for isinstance() calls referencing concrete backends."""
    violations: list[str] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "isinstance"
            and len(node.args) == 2
        ):
            continue

        type_arg = node.args[1]

        # isinstance(x, JsonGraphStore) or isinstance(x, Neo4jGraphStore)
        if isinstance(type_arg, ast.Name) and type_arg.id in _FORBIDDEN_NAMES:
            violations.append(
                f"{path}:{node.lineno}: "
                f"`isinstance(_, {type_arg.id})` is forbidden outside graph/"
            )

        # isinstance(x, (JsonGraphStore, Neo4jGraphStore))
        elif isinstance(type_arg, ast.Tuple):
            for elt in type_arg.elts:
                if isinstance(elt, ast.Name) and elt.id in _FORBIDDEN_NAMES:
                    violations.append(
                        f"{path}:{node.lineno}: "
                        f"`isinstance(_, ...{elt.id}...)` is forbidden outside graph/"
                    )

    return violations


# ---------------------------------------------------------------------------
# Test
# ---------------------------------------------------------------------------


def test_no_backend_imports_outside_graph() -> None:
    """Hard Gate II: no pipeline code imports concrete graph backend classes.

    Scans every .py file under src/code_analyzer/ (excluding graph/) using
    the Python ``ast`` module.  Fails with a detailed violation list if any
    file imports from ``json_store`` or ``neo4j_store`` directly, or calls
    ``isinstance`` against a concrete backend class.
    """
    pipeline_files = _collect_pipeline_files()
    assert pipeline_files, (
        f"No Python files found in {_SRC_ROOT} (excluding graph/). "
        "This likely means the source tree is missing — check the path."
    )

    violations: list[str] = []
    for path in pipeline_files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        violations.extend(_check_imports(path, tree))
        violations.extend(_check_isinstance_calls(path, tree))

    assert not violations, (
        "Hard Gate II violated — backend-specific symbols found outside graph/:\n"
        + "\n".join(f"  {v}" for v in violations)
    )
