"""Unit tests for scanner/source_loader.py.

Contract obligations from contracts/scanner.md:
  - Walk respects G-1 filter: src/main/java only, src/test/java silently skipped.
  - Encoding errors captured in result, not raised.
  - Aggregator modules (packaging="pom") produce empty result.
  - class_source_hashes keyed by FQN derived from file path.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import MagicMock

from code_analyzer.graph.models import ModuleNode
from code_analyzer.graph.source_store import EncodingError
from code_analyzer.scanner.source_loader import (
    _path_to_fqn,
    load_module_sources,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _module(
    artifact_id: str = "app",
    group_id: str = "com.example",
    version: str = "1.0",
    packaging: str = "jar",
    relative_path: str = ".",
) -> ModuleNode:
    coord = f"{group_id}:{artifact_id}:{version}"
    return ModuleNode(
        id=coord,
        group_id=group_id,
        artifact_id=artifact_id,
        version=version,
        packaging=packaging,
        relative_path=relative_path,
        artifact=coord,
    )


def _make_source_store(*, raise_encoding_for: set[str] | None = None) -> MagicMock:
    """Return a mock SourceStore whose put_file returns a deterministic hash."""
    store = MagicMock()
    encoding_paths: set[str] = raise_encoding_for or set()

    def put_file(path: Path) -> str:
        if path.name in encoding_paths or str(path) in encoding_paths:
            raise EncodingError(f"Not valid UTF-8: {path}")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    store.put_file = put_file
    return store


def _write_java(directory: Path, relative: str, content: str = "// ok") -> Path:
    """Create a .java file under *directory/relative*, creating parents."""
    target = directory / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def _write_binary(directory: Path, relative: str) -> Path:
    """Create a file containing bytes that are not valid UTF-8."""
    target = directory / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\xff\xfe invalid utf-8 \x80\x81")
    return target


# ---------------------------------------------------------------------------
# TestPathToFqn
# ---------------------------------------------------------------------------


class TestPathToFqn:
    def test_simple_class(self, tmp_path: Path) -> None:
        root = tmp_path / "src/main/java"
        java = root / "com/example/Foo.java"
        assert _path_to_fqn(java, root) == "com.example.Foo"

    def test_nested_package(self, tmp_path: Path) -> None:
        root = tmp_path / "src/main/java"
        java = root / "com/example/web/controller/GreetingController.java"
        assert _path_to_fqn(java, root) == "com.example.web.controller.GreetingController"

    def test_top_level_class(self, tmp_path: Path) -> None:
        root = tmp_path / "src/main/java"
        java = root / "Foo.java"
        assert _path_to_fqn(java, root) == "Foo"

    def test_anonymous_inner_class_file(self, tmp_path: Path) -> None:
        """Outer$Inner.java → com.example.Outer$Inner (keeps $ intact)."""
        root = tmp_path / "src/main/java"
        java = root / "com/example/Outer$Inner.java"
        assert _path_to_fqn(java, root) == "com.example.Outer$Inner"


# ---------------------------------------------------------------------------
# TestLoadModuleSourcesBasic
# ---------------------------------------------------------------------------


class TestLoadModuleSourcesBasic:
    def test_empty_src_main_java_returns_empty_result(self, tmp_path: Path) -> None:
        (tmp_path / "src/main/java").mkdir(parents=True)
        store = _make_source_store()
        result = load_module_sources(_module(), tmp_path, store)
        assert result.class_source_hashes == {}
        assert result.encoding_errors == []

    def test_missing_src_main_java_returns_empty_result(
        self, tmp_path: Path
    ) -> None:
        store = _make_source_store()
        result = load_module_sources(_module(), tmp_path, store)
        assert result.class_source_hashes == {}

    def test_single_java_file(self, tmp_path: Path) -> None:
        _write_java(tmp_path, "src/main/java/com/example/Foo.java")
        store = _make_source_store()
        result = load_module_sources(_module(), tmp_path, store)
        assert "com.example.Foo" in result.class_source_hashes
        # Hash must be a 64-char lowercase hex string.
        h = result.class_source_hashes["com.example.Foo"]
        assert len(h) == 64
        assert h.islower() or all(c in "0123456789abcdef" for c in h)

    def test_multiple_java_files(self, tmp_path: Path) -> None:
        _write_java(tmp_path, "src/main/java/com/example/Foo.java")
        _write_java(tmp_path, "src/main/java/com/example/Bar.java")
        _write_java(tmp_path, "src/main/java/com/example/service/Baz.java")
        store = _make_source_store()
        result = load_module_sources(_module(), tmp_path, store)
        assert set(result.class_source_hashes.keys()) == {
            "com.example.Foo",
            "com.example.Bar",
            "com.example.service.Baz",
        }

    def test_hash_matches_sha256_of_file_content(self, tmp_path: Path) -> None:
        java_file = _write_java(
            tmp_path, "src/main/java/com/example/Foo.java", "class Foo {}"
        )
        store = _make_source_store()
        result = load_module_sources(_module(), tmp_path, store)
        expected = hashlib.sha256(java_file.read_bytes()).hexdigest()
        assert result.class_source_hashes["com.example.Foo"] == expected


# ---------------------------------------------------------------------------
# TestG1Filter — src/test/java must be silently skipped
# ---------------------------------------------------------------------------


class TestG1Filter:
    def test_test_sources_not_loaded(self, tmp_path: Path) -> None:
        """A fixture with both src/main/java and src/test/java — only main appears."""
        _write_java(tmp_path, "src/main/java/com/example/Foo.java")
        _write_java(tmp_path, "src/test/java/com/example/FooTest.java")
        store = _make_source_store()
        result = load_module_sources(_module(), tmp_path, store)
        assert "com.example.Foo" in result.class_source_hashes
        assert "com.example.FooTest" not in result.class_source_hashes

    def test_test_sources_not_in_encoding_errors(self, tmp_path: Path) -> None:
        """src/test/java files must NOT even appear as encoding errors."""
        _write_java(tmp_path, "src/main/java/com/example/Foo.java")
        _write_binary(tmp_path, "src/test/java/com/example/BrokenTest.java")
        store = _make_source_store()
        result = load_module_sources(_module(), tmp_path, store)
        # FooTest encoding error should NOT be recorded (it was silently skipped)
        error_paths = [p for p, _ in result.encoding_errors]
        assert not any("test" in p for p in error_paths)

    def test_only_java_files_are_processed(self, tmp_path: Path) -> None:
        """Non-.java files in src/main/java are not loaded."""
        _write_java(tmp_path, "src/main/java/com/example/Foo.java")
        # Create a non-.java file
        txt = tmp_path / "src/main/java/com/example/README.txt"
        txt.write_text("notes", encoding="utf-8")
        store = _make_source_store()
        result = load_module_sources(_module(), tmp_path, store)
        assert set(result.class_source_hashes.keys()) == {"com.example.Foo"}


# ---------------------------------------------------------------------------
# TestEncodingErrorCapture
# ---------------------------------------------------------------------------


class TestEncodingErrorCapture:
    def _make_failing_store(self, bad_path: Path) -> MagicMock:
        """Return a store that raises EncodingError for *bad_path*."""
        store = MagicMock()

        def put_file(path: Path) -> str:
            if path == bad_path:
                raise EncodingError(f"Not valid UTF-8: {path}")
            return hashlib.sha256(path.read_bytes()).hexdigest()

        store.put_file = put_file
        return store

    def test_encoding_error_recorded_not_raised(self, tmp_path: Path) -> None:
        bad = _write_binary(tmp_path, "src/main/java/com/example/Broken.java")
        _write_java(tmp_path, "src/main/java/com/example/Good.java")
        store = self._make_failing_store(bad)
        # Must NOT raise — encoding errors are recorded
        result = load_module_sources(_module(), tmp_path, store)
        assert len(result.encoding_errors) == 1

    def test_encoding_error_path_recorded(self, tmp_path: Path) -> None:
        bad = _write_binary(tmp_path, "src/main/java/com/example/Broken.java")
        store = self._make_failing_store(bad)
        result = load_module_sources(_module(), tmp_path, store)
        error_paths = [p for p, _ in result.encoding_errors]
        assert any("Broken.java" in p for p in error_paths)

    def test_encoding_error_message_recorded(self, tmp_path: Path) -> None:
        bad = _write_binary(tmp_path, "src/main/java/com/example/Broken.java")
        store = self._make_failing_store(bad)
        result = load_module_sources(_module(), tmp_path, store)
        _, error_msg = result.encoding_errors[0]
        assert error_msg  # non-empty message

    def test_good_files_still_loaded_after_encoding_error(
        self, tmp_path: Path
    ) -> None:
        bad = _write_binary(tmp_path, "src/main/java/com/example/Broken.java")
        _write_java(tmp_path, "src/main/java/com/example/Good.java")
        store = self._make_failing_store(bad)
        result = load_module_sources(_module(), tmp_path, store)
        assert "com.example.Good" in result.class_source_hashes
        assert "com.example.Broken" not in result.class_source_hashes

    def test_multiple_encoding_errors_all_recorded(self, tmp_path: Path) -> None:
        bad1 = _write_binary(tmp_path, "src/main/java/com/example/A.java")
        bad2 = _write_binary(tmp_path, "src/main/java/com/example/B.java")
        _write_java(tmp_path, "src/main/java/com/example/Good.java")

        store = MagicMock()

        def put_file(path: Path) -> str:
            if path in (bad1, bad2):
                raise EncodingError(f"bad: {path.name}")
            return hashlib.sha256(path.read_bytes()).hexdigest()

        store.put_file = put_file
        result = load_module_sources(_module(), tmp_path, store)
        assert len(result.encoding_errors) == 2
        assert "com.example.Good" in result.class_source_hashes


# ---------------------------------------------------------------------------
# TestAggregatorModule
# ---------------------------------------------------------------------------


class TestAggregatorModule:
    def test_aggregator_pom_returns_empty_result(self, tmp_path: Path) -> None:
        _write_java(tmp_path, "src/main/java/com/example/Foo.java")
        store = _make_source_store()
        aggregator = _module(packaging="pom")
        result = load_module_sources(aggregator, tmp_path, store)
        assert result.class_source_hashes == {}
        assert result.encoding_errors == []

    def test_aggregator_does_not_call_put_file(self, tmp_path: Path) -> None:
        store = MagicMock()
        aggregator = _module(packaging="pom")
        load_module_sources(aggregator, tmp_path, store)
        store.put_file.assert_not_called()


# ---------------------------------------------------------------------------
# TestModuleRelativePath — module in subdirectory
# ---------------------------------------------------------------------------


class TestModuleRelativePath:
    def test_loads_from_module_subdirectory(self, tmp_path: Path) -> None:
        """Module at relative_path='api' — src/main/java is under api/."""
        (tmp_path / "api").mkdir()
        _write_java(
            tmp_path / "api",
            "src/main/java/com/example/api/ApiController.java",
        )
        mod = _module(relative_path="api")
        store = _make_source_store()
        result = load_module_sources(mod, tmp_path, store)
        assert "com.example.api.ApiController" in result.class_source_hashes

    def test_does_not_load_files_from_sibling_modules(self, tmp_path: Path) -> None:
        """Only the module's own src/main/java is walked, not sibling modules."""
        (tmp_path / "api").mkdir()
        (tmp_path / "domain").mkdir()
        _write_java(tmp_path / "api", "src/main/java/com/example/ApiClass.java")
        _write_java(
            tmp_path / "domain", "src/main/java/com/example/DomainClass.java"
        )
        mod = _module(relative_path="api")
        store = _make_source_store()
        result = load_module_sources(mod, tmp_path, store)
        assert "com.example.ApiClass" in result.class_source_hashes
        assert "com.example.DomainClass" not in result.class_source_hashes
