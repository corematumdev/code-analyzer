"""Static import boundary tests — Hard Gate II and Strong Principle VIII.

AST-scans every Python file under src/code_analyzer/ to enforce two rules:

Hard Gate II — GraphStore boundary (Constitution Principle II):
  No file *outside* src/code_analyzer/graph/ may import the concrete backend
  modules (json_store, neo4j_store) or call isinstance() against the concrete
  backend classes (JsonGraphStore, Neo4jGraphStore).

Strong Principle VIII — Anthropic SDK boundary (Constitution Principle VIII v1.1.0):
  The ``anthropic`` SDK (``import anthropic`` / ``from anthropic import …`` /
  ``from anthropic.X import …``) may appear in exactly ONE source file:
  ``src/code_analyzer/llm/providers/anthropic.py``.  All other source files that
  import ``anthropic`` are Constitution violations.

Adding a new vendor SDK boundary (Feature 003+) is a single-tuple addition to
the ``_RULES`` list — no structural changes required.
"""

from __future__ import annotations

import ast
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_SRC_ROOT = Path(__file__).parent.parent.parent / "src" / "code_analyzer"

# ---------------------------------------------------------------------------
# Rules: (forbidden_prefixes, exclusion_paths, label)
#
# forbidden_prefixes — frozenset of import prefixes to forbid.
#   A source import matches if:
#     module == prefix  OR  module.startswith(prefix + ".")
#   This catches both exact matches (e.g. "code_analyzer.graph.json_store")
#   and namespace sub-imports (e.g. "anthropic.types" matches prefix "anthropic").
#
# exclusion_paths — frozenset of Paths that are *allowed* to use these imports.
#   A Path can be a directory (any file inside is excluded) or a specific file.
#
# label — human-readable name used in violation messages.
# ---------------------------------------------------------------------------

_RULES: list[tuple[frozenset[str], frozenset[Path], str]] = [
    # Hard Gate II: concrete graph backend modules must not leak into pipeline code.
    (
        frozenset(
            {
                "code_analyzer.graph.json_store",
                "code_analyzer.graph.neo4j_store",
            }
        ),
        frozenset({_SRC_ROOT / "graph"}),  # entire graph/ directory is excluded
        "Hard Gate II: GraphStore boundary",
    ),
    # Strong Principle VIII: anthropic SDK confined to AnthropicProvider module.
    # Prefix "anthropic" matches: `import anthropic`, `from anthropic import …`,
    # `from anthropic.types import …`, etc.
    (
        frozenset({"anthropic"}),
        frozenset({_SRC_ROOT / "llm" / "providers" / "anthropic.py"}),
        "Strong Principle VIII: Anthropic SDK boundary",
    ),
]

# GraphStore isinstance checks — specific to the GraphStore rule.
_FORBIDDEN_GRAPH_NAMES: frozenset[str] = frozenset({"JsonGraphStore", "Neo4jGraphStore"})


# ---------------------------------------------------------------------------
# AST helpers
# ---------------------------------------------------------------------------


def _file_is_excluded(path: Path, exclusion_paths: frozenset[Path]) -> bool:
    """Return True if *path* is covered by any entry in *exclusion_paths*.

    An exclusion entry can be:
      - A directory  → any file whose parent chain includes that directory.
      - A specific file → only that exact file.
    """
    for excl in exclusion_paths:
        if excl.is_dir() and (excl in path.parents or path == excl):
            return True
        if not excl.is_dir() and path == excl:
            return True
    return False


def _import_matches_prefix(module_name: str, forbidden_prefixes: frozenset[str]) -> bool:
    """Return True if *module_name* matches any forbidden prefix.

    Matches if the module name equals the prefix exactly, or starts with
    ``prefix + "."`` (covering sub-module imports like ``anthropic.types``).
    """
    for prefix in forbidden_prefixes:
        if module_name == prefix or module_name.startswith(prefix + "."):
            return True
    return False


def _check_imports(
    path: Path,
    tree: ast.Module,
    forbidden_prefixes: frozenset[str],
    label: str,
) -> list[str]:
    """Return violation messages for forbidden import statements."""
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if _import_matches_prefix(module, forbidden_prefixes):
                violations.append(
                    f"{path}:{node.lineno}: "
                    f"`from {module} import ...` violates {label}"
                )
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if _import_matches_prefix(alias.name, forbidden_prefixes):
                    violations.append(
                        f"{path}:{node.lineno}: "
                        f"`import {alias.name}` violates {label}"
                    )
    return violations


