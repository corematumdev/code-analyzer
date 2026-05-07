"""Unit tests for FilesystemSummaryStore — T031.

Covers contracts/content-stores.md §3 test obligations:
  - Round-trip for each summary kind (class, package, subsystem).
  - Idempotency: second put of the same summary doesn't touch the stored file.
  - Sub-namespace isolation: a ClassSummary and a PackageSummary sharing the
    same inputs_hash coexist in separate sub-directories without collision.
  - Consistency check: put_*(hash, summary) raises ValueError when
    hash != summary.inputs_hash.
  - KeyError on missing hash in get_*.
  - ValidationError when stored JSON is corrupt.
  - has_* reflects presence/absence correctly.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from code_analyzer.graph.models import (
    ClassSummary,
    FieldConfidence,
    PackageSummary,
    SubsystemSummary,
)
from code_analyzer.graph.summary_store import FilesystemSummaryStore

if TYPE_CHECKING:
    from pathlib import Path

# ---------------------------------------------------------------------------
# Test-data constants and builders
# ---------------------------------------------------------------------------

_HASH_A = "a" * 64
_HASH_B = "b" * 64

_DT = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
_MODEL = "claude-sonnet-4-5"
_PROMPT = "synthesis-v1.0"


def _class_summary(inputs_hash: str = _HASH_A) -> ClassSummary:
    return ClassSummary(
        class_fqn="com.example.FooService",
        summary_text="Handles foo processing.",
        public_methods=("com.example.FooService.process(Request):Response",),
        dependencies=("com.example.BarRepository",),
        confidence=FieldConfidence.HIGH,
        inputs_hash=inputs_hash,
        model=_MODEL,
        prompt_version=_PROMPT,
        generated_at=_DT,
    )


def _package_summary(inputs_hash: str = _HASH_A) -> PackageSummary:
    return PackageSummary(
        package_fqn="com.example",
        summary_text="Core business logic.",
        classes=("com.example.FooService",),
        confidence=FieldConfidence.MEDIUM,
        inputs_hash=inputs_hash,
        model=_MODEL,
        prompt_version=_PROMPT,
        generated_at=_DT,
    )


def _subsystem_summary(inputs_hash: str = _HASH_A) -> SubsystemSummary:
    return SubsystemSummary(
        subsystem_id="example-core",
        summary_text="Core example subsystem.",
        modules=("com.example:core:1.0",),
        confidence=FieldConfidence.LOW,
        inputs_hash=inputs_hash,
        model=_MODEL,
        prompt_version=_PROMPT,
        generated_at=_DT,
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def store(tmp_path: Path) -> FilesystemSummaryStore:
    return FilesystemSummaryStore(output_root=tmp_path / "output")


# ---------------------------------------------------------------------------
# TestRoundTrip — one test class per summary kind
# ---------------------------------------------------------------------------


class TestClassRoundTrip:
    def test_put_returns_inputs_hash(self, store: FilesystemSummaryStore) -> None:
        assert store.put_class(_HASH_A, _class_summary()) == _HASH_A

    def test_get_returns_equal_summary(self, store: FilesystemSummaryStore) -> None:
        s = _class_summary()
        store.put_class(_HASH_A, s)
        assert store.get_class(_HASH_A) == s

    def test_stored_at_class_namespace(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_class(_HASH_A, _class_summary())
        expected = tmp_path / "output" / "summaries" / "class" / f"{_HASH_A}.json"
        assert expected.exists()

    def test_stored_file_is_valid_json(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_class(_HASH_A, _class_summary())
        path = tmp_path / "output" / "summaries" / "class" / f"{_HASH_A}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["class_fqn"] == "com.example.FooService"

    def test_round_trip_preserves_all_fields(
        self, store: FilesystemSummaryStore
    ) -> None:
        s = _class_summary()
        store.put_class(_HASH_A, s)
        loaded = store.get_class(_HASH_A)
        assert loaded.class_fqn == s.class_fqn
        assert loaded.summary_text == s.summary_text
        assert loaded.public_methods == s.public_methods
        assert loaded.dependencies == s.dependencies
        assert loaded.confidence == s.confidence
        assert loaded.inputs_hash == s.inputs_hash
        assert loaded.generated_at == s.generated_at


class TestPackageRoundTrip:
    def test_put_returns_inputs_hash(self, store: FilesystemSummaryStore) -> None:
        assert store.put_package(_HASH_A, _package_summary()) == _HASH_A

    def test_get_returns_equal_summary(self, store: FilesystemSummaryStore) -> None:
        s = _package_summary()
        store.put_package(_HASH_A, s)
        assert store.get_package(_HASH_A) == s

    def test_stored_at_package_namespace(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_package(_HASH_A, _package_summary())
        expected = tmp_path / "output" / "summaries" / "package" / f"{_HASH_A}.json"
        assert expected.exists()

    def test_round_trip_preserves_all_fields(
        self, store: FilesystemSummaryStore
    ) -> None:
        s = _package_summary()
        store.put_package(_HASH_A, s)
        loaded = store.get_package(_HASH_A)
        assert loaded.package_fqn == s.package_fqn
        assert loaded.summary_text == s.summary_text
        assert loaded.classes == s.classes
        assert loaded.confidence == s.confidence
        assert loaded.inputs_hash == s.inputs_hash


class TestSubsystemRoundTrip:
    def test_put_returns_inputs_hash(self, store: FilesystemSummaryStore) -> None:
        assert store.put_subsystem(_HASH_A, _subsystem_summary()) == _HASH_A

    def test_get_returns_equal_summary(self, store: FilesystemSummaryStore) -> None:
        s = _subsystem_summary()
        store.put_subsystem(_HASH_A, s)
        assert store.get_subsystem(_HASH_A) == s

    def test_stored_at_subsystem_namespace(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_subsystem(_HASH_A, _subsystem_summary())
        expected = tmp_path / "output" / "summaries" / "subsystem" / f"{_HASH_A}.json"
        assert expected.exists()

    def test_round_trip_preserves_all_fields(
        self, store: FilesystemSummaryStore
    ) -> None:
        s = _subsystem_summary()
        store.put_subsystem(_HASH_A, s)
        loaded = store.get_subsystem(_HASH_A)
        assert loaded.subsystem_id == s.subsystem_id
        assert loaded.summary_text == s.summary_text
        assert loaded.modules == s.modules
        assert loaded.confidence == s.confidence
        assert loaded.inputs_hash == s.inputs_hash


# ---------------------------------------------------------------------------
# TestIdempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    def test_put_class_twice_does_not_overwrite(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_class(_HASH_A, _class_summary())
        path = tmp_path / "output" / "summaries" / "class" / f"{_HASH_A}.json"
        mtime = path.stat().st_mtime_ns
        store.put_class(_HASH_A, _class_summary())
        assert path.stat().st_mtime_ns == mtime

    def test_put_package_twice_does_not_overwrite(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_package(_HASH_A, _package_summary())
        path = tmp_path / "output" / "summaries" / "package" / f"{_HASH_A}.json"
        mtime = path.stat().st_mtime_ns
        store.put_package(_HASH_A, _package_summary())
        assert path.stat().st_mtime_ns == mtime

    def test_put_subsystem_twice_does_not_overwrite(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_subsystem(_HASH_A, _subsystem_summary())
        path = tmp_path / "output" / "summaries" / "subsystem" / f"{_HASH_A}.json"
        mtime = path.stat().st_mtime_ns
        store.put_subsystem(_HASH_A, _subsystem_summary())
        assert path.stat().st_mtime_ns == mtime


# ---------------------------------------------------------------------------
# TestNamespaceIsolation
# ---------------------------------------------------------------------------


class TestNamespaceIsolation:
    """ClassSummary and PackageSummary sharing the same inputs_hash must coexist."""

    def test_class_and_package_with_same_hash_coexist(
        self, store: FilesystemSummaryStore
    ) -> None:
        cs = _class_summary(inputs_hash=_HASH_A)
        ps = _package_summary(inputs_hash=_HASH_A)
        store.put_class(_HASH_A, cs)
        store.put_package(_HASH_A, ps)
        assert store.get_class(_HASH_A) == cs
        assert store.get_package(_HASH_A) == ps

    def test_class_and_subsystem_with_same_hash_coexist(
        self, store: FilesystemSummaryStore
    ) -> None:
        cs = _class_summary(inputs_hash=_HASH_A)
        ss = _subsystem_summary(inputs_hash=_HASH_A)
        store.put_class(_HASH_A, cs)
        store.put_subsystem(_HASH_A, ss)
        assert store.get_class(_HASH_A) == cs
        assert store.get_subsystem(_HASH_A) == ss

    def test_package_and_subsystem_with_same_hash_coexist(
        self, store: FilesystemSummaryStore
    ) -> None:
        ps = _package_summary(inputs_hash=_HASH_A)
        ss = _subsystem_summary(inputs_hash=_HASH_A)
        store.put_package(_HASH_A, ps)
        store.put_subsystem(_HASH_A, ss)
        assert store.get_package(_HASH_A) == ps
        assert store.get_subsystem(_HASH_A) == ss

    def test_all_three_with_same_hash_coexist(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_class(_HASH_A, _class_summary(_HASH_A))
        store.put_package(_HASH_A, _package_summary(_HASH_A))
        store.put_subsystem(_HASH_A, _subsystem_summary(_HASH_A))
        for ns in ("class", "package", "subsystem"):
            path = tmp_path / "output" / "summaries" / ns / f"{_HASH_A}.json"
            assert path.exists(), f"Expected file in {ns!r} namespace"


# ---------------------------------------------------------------------------
# TestConsistencyCheck
# ---------------------------------------------------------------------------


class TestConsistencyCheck:
    def test_put_class_wrong_hash_raises_value_error(
        self, store: FilesystemSummaryStore
    ) -> None:
        with pytest.raises(ValueError, match="inputs_hash"):
            store.put_class(_HASH_B, _class_summary(inputs_hash=_HASH_A))

    def test_put_package_wrong_hash_raises_value_error(
        self, store: FilesystemSummaryStore
    ) -> None:
        with pytest.raises(ValueError, match="inputs_hash"):
            store.put_package(_HASH_B, _package_summary(inputs_hash=_HASH_A))

    def test_put_subsystem_wrong_hash_raises_value_error(
        self, store: FilesystemSummaryStore
    ) -> None:
        with pytest.raises(ValueError, match="inputs_hash"):
            store.put_subsystem(_HASH_B, _subsystem_summary(inputs_hash=_HASH_A))


# ---------------------------------------------------------------------------
# TestHas
# ---------------------------------------------------------------------------


class TestHas:
    def test_has_class_false_before_put(self, store: FilesystemSummaryStore) -> None:
        assert store.has_class(_HASH_A) is False

    def test_has_class_true_after_put(self, store: FilesystemSummaryStore) -> None:
        store.put_class(_HASH_A, _class_summary())
        assert store.has_class(_HASH_A) is True

    def test_has_package_false_before_put(self, store: FilesystemSummaryStore) -> None:
        assert store.has_package(_HASH_A) is False

    def test_has_package_true_after_put(self, store: FilesystemSummaryStore) -> None:
        store.put_package(_HASH_A, _package_summary())
        assert store.has_package(_HASH_A) is True

    def test_has_subsystem_false_before_put(
        self, store: FilesystemSummaryStore
    ) -> None:
        assert store.has_subsystem(_HASH_A) is False

    def test_has_subsystem_true_after_put(
        self, store: FilesystemSummaryStore
    ) -> None:
        store.put_subsystem(_HASH_A, _subsystem_summary())
        assert store.has_subsystem(_HASH_A) is True

    def test_namespaces_independent(self, store: FilesystemSummaryStore) -> None:
        """Storing a class summary does not affect has_package / has_subsystem."""
        store.put_class(_HASH_A, _class_summary())
        assert store.has_package(_HASH_A) is False
        assert store.has_subsystem(_HASH_A) is False


# ---------------------------------------------------------------------------
# TestErrorContracts
# ---------------------------------------------------------------------------


class TestErrorContracts:
    def test_get_class_missing_raises_key_error(
        self, store: FilesystemSummaryStore
    ) -> None:
        with pytest.raises(KeyError):
            store.get_class(_HASH_A)

    def test_get_package_missing_raises_key_error(
        self, store: FilesystemSummaryStore
    ) -> None:
        with pytest.raises(KeyError):
            store.get_package(_HASH_A)

    def test_get_subsystem_missing_raises_key_error(
        self, store: FilesystemSummaryStore
    ) -> None:
        with pytest.raises(KeyError):
            store.get_subsystem(_HASH_A)

    def test_get_class_corrupt_json_raises_validation_error(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_class(_HASH_A, _class_summary())
        path = tmp_path / "output" / "summaries" / "class" / f"{_HASH_A}.json"
        path.write_text('{"class_fqn": "only"}', encoding="utf-8")
        with pytest.raises(ValidationError):
            store.get_class(_HASH_A)

    def test_get_package_corrupt_json_raises_validation_error(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_package(_HASH_A, _package_summary())
        path = tmp_path / "output" / "summaries" / "package" / f"{_HASH_A}.json"
        path.write_text('{"package_fqn": "only"}', encoding="utf-8")
        with pytest.raises(ValidationError):
            store.get_package(_HASH_A)

    def test_get_subsystem_corrupt_json_raises_validation_error(
        self, store: FilesystemSummaryStore, tmp_path: Path
    ) -> None:
        store.put_subsystem(_HASH_A, _subsystem_summary())
        path = tmp_path / "output" / "summaries" / "subsystem" / f"{_HASH_A}.json"
        path.write_text('{"subsystem_id": "only"}', encoding="utf-8")
        with pytest.raises(ValidationError):
            store.get_subsystem(_HASH_A)
