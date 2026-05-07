"""Tests for structured logging configuration and event-key discipline.

test_event_keys_in_namespace  (T016 / T112)
    AST-scans every Python source file under src/code_analyzer/ and asserts
    that every logger.{info,warning,error,debug}(literal, ...) call uses an
    event key that exists in logging_events.ALL_EVENT_KEYS.

    This is the automated enforcement of the closed-namespace contract from
    research.md §11.  It runs as part of the normal unit test suite so
    violations are caught immediately, not at code-review time.

    T112 additions (now that the codebase is complete):
      - Minimum file-scan count guards against accidentally shrinking _SRC_ROOT.
      - Minimum call-count guard ensures the test is never vacuously green.
      - Companion test asserts no duplicate string values exist in the namespace.

test_no_duplicate_event_key_values  (T112)
    Asserts that every EVENT_* constant in logging_events.py has a unique
    dotted-string value.  Duplicates break the cost command's analytics and
    can silently hide missing events.

test_configure_logging_creates_file
    Smoke-test: configure_logging() should create the log file directory and
    return an existing path.

test_configure_logging_idempotent
    Calling configure_logging() twice must not accumulate duplicate handlers
    on the root logger.

test_new_run_id_uniqueness
    new_run_id() must return distinct values on successive calls.
"""

from __future__ import annotations

import ast
import logging
from pathlib import Path

import pytest

import code_analyzer.logging_events as _events_module
from code_analyzer.logging_config import configure_logging, new_run_id
from code_analyzer.logging_events import ALL_EVENT_KEYS

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SRC_ROOT = Path(__file__).parent.parent.parent / "src" / "code_analyzer"

_LOGGER_METHODS = {"info", "warning", "error", "debug", "critical"}

# T112 scope guardrails — alert if the codebase is accidentally pruned.
_MIN_PY_FILES = 30      # code-analyzer-v3 has 40+ source files
_MIN_LOGGER_CALLS = 50  # codebase emits 80+ structured log calls

# All EVENT_* constant names defined in logging_events.py.
_EVENT_CONSTANT_NAMES: frozenset[str] = frozenset(
    name
    for name, value in vars(_events_module).items()
    if name.startswith("EVENT_") and isinstance(value, str)
)


def _build_module_string_constants(tree: ast.Module) -> dict[str, str]:
    """Return a mapping of name → string value for all module-level assignments.

    Only simple ``NAME = "literal"`` forms at module scope are captured.  This
    lets the collector resolve private aliases like::

        _EVENT_PACKAGE_CACHED = EVENT_SYNTHESIS_PACKAGE_LOOKUP_CACHED

    when the right-hand side is itself a name from ``_events_module``.  Two
    passes are made:

    Pass 1 — inline string literals:  ``NAME = "dotted.key"``
    Pass 2 — name aliases:            ``NAME = OTHER_NAME`` where OTHER_NAME
              was resolved in pass 1 or exists in ``_events_module``.
    """
    constants: dict[str, str] = {}

    # Pass 1: direct string literals.
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            continue
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            constants[node.targets[0].id] = node.value.value

    # Pass 2: name aliases (e.g. _X = EVENT_Y or _X = events_mod.EVENT_Y).
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            continue
        name = node.targets[0].id
        if name in constants:
            continue  # already resolved in pass 1

        ref_name: str | None = None
        if isinstance(node.value, ast.Name):
            ref_name = node.value.id
        elif isinstance(node.value, ast.Attribute):
            ref_name = node.value.attr

        if ref_name is not None:
            # Try the file's own constants first, then _events_module.
            if ref_name in constants:
                constants[name] = constants[ref_name]
            else:
                resolved = getattr(_events_module, ref_name, None)
                if isinstance(resolved, str):
                    constants[name] = resolved

    return constants


def _collect_logger_calls(path: Path) -> list[tuple[Path, int, str]]:
    """Return (file, line, resolved_event_key) for every logger.<method>(...) call.

    The codebase uses structlog-style calls where the first positional argument is
    a module-level constant reference, not an inline string literal.  Three
    first-argument forms are handled:

    1. String literal  → logger.info("some.event.key", ...)
       Captured as-is.

    2. Bare name       → logger.info(EVENT_SCAN_STARTED, ...)
       Resolved against the file's own module-level constants first, then
       against ``_events_module``.  Yields ``<name:X>`` sentinel if not found.

    3. Attribute ref   → logger.info(events.EVENT_SCAN_STARTED, ...)
       Same resolution using the attribute name portion.
    """
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []

    # Build a per-file constant table to resolve local aliases like
    # _EVENT_PACKAGE_CACHED = EVENT_SYNTHESIS_PACKAGE_LOOKUP_CACHED
    local_constants = _build_module_string_constants(tree)  # type: ignore[arg-type]

    results: list[tuple[Path, int, str]] = []

    def _resolve_name(ref: str) -> str:
        """Return the event-key string for ``ref``, or ``<name:ref>`` sentinel."""
        if ref in local_constants:
            return local_constants[ref]
        resolved = getattr(_events_module, ref, None)
        if isinstance(resolved, str):
            return resolved
        return f"<name:{ref}>"

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        # Match: logger.info(...)  log.warning(...)  self._log.error(...)
        # Check attribute name only — covers any variable name for the logger.
        if not isinstance(func, ast.Attribute):
            continue
        if func.attr not in _LOGGER_METHODS:
            continue
        if not node.args:
            continue

        first_arg = node.args[0]

        if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
            results.append((path, node.lineno, first_arg.value))
        elif isinstance(first_arg, ast.Name):
            results.append((path, node.lineno, _resolve_name(first_arg.id)))
        elif isinstance(first_arg, ast.Attribute):
            results.append((path, node.lineno, _resolve_name(first_arg.attr)))

    return results


