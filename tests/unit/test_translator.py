"""Unit tests for scanner/translator.py.

Contract obligations from contracts/scanner.md §Test obligations:
  - Given fake jQAssistant query results, assert correct Pydantic models.
  - Covers stereotype recognition, RequestMapping parsing, edge construction.

Tests are table-driven where possible to keep data and assertion logic
separate.
"""

from __future__ import annotations

from code_analyzer.graph.models import ModuleNode
from code_analyzer.scanner.translator import (
    PLACEHOLDER_HASH,
    TranslationResult,
    Translator,
    _package_from_fqn,
    _parse_return_type,
    _source_file_from_fqn,
)

# ---------------------------------------------------------------------------
# Shared test data factories
# ---------------------------------------------------------------------------


def _module(
    artifact_id: str = "app",
    group_id: str = "com.example",
    version: str = "1.0",
) -> ModuleNode:
    coordinate = f"{group_id}:{artifact_id}:{version}"
    return ModuleNode(
        id=coordinate,
        group_id=group_id,
        artifact_id=artifact_id,
        version=version,
        packaging="jar",
        relative_path=artifact_id,
        artifact=coordinate,
    )


def _class_row(
    fqn: str,
    name: str | None = None,
    annotations: list[dict] | None = None,
    abstract: bool = False,
    source_file_name: str | None = None,
) -> dict:
    return {
        "fqn": fqn,
        "name": name or fqn.rsplit(".", 1)[-1],
        "abstract": abstract,
        "visibility": "public",
        "source_file_name": source_file_name,
        "annotations": annotations or [],
    }


def _ann(fqn: str) -> dict:
    return {"annotation_fqn": fqn, "annotation_name": fqn.rsplit(".", 1)[-1]}


def _method_row(
    class_fqn: str,
    name: str,
    signature: str = "()",
    visibility: str = "public",
    annotations: list[dict] | None = None,
    parameters: list[dict] | None = None,
    first_line: int | None = 10,
    last_line: int | None = 15,
    is_static: bool = False,
    is_abstract: bool = False,
) -> dict:
    return {
        "declaring_type_fqn": class_fqn,
        "name": name,
        "signature": signature,
        "visibility": visibility,
        "is_static": is_static,
        "is_abstract": is_abstract,
        "is_synthetic": False,
        "first_line": first_line,
        "last_line": last_line,
        "annotations": annotations or [],
        "parameters": parameters or [],
    }


def _param(name: str, type_: str, index: int = 0) -> dict:
    return {"name": name, "type": type_, "index": index}


def _field_access_row(
    method_type_fqn: str,
    method_name: str,
    field_type_fqn: str,
    field_name: str,
    field_type: str = "java.lang.String",
    method_signature: str = "()",
    access_kind: str = "READS",
) -> dict:
    return {
        "method_type_fqn": method_type_fqn,
        "method_name": method_name,
        "method_signature": method_signature,
        "field_type_fqn": field_type_fqn,
        "field_name": field_name,
        "field_declared_type": field_type,
        "access_kind": access_kind,
    }


def _invocation_row(
    caller_type: str,
    caller_name: str,
    callee_type: str,
    callee_name: str,
    caller_sig: str = "()",
    callee_sig: str = "()",
) -> dict:
    return {
        "caller_type_fqn": caller_type,
        "caller_name": caller_name,
        "caller_signature": caller_sig,
        "callee_type_fqn": callee_type,
        "callee_name": callee_name,
        "callee_signature": callee_sig,
    }


def _inheritance_row(from_fqn: str, to_fqn: str, kind: str) -> dict:
    return {"from_fqn": from_fqn, "to_fqn": to_fqn, "kind": kind}


def _translate(
    classes: list[dict] | None = None,
    methods: list[dict] | None = None,
    invocations: list[dict] | None = None,
    field_accesses: list[dict] | None = None,
    inheritance: list[dict] | None = None,
    annotation_attrs: list[dict] | None = None,
    method_annotation_attrs: list[dict] | None = None,
    modules: list[ModuleNode] | None = None,
    class_to_artifact: dict[str, str] | None = None,
) -> TranslationResult:
    t = Translator(
        modules=modules or [_module()],
        class_to_artifact=class_to_artifact or {},
    )
    return t.translate(
        classes_rows=classes or [],
        methods_rows=methods or [],
        invocations_rows=invocations or [],
        field_access_rows=field_accesses or [],
        inheritance_rows=inheritance or [],
        annotation_attr_rows=annotation_attrs or [],
        method_annotation_attr_rows=method_annotation_attrs or [],
    )


