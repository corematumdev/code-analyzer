"""Unit tests for graph model invariants (data-model.md §8).

Each §8 invariant has at minimum one positive test (valid data accepted) and one
negative test (invalid data raises ValidationError).

Invariant groups covered:
  §8.1  MethodNode   — generated/trivial constraints; audit_status; visibility.
  §8.2  ClassNode    — interface constraints; source_file path constraint.
  §8.3  MethodSpec   — spec_hash hex64; audit coupling.
  §8.4  *Summary     — inputs_hash hex64 for ClassSummary, PackageSummary,
                       SubsystemSummary.
"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from code_analyzer.graph.models import (
    Annotation,
    ClassNode,
    ClassSummary,
    Edge,
    ExceptionDescription,
    FieldConfidence,
    FieldNode,
    GradedField,
    InputDescription,
    MethodNode,
    MethodSpec,
    ModuleNode,
    OutputDescription,
    PackageNode,
    PackageSummary,
    Parameter,
    RequestMapping,
    SubsystemSummary,
)

# ---------------------------------------------------------------------------
# Shared helpers / fixtures
# ---------------------------------------------------------------------------

_VALID_HASH = "a" * 64  # 64 lowercase hex chars — valid
_SHORT_HASH = "a" * 63  # too short
_NONHEX_HASH = "z" * 64  # invalid characters


def _now() -> datetime:
    return datetime.now(UTC)


def _make_method_node(**overrides: object) -> MethodNode:
    defaults: dict[str, object] = {
        "id": "com.example.Foo.bar(int):void",
        "fqn": "com.example.Foo.bar",
        "simple_name": "bar",
        "class_fqn": "com.example.Foo",
        "artifact": "com.example:app:1.0.0",
        "visibility": "public",
        "return_type": "void",
        "source_start_line": 10,
        "source_end_line": 15,
    }
    defaults.update(overrides)
    return MethodNode(**defaults)  # type: ignore[arg-type]


def _make_class_node(**overrides: object) -> ClassNode:
    defaults: dict[str, object] = {
        "id": "com.example.Foo",
        "fqn": "com.example.Foo",
        "simple_name": "Foo",
        "package": "com.example",
        "artifact": "com.example:app:1.0.0",
        "source_file": "src/main/java/com/example/Foo.java",
        "source_hash": _VALID_HASH,
    }
    defaults.update(overrides)
    return ClassNode(**defaults)  # type: ignore[arg-type]


def _make_method_spec(**overrides: object) -> MethodSpec:
    _graded_str = GradedField[str](value="test", confidence=FieldConfidence.HIGH)
    _graded_output = GradedField[OutputDescription](
        value=OutputDescription(type="void", role="nothing"),
        confidence=FieldConfidence.HIGH,
    )
    defaults: dict[str, object] = {
        "method_fqn": "com.example.Foo.bar",
        "purpose": _graded_str,
        "outputs": _graded_output,
        "business_logic_summary": _graded_str,
        "spec_hash": _VALID_HASH,
        "model": "claude-sonnet-4-5",
        "prompt_version": "v1",
        "generated_at": _now(),
    }
    defaults.update(overrides)
    return MethodSpec(**defaults)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# §8.1  MethodNode invariants
# ---------------------------------------------------------------------------


class TestMethodNodeVisibility:
    def test_valid_visibility_public(self) -> None:
        node = _make_method_node(visibility="public")
        assert node.visibility == "public"

    def test_valid_visibility_private(self) -> None:
        assert _make_method_node(visibility="private").visibility == "private"

    def test_valid_visibility_protected(self) -> None:
        assert _make_method_node(visibility="protected").visibility == "protected"

    def test_valid_visibility_package(self) -> None:
        assert _make_method_node(visibility="package").visibility == "package"

    def test_invalid_visibility_raises(self) -> None:
        with pytest.raises(ValidationError, match="visibility"):
            _make_method_node(visibility="default")


class TestMethodNodeAuditStatus:
    def test_audit_status_none(self) -> None:
        assert _make_method_node(audit_status=None).audit_status is None

    def test_audit_status_passed(self) -> None:
        assert _make_method_node(audit_status="passed").audit_status == "passed"

    def test_audit_status_failed(self) -> None:
        assert _make_method_node(audit_status="failed").audit_status == "failed"

    def test_invalid_audit_status_raises(self) -> None:
        with pytest.raises(ValidationError, match="audit_status"):
            _make_method_node(audit_status="unknown")


class TestMethodNodeGeneratedNotTrivial:
    """§8.1: is_generated=True ⇒ is_trivial=False."""

    def test_generated_true_trivial_false_valid(self) -> None:
        node = _make_method_node(is_generated=True, is_trivial=False)
        assert node.is_generated is True
        assert node.is_trivial is False

    def test_generated_true_trivial_true_invalid(self) -> None:
        with pytest.raises(ValidationError, match="generated"):
            _make_method_node(is_generated=True, is_trivial=True)


class TestMethodNodeGeneratedNoSpec:
    """§8.1: is_generated=True ⇒ spec_hash=None and audit_status=None."""

    def test_generated_without_spec_hash_valid(self) -> None:
        node = _make_method_node(is_generated=True, spec_hash=None, audit_status=None)
        assert node.spec_hash is None

    def test_generated_with_spec_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="spec_hash"):
            _make_method_node(is_generated=True, spec_hash=_VALID_HASH)

    def test_generated_with_audit_status_invalid(self) -> None:
        with pytest.raises(ValidationError, match="audit_status"):
            _make_method_node(is_generated=True, audit_status="passed")


class TestMethodNodeTrivialNoSpec:
    """§8.1: is_trivial=True ⇒ spec_hash=None and audit_status=None."""

    def test_trivial_without_spec_hash_valid(self) -> None:
        node = _make_method_node(is_trivial=True, spec_hash=None, audit_status=None)
        assert node.is_trivial is True
        assert node.spec_hash is None

    def test_trivial_with_spec_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="spec_hash"):
            _make_method_node(is_trivial=True, spec_hash=_VALID_HASH)

    def test_trivial_with_audit_status_invalid(self) -> None:
        with pytest.raises(ValidationError, match="audit_status"):
            _make_method_node(is_trivial=True, audit_status="failed")


# ---------------------------------------------------------------------------
# §8.2  ClassNode invariants
# ---------------------------------------------------------------------------


class TestClassNodeInterfaceConstraints:
    """§8.2: is_interface=True ⇒ is_abstract=True and extends=None."""

    def test_interface_valid(self) -> None:
        node = _make_class_node(is_interface=True, is_abstract=True, extends=None)
        assert node.is_interface is True
        assert node.is_abstract is True
        assert node.extends is None

    def test_interface_not_abstract_invalid(self) -> None:
        with pytest.raises(ValidationError, match="is_abstract"):
            _make_class_node(is_interface=True, is_abstract=False)

    def test_interface_with_extends_invalid(self) -> None:
        with pytest.raises(ValidationError, match="extends"):
            _make_class_node(is_interface=True, is_abstract=True, extends="com.example.Base")

    def test_non_interface_with_extends_valid(self) -> None:
        node = _make_class_node(is_interface=False, extends="com.example.Base")
        assert node.extends == "com.example.Base"


class TestClassNodeSourceFile:
    """§8.2: source_file must be under src/main/java."""

    def test_valid_source_path(self) -> None:
        node = _make_class_node(source_file="src/main/java/com/example/Foo.java")
        assert node.source_file.startswith("src/main/java")

    def test_test_source_path_invalid(self) -> None:
        with pytest.raises(ValidationError, match="src/main/java"):
            _make_class_node(source_file="src/test/java/com/example/FooTest.java")

    def test_bare_path_invalid(self) -> None:
        with pytest.raises(ValidationError, match="src/main/java"):
            _make_class_node(source_file="com/example/Foo.java")


class TestClassNodeSourceHash:
    """ClassNode.source_hash must be a 64-char hex string."""

    def test_valid_source_hash(self) -> None:
        node = _make_class_node(source_hash=_VALID_HASH)
        assert len(node.source_hash) == 64

    def test_short_source_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="source_hash"):
            _make_class_node(source_hash=_SHORT_HASH)

    def test_nonhex_source_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="source_hash"):
            _make_class_node(source_hash=_NONHEX_HASH)


# ---------------------------------------------------------------------------
# §8.3  MethodSpec invariants
# ---------------------------------------------------------------------------


class TestMethodSpecHashFormat:
    """§8.3: spec_hash is a 64-char lowercase hex string."""

    def test_valid_spec_hash(self) -> None:
        spec = _make_method_spec(spec_hash=_VALID_HASH)
        assert len(spec.spec_hash) == 64

    def test_real_sha256_hex(self) -> None:
        import hashlib

        real_hash = hashlib.sha256(b"test method source").hexdigest()
        spec = _make_method_spec(spec_hash=real_hash)
        assert len(spec.spec_hash) == 64

    def test_short_spec_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="spec_hash"):
            _make_method_spec(spec_hash=_SHORT_HASH)

    def test_nonhex_spec_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="spec_hash"):
            _make_method_spec(spec_hash=_NONHEX_HASH)

    def test_uppercase_hex_invalid(self) -> None:
        with pytest.raises(ValidationError, match="spec_hash"):
            _make_method_spec(spec_hash="A" * 64)


class TestMethodSpecAuditCoupling:
    """§8.3: audit_status='failed' ⇒ audit_rationale is not None."""

    def test_failed_with_rationale_valid(self) -> None:
        spec = _make_method_spec(
            audit_status="failed",
            audit_rationale="The purpose field does not match observable behaviour.",
        )
        assert spec.audit_status == "failed"
        assert spec.audit_rationale is not None

    def test_failed_without_rationale_invalid(self) -> None:
        with pytest.raises(ValidationError, match="audit_rationale"):
            _make_method_spec(audit_status="failed", audit_rationale=None)

    def test_passed_without_rationale_valid(self) -> None:
        spec = _make_method_spec(audit_status="passed", audit_rationale=None)
        assert spec.audit_status == "passed"
        assert spec.audit_rationale is None

    def test_none_audit_status_valid(self) -> None:
        spec = _make_method_spec(audit_status=None, audit_rationale=None)
        assert spec.audit_status is None

    def test_invalid_audit_status_raises(self) -> None:
        with pytest.raises(ValidationError, match="audit_status"):
            _make_method_spec(audit_status="pending")


# ---------------------------------------------------------------------------
# §8.4  Summary model invariants — inputs_hash must be 64-char hex
# ---------------------------------------------------------------------------


class TestClassSummaryInputsHash:
    def test_valid_inputs_hash(self) -> None:
        s = ClassSummary(
            class_fqn="com.example.Foo",
            summary_text="A service.",
            confidence=FieldConfidence.HIGH,
            inputs_hash=_VALID_HASH,
            model="claude-sonnet-4-5",
            prompt_version="v1",
            generated_at=_now(),
        )
        assert len(s.inputs_hash) == 64

    def test_short_inputs_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="inputs_hash"):
            ClassSummary(
                class_fqn="com.example.Foo",
                summary_text="A service.",
                confidence=FieldConfidence.HIGH,
                inputs_hash=_SHORT_HASH,
                model="claude-sonnet-4-5",
                prompt_version="v1",
                generated_at=_now(),
            )


class TestPackageSummaryInputsHash:
    def test_valid_inputs_hash(self) -> None:
        s = PackageSummary(
            package_fqn="com.example",
            summary_text="Domain layer.",
            confidence=FieldConfidence.MEDIUM,
            inputs_hash=_VALID_HASH,
            model="claude-sonnet-4-5",
            prompt_version="v1",
            generated_at=_now(),
        )
        assert len(s.inputs_hash) == 64

    def test_nonhex_inputs_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="inputs_hash"):
            PackageSummary(
                package_fqn="com.example",
                summary_text="Domain layer.",
                confidence=FieldConfidence.MEDIUM,
                inputs_hash=_NONHEX_HASH,
                model="claude-sonnet-4-5",
                prompt_version="v1",
                generated_at=_now(),
            )


class TestSubsystemSummaryInputsHash:
    def test_valid_inputs_hash(self) -> None:
        s = SubsystemSummary(
            subsystem_id="com.example",
            summary_text="Core subsystem.",
            confidence=FieldConfidence.LOW,
            inputs_hash=_VALID_HASH,
            model="claude-sonnet-4-5",
            prompt_version="v1",
            generated_at=_now(),
        )
        assert len(s.inputs_hash) == 64

    def test_short_inputs_hash_invalid(self) -> None:
        with pytest.raises(ValidationError, match="inputs_hash"):
            SubsystemSummary(
                subsystem_id="com.example",
                summary_text="Core subsystem.",
                confidence=FieldConfidence.LOW,
                inputs_hash=_SHORT_HASH,
                model="claude-sonnet-4-5",
                prompt_version="v1",
                generated_at=_now(),
            )


# ---------------------------------------------------------------------------
# Smoke tests — construction of all model types with valid data
# ---------------------------------------------------------------------------


class TestSmokeConstruction:
    """Verify every public model can be instantiated with valid inputs."""

    def test_annotation(self) -> None:
        a = Annotation(fqn="org.springframework.web.bind.annotation.GetMapping")
        assert a.fqn.endswith("GetMapping")

    def test_parameter(self) -> None:
        p = Parameter(name="id", type="Long")
        assert p.type == "Long"

    def test_request_mapping(self) -> None:
        rm = RequestMapping(method="GET", path="/users/{id}")
        assert rm.method == "GET"

    def test_input_description(self) -> None:
        i = InputDescription(name="id", type="Long", role="The user identifier")
        assert i.role

    def test_output_description(self) -> None:
        o = OutputDescription(type="User", role="The found user or empty")
        assert o.type == "User"

    def test_exception_description(self) -> None:
        e = ExceptionDescription(
            type="java.lang.IllegalArgumentException", when="id is null"
        )
        assert e.type.endswith("IllegalArgumentException")

    def test_graded_field_str(self) -> None:
        gf: GradedField[str] = GradedField(
            value="does something", confidence=FieldConfidence.HIGH
        )
        assert gf.confidence == FieldConfidence.HIGH

    def test_module_node(self) -> None:
        m = ModuleNode(
            id="com.example:app:1.0.0",
            group_id="com.example",
            artifact_id="app",
            version="1.0.0",
            packaging="jar",
            relative_path="app",
            artifact="com.example:app:1.0.0",
        )
        assert m.packaging == "jar"

    def test_package_node(self) -> None:
        p = PackageNode(
            id="com.example.service",
            fqn="com.example.service",
            artifact="com.example:app:1.0.0",
        )
        assert p.fqn == p.id

    def test_class_node(self) -> None:
        c = _make_class_node()
        assert c.simple_name == "Foo"

    def test_method_node(self) -> None:
        m = _make_method_node()
        assert m.visibility == "public"

    def test_field_node(self) -> None:
        f = FieldNode(
            id="com.example.Foo.count",
            fqn="com.example.Foo.count",
            simple_name="count",
            class_fqn="com.example.Foo",
            artifact="com.example:app:1.0.0",
            type="int",
            visibility="private",
            is_static=True,
            is_final=True,
        )
        assert f.is_final is True

    def test_edge(self) -> None:
        e = Edge(
            source="com.example.Foo",
            target="com.example.Bar",
            kind="DEPENDS_ON",
        )
        assert e.kind == "DEPENDS_ON"

    def test_method_spec_full(self) -> None:
        spec = _make_method_spec()
        assert spec.model == "claude-sonnet-4-5"

    def test_class_summary(self) -> None:
        s = ClassSummary(
            class_fqn="com.example.Foo",
            summary_text="Manages greetings.",
            confidence=FieldConfidence.HIGH,
            inputs_hash=_VALID_HASH,
            model="claude-sonnet-4-5",
            prompt_version="v1",
            generated_at=_now(),
        )
        assert s.confidence == FieldConfidence.HIGH

    def test_package_summary(self) -> None:
        s = PackageSummary(
            package_fqn="com.example",
            summary_text="Domain layer.",
            confidence=FieldConfidence.MEDIUM,
            inputs_hash=_VALID_HASH,
            model="claude-sonnet-4-5",
            prompt_version="v1",
            generated_at=_now(),
        )
        assert s.classes == ()

    def test_subsystem_summary(self) -> None:
        s = SubsystemSummary(
            subsystem_id="com.example",
            summary_text="Core subsystem.",
            modules=("com.example:app:1.0.0",),
            confidence=FieldConfidence.HIGH,
            inputs_hash=_VALID_HASH,
            model="claude-sonnet-4-5",
            prompt_version="v1",
            generated_at=_now(),
        )
        assert "com.example:app:1.0.0" in s.modules
