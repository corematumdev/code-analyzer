"""Unit tests for FilesystemSourceStore — T027.

Covers contracts/content-stores.md §1 test obligations:
  - Round-trip: put_file → get_file returns identical content.
  - Idempotency: putting the same file twice writes once (storage mtime stable).
  - Method-source slicing: correct slice for 1-line, multi-line, last-line-of-file.
  - Identical-content sharing: two files with the same bytes produce one hash and
    one storage entry.
  - Boundary errors: start_line < 1, start_line > end_line, end_line > line_count
    all raise ValueError.
  - KeyError when hash is absent.
  - EncodingError on non-UTF-8 input.
  - has() reflects put/absent state.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

import pytest

from code_analyzer.graph.source_store import (
    EncodingError,
    FilesystemSourceStore,
    SourceStoreError,
)

if TYPE_CHECKING:
    from pathlib import Path

# ---------------------------------------------------------------------------
# Test-data helpers
# ---------------------------------------------------------------------------

_JAVA_CONTENT = (
    "package com.example;\n"
    "\n"
    "public class Foo {\n"
    "    public void bar() {\n"
    '        System.out.println("hello");\n'
    "    }\n"
    "}\n"
)
# _JAVA_CONTENT has 7 lines (each ends with \n, last line is "}\n")
_JAVA_LINE_COUNT = len(_JAVA_CONTENT.splitlines(keepends=True))  # 7


def _write_java(
    tmp_path: Path,
    name: str = "Foo.java",
    content: str = _JAVA_CONTENT,
) -> Path:
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


def _sha256_of(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def store(tmp_path: Path) -> FilesystemSourceStore:
    """Provide a fresh FilesystemSourceStore backed by a per-test temp dir."""
    return FilesystemSourceStore(output_root=tmp_path / "output")


# ---------------------------------------------------------------------------
# TestPutAndGetFile — round-trip
# ---------------------------------------------------------------------------


class TestPutAndGetFile:
    def test_put_returns_sha256_hash(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        path = _write_java(tmp_path)
        h = store.put_file(path)
        assert h == _sha256_of(_JAVA_CONTENT)

    def test_hash_is_64_hex_chars(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        path = _write_java(tmp_path)
        h = store.put_file(path)
        assert len(h) == 64
        assert all(c in "0123456789abcdef" for c in h)

    def test_get_file_returns_identical_content(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        path = _write_java(tmp_path)
        h = store.put_file(path)
        assert store.get_file(h) == _JAVA_CONTENT

    def test_stored_file_exists_at_expected_path(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        path = _write_java(tmp_path)
        h = store.put_file(path)
        expected = tmp_path / "output" / "source" / h[:2] / f"{h}.java"
        assert expected.exists()

    def test_stored_content_matches_original_bytes(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        path = _write_java(tmp_path)
        h = store.put_file(path)
        assert store.get_file(h) == path.read_text(encoding="utf-8")

    def test_different_content_produces_different_hash(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        p1 = _write_java(tmp_path, "A.java", "class A {}")
        p2 = _write_java(tmp_path, "B.java", "class B {}")
        assert store.put_file(p1) != store.put_file(p2)


# ---------------------------------------------------------------------------
# TestIdempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    def test_same_file_twice_returns_same_hash(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        path = _write_java(tmp_path)
        h1 = store.put_file(path)
        h2 = store.put_file(path)
        assert h1 == h2

    def test_same_file_twice_does_not_overwrite_storage(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        path = _write_java(tmp_path)
        h = store.put_file(path)
        stored = tmp_path / "output" / "source" / h[:2] / f"{h}.java"
        mtime_after_first = stored.stat().st_mtime_ns
        store.put_file(path)  # second put — must be a no-op
        assert stored.stat().st_mtime_ns == mtime_after_first

    def test_identical_content_from_two_paths_shares_one_entry(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        """Two files with the same bytes → same hash → one storage file."""
        pa = _write_java(tmp_path, "Copy1.java")
        pb = _write_java(tmp_path, "Copy2.java")
        ha = store.put_file(pa)
        hb = store.put_file(pb)
        assert ha == hb
        # Only one .java file should exist in the storage sub-directory
        storage_dir = tmp_path / "output" / "source" / ha[:2]
        assert len(list(storage_dir.glob("*.java"))) == 1


# ---------------------------------------------------------------------------
# TestHas
# ---------------------------------------------------------------------------


class TestHas:
    def test_has_false_before_put(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        expected_hash = _sha256_of(_JAVA_CONTENT)
        assert store.has(expected_hash) is False

    def test_has_true_after_put(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        path = _write_java(tmp_path)
        h = store.put_file(path)
        assert store.has(h) is True

    def test_has_false_for_arbitrary_unknown_hash(
        self, store: FilesystemSourceStore
    ) -> None:
        assert store.has("a" * 64) is False


# ---------------------------------------------------------------------------
# TestGetMethodSource — 1-indexed inclusive slice
# ---------------------------------------------------------------------------


class TestGetMethodSource:
    """get_method_source returns the correct byte-faithful slice."""

    def _put(
        self,
        store: FilesystemSourceStore,
        tmp_path: Path,
        content: str = _JAVA_CONTENT,
    ) -> str:
        p = _write_java(tmp_path, content=content)
        return store.put_file(p)

    def test_first_line_only(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._put(store, tmp_path)
        expected = _JAVA_CONTENT.splitlines(keepends=True)[0]
        assert store.get_method_source(h, 1, 1) == expected

    def test_single_line_in_middle(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._put(store, tmp_path)
        # Line 3 is "public class Foo {\n"
        result = store.get_method_source(h, 3, 3)
        assert "public class Foo" in result

    def test_multi_line_slice(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._put(store, tmp_path)
        lines = _JAVA_CONTENT.splitlines(keepends=True)
        expected = "".join(lines[3:6])  # lines 4–6 (0-indexed 3–5)
        assert store.get_method_source(h, 4, 6) == expected

    def test_last_line_of_file(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._put(store, tmp_path)
        lines = _JAVA_CONTENT.splitlines(keepends=True)
        last = _JAVA_LINE_COUNT
        assert store.get_method_source(h, last, last) == lines[-1]

    def test_entire_file(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._put(store, tmp_path)
        assert store.get_method_source(h, 1, _JAVA_LINE_COUNT) == _JAVA_CONTENT

    def test_slice_can_serve_as_spec_hash_input(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        """Returned slice is byte-faithful — suitable as spec_hash input."""
        h = self._put(store, tmp_path)
        method_source = store.get_method_source(h, 4, 6)
        spec_hash = hashlib.sha256(method_source.encode("utf-8")).hexdigest()
        assert len(spec_hash) == 64

    def test_file_without_trailing_newline(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        content = "line1\nline2\nline3"  # no final newline
        h = self._put(store, tmp_path, content=content)
        assert store.get_method_source(h, 3, 3) == "line3"
        assert store.get_method_source(h, 1, 3) == content

    def test_single_line_file(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        content = "class Tiny {}"
        h = self._put(store, tmp_path, content=content)
        assert store.get_method_source(h, 1, 1) == "class Tiny {}"


# ---------------------------------------------------------------------------
# TestErrorContracts
# ---------------------------------------------------------------------------


class TestErrorContracts:
    """Error-raising behavior per contracts/content-stores.md §1 Error contract."""

    # ------------------------------------------------------------------
    # put_file errors
    # ------------------------------------------------------------------

    def test_put_nonexistent_path_raises_file_not_found(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        with pytest.raises(FileNotFoundError):
            store.put_file(tmp_path / "does_not_exist.java")

    def test_put_non_utf8_raises_encoding_error(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        bad = tmp_path / "bad.java"
        bad.write_bytes(b"\xff\xfe invalid latin-1 bytes \x80\x81")
        with pytest.raises(EncodingError):
            store.put_file(bad)

    def test_encoding_error_is_source_store_error(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        bad = tmp_path / "bad.java"
        bad.write_bytes(b"\xff\xfe invalid latin-1 bytes \x80\x81")
        with pytest.raises(SourceStoreError):
            store.put_file(bad)

    def test_encoding_error_message_contains_path(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        bad = tmp_path / "bad.java"
        bad.write_bytes(b"\xff\xfe\x80\x81")
        with pytest.raises(EncodingError, match="bad.java"):
            store.put_file(bad)

    # ------------------------------------------------------------------
    # get_file errors
    # ------------------------------------------------------------------

    def test_get_file_missing_hash_raises_key_error(
        self, store: FilesystemSourceStore
    ) -> None:
        with pytest.raises(KeyError):
            store.get_file("b" * 64)

    # ------------------------------------------------------------------
    # get_method_source — KeyError
    # ------------------------------------------------------------------

    def test_get_method_source_missing_hash_raises_key_error(
        self, store: FilesystemSourceStore
    ) -> None:
        with pytest.raises(KeyError):
            store.get_method_source("c" * 64, 1, 1)

    # ------------------------------------------------------------------
    # get_method_source — boundary ValueError
    # ------------------------------------------------------------------

    def _hash(self, store: FilesystemSourceStore, tmp_path: Path) -> str:
        p = _write_java(tmp_path)
        return store.put_file(p)

    def test_start_line_zero_raises_value_error(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._hash(store, tmp_path)
        with pytest.raises(ValueError, match="start_line"):
            store.get_method_source(h, 0, 1)

    def test_start_line_negative_raises_value_error(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._hash(store, tmp_path)
        with pytest.raises(ValueError):
            store.get_method_source(h, -5, 1)

    def test_start_greater_than_end_raises_value_error(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._hash(store, tmp_path)
        with pytest.raises(ValueError, match="end_line"):
            store.get_method_source(h, 5, 3)

    def test_end_line_exceeds_file_raises_value_error(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._hash(store, tmp_path)
        with pytest.raises(ValueError, match="line_count"):
            store.get_method_source(h, 1, _JAVA_LINE_COUNT + 1)

    def test_end_line_exactly_at_line_count_is_valid(
        self, store: FilesystemSourceStore, tmp_path: Path
    ) -> None:
        h = self._hash(store, tmp_path)
        # Should not raise — last valid line
        result = store.get_method_source(h, _JAVA_LINE_COUNT, _JAVA_LINE_COUNT)
        assert result  # non-empty