# ---------------------------------------------------------------------------
# TestHelpers — unit tests for internal helpers
# ---------------------------------------------------------------------------


class TestHelpers:
    def test_package_from_fqn(self) -> None:
        assert _package_from_fqn("com.example.Foo") == "com.example"
        assert _package_from_fqn("Foo") == ""

    def test_package_from_fqn_nested(self) -> None:
        assert _package_from_fqn("com.example.Outer$Inner") == "com.example"

    def test_source_file_from_fqn_with_name(self) -> None:
        path = _source_file_from_fqn("com.example.web.Foo", "Foo.java")
        assert path == "src/main/java/com/example/web/Foo.java"

    def test_source_file_from_fqn_without_name(self) -> None:
        path = _source_file_from_fqn("com.example.Foo", None)
        assert path == "src/main/java/com/example/Foo.java"

    def test_source_file_starts_with_src_main_java(self) -> None:
        path = _source_file_from_fqn("com.example.Foo", None)
        assert path.startswith("src/main/java")

    def test_parse_return_type_readable_format(self) -> None:
        assert _parse_return_type("() : void") == "void"
        assert _parse_return_type("(String) : String") == "String"
        assert _parse_return_type("(int, String) : boolean") == "boolean"

    def test_parse_return_type_bytecode(self) -> None:
        assert _parse_return_type("()V") == "void"
        assert _parse_return_type("(I)Z") == "boolean"
        assert _parse_return_type("(Ljava/lang/String;)Ljava/lang/String;") == "java.lang.String"

    def test_parse_return_type_none(self) -> None:
        assert _parse_return_type(None) == "void"


# ---------------------------------------------------------------------------
# TestClassTranslation — basic class node production
# ---------------------------------------------------------------------------


class TestClassTranslation:
    def test_produces_class_node(self) -> None:
        result = _translate(
            classes=[_class_row("com.example.app.Foo")]
        )
        assert len(result.classes) == 1
        cls = result.classes[0]
        assert cls.id == "com.example.app.Foo"
        assert cls.fqn == "com.example.app.Foo"
        assert cls.simple_name == "Foo"

    def test_produces_package_node(self) -> None:
        result = _translate(classes=[_class_row("com.example.app.Foo")])
        pkg_ids = {p.id for p in result.packages}
        assert "com.example.app" in pkg_ids

    def test_source_hash_is_placeholder(self) -> None:
        result = _translate(classes=[_class_row("com.example.app.Foo")])
        assert result.classes[0].source_hash == PLACEHOLDER_HASH

    def test_null_annotation_entries_filtered(self) -> None:
        """collect() from jQAssistant injects null entries for unannotated types."""
        row = _class_row(
            "com.example.app.Foo",
            annotations=[
                {"annotation_fqn": None, "annotation_name": None},  # null entry
            ],
        )
        result = _translate(classes=[row])
        assert result.classes[0].annotations == ()

    def test_artifact_assigned(self) -> None:
        modules = [_module("app", "com.example", "1.0")]
        result = _translate(
            classes=[_class_row("com.example.app.Foo")],
            modules=modules,
        )
        assert result.classes[0].artifact == "com.example:app:1.0"

    def test_explicit_class_to_artifact(self) -> None:
        modules = [_module("api"), _module("domain")]
        result = _translate(
            classes=[_class_row("com.example.domain.Entity")],
            modules=modules,
            class_to_artifact={"com.example.domain.Entity": "com.example:domain:1.0"},
        )
        assert result.classes[0].artifact == "com.example:domain:1.0"


# ---------------------------------------------------------------------------
# TestStereotypeRecognition — all 6 stereotypes + no-stereotype case
# ---------------------------------------------------------------------------


