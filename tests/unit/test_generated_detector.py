"""Unit tests for scanner/generated_detector.py.

Table-driven over all four signals of the cascade:

Signal 1 — @Generated annotation (3 FQN variants)
Signal 2 — Lombok (8 patterns: getter, boolean getter, setter, equals,
           hashCode, toString, builder, all-args/no-args constructors)
Signal 3 — JPA static metamodel
Signal 4 — Synthetic flag
Negatives — similar-shaped user-written methods that must NOT classify

Contract obligations (contracts/scanner.md test obligations):
  ~30 examples covering @Generated (3 variants), Lombok (8 patterns),
  JPA metamodel, synthetic, plus negative cases.
"""

from __future__ import annotations

from code_analyzer.graph.models import (
    Annotation,
    ClassNode,
    MethodNode,
    Parameter,
)
from code_analyzer.scanner.generated_detector import classify_method

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_PLACEHOLDER_HASH = "0" * 64


def _ann(fqn: str, attributes: dict[str, str] | None = None) -> Annotation:
    return Annotation(fqn=fqn, attributes=attributes or {})


def _class(
    fqn: str = "com.example.Foo",
    annotations: list[Annotation] | None = None,
) -> ClassNode:
    simple_name = fqn.rsplit(".", 1)[-1]
    package = fqn.rsplit(".", 1)[0] if "." in fqn else ""
    return ClassNode(
        id=fqn,
        fqn=fqn,
        simple_name=simple_name,
        package=package,
        artifact="com.example:app:1.0",
        annotations=tuple(annotations or []),
        source_file="src/main/java/com/example/Foo.java",
        source_hash=_PLACEHOLDER_HASH,
    )


def _method(
    name: str,
    class_fqn: str = "com.example.Foo",
    params: list[Parameter] | None = None,
    annotations: list[Annotation] | None = None,
    is_synthetic: bool = False,
    visibility: str = "public",
    return_type: str = "void",
) -> MethodNode:
    sig = f"({','.join(p.type for p in (params or []))}){return_type}"
    return MethodNode(
        id=f"{class_fqn}.{name}{sig}",
        fqn=f"{class_fqn}.{name}",
        simple_name=name,
        class_fqn=class_fqn,
        artifact="com.example:app:1.0",
        visibility=visibility,
        is_synthetic=is_synthetic,
        parameters=tuple(params or []),
        return_type=return_type,
        annotations=tuple(annotations or []),
        source_start_line=1,
        source_end_line=5,
    )


def _param(type_: str = "java.lang.String", name: str = "arg") -> Parameter:
    return Parameter(name=name, type=type_)


def _classify(
    class_node: ClassNode,
    method_node: MethodNode,
    method_annotations: list[Annotation] | None = None,
) -> tuple[bool, str | None]:
    return classify_method(
        class_node,
        method_node,
        method_annotations if method_annotations is not None else list(method_node.annotations),
    )


# ---------------------------------------------------------------------------
# Signal 1 — @Generated annotation (3 FQN variants + value attribute)
# ---------------------------------------------------------------------------


class TestSignal1GeneratedAnnotation:
    def test_javax_annotation_processing_generated(self) -> None:
        cls = _class()
        m = _method("doWork")
        anns = [_ann("javax.annotation.processing.Generated")]
        is_gen, by = _classify(cls, m, anns)
        assert is_gen is True
        assert by == "annotated_generated"

    def test_javax_annotation_generated(self) -> None:
        cls = _class()
        m = _method("doWork")
        anns = [_ann("javax.annotation.Generated")]
        is_gen, by = _classify(cls, m, anns)
        assert is_gen is True
        assert by == "annotated_generated"

    def test_jakarta_annotation_generated(self) -> None:
        cls = _class()
        m = _method("doWork")
        anns = [_ann("jakarta.annotation.Generated")]
        is_gen, by = _classify(cls, m, anns)
        assert is_gen is True
        assert by == "annotated_generated"

    def test_generated_annotation_with_value_attribute(self) -> None:
        """The 'value' attribute of @Generated should be used as generated_by."""
        cls = _class()
        m = _method("doWork")
        anns = [_ann("javax.annotation.processing.Generated", {"value": "mapstruct"})]
        is_gen, by = _classify(cls, m, anns)
        assert is_gen is True
        assert by == "mapstruct"

    def test_generated_signal1_beats_lombok_signal2(self) -> None:
        """@Generated takes priority even if class has @Data and method is a getter."""
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("getName", return_type="java.lang.String")
        anns = [_ann("javax.annotation.processing.Generated", {"value": "custom"})]
        is_gen, by = _classify(cls, m, anns)
        assert by == "custom"  # signal 1 won, not "lombok"

    def test_no_generated_annotation_returns_false(self) -> None:
        cls = _class()
        m = _method("doWork")
        is_gen, by = _classify(cls, m, [])
        assert is_gen is False
        assert by is None


