"""Integration tests for JqassistantSession against a real jQAssistant binary.

These tests are the "spike" artifact described in build prompt §12 step 2.
They validate the embedded-server-mode decision end-to-end: the code-analyzer
can start jQAssistant, scan real compiled Java bytecode, and retrieve facts
via Cypher queries.

**Skip conditions** (handled automatically by tests/integration/conftest.py):
  - ``jqassistant.sh`` is not on PATH  →  all tests in this file are skipped.
  - The multimodule fixture compiled classes are absent  →  individual tests
    skip with a clear message pointing to the required ``mvn compile`` step.

**To run these tests manually**:
  1. Install jQAssistant (e.g. ``~/tools/jqassistant``) and add its ``bin/``
     directory to PATH.
  2. Build the multimodule fixture:
       ``cd tests/fixtures/multimodule-spring-app && mvn compile``
  3. ``uv run pytest tests/integration/test_jqassistant_real.py -v``
"""

from __future__ import annotations

from pathlib import Path

import pytest

from code_analyzer.config import JqassistantConfig
from code_analyzer.graph.models import ModuleNode
from code_analyzer.scanner.jqassistant import JqassistantSession, ScanResult

# ---------------------------------------------------------------------------
# Constants / paths
# ---------------------------------------------------------------------------

FIXTURE_ROOT = Path(__file__).parent.parent / "fixtures" / "multimodule-spring-app"

# Maven coordinates used for the root / parent module.
ROOT_MODULE_ID = "com.example:multimodule-spring-app:1.0-SNAPSHOT"

# Sub-modules to scan (must match the POM structure of the fixture).
_MODULES = [
    ("com.example:api:1.0-SNAPSHOT", "api"),
    ("com.example:service:1.0-SNAPSHOT", "service"),
]

# Known class FQNs that must appear in the query results.
_EXPECTED_CLASSES = {
    "GreetingController",
    "GreetingService",
    "GreetingRepository",
    "Greeting",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_module(module_id: str, relative_path: str) -> ModuleNode:
    parts = module_id.split(":")
    group_id, artifact_id, version = parts[0], parts[1], parts[2]
    return ModuleNode(
        id=module_id,
        group_id=group_id,
        artifact_id=artifact_id,
        version=version,
        packaging="jar",
        relative_path=relative_path,
        artifact=module_id,
    )


def _make_config() -> JqassistantConfig:
    return JqassistantConfig(
        binary_name="jqassistant.sh",
        server_start_timeout_seconds=60,
        scan_timeout_seconds=300,
        database="neo4j",
    )


def _fixture_classes_dir(relative_path: str) -> Path:
    return FIXTURE_ROOT / relative_path / "target" / "classes"


def _require_fixture_compiled(relative_path: str) -> Path:
    """Return the compiled classes dir, skipping if it doesn't exist."""
    classes_dir = _fixture_classes_dir(relative_path)
    if not classes_dir.exists():
        pytest.skip(
            f"Fixture compiled classes not found at {classes_dir}. "
            f"Run 'mvn compile' inside {FIXTURE_ROOT} first."
        )
    return classes_dir


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
class TestJqassistantSessionLifecycle:
    """Verify that the embedded server starts, accepts queries, and stops."""

    def test_context_manager_starts_and_stops(self) -> None:
        """JqassistantSession can be entered and exited without raising."""
        config = _make_config()
        with JqassistantSession(config) as session:
            assert session._store_uri is not None
            assert session._driver is None
            assert session._server_process is None
            session.query("MATCH (n:Type) RETURN n LIMIT 1")
            assert session._driver is not None
            assert session._port is not None

    def test_empty_query_returns_list(self) -> None:
        """A valid Cypher query returns a list (possibly empty before scanning)."""
        config = _make_config()
        with JqassistantSession(config) as session:
            results = session.query("MATCH (n:Type) RETURN n.fqn AS fqn LIMIT 1")
            assert isinstance(results, list)


@pytest.mark.requires_jqassistant
class TestScanAndQuery:
    """Scan the multimodule fixture and assert known classes appear in results."""

    def test_scan_module_returns_succeeded_true(self) -> None:
        """scan_module returns ScanResult.succeeded == True for valid classes dir."""
        relative_path = _MODULES[0][1]
        classes_dir = _require_fixture_compiled(relative_path)
        module = _make_module(_MODULES[0][0], relative_path)

        with JqassistantSession(_make_config()) as session:
            result = session.scan_module(module, classes_dir)

        assert isinstance(result, ScanResult)
        assert result.succeeded is True, f"Scan failed: {result.error}"
        assert result.module_id == _MODULES[0][0]

    def test_classes_query_returns_expected_types(self) -> None:
        """After scanning all sub-modules, QUERY_CLASSES returns the known fixture classes."""
        from code_analyzer.scanner.cypher_queries import QUERY_CLASSES_WITH_ANNOTATIONS

        with JqassistantSession(_make_config()) as session:
            for module_id, relative_path in _MODULES:
                classes_dir = _require_fixture_compiled(relative_path)
                module = _make_module(module_id, relative_path)
                result = session.scan_module(module, classes_dir)
                assert result.succeeded, (
                    f"Scan of {module_id} failed: {result.error}"
                )

            rows = session.query(QUERY_CLASSES_WITH_ANNOTATIONS)

        assert len(rows) > 0, "Expected non-empty query results after scanning fixture"

        found_names = {row.get("name") for row in rows}
        for expected in _EXPECTED_CLASSES:
            assert expected in found_names, (
                f"Expected class '{expected}' not found in query results. "
                f"Found: {sorted(found_names)}"
            )

    def test_methods_query_returns_results(self) -> None:
        """After scanning, QUERY_METHODS returns method records."""
        from code_analyzer.scanner.cypher_queries import QUERY_METHODS_WITH_DETAILS

        with JqassistantSession(_make_config()) as session:
            for module_id, relative_path in _MODULES:
                classes_dir = _require_fixture_compiled(relative_path)
                session.scan_module(
                    _make_module(module_id, relative_path), classes_dir
                )

            rows = session.query(QUERY_METHODS_WITH_DETAILS)

        assert len(rows) > 0, "Expected method rows after scanning fixture"
        first = rows[0]
        assert "name" in first, f"Expected 'name' column in method row: {first}"
        assert "declaring_type_fqn" in first, (
            f"Expected 'declaring_type_fqn' column in method row: {first}"
        )

    def test_scan_nonexistent_dir_returns_failed_result(self) -> None:
        """scan_module with a missing classes_dir returns succeeded=False."""
        missing = FIXTURE_ROOT / "nonexistent" / "target" / "classes"
        module = _make_module("com.example:ghost:1.0", "nonexistent")

        with JqassistantSession(_make_config()) as session:
            result = session.scan_module(module, missing)

        assert result.succeeded is False
        assert result.error is not None

    def test_inheritance_query_returns_results(self) -> None:
        """After scanning, QUERY_INHERITANCE_AND_INTERFACES returns edges."""
        from code_analyzer.scanner.cypher_queries import QUERY_INHERITANCE_AND_INTERFACES

        with JqassistantSession(_make_config()) as session:
            for module_id, relative_path in _MODULES:
                classes_dir = _require_fixture_compiled(relative_path)
                session.scan_module(_make_module(module_id, relative_path), classes_dir)

            rows = session.query(QUERY_INHERITANCE_AND_INTERFACES)

        assert isinstance(rows, list)
        if rows:
            first = rows[0]
            assert "from_fqn" in first
            assert "to_fqn" in first
            assert "kind" in first
            assert first["kind"] in ("EXTENDS", "IMPLEMENTS")