_STEREOTYPE_CASES = [
    (
        "org.springframework.stereotype.Controller",
        "controller",
    ),
    (
        "org.springframework.web.bind.annotation.RestController",
        "controller",
    ),
    (
        "org.springframework.stereotype.Service",
        "service",
    ),
    (
        "org.springframework.stereotype.Repository",
        "repository",
    ),
    (
        "org.springframework.stereotype.Component",
        "component",
    ),
    (
        "org.springframework.context.annotation.Configuration",
        "configuration",
    ),
    (
        "jakarta.persistence.Entity",
        "entity",
    ),
    (
        "javax.persistence.Entity",
        "entity",
    ),
]


class TestStereotypeRecognition:
    def test_no_annotation_no_stereotype(self) -> None:
        result = _translate(classes=[_class_row("com.example.app.Plain")])
        assert result.classes[0].stereotype is None

    def test_unknown_annotation_no_stereotype(self) -> None:
        result = _translate(
            classes=[
                _class_row(
                    "com.example.app.Plain",
                    annotations=[_ann("com.example.MyAnnotation")],
                )
            ]
        )
        assert result.classes[0].stereotype is None

    def test_all_stereotypes(self) -> None:
        for ann_fqn, expected_stereotype in _STEREOTYPE_CASES:
            result = _translate(
                classes=[
                    _class_row(
                        f"com.example.app.MyClass_{ann_fqn.rsplit('.', 1)[-1]}",
                        annotations=[_ann(ann_fqn)],
                    )
                ]
            )
            actual = result.classes[0].stereotype
            assert actual == expected_stereotype, (
                f"Expected stereotype '{expected_stereotype}' for {ann_fqn}, got {actual!r}"
            )

    def test_annotation_stored_on_class_node(self) -> None:
        result = _translate(
            classes=[
                _class_row(
                    "com.example.app.MyService",
                    annotations=[
                        _ann("org.springframework.stereotype.Service")
                    ],
                )
            ]
        )
        ann_fqns = {a.fqn for a in result.classes[0].annotations}
        assert "org.springframework.stereotype.Service" in ann_fqns


# ---------------------------------------------------------------------------
# TestRequestMappingParsing — 5 HTTP methods + path attribute
# ---------------------------------------------------------------------------


def _method_ann_attr(
    type_fqn: str,
    method_name: str,
    method_sig: str,
    ann_fqn: str,
    attr_name: str,
    attr_value: str,
) -> dict:
    return {
        "declaring_type_fqn": type_fqn,
        "method_name": method_name,
        "method_signature": method_sig,
        "annotation_type_fqn": ann_fqn,
        "attribute_name": attr_name,
        "attribute_value": attr_value,
    }


_HTTP_METHOD_CASES = [
    ("org.springframework.web.bind.annotation.GetMapping", "GET"),
    ("org.springframework.web.bind.annotation.PostMapping", "POST"),
    ("org.springframework.web.bind.annotation.PutMapping", "PUT"),
    ("org.springframework.web.bind.annotation.DeleteMapping", "DELETE"),
    ("org.springframework.web.bind.annotation.PatchMapping", "PATCH"),
]