# ---------------------------------------------------------------------------
# Signal 2 — Lombok (8 patterns)
# ---------------------------------------------------------------------------


class TestSignal2LombokGetter:
    def test_get_prefix_zero_params(self) -> None:
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("getName", params=[], return_type="java.lang.String")
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_is_prefix_boolean_getter(self) -> None:
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("isActive", params=[], return_type="boolean")
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_getter_annotation_on_class(self) -> None:
        cls = _class(annotations=[_ann("lombok.Getter")])
        m = _method("getCount", params=[], return_type="int")
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_value_annotation_produces_getter(self) -> None:
        cls = _class(annotations=[_ann("lombok.Value")])
        m = _method("getMessage", params=[], return_type="java.lang.String")
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"


class TestSignal2LombokSetter:
    def test_set_prefix_one_param(self) -> None:
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("setName", params=[_param("java.lang.String")])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_setter_annotation_on_class(self) -> None:
        cls = _class(annotations=[_ann("lombok.Setter")])
        m = _method("setCount", params=[_param("int")])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_value_class_does_not_produce_setter(self) -> None:
        """@Value is immutable — no setters generated."""
        cls = _class(annotations=[_ann("lombok.Value")])
        m = _method("setName", params=[_param("java.lang.String")])
        is_gen, by = _classify(cls, m)
        assert is_gen is False


class TestSignal2LombokEqualsHashCodeToString:
    def test_equals(self) -> None:
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("equals", params=[_param("java.lang.Object")])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_hash_code(self) -> None:
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("hashCode", params=[])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_to_string(self) -> None:
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("toString", params=[])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_value_annotation_also_produces_equals(self) -> None:
        cls = _class(annotations=[_ann("lombok.Value")])
        m = _method("equals", params=[_param("java.lang.Object")])
        is_gen, by = _classify(cls, m)
        assert is_gen is True


class TestSignal2LombokConstructors:
    def test_all_args_constructor(self) -> None:
        cls = _class(annotations=[_ann("lombok.AllArgsConstructor")])
        m = _method("<init>", params=[_param("java.lang.String"), _param("int")])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_no_args_constructor(self) -> None:
        cls = _class(annotations=[_ann("lombok.NoArgsConstructor")])
        m = _method("<init>", params=[])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_required_args_constructor(self) -> None:
        cls = _class(annotations=[_ann("lombok.RequiredArgsConstructor")])
        m = _method("<init>", params=[_param("java.lang.String")])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_data_annotation_produces_constructor(self) -> None:
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("<init>", params=[_param("java.lang.String"), _param("int")])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"


class TestSignal2LombokBuilder:
    def test_builder_static_method(self) -> None:
        cls = _class(annotations=[_ann("lombok.Builder")])
        m = _method("builder", params=[])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_build_terminal_method(self) -> None:
        cls = _class(annotations=[_ann("lombok.Builder")])
        m = _method("build", params=[])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_to_builder_method(self) -> None:
        cls = _class(annotations=[_ann("lombok.Builder")])
        m = _method("toBuilder", params=[])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"

    def test_super_builder_annotation(self) -> None:
        cls = _class(annotations=[_ann("lombok.experimental.SuperBuilder")])
        m = _method("builder", params=[])
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "lombok"


# ---------------------------------------------------------------------------
# Signal 3 — JPA static metamodel
# ---------------------------------------------------------------------------


