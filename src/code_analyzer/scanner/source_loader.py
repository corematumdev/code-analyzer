"""Java source file loader for the scanner stage.

Walks each Maven module's ``src/main/java`` directory, stores every ``.java``
file in the :class:`~code_analyzer.graph.source_store.SourceStore`, and
returns a mapping from class FQN to SHA-256 source hash.

Contract guarantees
-------------------
- **G-1 filter**: ``src/test/java`` is silently skipped.  No test source file
  ever enters the store or appears in the result.  This is by design and is
  NOT listed as a "finding" in the verification report.
- **Encoding errors**: files that cannot be decoded as UTF-8 are recorded in
  ``SourceLoadResult.encoding_errors`` and silently skipped — they do NOT
  abort the load (Constitution Principle X).
- Aggregator modules (``packaging="pom"``) have no ``src/main/java``.  Calling
  :func:`load_module_sources` on them is safe and returns an empty result.

Public API
----------
``load_module_sources(module, project_path, source_store) -> SourceLoadResult``
``_path_to_fqn(java_file, src_main_java_root) -> str``  (exposed for tests)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from code_analyzer.graph.source_store import EncodingError
from code_analyzer.logging_events import EVENT_SCAN_SOURCE_LOADER_COMPLETED

if TYPE_CHECKING:
    from code_analyzer.graph.models import ModuleNode
    from code_analyzer.graph.source_store import SourceStore

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass
class SourceLoadResult:
    """Outcome of loading source files for one Maven module.

    Attributes
    ----------
    class_source_hashes:
        Mapping from class FQN (e.g. ``"com.example.Foo"``) to the 64-char
        lowercase hex SHA-256 of that file's byte content, as returned by
        :meth:`~code_analyzer.graph.source_store.SourceStore.put_file`.
    encoding_errors:
        List of ``(relative_path, error_message)`` tuples for files that
        raised :class:`~code_analyzer.graph.source_store.EncodingError`.
        These files are excluded from ``class_source_hashes`` and their
        corresponding ``ClassNode.source_hash`` remains as the placeholder
        value (SHA-256 of raw bytes — see contracts/content-stores.md §1).
    """

    class_source_hashes: dict[str, str] = field(default_factory=dict)
    encoding_errors: list[tuple[str, str]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _path_to_fqn(java_file: Path, src_main_java_root: Path) -> str:
    """Derive the Java class FQN from a ``.java`` file path.

    Parameters
    ----------
    java_file:
        Absolute or relative path to the ``.java`` file.
    src_main_java_root:
        Absolute path to the ``src/main/java`` directory that *java_file*
        lives under.

    Returns
    -------
    str
        Fully-qualified class name, e.g. ``"com.example.web.GreetingController"``.

    Examples
    --------
    >>> _path_to_fqn(
    ...     Path("/proj/api/src/main/java/com/example/Foo.java"),
    ...     Path("/proj/api/src/main/java"),
    ... )
    'com.example.Foo'
    """
    relative = java_file.relative_to(src_main_java_root)
    # Convert path separators to dots and strip the .java extension.
    parts = relative.parts
    if not parts:
        return ""
    last = parts[-1]
    if last.endswith(".java"):
        last = last[: -len(".java")]
    return ".".join(list(parts[:-1]) + [last])


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_module_sources(
    module: ModuleNode,
    project_path: Path,
    source_store: SourceStore,
) -> SourceLoadResult:
    """Walk ``src/main/java`` for *module* and store every ``.java`` file.

    Silently skips ``src/test/java`` per G-1 — this is by design and is
    never reported as an error or finding.

    Parameters
    ----------
    module:
        The Maven module to load.  Its ``relative_path`` is joined with
        *project_path* to locate ``src/main/java``.
    project_path:
        Absolute path to the Maven project root (the directory containing
        the root ``pom.xml``).
    source_store:
        A :class:`~code_analyzer.graph.source_store.SourceStore` instance
        that accepts :meth:`put_file` calls.

    Returns
    -------
    SourceLoadResult
        A result object with ``class_source_hashes`` and ``encoding_errors``.
    """
    result = SourceLoadResult()

    if module.packaging == "pom":
        # Aggregator module — no source to load.
        return result

    module_dir = project_path / module.relative_path
    src_main_java = module_dir / "src" / "main" / "java"

    if not src_main_java.exists():
        logger.debug(
            EVENT_SCAN_SOURCE_LOADER_COMPLETED,
            module_id=module.id,
            note="src/main/java not found; skipping",
            path=str(src_main_java),
        )
        return result

    files_stored = 0
    for java_file in sorted(src_main_java.rglob("*.java")):
        fqn = _path_to_fqn(java_file, src_main_java)
        if not fqn:
            continue
        try:
            source_hash = source_store.put_file(java_file)
        except EncodingError as exc:
            # Record the error; skip storing this file (Constitution Principle X).
            relative_str = str(java_file.relative_to(project_path))
            result.encoding_errors.append((relative_str, str(exc)))
            logger.warning(
                EVENT_SCAN_SOURCE_LOADER_COMPLETED,
                module_id=module.id,
                warning="Encoding error loading source file",
                path=relative_str,
                error=str(exc),
            )
            continue
        result.class_source_hashes[fqn] = source_hash
        files_stored += 1

    logger.info(
        EVENT_SCAN_SOURCE_LOADER_COMPLETED,
        module_id=module.id,
        files_stored=files_stored,
        encoding_errors=len(result.encoding_errors),
    )
    return result