class TestRequestMappingParsing:
    def test_no_mapping_annotation_gives_none(self) -> None:
        result = _translate(
            methods=[_method_row("com.example.Foo", "doSomething")]
        )
        assert result.methods[0].request_mapping is None

    def test_all_five_http_methods(self) -> None:
        for ann_fqn, expected_http in _HTTP_METHOD_CASES:
            result = _translate(
                methods=[
                    _method_row(
                        "com.example.app.MyController",
                        f"handle_{expected_http.lower()}",
                        annotations=[_ann(ann_fqn)],
                    )
                ]
            )
            m = result.methods[0]
            assert m.request_mapping is not None, f"No request_mapping for {ann_fqn}"
            assert m.request_mapping.method == expected_http

    def test_get_mapping_with_path_attribute(self) -> None:
        ann_fqn = "org.springframework.web.bind.annotation.GetMapping"
        result = _translate(
            methods=[
                _method_row(
                    "com.example.app.GreetingController",
                    "greet",
                    signature="(java.lang.String)",
                    annotations=[_ann(ann_fqn)],
                )
            ],
            method_annotation_attrs=[
                _method_ann_attr(
                    "com.example.app.GreetingController",
                    "greet",
                    "(java.lang.String)",
                    ann_fqn,
                    "value",
                    "/api/v1/greet",
                )
            ],
        )
        m = result.methods[0]
        assert m.request_mapping is not None
        assert m.request_mapping.method == "GET"
        assert m.request_mapping.path == "/api/v1/greet"

    def test_post_mapping_with_path_attribute(self) -> None:
        ann_fqn = "org.springframework.web.bind.annotation.PostMapping"
        result = _translate(
            methods=[
                _method_row(
                    "com.example.app.UserController",
                    "createUser",
                    annotations=[_ann(ann_fqn)],
                )
            ],
            method_annotation_attrs=[
                _method_ann_attr(
                    "com.example.app.UserController",
                    "createUser",
                    "()",
                    ann_fqn,
                    "value",
                    "/api/users",
                )
            ],
        )
        m = result.methods[0]
        assert m.request_mapping is not None
        assert m.request_mapping.method == "POST"
        assert m.request_mapping.path == "/api/users"

    def test_request_mapping_with_method_attribute(self) -> None:
        ann_fqn = "org.springframework.web.bind.annotation.RequestMapping"
        result = _translate(
            methods=[
                _method_row(
                    "com.example.app.MyController",
                    "handle",
                    annotations=[_ann(ann_fqn)],
                )
            ],
            method_annotation_attrs=[
                _method_ann_attr(
                    "com.example.app.MyController",
                    "handle",
                    "()",
                    ann_fqn,
                    "method",
                    "GET",
                ),
                _method_ann_attr(
                    "com.example.app.MyController",
                    "handle",
                    "()",
                    ann_fqn,
                    "value",
                    "/items",
                ),
            ],
        )
        m = result.methods[0]
        assert m.request_mapping is not None
        assert m.request_mapping.method == "GET"
        assert m.request_mapping.path == "/items"

    def test_request_mapping_without_method_returns_none(self) -> None:
        """@RequestMapping with no 'method' attr — cannot determine HTTP method."""
        ann_fqn = "org.springframework.web.bind.annotation.RequestMapping"
        result = _translate(
            methods=[
                _method_row(
                    "com.example.app.MyController",
                    "handle",
                    annotations=[_ann(ann_fqn)],
                )
            ],
        )
        m = result.methods[0]
        assert m.request_mapping is None


# ---------------------------------------------------------------------------
# TestEdgeConstruction — each of the 7 edge kinds at least once
# ---------------------------------------------------------------------------


