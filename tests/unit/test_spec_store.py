"""Unit tests for FilesystemSpecStore — T029.

Covers contracts/content-stores.md §2 test obligations:
  - Round-trip: put → get returns an equal MethodSpec.
  - Idempotency: storing the same spec twice writes once (storage mtime stable).
  - Consistency check: put(hash, spec) raises ValueError when hash != spec.spec_hash.
  - Deterministic serialization: two equal MethodSpec instances produce identical JSON.
  - all_hashes() returns the expected set for a known store state.
  - KeyError on missing hash.
  - ValidationError when stored JSON is corrupt.
  - has() reflects presence/absence.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from code_analyzer.graph.models import (
    FieldConfidence,
    GradedField,
    InputDescription,
    MethodSpec,
    OutputDescription,
)
from code_analyzer.graph.spec_store import FilesystemSpecStore

if TYPE_CHECKING:
    from pathlib import Path

# ---------------------------------------------------------------------------
# Test-data constants and builders
# ---------------------------------------------------------------------------

_HASH_A = "a" * 64  # spec_hash for _make_spec_a()
_HASH_B = "b" * 64  # spec_hash for _make_spec_b()
_HASH_C = "c" * 64  # spec_hash for a third spec


def _make_spec(
    spec_hash: str = _HASH_A,
    fqn: str = "com.example.Foo.bar(int):void",
) -> MethodSpec:
    """Return a minimal but fully valid MethodSpec."""
    return MethodSpec(
        method_fqn=fqn,
        purpose=GradedField(value="Performs the bar operation.", confidence=FieldConfidence.HIGH),
        inputs=(
            GradedField(
                value=InputDescription(name="x", type="int", role="the operand"),
                confidence=FieldConfidence.HIGH,
            ),
        ),
        outputs=GradedField(
            value=OutputDescription(type="void", role="no return value"),
            confidence=FieldConfidence.HIGH,
        ),
        business_logic_summary=GradedField(
            value="Validates x then delegates to the internal processor.",
            confidence=FieldConfidence.MEDIUM,
        ),
        spec_hash=spec_hash,
        model="claude-sonnet-4-5",
        prompt_version="enrichment-v1.0",
        generated_at=datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC),
    )


def _make_spec_b() -> MethodSpec:
    return _make_spec(spec_hash=_HASH_B, fqn="com.example.Foo.baz():void")


def _make_spec_c() -> MethodSpec:
    return _make_spec(spec_hash=_HASH_C, fqn="com.example.Foo.qux():void")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def store(tmp_path: Path) -> FilesystemSpecStore:
    """Provide a fresh FilesystemSpecStore backed by a per-test temp dir."""
    return FilesystemSpecStore(output_root=tmp_path / "output")


# ---------------------------------------------------------------------------
# TestPutAndGet — round-trip
# ---------------------------------------------------------------------------


class TestPutAndGet:
    def test_put_returns_spec_hash(self, store: FilesystemSpecStore) -> None:
        spec = _make_spec()
        result = store.put(_HASH_A, spec)
        assert result == _HASH_A

    def test_get_returns_equal_spec(self, store: FilesystemSpecStore) -> None:
        spec = _make_spec()
        store.put(_HASH_A, spec)
        assert store.get(_HASH_A) == spec

    def test_stored_file_exists_at_expected_path(
        self, store: FilesystemSpecStore, tmp_path: Path
    ) -> None:
        store.put(_HASH_A, _make_spec())
        expected = tmp_path / "output" / "specs" / _HASH_A[:2] / f"{_HASH_A}.json"
        assert expected.exists()

    def test_stored_file_is_valid_json(
        self, store: FilesystemSpecStore, tmp_path: Path
    ) -> None:
        store.put(_HASH_A, _make_spec())
        path = tmp_path / "output" / "specs" / _HASH_A[:2] / f"{_HASH_A}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["method_fqn"] == "com.example.Foo.bar(int):void"

    def test_stored_file_has_indent(
        self, store: FilesystemSpecStore, tmp_path: Path
    ) -> None:
        """model_dump_json(indent=2) produces human-readable JSON."""
        store.put(_HASH_A, _make_spec())
        path = tmp_path / "output" / "specs" / _HASH_A[:2] / f"{_HASH_A}.json"
        raw = path.read_text(encoding="utf-8")
        assert "\n" in raw  # indented JSON contains newlines

    def test_round_trip_preserves_all_fields(self, store: FilesystemSpecStore) -> None:
        spec = _make_spec()
        store.put(_HASH_A, spec)
        loaded = store.get(_HASH_A)
        assert loaded.method_fqn == spec.method_fqn
        assert loaded.spec_hash == spec.spec_hash
        assert loaded.model == spec.model
        assert loaded.prompt_version == spec.prompt_version
        assert loaded.generated_at == spec.generated_at
        assert loaded.purpose == spec.purpose
        assert loaded.outputs == spec.outputs
        assert loaded.inputs == spec.inputs
        assert loaded.business_logic_summary == spec.business_logic_summary


# ---------------------------------------------------------------------------
# TestIdempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    def test_same_spec_twice_returns_same_hash(
        self, store: FilesystemSpecStore
    ) -> None:
        spec = _make_spec()
        h1 = store.put(_HASH_A, spec)
        h2 = store.put(_HASH_A, spec)
        assert h1 == h2 == _HASH_A

    def test_same_spec_twice_does_not_overwrite_file(
        self, store: FilesystemSpecStore, tmp_path: Path
    ) -> None:
        spec = _make_spec()
        store.put(_HASH_A, spec)
        stored = tmp_path / "output" / "specs" / _HASH_A[:2] / f"{_HASH_A}.json"
        mtime_first = stored.stat().st_mtime_ns
        store.put(_HASH_A, spec)  # second put — must be a no-op
        assert stored.stat().st_mtime_ns == mtime_first

    def test_put_when_already_present_returns_hash(
        self, store: FilesystemSpecStore
    ) -> None:
        store.put(_HASH_A, _make_spec())
        result = store.put(_HASH_A, _make_spec())  # same hash, same data
        assert result == _HASH_A


# ---------------------------------------------------------------------------
# TestConsistencyCheck
# ---------------------------------------------------------------------------


class TestConsistencyCheck:
    """put(hash, spec) must raise ValueError when hash != spec.spec_hash."""

    def test_mismatched_hash_raises_value_error(
        self, store: FilesystemSpecStore
    ) -> None:
        spec_a = _make_spec(spec_hash=_HASH_A)
        with pytest.raises(ValueError):
            store.put(_HASH_B, spec_a)  # wrong key for this spec

    def test_error_message_contains_both_hashes(
        self, store: FilesystemSpecStore
    ) -> None:
        spec_a = _make_spec(spec_hash=_HASH_A)
        with pytest.raises(ValueError, match=_HASH_B[:8]):
            store.put(_HASH_B, spec_a)

    def test_correct_hash_does_not_raise(self, store: FilesystemSpecStore) -> None:
        spec = _make_spec(spec_hash=_HASH_A)
        store.put(_HASH_A, spec)  # must not raise


# ---------------------------------------------------------------------------
# TestDeterministicSerialization
# ---------------------------------------------------------------------------


class TestDeterministicSerialization:
    """Two equal MethodSpec instances must produce identical JSON (§2 Semantics)."""

    def test_identical_specs_produce_identical_json(
        self, store: FilesystemSpecStore, tmp_path: Path
    ) -> None:
        spec1 = _make_spec()
        spec2 = _make_spec()  # reconstructed from same data
        assert spec1 == spec2
        assert spec1.model_dump_json(indent=2) == spec2.model_dump_json(indent=2)

    def test_two_stores_produce_same_file_content(
        self, store: FilesystemSpecStore, tmp_path: Path
    ) -> None:
        """Serialization must be deterministic — same spec → same bytes."""
        store2 = FilesystemSpecStore(output_root=tmp_path / "output2")
        store.put(_HASH_A, _make_spec())
        store2.put(_HASH_A, _make_spec())

        path1 = tmp_path / "output" / "specs" / _HASH_A[:2] / f"{_HASH_A}.json"
        path2 = tmp_path / "output2" / "specs" / _HASH_A[:2] / f"{_HASH_A}.json"
        assert path1.read_text(encoding="utf-8") == path2.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# TestAllHashes
# ---------------------------------------------------------------------------


class TestAllHashes:
    def test_empty_store_returns_no_hashes(
        self, store: FilesystemSpecStore
    ) -> None:
        assert list(store.all_hashes()) == []

    def test_all_hashes_after_single_put(self, store: FilesystemSpecStore) -> None:
        store.put(_HASH_A, _make_spec())
        assert set(store.all_hashes()) == {_HASH_A}

    def test_all_hashes_after_multiple_puts(
        self, store: FilesystemSpecStore
    ) -> None:
        store.put(_HASH_A, _make_spec())
        store.put(_HASH_B, _make_spec_b())
        store.put(_HASH_C, _make_spec_c())
        assert set(store.all_hashes()) == {_HASH_A, _HASH_B, _HASH_C}

    def test_all_hashes_idempotent_on_same_put(
        self, store: FilesystemSpecStore
    ) -> None:
        """Putting the same spec twice does not duplicate the hash."""
        store.put(_HASH_A, _make_spec())
        store.put(_HASH_A, _make_spec())
        assert list(store.all_hashes()).count(_HASH_A) == 1

    def test_all_hashes_returns_64_char_strings(
        self, store: FilesystemSpecStore
    ) -> None:
        store.put(_HASH_A, _make_spec())
        for h in store.all_hashes():
            assert len(h) == 64


# ---------------------------------------------------------------------------
# TestHas
# ---------------------------------------------------------------------------


class TestHas:
    def test_has_false_before_put(self, store: FilesystemSpecStore) -> None:
        assert store.has(_HASH_A) is False

    def test_has_true_after_put(self, store: FilesystemSpecStore) -> None:
        store.put(_HASH_A, _make_spec())
        assert store.has(_HASH_A) is True

    def test_has_false_for_unrelated_hash(self, store: FilesystemSpecStore) -> None:
        store.put(_HASH_A, _make_spec())
        assert store.has(_HASH_B) is False


# ---------------------------------------------------------------------------
# TestErrorContracts
# ---------------------------------------------------------------------------


class TestErrorContracts:
    def test_get_missing_hash_raises_key_error(
        self, store: FilesystemSpecStore
    ) -> None:
        with pytest.raises(KeyError):
            store.get(_HASH_A)

    def test_get_corrupt_json_raises_validation_error(
        self, store: FilesystemSpecStore, tmp_path: Path
    ) -> None:
        """Corrupt file content raises Pydantic ValidationError on get."""
        store.put(_HASH_A, _make_spec())
        stored = tmp_path / "output" / "specs" / _HASH_A[:2] / f"{_HASH_A}.json"
        stored.write_text('{"method_fqn": "only_this_field"}', encoding="utf-8")
        with pytest.raises(ValidationError):
            store.get(_HASH_A)

    def test_put_wrong_hash_raises_value_error(
        self, store: FilesystemSpecStore
    ) -> None:
        with pytest.raises(ValueError, match="spec_hash"):
            store.put(_HASH_B, _make_spec(spec_hash=_HASH_A))