class TestSignal3JpaMetamodel:
    def test_class_name_ends_underscore_with_static_metamodel(self) -> None:
        cls = _class(
            fqn="com.example.Greeting_",
            annotations=[_ann("jakarta.persistence.StaticMetamodel")],
        )
        m = _method("doSomething", class_fqn="com.example.Greeting_")
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "jpa_metamodel"

    def test_javax_static_metamodel_also_works(self) -> None:
        cls = _class(
            fqn="com.example.Order_",
            annotations=[_ann("javax.persistence.StaticMetamodel")],
        )
        m = _method("anyMethod", class_fqn="com.example.Order_")
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "jpa_metamodel"

    def test_class_name_ends_underscore_no_annotation(self) -> None:
        """Name ends with '_' but no @StaticMetamodel → not a metamodel class."""
        cls = _class(fqn="com.example.Result_")
        m = _method("compute", class_fqn="com.example.Result_")
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_static_metamodel_annotation_but_name_no_underscore(self) -> None:
        """@StaticMetamodel without trailing '_' on name → not matched."""
        cls = _class(
            fqn="com.example.GreetingMeta",
            annotations=[_ann("jakarta.persistence.StaticMetamodel")],
        )
        m = _method("anyMethod", class_fqn="com.example.GreetingMeta")
        is_gen, by = _classify(cls, m)
        assert is_gen is False


# ---------------------------------------------------------------------------
# Signal 4 — Synthetic flag
# ---------------------------------------------------------------------------


class TestSignal4Synthetic:
    def test_is_synthetic_true(self) -> None:
        cls = _class()
        m = _method("lambda$0", is_synthetic=True)
        is_gen, by = _classify(cls, m)
        assert is_gen is True
        assert by == "unknown_synthetic"

    def test_is_synthetic_false(self) -> None:
        cls = _class()
        m = _method("doWork", is_synthetic=False)
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_synthetic_does_not_override_lombok(self) -> None:
        """Lombok signal (2) is tested before synthetic (4) — same result here
        because signal 2 fires first, but the outcome is still True/'lombok'."""
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("getName", is_synthetic=True, return_type="java.lang.String")
        is_gen, by = _classify(cls, m)
        # Signal 2 fires first — by is 'lombok', not 'unknown_synthetic'
        assert is_gen is True
        assert by == "lombok"


# ---------------------------------------------------------------------------
# Negative cases — user-written methods that must NOT be classified as generated
# ---------------------------------------------------------------------------


class TestNegativeCases:
    def test_no_signal_returns_false_none(self) -> None:
        cls = _class()
        m = _method("processOrder")
        is_gen, by = _classify(cls, m)
        assert is_gen is False
        assert by is None

    def test_getter_shaped_method_without_lombok(self) -> None:
        """A getName() on a class without @Data/@Getter is user-written."""
        cls = _class()  # no Lombok annotations
        m = _method("getName", return_type="java.lang.String")
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_setter_shaped_method_without_lombok(self) -> None:
        cls = _class()
        m = _method("setName", params=[_param("java.lang.String")])
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_equals_without_data_annotation(self) -> None:
        cls = _class()
        m = _method("equals", params=[_param("java.lang.Object")])
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_getter_with_params_not_classified(self) -> None:
        """getName(String) doesn't look like a Lombok getter (getters have 0 params)."""
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("getName", params=[_param("java.lang.String")])
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_setter_with_no_params_not_classified(self) -> None:
        """setName() with no params doesn't match Lombok setter pattern."""
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("setName", params=[])
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_business_method_on_data_class_not_classified(self) -> None:
        """A non-getter/setter method on a @Data class is user-written."""
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("processGreeting")
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_get_lowercase_not_getter(self) -> None:
        """getname() — lowercase after 'get' is not a Java getter convention."""
        cls = _class(annotations=[_ann("lombok.Data")])
        m = _method("getname", return_type="java.lang.String")
        is_gen, by = _classify(cls, m)
        assert is_gen is False

    def test_builder_method_without_builder_annotation(self) -> None:
        """builder() method on a class without @Builder is user-written."""
        cls = _class()
        m = _method("builder")
        is_gen, by = _classify(cls, m)
        assert is_gen is False