class TestEdgeConstruction:
    # --- CONTAINS ---

    def test_contains_package_in_class(self) -> None:
        result = _translate(
            classes=[_class_row("com.example.app.Foo")]
        )
        edge_pairs = {(e.source, e.target, e.kind) for e in result.edges}
        assert ("com.example.app", "com.example.app.Foo", "CONTAINS") in edge_pairs

    def test_contains_class_in_method(self) -> None:
        result = _translate(
            methods=[_method_row("com.example.app.Foo", "bar")]
        )
        edge_pairs = {(e.source, e.target, e.kind) for e in result.edges}
        assert any(
            s == "com.example.app.Foo" and k == "CONTAINS"
            for s, _, k in edge_pairs
        )

    def test_contains_class_in_field(self) -> None:
        result = _translate(
            field_accesses=[
                _field_access_row(
                    "com.example.app.Foo", "doIt",
                    "com.example.app.Foo", "myField"
                )
            ]
        )
        edge_pairs = {(e.source, e.target, e.kind) for e in result.edges}
        assert (
            "com.example.app.Foo",
            "com.example.app.Foo.myField",
            "CONTAINS",
        ) in edge_pairs

    # --- DEPENDS_ON ---

    def test_depends_on_passed_through(self) -> None:
        from code_analyzer.graph.models import Edge

        dep_edge = Edge(
            source="com.example:api:1.0",
            target="com.example:domain:1.0",
            kind="DEPENDS_ON",
        )
        modules = [_module("api"), _module("domain")]
        t = Translator(modules=modules)
        result = t.translate(
            classes_rows=[],
            methods_rows=[],
            invocations_rows=[],
            field_access_rows=[],
            inheritance_rows=[],
            annotation_attr_rows=[],
            module_depends_on=[dep_edge],
        )
        edge_kinds = {(e.source, e.target, e.kind) for e in result.edges}
        assert (
            "com.example:api:1.0",
            "com.example:domain:1.0",
            "DEPENDS_ON",
        ) in edge_kinds

    # --- EXTENDS ---

    def test_extends_edge(self) -> None:
        result = _translate(
            inheritance=[
                _inheritance_row(
                    "com.example.app.Child", "com.example.app.Parent", "EXTENDS"
                )
            ]
        )
        edge_kinds = {(e.source, e.target, e.kind) for e in result.edges}
        assert (
            "com.example.app.Child",
            "com.example.app.Parent",
            "EXTENDS",
        ) in edge_kinds

    # --- IMPLEMENTS ---

    def test_implements_edge(self) -> None:
        result = _translate(
            inheritance=[
                _inheritance_row(
                    "com.example.app.MyClass",
                    "com.example.app.MyInterface",
                    "IMPLEMENTS",
                )
            ]
        )
        edge_kinds = {(e.source, e.target, e.kind) for e in result.edges}
        assert (
            "com.example.app.MyClass",
            "com.example.app.MyInterface",
            "IMPLEMENTS",
        ) in edge_kinds

    # --- INVOKES ---

    def test_invokes_edge(self) -> None:
        result = _translate(
            invocations=[
                _invocation_row(
                    "com.example.app.Controller",
                    "handle",
                    "com.example.app.Service",
                    "process",
                )
            ]
        )
        edge_kinds = {e.kind for e in result.edges}
        assert "INVOKES" in edge_kinds

        invokes_edge = next(e for e in result.edges if e.kind == "INVOKES")
        assert "Controller" in invokes_edge.source
        assert "Service" in invokes_edge.target

    # --- ACCESSES ---

    def test_accesses_edge(self) -> None:
        result = _translate(
            field_accesses=[
                _field_access_row(
                    "com.example.app.Foo", "doSomething",
                    "com.example.app.Foo", "count",
                    access_kind="READS",
                )
            ]
        )
        edge_kinds = {e.kind for e in result.edges}
        assert "ACCESSES" in edge_kinds

        acc_edge = next(e for e in result.edges if e.kind == "ACCESSES")
        assert "doSomething" in acc_edge.source
        assert "count" in acc_edge.target

    # --- INJECTS ---

    def test_injects_edge_from_service_constructor(self) -> None:
        """@Service with a constructor whose param is a known class → INJECTS."""
        service_fqn = "com.example.app.GreetingService"
        repo_fqn = "com.example.app.GreetingRepository"
        result = _translate(
            classes=[
                _class_row(
                    service_fqn,
                    annotations=[
                        _ann("org.springframework.stereotype.Service")
                    ],
                ),
                _class_row(repo_fqn),
            ],
            methods=[
                _method_row(
                    service_fqn,
                    "<init>",
                    parameters=[_param("repo", repo_fqn, index=0)],
                )
            ],
        )
        edge_kinds = {(e.source, e.target, e.kind) for e in result.edges}
        assert (service_fqn, repo_fqn, "INJECTS") in edge_kinds

    def test_injects_edge_from_autowired_constructor(self) -> None:
        """@Autowired on constructor → INJECTS even without class stereotype."""
        svc_fqn = "com.example.app.MyService"
        dep_fqn = "com.example.app.MyDep"
        result = _translate(
            classes=[
                _class_row(svc_fqn),
                _class_row(dep_fqn),
            ],
            methods=[
                _method_row(
                    svc_fqn,
                    "<init>",
                    annotations=[
                        _ann("org.springframework.beans.factory.annotation.Autowired")
                    ],
                    parameters=[_param("dep", dep_fqn, index=0)],
                )
            ],
        )
        edge_kinds = {(e.source, e.target, e.kind) for e in result.edges}
        assert (svc_fqn, dep_fqn, "INJECTS") in edge_kinds

    def test_no_injects_for_non_managed_class(self) -> None:
        """No @Service/@Component/etc. and no @Autowired → no INJECTS edge."""
        svc_fqn = "com.example.app.PlainClass"
        dep_fqn = "com.example.app.OtherClass"
        result = _translate(
            classes=[_class_row(svc_fqn), _class_row(dep_fqn)],
            methods=[
                _method_row(
                    svc_fqn,
                    "<init>",
                    parameters=[_param("other", dep_fqn, index=0)],
                )
            ],
        )
        inject_edges = [e for e in result.edges if e.kind == "INJECTS"]
        assert inject_edges == []

    def test_no_self_injects(self) -> None:
        """A constructor should not create an INJECTS edge pointing to itself."""
        fqn = "com.example.app.MyService"
        result = _translate(
            classes=[
                _class_row(
                    fqn,
                    annotations=[_ann("org.springframework.stereotype.Service")],
                )
            ],
            methods=[
                _method_row(
                    fqn,
                    "<init>",
                    parameters=[_param("self", fqn, index=0)],
                )
            ],
        )
        for e in result.edges:
            if e.kind == "INJECTS":
                assert e.source != e.target