def _all_logger_calls() -> list[tuple[Path, int, str]]:
    """Walk the entire src/code_analyzer tree and collect every logger call site."""
    calls: list[tuple[Path, int, str]] = []
    for py_file in _SRC_ROOT.rglob("*.py"):
        calls.extend(_collect_logger_calls(py_file))
    return calls


# ---------------------------------------------------------------------------
# The namespace gate — this is the canonical Hard Principle X enforcement
# ---------------------------------------------------------------------------


def test_event_keys_in_namespace() -> None:
    """Every logger.<level>(literal) call site must use a key from ALL_EVENT_KEYS.

    Files with no logger calls are silently skipped.
    Violations are reported together so the developer can fix them all at once.

    Scope guards (T112): assert the scan actually found a meaningful number of
    source files and call sites so this test can never pass vacuously if
    _SRC_ROOT drifts or the rglob pattern is accidentally restricted.
    """
    all_calls = _all_logger_calls()
    scanned_files = {fp for fp, _, _ in all_calls}

    # --- T112 scope guardrails ---
    all_py_files = list(_SRC_ROOT.rglob("*.py"))
    if len(all_py_files) < _MIN_PY_FILES:
        pytest.fail(
            f"Scan scope too small: found only {len(all_py_files)} .py file(s) "
            f"under {_SRC_ROOT} (expected >= {_MIN_PY_FILES}). "
            f"Check that _SRC_ROOT is correct."
        )
    if len(all_calls) < _MIN_LOGGER_CALLS:
        pytest.fail(
            f"Too few logger calls found: {len(all_calls)} across "
            f"{len(scanned_files)} file(s) (expected >= {_MIN_LOGGER_CALLS}). "
            f"The AST collector may have broken or the codebase was pruned."
        )

    # --- Core namespace gate ---
    violations: list[str] = []
    for file_path, line_no, event_key in all_calls:
        if event_key not in ALL_EVENT_KEYS:
            rel = file_path.relative_to(_SRC_ROOT.parent.parent)
            violations.append(f"  {rel}:{line_no} — unknown event key: {event_key!r}")

    if violations:
        violation_list = "\n".join(violations)
        pytest.fail(
            f"Found {len(violations)} logger call(s) using event keys not in "
            f"logging_events.ALL_EVENT_KEYS.\n"
            f"Add the missing key(s) to src/code_analyzer/logging_events.py:\n"
            f"{violation_list}"
        )


def test_no_duplicate_event_key_values() -> None:
    """No two EVENT_* constants in logging_events.py may share the same string value.

    Duplicate values break analytics (the cost command counts events by key string),
    cause misleading log searches, and hide missing keys from ALL_EVENT_KEYS checks.
    """
    seen: dict[str, str] = {}  # value -> name
    duplicates: list[str] = []

    for name, value in vars(_events_module).items():
        if not name.startswith("EVENT_") or not isinstance(value, str):
            continue
        if value in seen:
            duplicates.append(
                f"  {name!r} and {seen[value]!r} both have value {value!r}"
            )
        else:
            seen[value] = name

    if duplicates:
        dup_list = "\n".join(duplicates)
        pytest.fail(
            f"Found {len(duplicates)} duplicate EVENT_* value(s) in "
            f"logging_events.py:\n{dup_list}"
        )


# ---------------------------------------------------------------------------
# Functional smoke tests for configure_logging
# ---------------------------------------------------------------------------


def test_configure_logging_creates_file(tmp_path: Path) -> None:
    """configure_logging() must create the log file and return an existing path."""
    log_file = configure_logging(level="INFO", output_dir=tmp_path)

    assert log_file.exists(), f"Log file not created: {log_file}"
    assert log_file.suffix == ".jsonl"
    assert "run-" in log_file.name
    assert (tmp_path / "logs").is_dir()


def test_configure_logging_idempotent(tmp_path: Path) -> None:
    """Calling configure_logging() twice must not accumulate duplicate handlers."""
    configure_logging(level="INFO", output_dir=tmp_path)
    handler_count_after_first = len(logging.getLogger().handlers)

    configure_logging(level="DEBUG", output_dir=tmp_path)
    handler_count_after_second = len(logging.getLogger().handlers)

    assert handler_count_after_second == handler_count_after_first, (
        f"Handler count grew from {handler_count_after_first} to "
        f"{handler_count_after_second} on second configure_logging() call."
    )


def test_configure_logging_respects_level(tmp_path: Path) -> None:
    """The root logger level must match the requested level string."""
    configure_logging(level="WARNING", output_dir=tmp_path)
    assert logging.getLogger().level == logging.WARNING

    configure_logging(level="DEBUG", output_dir=tmp_path)
    assert logging.getLogger().level == logging.DEBUG


def test_new_run_id_uniqueness() -> None:
    """new_run_id() must produce distinct values on successive calls."""
    ids = {new_run_id() for _ in range(50)}
    assert len(ids) == 50, "new_run_id() produced duplicate IDs"


def test_new_run_id_format() -> None:
    """new_run_id() must return a 12-character hex string."""
    run_id = new_run_id()
    assert len(run_id) == 12
    assert all(c in "0123456789abcdef" for c in run_id)
