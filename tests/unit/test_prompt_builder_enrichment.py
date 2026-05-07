"""Unit tests for enrichment/prompt_builder.py — T067.

Tests assert that ``build_enrichment_prompt`` produces prompts that contain
all required sections per ``contracts/enricher.md §Prompt building``:

1. System prompt: structured output instruction, grounding discipline,
   confidence rubric, dual-consumer formatting note.
2. User prompt: method FQN, signature, source code, class context
   (FQN, stereotype, fields), callee context (FQNs + purpose if spec'd),
   caller FQN list, annotations.

Uses:
- ``JsonGraphStore`` (hand-built) for structural context.
- Simple stub objects for ``SourceStore`` and ``SpecStore`` (no filesystem).
- ``MethodSpec`` fixtures for testing callee-purpose inclusion.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from code_analyzer.enrichment.prompt_builder import (
    PROMPT_VERSION_ENRICHMENT_V1,
    build_enrichment_prompt,
)
from code_analyzer.graph.json_store import JsonGraphStore
from code_analyzer.graph.models import (
    Annotation,
    ClassNode,
    Edge,
    FieldConfidence,
    FieldNode,
    GradedField,
    MethodNode,
    MethodSpec,
    ModuleNode,
    OutputDescription,
    PackageNode,
    Parameter,
    RequestMapping,
)

if TYPE_CHECKING:
    from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_HASH = "a" * 64
_SPEC_HASH = "b" * 64
_MOD_ID = "com.example:domain:1.0.0"
_PKG_FQN = "com.example.domain"
_CLS_FQN = "com.example.domain.GreetingService"
_MTH_FQN = "com.example.domain.GreetingService.save"
_MTH_ID = f"{_MTH_FQN}(Greeting): void"
_CALLEE_FQN = "com.example.domain.GreetingRepository.save"
_CALLEE_ID = f"{_CALLEE_FQN}(Greeting): void"
_CALLER_FQN = "com.example.web.GreetingController.create"
_CALLER_ID = f"{_CALLER_FQN}(String): void"
_SOURCE_CODE = "    public void save(Greeting g) {\n        repo.save(g);\n    }"


# ---------------------------------------------------------------------------
# Stub stores
# ---------------------------------------------------------------------------


class _StubSourceStore:
    """Minimal SourceStore that returns a fixed source snippet."""

    def get_method_source(self, source_hash: str, start_line: int, end_line: int) -> str:
        return _SOURCE_CODE

    def put_file(self, path: object) -> str:
        return _HASH

    def get_file(self, source_hash: str) -> str:
        return _SOURCE_CODE

    def has(self, source_hash: str) -> bool:
        return True


class _StubSpecStore:
    """SpecStore with optional pre-loaded specs."""

    def __init__(self, specs: dict[str, MethodSpec] | None = None) -> None:
        self._specs: dict[str, MethodSpec] = specs or {}

    def has(self, spec_hash: str) -> bool:
        return spec_hash in self._specs

    def get(self, spec_hash: str) -> MethodSpec:
        return self._specs[spec_hash]

    def put(self, spec_hash: str, spec: MethodSpec) -> str:
        self._specs[spec_hash] = spec
        return spec_hash

    def all_hashes(self) -> object:
        return iter(self._specs)


# ---------------------------------------------------------------------------
# Graph builder helpers
# ---------------------------------------------------------------------------


def _build_store(tmp_path: Path) -> JsonGraphStore:
    return JsonGraphStore(output_path=tmp_path / "pb_test.jgf.json")


def _method(
    *,
    id: str = _MTH_ID,
    fqn: str = _MTH_FQN,
    simple_name: str = "save",
    class_fqn: str = _CLS_FQN,
    artifact: str = _MOD_ID,
    visibility: str = "public",
    return_type: str = "void",
    parameters: tuple[Parameter, ...] = (Parameter(name="g", type="Greeting"),),
    annotations: tuple[Annotation, ...] = (),
    is_static: bool = False,
    is_abstract: bool = False,
    request_mapping: RequestMapping | None = None,
    source_start_line: int = 10,
    source_end_line: int = 12,
) -> MethodNode:
    return MethodNode(
        id=id,
        fqn=fqn,
        simple_name=simple_name,
        class_fqn=class_fqn,
        artifact=artifact,
        visibility=visibility,
        return_type=return_type,
        parameters=parameters,
        annotations=annotations,
        is_static=is_static,
        is_abstract=is_abstract,
        request_mapping=request_mapping,
        source_start_line=source_start_line,
        source_end_line=source_end_line,
    )


def _class_node(
    *,
    fqn: str = _CLS_FQN,
    stereotype: str | None = "service",
    extends: str | None = None,
    implements: tuple[str, ...] = (),
    annotations: tuple[Annotation, ...] = (),
) -> ClassNode:
    simple = fqn.rsplit(".", 1)[-1]
    pkg = fqn.rsplit(".", 1)[0]
    return ClassNode(
        id=fqn,
        fqn=fqn,
        simple_name=simple,
        package=pkg,
        artifact=_MOD_ID,
        stereotype=stereotype,
        extends=extends,
        implements=implements,
        annotations=annotations,
        source_file="src/main/java/com/example/domain/GreetingService.java",
        source_hash=_HASH,
    )


def _minimal_spec(purpose_text: str = "Saves a greeting to the database.") -> MethodSpec:
    """Build a minimal MethodSpec with just enough fields populated."""
    return MethodSpec(
        method_fqn=_CALLEE_FQN,
        purpose=GradedField(value=purpose_text, confidence=FieldConfidence.HIGH),
        outputs=GradedField(
            value=OutputDescription(type="void", role="no return value"),
            confidence=FieldConfidence.HIGH,
        ),
        business_logic_summary=GradedField(
            value="Delegates persistence to the repository layer.",
            confidence=FieldConfidence.HIGH,
        ),
        spec_hash=_SPEC_HASH,
        model="claude-sonnet-4-5",
        prompt_version=PROMPT_VERSION_ENRICHMENT_V1,
        generated_at=datetime.datetime(2026, 5, 5, tzinfo=datetime.UTC),
    )


def _populate_graph(store: JsonGraphStore) -> MethodNode:
    """Write a standard service→repository call graph and return the target method."""
    mod = ModuleNode(
        id=_MOD_ID, group_id="com.example", artifact_id="domain",
        version="1.0.0", packaging="jar", relative_path="domain", artifact=_MOD_ID,
    )
    pkg = PackageNode(id=_PKG_FQN, fqn=_PKG_FQN, artifact=_MOD_ID)
    cls = _class_node()
    field = FieldNode(
        id=f"{_CLS_FQN}.repo",
        fqn=f"{_CLS_FQN}.repo",
        simple_name="repo",
        class_fqn=_CLS_FQN,
        artifact=_MOD_ID,
        type="GreetingRepository",
        visibility="private",
    )
    method = _method()
    callee = _method(
        id=_CALLEE_ID,
        fqn=_CALLEE_FQN,
        simple_name="save",
        class_fqn="com.example.domain.GreetingRepository",
        artifact=_MOD_ID,
    )
    caller_cls = _class_node(fqn="com.example.web.GreetingController", stereotype="controller")
    caller = _method(
        id=_CALLER_ID,
        fqn=_CALLER_FQN,
        simple_name="create",
        class_fqn="com.example.web.GreetingController",
        artifact="com.example:web:1.0.0",
        parameters=(Parameter(name="message", type="String"),),
        return_type="void",
    )

    store.write_node(mod)
    store.write_node(pkg)
    store.write_node(cls)
    store.write_node(field)
    store.write_node(method)
    store.write_node(callee)
    store.write_node(caller_cls)
    store.write_node(caller)

    store.write_edge(Edge(source=mod.id, target=pkg.id, kind="CONTAINS"))
    store.write_edge(Edge(source=pkg.id, target=cls.id, kind="CONTAINS"))
    store.write_edge(Edge(source=cls.id, target=method.id, kind="CONTAINS"))
    store.write_edge(Edge(source=cls.id, target=field.id, kind="CONTAINS"))
    store.write_edge(Edge(source=method.id, target=callee.id, kind="INVOKES"))
    store.write_edge(Edge(source=caller.id, target=method.id, kind="INVOKES"))

    return method


# ---------------------------------------------------------------------------
# Tests: system prompt
# ---------------------------------------------------------------------------


class TestSystemPrompt:
    def test_contains_tool_name(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        sys_p, _ = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "submit_method_spec" in sys_p

    def test_contains_grounding_instruction(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        sys_p, _ = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        # Check for grounding discipline language
        assert "grounding" in sys_p.lower() or "evidence" in sys_p.lower()

    def test_contains_confidence_rubric(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        sys_p, _ = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "HIGH" in sys_p
        assert "MEDIUM" in sys_p
        assert "LOW" in sys_p

    def test_contains_dual_consumer_instruction(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        sys_p, _ = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "business_logic_summary" in sys_p

    def test_contains_methodspec_schema(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        sys_p, _ = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        # MethodSpec schema has "purpose" and "spec_hash" as keys
        assert "purpose" in sys_p
        assert "spec_hash" in sys_p


# ---------------------------------------------------------------------------
# Tests: user prompt — method header
# ---------------------------------------------------------------------------


class TestUserPromptMethodHeader:
    def test_contains_method_fqn(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert _MTH_FQN in user_p

    def test_contains_signature(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        # Signature includes param type and return type
        assert "Greeting" in user_p
        assert "void" in user_p

    def test_contains_visibility_modifier(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "public" in user_p

    def test_static_modifier_included_when_set(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method(is_static=True)
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "static" in user_p

    def test_annotations_in_user_prompt(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method(
            annotations=(Annotation(fqn="org.springframework.transaction.annotation.Transactional"),),
        )
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "Transactional" in user_p


# ---------------------------------------------------------------------------
# Tests: user prompt — source code
# ---------------------------------------------------------------------------


class TestUserPromptSourceCode:
    def test_contains_source_code(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "repo.save(g)" in user_p

    def test_source_code_in_java_fence(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "```java" in user_p


# ---------------------------------------------------------------------------
# Tests: user prompt — class context
# ---------------------------------------------------------------------------


class TestUserPromptClassContext:
    def test_contains_class_fqn(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert _CLS_FQN in user_p

    def test_contains_stereotype(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node(stereotype="service"))
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "service" in user_p

    def test_contains_declared_fields(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _populate_graph(store)
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "repo" in user_p
        assert "GreetingRepository" in user_p

    def test_contains_sibling_methods(self, tmp_path: Path) -> None:
        """Sibling method names appear in class context."""
        store = _build_store(tmp_path)
        store.write_node(_class_node())
        method = _method()
        sibling = _method(
            id=f"{_CLS_FQN}.findAll():List",
            fqn=f"{_CLS_FQN}.findAll",
            simple_name="findAll",
        )
        store.write_node(method)
        store.write_node(sibling)
        store.write_edge(Edge(source=_CLS_FQN, target=method.id, kind="CONTAINS"))
        store.write_edge(Edge(source=_CLS_FQN, target=sibling.id, kind="CONTAINS"))
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "findAll" in user_p

    def test_contains_implements_interface(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node(implements=("com.example.domain.GreetingPort",)))
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "GreetingPort" in user_p

    def test_contains_extends(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node(extends="com.example.domain.BaseService"))
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "BaseService" in user_p


# ---------------------------------------------------------------------------
# Tests: user prompt — callee context
# ---------------------------------------------------------------------------


class TestUserPromptCalleeContext:
    def test_callee_fqn_present_when_no_spec(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _populate_graph(store)
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert _CALLEE_FQN in user_p

    def test_callee_purpose_included_when_spec_available(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _populate_graph(store)

        # Give the callee a spec_hash and a matching SpecStore entry
        callee_node = store.get_node(_CALLEE_ID)
        assert isinstance(callee_node, MethodNode)
        callee_with_spec = MethodNode(
            **{**callee_node.model_dump(), "spec_hash": _SPEC_HASH}
        )
        store.update_node(callee_with_spec)

        spec = _minimal_spec("Saves a greeting to the database.")
        spec_store = _StubSpecStore({_SPEC_HASH: spec})

        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), spec_store)
        assert "Saves a greeting to the database." in user_p

    def test_callee_not_yet_specced_label(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _populate_graph(store)
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "not yet spec" in user_p.lower()

    def test_no_callees_message(self, tmp_path: Path) -> None:
        """When a method has no callees, the section says so."""
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "no calls" in user_p.lower()


# ---------------------------------------------------------------------------
# Tests: user prompt — caller context
# ---------------------------------------------------------------------------


class TestUserPromptCallerContext:
    def test_caller_fqn_present(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _populate_graph(store)
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert _CALLER_FQN in user_p

    def test_caller_context_warns_not_to_infer(self, tmp_path: Path) -> None:
        """The caller section must include the grounding caveat."""
        store = _build_store(tmp_path)
        method = _populate_graph(store)
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert "context only" in user_p.lower() or "do not" in user_p.lower() or "not infer" in user_p.lower()

    def test_no_callers_message(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        # No callers → informational message
        assert "no project methods call" in user_p.lower() or "entry point" in user_p.lower()


# ---------------------------------------------------------------------------
# Tests: user prompt — module/package context
# ---------------------------------------------------------------------------


class TestUserPromptModulePackage:
    def test_contains_artifact(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert _MOD_ID in user_p

    def test_contains_package(self, tmp_path: Path) -> None:
        store = _build_store(tmp_path)
        method = _method()
        store.write_node(method)
        store.write_node(_class_node())
        _, user_p = build_enrichment_prompt(method, store, _StubSourceStore(), _StubSpecStore())
        assert _PKG_FQN in user_p


# ---------------------------------------------------------------------------
# Tests: prompt version constant
# ---------------------------------------------------------------------------


def test_prompt_version_constant() -> None:
    assert PROMPT_VERSION_ENRICHMENT_V1 == "enrichment-v1.0"