# ---------------------------------------------------------------------------
# TestMethodTranslation — parameter and line-number handling
# ---------------------------------------------------------------------------


class TestMethodTranslation:
    def test_produces_method_node(self) -> None:
        result = _translate(
            methods=[_method_row("com.example.app.Foo", "doWork")]
        )
        assert len(result.methods) == 1
        m = result.methods[0]
        assert m.simple_name == "doWork"
        assert m.class_fqn == "com.example.app.Foo"

    def test_line_numbers_extracted(self) -> None:
        result = _translate(
            methods=[
                _method_row(
                    "com.example.app.Foo", "work", first_line=42, last_line=55
                )
            ]
        )
        m = result.methods[0]
        assert m.source_start_line == 42
        assert m.source_end_line == 55

    def test_missing_line_numbers_default_to_minus_one(self) -> None:
        result = _translate(
            methods=[
                _method_row(
                    "com.example.app.Foo", "work",
                    first_line=None, last_line=None
                )
            ]
        )
        m = result.methods[0]
        assert m.source_start_line == -1
        assert m.source_end_line == -1

    def test_parameters_extracted(self) -> None:
        result = _translate(
            methods=[
                _method_row(
                    "com.example.app.Foo",
                    "process",
                    parameters=[
                        _param("id", "java.lang.Long", index=0),
                        _param("name", "java.lang.String", index=1),
                    ],
                )
            ]
        )
        m = result.methods[0]
        assert len(m.parameters) == 2
        types = {p.type for p in m.parameters}
        assert "java.lang.Long" in types
        assert "java.lang.String" in types

    def test_visibility_defaults_to_package(self) -> None:
        result = _translate(
            methods=[
                _method_row(
                    "com.example.app.Foo", "myMethod", visibility="unknown_jqa_value"
                )
            ]
        )
        assert result.methods[0].visibility == "package"

    def test_duplicate_method_rows_deduped(self) -> None:
        """Q2 can produce multiple rows per method due to annotation/param joins."""
        row = _method_row("com.example.app.Foo", "doWork")
        result = _translate(methods=[row, row, row])
        assert len(result.methods) == 1


# ---------------------------------------------------------------------------
# TestFieldTranslation
# ---------------------------------------------------------------------------


class TestFieldTranslation:
    def test_field_node_produced_from_access_row(self) -> None:
        result = _translate(
            field_accesses=[
                _field_access_row(
                    "com.example.app.Foo", "doSomething",
                    "com.example.app.Foo", "value", "java.lang.Integer"
                )
            ]
        )
        assert len(result.fields) == 1
        f = result.fields[0]
        assert f.simple_name == "value"
        assert f.type == "java.lang.Integer"

    def test_duplicate_field_accesses_deduped(self) -> None:
        row = _field_access_row(
            "com.example.app.Foo", "work",
            "com.example.app.Foo", "count",
        )
        result = _translate(field_accesses=[row, row])
        assert len(result.fields) == 1