def _check_isinstance_calls(path: Path, tree: ast.Module) -> list[str]:
    """Return violations for isinstance() calls referencing concrete GraphStore types.

    This check is specific to the GraphStore rule (Hard Gate II).
    """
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

        if isinstance(type_arg, ast.Name) and type_arg.id in _FORBIDDEN_GRAPH_NAMES:
            violations.append(
                f"{path}:{node.lineno}: "
                f"`isinstance(_, {type_arg.id})` is forbidden outside graph/"
            )

        elif isinstance(type_arg, ast.Tuple):
            for elt in type_arg.elts:
                if isinstance(elt, ast.Name) and elt.id in _FORBIDDEN_GRAPH_NAMES:
                    violations.append(
                        f"{path}:{node.lineno}: "
                        f"`isinstance(_, ...{elt.id}...)` is forbidden outside graph/"
                    )

    return violations


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_no_forbidden_imports() -> None:
    """Enforce all import boundary rules defined in _RULES.

    For each rule, scans every .py file under src/code_analyzer/ (excluding
    files/directories listed in the rule's exclusion_paths) and asserts that
    no import statement references a forbidden module prefix.

    Rules currently enforced:
      - Hard Gate II: GraphStore concrete backends stay inside graph/
      - Strong Principle VIII: anthropic SDK stays inside AnthropicProvider
    """
    all_violations: list[str] = []

    for forbidden_prefixes, exclusion_paths, label in _RULES:
        source_files = [
            p
            for p in _SRC_ROOT.rglob("*.py")
            if not _file_is_excluded(p, exclusion_paths)
        ]
        assert source_files, (
            f"[{label}] No Python files found in {_SRC_ROOT}. "
            "This likely means the source tree is missing — check the path."
        )

        for path in source_files:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            all_violations.extend(_check_imports(path, tree, forbidden_prefixes, label))

    assert not all_violations, (
        "Import boundary violation(s) detected:\n"
        + "\n".join(f"  {v}" for v in all_violations)
    )


def test_no_backend_imports_outside_graph() -> None:
    """Hard Gate II: no pipeline code calls isinstance() with concrete graph backends.

    Complements test_no_forbidden_imports (which covers import statements).
    Scans every .py file under src/code_analyzer/ *excluding* graph/ and
    asserts that no isinstance() call references JsonGraphStore or Neo4jGraphStore.
    """
    graph_dir = _SRC_ROOT / "graph"
    pipeline_files = [p for p in _SRC_ROOT.rglob("*.py") if graph_dir not in p.parents]
    assert pipeline_files, (
        f"No Python files found in {_SRC_ROOT} (excluding graph/). "
        "This likely means the source tree is missing — check the path."
    )

    violations: list[str] = []
    for path in pipeline_files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        violations.extend(_check_isinstance_calls(path, tree))

    assert not violations, (
        "Hard Gate II violated — isinstance() with concrete backend types found outside graph/:\n"
        + "\n".join(f"  {v}" for v in violations)
    )


def test_no_anthropic_at_top_of_factory() -> None:
    """Strong Principle VIII (R0.3): factory.py must NOT eagerly import provider modules.

    Top-level (module-scope) statements in src/code_analyzer/llm/factory.py
    must not import any ``code_analyzer.llm.providers.*`` symbol.  Provider
    imports are required to be lazy — inside the ``build_llm_provider`` function
    body — so that importing the factory does not drag in any vendor SDK.

    This test is independent of the runtime subprocess check in TestLazyImport
    (test_factory.py) and enforces the same invariant via static AST analysis.
    """
    factory_path = _SRC_ROOT / "llm" / "factory.py"
    assert factory_path.exists(), f"factory.py not found at {factory_path}"

    source = factory_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(factory_path))

    violations: list[str] = []
    for node in tree.body:  # only TOP-LEVEL statements
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.startswith("code_analyzer.llm.providers"):
                violations.append(
                    f"factory.py:{node.lineno}: top-level `from {module} import ...` "
                    "— provider imports must be lazy (inside build_llm_provider body)"
                )
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("code_analyzer.llm.providers"):
                    violations.append(
                        f"factory.py:{node.lineno}: top-level `import {alias.name}` "
                        "— provider imports must be lazy (inside build_llm_provider body)"
                    )

    assert not violations, (
        "Strong Principle VIII (R0.3) violated — factory.py has top-level provider imports:\n"
        + "\n".join(f"  {v}" for v in violations)
    )
