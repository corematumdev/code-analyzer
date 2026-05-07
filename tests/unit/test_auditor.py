"""Unit tests for enrichment/auditor.py — T071.

Contract obligations:
  - Sampling determinism: same seed → same sample.
  - Threshold logic: parametrized over (pass_rate, warn_threshold,
    fail_threshold) → {PASSED, WARNED, FAILED}.
  - Per-element vs aggregate distinction: a single failed spec does NOT
    abort the run; only aggregate failure marks the run as FAILED.

Additional tests:
  - Empty pool → classification "N/A".
  - ``re_audit=False`` excludes already-audited methods.
  - ``re_audit=True`` includes already-audited methods.
  - ``dry_run=True`` makes zero LLM calls.
  - Missing spec → method skipped, excluded from pass-rate denominator.
  - LLMSchemaValidationError → method skipped, excluded from denominator.
  - Failed method → audit_rationale written to SpecStore.
  - Confidence-accuracy crosstab is populated correctly.
  - Standalone mode (sample_pool=None) queries graph for all methods
    with spec_hash set.
  - Embedded mode (sample_pool provided) uses provided pool directly.
  - Sample count is ceil(ratio × eligible), not floor.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError as PydanticValidationError

from code_analyzer.config import AuditConfig
from code_analyzer.enrichment.auditor import (
    AuditFieldFinding,
    Auditor,
    AuditResult,
    _sample_pool,
    _spec_overall_confidence,
)
from code_analyzer.graph.models import (
    ClassNode,
    FieldConfidence,
    GradedField,
    MethodNode,
    MethodSpec,
    OutputDescription,
)
from code_analyzer.llm.client import (
    LLMCallMetadata,
    LLMSchemaValidationError,
)
from code_analyzer.reporting.cost_tracker import CostTracker

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_HASH = "a" * 64
_SPEC_HASH = "b" * 64
_SPEC_HASH2 = "c" * 64
_SOURCE_HASH = "d" * 64
_MOD = "com.example:domain:1.0.0"
_CLS_FQN = "com.example.domain.GreetingService"
_MTH_BASE = "com.example.domain.GreetingService"


# ---------------------------------------------------------------------------
# Fixture factories
# ---------------------------------------------------------------------------


def _make_method(
    idx: int = 0,
    *,
    spec_hash: str | None = None,
    audit_status: str | None = None,
    is_generated: bool = False,
    is_trivial: bool = False,
) -> MethodNode:
    fqn = f"{_MTH_BASE}.method{idx}"
    method_id = f"{fqn}(): void"
    return MethodNode(
        id=method_id,
        fqn=fqn,
        simple_name=f"method{idx}",
        class_fqn=_CLS_FQN,
        artifact=_MOD,
        visibility="public",
        return_type="void",
        source_start_line=1,
        source_end_line=5,
        is_generated=is_generated,
        is_trivial=is_trivial,
        spec_hash=spec_hash,
        audit_status=audit_status,
    )


def _make_class_node() -> ClassNode:
    return ClassNode(
        id=_CLS_FQN,
        fqn=_CLS_FQN,
        simple_name="GreetingService",
        artifact=_MOD,
        package="com.example.domain",
        source_file="src/main/java/com/example/domain/GreetingService.java",
        source_hash=_SOURCE_HASH,
        is_abstract=False,
        is_interface=False,
    )


def _make_spec(
    method_fqn: str = f"{_MTH_BASE}.method0",
    spec_hash: str = _SPEC_HASH,
    confidence: FieldConfidence = FieldConfidence.HIGH,
    audit_status: str | None = None,
    audit_rationale: str | None = None,
) -> MethodSpec:
    return MethodSpec(
        method_fqn=method_fqn,
        purpose=GradedField(value="Does greeting.", confidence=confidence),
        outputs=GradedField(
            value=OutputDescription(type="void", role="nothing"),
            confidence=confidence,
        ),
        business_logic_summary=GradedField(
            value="Saves a greeting entity.", confidence=confidence
        ),
        spec_hash=spec_hash,
        model="claude-sonnet-4-5",
        prompt_version="enrichment-v1.0",
        generated_at=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        audit_status=audit_status,
        audit_rationale=audit_rationale,
    )


def _make_metadata() -> LLMCallMetadata:
    return LLMCallMetadata(
        model="claude-sonnet-4-5",
        tokens_prompt=100,
        tokens_response=50,
        latency_ms=200,
        cost_usd=0.001,
        request_id="req-001",
        prompt_version="audit-v1.0",
    )


# ---------------------------------------------------------------------------
# Stub stores
# ---------------------------------------------------------------------------


class _StubSourceStore:
    def get_method_source(self, source_hash: str, start_line: int, end_line: int) -> str:
        return "    public void method0() { }"

    def put_file(self, path: object) -> str:
        return _SOURCE_HASH

    def get_file(self, source_hash: str) -> str:
        return "    public void method0() { }"


class _StubSpecStore:
    def __init__(self, specs: dict[str, MethodSpec] | None = None) -> None:
        self._specs: dict[str, MethodSpec] = specs or {}
        self.put_calls: list[tuple[str, MethodSpec]] = []

    def has(self, spec_hash: str) -> bool:
        return spec_hash in self._specs

    def get(self, spec_hash: str) -> MethodSpec:
        return self._specs[spec_hash]

    def put(self, spec_hash: str, spec: MethodSpec) -> str:
        self.put_calls.append((spec_hash, spec))
        self._specs[spec_hash] = spec
        return spec_hash

    def all_hashes(self) -> Iterator[str]:
        return iter(self._specs)


class _StubGraphStore:
    """Minimal in-memory GraphStore stub for audit tests."""

    def __init__(
        self,
        methods: list[MethodNode] | None = None,
        class_node: ClassNode | None = None,
    ) -> None:
        self._methods = methods or []
        self._class_node = class_node or _make_class_node()
        self.update_calls: list[MethodNode] = []

    def get_node(self, node_id: str) -> Any:
        if node_id == _CLS_FQN:
            return self._class_node
        for m in self._methods:
            if m.id == node_id:
                return m
        raise KeyError(node_id)

    def get_nodes_by_kind(self, kind: str) -> Iterator[Any]:
        if kind == "MethodNode":
            return iter(self._methods)
        return iter([])

    def update_node(self, node: Any) -> None:
        self.update_calls.append(node)
        # Replace in-memory copy so subsequent reads see the update
        self._methods = [node if m.id == node.id else m for m in self._methods]


# ---------------------------------------------------------------------------
# LLM mock helpers
# ---------------------------------------------------------------------------


def _make_llm_mock(accurate: bool = True) -> MagicMock:
    """Return a mock LLMClient whose complete_with_tool always returns *accurate*."""
    mock = MagicMock()
    mock.complete_with_tool.return_value = (
        AuditResult(
            accurate=accurate,
            field_findings=[
                AuditFieldFinding(
                    field_name="purpose",
                    accurate=accurate,
                    rationale="Looks good." if accurate else "Wrong purpose.",
                )
            ],
            overall_rationale="All good." if accurate else "Spec is inaccurate.",
        ),
        _make_metadata(),
    )
    return mock


def _make_auditor(
    methods: list[MethodNode] | None = None,
    specs: dict[str, MethodSpec] | None = None,
    llm_mock: MagicMock | None = None,
    seed: int = 42,
    output_dir: object = None,
) -> tuple[Auditor, _StubGraphStore, _StubSpecStore]:
    graph_store = _StubGraphStore(methods=methods)
    spec_store = _StubSpecStore(specs=specs)
    auditor = Auditor(
        graph_store=graph_store,
        source_store=_StubSourceStore(),
        spec_store=spec_store,
        llm_client=llm_mock or _make_llm_mock(),
        cost_tracker=CostTracker(),
        config=AuditConfig(),
        output_dir=output_dir,  # type: ignore[arg-type]
        _seed=seed,
    )
    return auditor, graph_store, spec_store


# ===========================================================================
# Section 1: Sampling determinism
# ===========================================================================


class TestSamplingDeterminism:
    """same seed → same sample; different seed → (usually) different sample."""

    def _make_pool(self, n: int) -> list[MethodNode]:
        return [_make_method(i, spec_hash=_SPEC_HASH) for i in range(n)]

    def test_same_seed_same_sample(self) -> None:
        pool = self._make_pool(20)
        s1 = _sample_pool(pool, ratio=0.30, seed=42, re_audit=False)
        s2 = _sample_pool(pool, ratio=0.30, seed=42, re_audit=False)
        assert [m.id for m in s1] == [m.id for m in s2]

    def test_different_seeds_different_samples(self) -> None:
        pool = self._make_pool(20)
        s1 = _sample_pool(pool, ratio=0.50, seed=1, re_audit=False)
        s2 = _sample_pool(pool, ratio=0.50, seed=9999, re_audit=False)
        # Not strictly guaranteed but extremely likely for n=20 with different seeds
        assert [m.id for m in s1] != [m.id for m in s2]

    def test_sample_count_is_ceil_of_ratio(self) -> None:
        pool = self._make_pool(10)
        # ceil(0.10 × 10) = 1
        s = _sample_pool(pool, ratio=0.10, seed=42, re_audit=False)
        assert len(s) == 1

    def test_sample_count_rounds_up(self) -> None:
        pool = self._make_pool(10)
        # ceil(0.11 × 10) = ceil(1.1) = 2
        s = _sample_pool(pool, ratio=0.11, seed=42, re_audit=False)
        assert len(s) == 2

    def test_ratio_1_returns_all(self) -> None:
        pool = self._make_pool(5)
        s = _sample_pool(pool, ratio=1.0, seed=42, re_audit=False)
        assert len(s) == 5

    def test_empty_pool_returns_empty(self) -> None:
        s = _sample_pool([], ratio=0.50, seed=42, re_audit=False)
        assert s == []

    def test_re_audit_false_excludes_already_audited(self) -> None:
        pool = [
            _make_method(0, spec_hash=_SPEC_HASH, audit_status="passed"),
            _make_method(1, spec_hash=_SPEC_HASH),
            _make_method(2, spec_hash=_SPEC_HASH),
        ]
        s = _sample_pool(pool, ratio=1.0, seed=42, re_audit=False)
        ids = {m.id for m in s}
        # method0 is already audited — must NOT appear
        assert pool[0].id not in ids
        # method1 and method2 must appear
        assert pool[1].id in ids
        assert pool[2].id in ids

    def test_re_audit_true_includes_already_audited(self) -> None:
        pool = [
            _make_method(0, spec_hash=_SPEC_HASH, audit_status="passed"),
            _make_method(1, spec_hash=_SPEC_HASH, audit_status="failed"),
        ]
        s = _sample_pool(pool, ratio=1.0, seed=42, re_audit=True)
        assert len(s) == 2

    def test_auditor_uses_injected_seed(self) -> None:
        """Running two Auditors with the same seed on the same pool → same sample."""
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(20)]
        specs = {_SPEC_HASH: _make_spec()}
        llm = _make_llm_mock(accurate=True)

        auditor1, _, _ = _make_auditor(methods=methods, specs=specs, llm_mock=llm, seed=7)
        auditor2, _, _ = _make_auditor(
            methods=methods,
            specs={_SPEC_HASH: _make_spec()},
            llm_mock=_make_llm_mock(accurate=True),
            seed=7,
        )

        report1 = auditor1.audit(sample_pool=iter(methods), ratio=0.30)
        report2 = auditor2.audit(sample_pool=iter(methods), ratio=0.30)

        assert report1.total_audited == report2.total_audited
        assert report1.passed_count == report2.passed_count


# ===========================================================================
# Section 2: Threshold logic (parametrized)
# ===========================================================================


@pytest.mark.parametrize(
    "passed, total, warn_threshold, fail_threshold, expected_classification",
    [
        # --- PASSED ---
        (10, 10, 0.90, 0.80, "PASSED"),   # perfect
        (9, 10, 0.90, 0.80, "PASSED"),    # exactly at warn threshold
        (10, 10, 0.50, 0.30, "PASSED"),   # loose thresholds
        # --- WARNED ---
        (8, 10, 0.90, 0.80, "WARNED"),    # 80% — exactly at fail threshold (>=) → WARNED
        (85, 100, 0.90, 0.80, "WARNED"),  # 85% — between thresholds
        # --- FAILED ---
        (7, 10, 0.90, 0.80, "FAILED"),    # 70% — below fail threshold
        (0, 10, 0.90, 0.80, "FAILED"),    # 0% — catastrophic
        (79, 100, 0.90, 0.80, "FAILED"),  # 79% — just below fail threshold
    ],
)
def test_threshold_classification(
    passed: int,
    total: int,
    warn_threshold: float,
    fail_threshold: float,
    expected_classification: str,
) -> None:
    """Threshold logic produces the correct PASSED/WARNED/FAILED classification."""
    failed = total - passed
    # Build pool of `total` methods, each with a spec
    methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(total)]
    specs = {_SPEC_HASH: _make_spec()}

    # LLM returns "passed" for first `passed` calls, then "failed"
    call_counter: list[int] = [0]
    llm_mock = MagicMock()

    def _side_effect(**kwargs: Any) -> tuple[AuditResult, LLMCallMetadata]:
        idx = call_counter[0]
        call_counter[0] += 1
        is_accurate = idx < passed
        return (
            AuditResult(
                accurate=is_accurate,
                overall_rationale="ok" if is_accurate else "wrong",
            ),
            _make_metadata(),
        )

    llm_mock.complete_with_tool.side_effect = _side_effect

    auditor, _, _ = _make_auditor(methods=methods, specs=specs, llm_mock=llm_mock, seed=0)
    report = auditor.audit(
        sample_pool=iter(methods),
        ratio=1.0,  # sample everything
        warn_threshold=warn_threshold,
        fail_threshold=fail_threshold,
    )

    assert report.classification == expected_classification
    assert report.passed_count == passed
    assert report.failed_count == failed
    assert report.total_audited == total


def test_zero_audited_specs_returns_na() -> None:
    """When zero specs are successfully audited, classification is N/A."""
    auditor, _, _ = _make_auditor(methods=[], specs={}, seed=42)
    report = auditor.audit(sample_pool=iter([]), ratio=0.10)
    assert report.classification == "N/A"
    assert report.pass_rate < 0
    assert report.total_audited == 0


# ===========================================================================
# Section 3: Per-element vs aggregate distinction
# ===========================================================================


class TestPerElementVsAggregate:
    """A single failed spec does not abort the run; all methods are processed."""

    def test_single_failed_spec_does_not_abort(self) -> None:
        """Three methods: first one fails audit; remaining two continue and pass."""
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(3)]
        specs = {_SPEC_HASH: _make_spec()}

        call_counter: list[int] = [0]
        llm_mock = MagicMock()

        def _side_effect(**kwargs: Any) -> tuple[AuditResult, LLMCallMetadata]:
            accurate = call_counter[0] > 0  # first call fails, rest pass
            call_counter[0] += 1
            return (
                AuditResult(accurate=accurate, overall_rationale="msg"),
                _make_metadata(),
            )

        llm_mock.complete_with_tool.side_effect = _side_effect

        auditor, graph_store, _ = _make_auditor(
            methods=methods, specs=specs, llm_mock=llm_mock, seed=0
        )
        report = auditor.audit(sample_pool=iter(methods), ratio=1.0)

        # All three were attempted
        assert report.total_audited == 3
        assert report.failed_count == 1
        assert report.passed_count == 2
        # Pass-rate = 2/3 ≈ 0.667 < 0.80 → FAILED
        assert report.classification == "FAILED"
        # Three update_node calls were made (one per method)
        assert len(graph_store.update_calls) == 3

    def test_single_failed_does_not_block_remaining_methods(self) -> None:
        """Confirm that after a failure the loop continues to the next method."""
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(5)]
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=False)  # all fail

        auditor, graph_store, _ = _make_auditor(
            methods=methods, specs=specs, llm_mock=llm_mock, seed=0
        )
        report = auditor.audit(
            sample_pool=iter(methods),
            ratio=1.0,
            warn_threshold=0.90,
            fail_threshold=0.80,
        )

        # All five were attempted despite every one failing
        assert report.total_audited == 5
        assert report.failed_count == 5
        assert llm_mock.complete_with_tool.call_count == 5

    def test_failed_spec_gets_audit_status_on_node(self) -> None:
        """Per-element failure → method node gets audit_status='failed'."""
        method = _make_method(0, spec_hash=_SPEC_HASH)
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=False)

        auditor, graph_store, _ = _make_auditor(
            methods=[method], specs=specs, llm_mock=llm_mock, seed=0
        )
        auditor.audit(sample_pool=iter([method]), ratio=1.0)

        assert len(graph_store.update_calls) == 1
        updated = graph_store.update_calls[0]
        assert updated.audit_status == "failed"

    def test_passed_spec_gets_audit_status_on_node(self) -> None:
        """Per-element success → method node gets audit_status='passed'."""
        method = _make_method(0, spec_hash=_SPEC_HASH)
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, graph_store, _ = _make_auditor(
            methods=[method], specs=specs, llm_mock=llm_mock, seed=0
        )
        auditor.audit(sample_pool=iter([method]), ratio=1.0)

        updated = graph_store.update_calls[0]
        assert updated.audit_status == "passed"

    def test_aggregate_failure_does_not_raise_exception(self) -> None:
        """Aggregate FAILED classification returns a report; it does NOT raise."""
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(5)]
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=False)

        auditor, _, _ = _make_auditor(
            methods=methods, specs=specs, llm_mock=llm_mock, seed=0
        )
        # Should NOT raise
        report = auditor.audit(
            sample_pool=iter(methods),
            ratio=1.0,
            fail_threshold=0.80,
        )
        assert report.classification == "FAILED"


# ===========================================================================
# Section 4: Missing / invalid spec handling
# ===========================================================================


class TestMissingSpecHandling:
    """Missing spec → method skipped, excluded from pass-rate denominator."""

    def test_missing_spec_hash_skips_method(self) -> None:
        """Method with spec_hash=None is skipped (not in denominator)."""
        method_no_spec = _make_method(0, spec_hash=None)
        method_with_spec = _make_method(1, spec_hash=_SPEC_HASH)
        specs = {_SPEC_HASH: _make_spec(method_fqn=f"{_MTH_BASE}.method1")}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, _ = _make_auditor(
            methods=[method_no_spec, method_with_spec],
            specs=specs,
            llm_mock=llm_mock,
            seed=0,
        )
        report = auditor.audit(
            sample_pool=iter([method_no_spec, method_with_spec]),
            ratio=1.0,
        )

        # Only one method was actually audited
        assert report.total_audited == 1
        assert report.passed_count == 1
        # LLM was called only once (for the method that has a spec)
        assert llm_mock.complete_with_tool.call_count == 1

    def test_spec_not_in_store_skips_method(self) -> None:
        """Method with spec_hash pointing to a non-existent spec is skipped."""
        method = _make_method(0, spec_hash="e" * 64)  # hash not in store
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, _ = _make_auditor(
            methods=[method], specs={}, llm_mock=llm_mock, seed=0
        )
        report = auditor.audit(sample_pool=iter([method]), ratio=1.0)

        assert report.total_audited == 0
        assert llm_mock.complete_with_tool.call_count == 0

    def test_validation_failure_skips_method_from_denominator(self) -> None:
        """LLMSchemaValidationError → method skipped, not counted in pass-rate."""
        method_fail = _make_method(0, spec_hash=_SPEC_HASH)
        method_pass = _make_method(1, spec_hash=_SPEC_HASH2)
        specs = {
            _SPEC_HASH: _make_spec(method_fqn=f"{_MTH_BASE}.method0"),
            _SPEC_HASH2: _make_spec(
                method_fqn=f"{_MTH_BASE}.method1", spec_hash=_SPEC_HASH2
            ),
        }
        call_counter: list[int] = [0]
        llm_mock = MagicMock()

        def _make_validation_error() -> PydanticValidationError:
            from pydantic import BaseModel as _BM

            class _Dummy(_BM):
                x: int

            try:
                _Dummy.model_validate({})
            except PydanticValidationError as e:
                return e
            raise RuntimeError("unreachable")  # pragma: no cover

        def _side_effect(**kwargs: Any) -> tuple[AuditResult, LLMCallMetadata]:
            idx = call_counter[0]
            call_counter[0] += 1
            if idx == 0:
                ve = _make_validation_error()
                raise LLMSchemaValidationError("bad schema", ve, ve)
            return (
                AuditResult(accurate=True, overall_rationale="ok"),
                _make_metadata(),
            )

        llm_mock.complete_with_tool.side_effect = _side_effect

        auditor, _, _ = _make_auditor(
            methods=[method_fail, method_pass],
            specs=specs,
            llm_mock=llm_mock,
            seed=0,
        )
        report = auditor.audit(
            sample_pool=iter([method_fail, method_pass]),
            ratio=1.0,
        )

        # Only method_pass counted (denominator = 1, not 2)
        assert report.total_audited == 1
        assert report.passed_count == 1


# ===========================================================================
# Section 5: Failed audit → rationale written to SpecStore
# ===========================================================================


class TestAuditRationaleWriteback:
    def test_failed_spec_rationale_written_to_spec_store(self) -> None:
        method = _make_method(0, spec_hash=_SPEC_HASH)
        original_spec = _make_spec()
        specs = {_SPEC_HASH: original_spec}
        llm_mock = _make_llm_mock(accurate=False)

        auditor, _, spec_store = _make_auditor(
            methods=[method], specs=specs, llm_mock=llm_mock, seed=0
        )
        auditor.audit(sample_pool=iter([method]), ratio=1.0)

        # SpecStore.put should have been called with the updated spec
        assert len(spec_store.put_calls) == 1
        _, updated_spec = spec_store.put_calls[0]
        assert updated_spec.audit_status == "failed"
        assert updated_spec.audit_rationale == "Spec is inaccurate."

    def test_passed_spec_does_not_write_to_spec_store(self) -> None:
        method = _make_method(0, spec_hash=_SPEC_HASH)
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, spec_store = _make_auditor(
            methods=[method], specs=specs, llm_mock=llm_mock, seed=0
        )
        auditor.audit(sample_pool=iter([method]), ratio=1.0)

        # No writeback for passed specs
        assert len(spec_store.put_calls) == 0


# ===========================================================================
# Section 6: Dry-run
# ===========================================================================


class TestDryRun:
    def test_dry_run_makes_no_llm_calls(self) -> None:
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(5)]
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, _ = _make_auditor(
            methods=methods, specs=specs, llm_mock=llm_mock, seed=42
        )
        report = auditor.audit(
            sample_pool=iter(methods),
            ratio=0.50,
            dry_run=True,
        )

        assert llm_mock.complete_with_tool.call_count == 0
        assert report.total_audited == 0
        assert report.classification == "N/A"
        assert report.pass_rate < 0

    def test_dry_run_still_records_pool_size(self) -> None:
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(10)]
        specs = {_SPEC_HASH: _make_spec()}

        auditor, _, _ = _make_auditor(methods=methods, specs=specs, seed=42)
        report = auditor.audit(
            sample_pool=iter(methods),
            ratio=0.20,
            dry_run=True,
        )

        assert report.sample_pool_size == 10


# ===========================================================================
# Section 7: Standalone mode (sample_pool=None)
# ===========================================================================


class TestStandaloneMode:
    def test_standalone_queries_graph_for_methods_with_spec_hash(self) -> None:
        """When sample_pool=None, the auditor iterates all MethodNodes with spec_hash."""
        m_with_spec = _make_method(0, spec_hash=_SPEC_HASH)
        m_no_spec = _make_method(1, spec_hash=None)
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, _ = _make_auditor(
            methods=[m_with_spec, m_no_spec],
            specs=specs,
            llm_mock=llm_mock,
            seed=0,
        )
        # sample_pool=None triggers standalone mode
        report = auditor.audit(sample_pool=None, ratio=1.0)

        # Only m_with_spec is eligible; m_no_spec has no spec_hash
        assert report.sample_pool_size == 1
        assert report.total_audited == 1

    def test_standalone_with_empty_spec_store(self) -> None:
        """Standalone mode on an empty graph → no methods audited."""
        auditor, _, _ = _make_auditor(methods=[], specs={}, seed=42)
        report = auditor.audit(sample_pool=None, ratio=1.0)
        assert report.total_audited == 0
        assert report.classification == "N/A"


# ===========================================================================
# Section 8: Embedded mode (sample_pool provided)
# ===========================================================================


class TestEmbeddedMode:
    def test_embedded_mode_uses_provided_pool(self) -> None:
        """When sample_pool is provided, graph is not queried for method list."""
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(3)]
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, graph_store, _ = _make_auditor(
            methods=methods, specs=specs, llm_mock=llm_mock, seed=0
        )
        report = auditor.audit(sample_pool=iter(methods), ratio=1.0)

        assert report.sample_pool_size == 3
        assert report.total_audited == 3

    def test_config_defaults_used_when_params_omitted(self) -> None:
        """When ratio/thresholds are omitted, AuditConfig defaults are used."""
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(10)]
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        config = AuditConfig(ratio=0.20, warn_threshold=0.95, fail_threshold=0.70)
        graph_store = _StubGraphStore(methods=methods)
        spec_store = _StubSpecStore(specs=specs)
        auditor = Auditor(
            graph_store=graph_store,
            source_store=_StubSourceStore(),
            spec_store=spec_store,
            llm_client=llm_mock,
            cost_tracker=CostTracker(),
            config=config,
            _seed=42,
        )
        report = auditor.audit(sample_pool=iter(methods))

        # 20% of 10 = 2 methods sampled (ceil(2.0) = 2)
        assert report.total_audited == 2
        assert report.sampling_ratio == 0.20
        assert report.warn_threshold == 0.95
        assert report.fail_threshold == 0.70


# ===========================================================================
# Section 9: Confidence-accuracy crosstab
# ===========================================================================


class TestConfidenceCrosstab:
    def test_crosstab_records_passed_by_confidence(self) -> None:
        method = _make_method(0, spec_hash=_SPEC_HASH)
        spec = _make_spec(confidence=FieldConfidence.HIGH)
        specs = {_SPEC_HASH: spec}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, _ = _make_auditor(
            methods=[method], specs=specs, llm_mock=llm_mock, seed=0
        )
        report = auditor.audit(sample_pool=iter([method]), ratio=1.0)

        assert "HIGH" in report.confidence_accuracy_crosstab
        assert report.confidence_accuracy_crosstab["HIGH"]["passed"] == 1
        assert report.confidence_accuracy_crosstab["HIGH"]["failed"] == 0

    def test_crosstab_records_failed_by_confidence(self) -> None:
        method = _make_method(0, spec_hash=_SPEC_HASH)
        spec = _make_spec(confidence=FieldConfidence.MEDIUM)
        specs = {_SPEC_HASH: spec}
        llm_mock = _make_llm_mock(accurate=False)

        auditor, _, _ = _make_auditor(
            methods=[method], specs=specs, llm_mock=llm_mock, seed=0
        )
        report = auditor.audit(sample_pool=iter([method]), ratio=1.0)

        assert "MEDIUM" in report.confidence_accuracy_crosstab
        assert report.confidence_accuracy_crosstab["MEDIUM"]["failed"] == 1
        assert report.confidence_accuracy_crosstab["MEDIUM"]["passed"] == 0


# ===========================================================================
# Section 10: _spec_overall_confidence helper
# ===========================================================================


class TestSpecOverallConfidence:
    """_spec_overall_confidence returns the most-conservative (lowest) level."""

    def test_all_high_returns_high(self) -> None:
        spec = _make_spec(confidence=FieldConfidence.HIGH)
        assert _spec_overall_confidence(spec) == "HIGH"

    def test_mixed_returns_lowest(self) -> None:
        spec = MethodSpec(
            method_fqn=f"{_MTH_BASE}.method0",
            purpose=GradedField(value="Purpose.", confidence=FieldConfidence.HIGH),
            outputs=GradedField(
                value=OutputDescription(type="void", role="nothing"),
                confidence=FieldConfidence.LOW,  # lowest
            ),
            business_logic_summary=GradedField(
                value="Logic.", confidence=FieldConfidence.MEDIUM
            ),
            spec_hash=_SPEC_HASH,
            model="claude-sonnet-4-5",
            prompt_version="enrichment-v1.0",
            generated_at=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        )
        assert _spec_overall_confidence(spec) == "LOW"

    def test_all_medium_returns_medium(self) -> None:
        spec = _make_spec(confidence=FieldConfidence.MEDIUM)
        assert _spec_overall_confidence(spec) == "MEDIUM"


# ===========================================================================
# Section 11: Report metadata
# ===========================================================================


class TestReportMetadata:
    def test_report_contains_seed(self) -> None:
        methods = [_make_method(0, spec_hash=_SPEC_HASH)]
        specs = {_SPEC_HASH: _make_spec()}

        auditor, _, _ = _make_auditor(methods=methods, specs=specs, seed=12345)
        report = auditor.audit(
            sample_pool=iter(methods), ratio=1.0, dry_run=True
        )

        assert report.sampling_seed == 12345

    def test_report_contains_thresholds(self) -> None:
        auditor, _, _ = _make_auditor(methods=[], specs={}, seed=0)
        report = auditor.audit(
            sample_pool=iter([]),
            warn_threshold=0.85,
            fail_threshold=0.75,
            ratio=1.0,
        )

        assert report.warn_threshold == 0.85
        assert report.fail_threshold == 0.75

    def test_report_contains_sampling_ratio(self) -> None:
        methods = [_make_method(i, spec_hash=_SPEC_HASH) for i in range(10)]
        auditor, _, _ = _make_auditor(methods=methods, specs={_SPEC_HASH: _make_spec()}, seed=0)
        report = auditor.audit(
            sample_pool=iter(methods), ratio=0.30, dry_run=True
        )
        assert report.sampling_ratio == 0.30

    def test_failure_details_populated_for_failed_specs(self) -> None:
        method = _make_method(0, spec_hash=_SPEC_HASH)
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=False)

        auditor, _, _ = _make_auditor(
            methods=[method], specs=specs, llm_mock=llm_mock, seed=0
        )
        report = auditor.audit(sample_pool=iter([method]), ratio=1.0)

        assert len(report.failure_details) == 1
        detail = report.failure_details[0]
        assert detail.method_fqn == f"{_MTH_BASE}.method0"
        assert "inaccurate" in detail.overall_rationale.lower()

    def test_failure_details_empty_for_all_passed(self) -> None:
        method = _make_method(0, spec_hash=_SPEC_HASH)
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, _ = _make_auditor(
            methods=[method], specs=specs, llm_mock=llm_mock, seed=0
        )
        report = auditor.audit(sample_pool=iter([method]), ratio=1.0)

        assert report.failure_details == []


# ===========================================================================
# Section 12: re_audit flag via Auditor.audit()
# ===========================================================================


class TestReAuditFlag:
    def test_re_audit_false_skips_already_audited_in_run(self) -> None:
        already_audited = _make_method(0, spec_hash=_SPEC_HASH, audit_status="passed")
        fresh = _make_method(1, spec_hash=_SPEC_HASH)
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, _ = _make_auditor(
            methods=[already_audited, fresh],
            specs=specs,
            llm_mock=llm_mock,
            seed=0,
        )
        report = auditor.audit(
            sample_pool=iter([already_audited, fresh]),
            ratio=1.0,
            re_audit=False,
        )

        # Only `fresh` is eligible
        assert report.total_audited == 1
        assert llm_mock.complete_with_tool.call_count == 1

    def test_re_audit_true_includes_already_audited(self) -> None:
        already_audited = _make_method(0, spec_hash=_SPEC_HASH, audit_status="passed")
        specs = {_SPEC_HASH: _make_spec()}
        llm_mock = _make_llm_mock(accurate=True)

        auditor, _, _ = _make_auditor(
            methods=[already_audited],
            specs=specs,
            llm_mock=llm_mock,
            seed=0,
        )
        report = auditor.audit(
            sample_pool=iter([already_audited]),
            ratio=1.0,
            re_audit=True,
        )

        assert report.total_audited == 1
        assert llm_mock.complete_with_tool.call_count == 1
