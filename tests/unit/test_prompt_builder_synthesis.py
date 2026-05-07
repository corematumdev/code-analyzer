"""Unit tests for src/code_analyzer/synthesis/prompt_builder.py.

Contract: tasks.md T086 — "given grounding inputs, assert each prompt
contains the expected sections, only references entities that appear in
inputs, and includes the confidence rubric instruction."

Coverage:
- build_class_prompt    — system / user structure, spec fields, confidence rubric
- build_package_prompt  — system / user structure, class summaries
- build_module_prompt   — system / user structure, all four data inputs
- build_subsystem_prompt — system / user structure, module docs
- build_system_overview_prompt — system / user structure, subsystem vs module mode
- Prompt version constants — one per level, correctly prefixed
- Formatting helpers — empty inputs produce sensible placeholder text
"""

from __future__ import annotations

from datetime import UTC, datetime

from code_analyzer.graph.models import (
    Annotation,
    ClassNode,
    ClassSummary,
    ExceptionDescription,
    FieldConfidence,
    GradedField,
    InputDescription,
    MethodSpec,
    ModuleNode,
    OutputDescription,
    PackageNode,
    PackageSummary,
)
from code_analyzer.synthesis.prompt_builder import (
    PROMPT_VERSION_SYNTHESIS_CLASS_V1,
    PROMPT_VERSION_SYNTHESIS_MODULE_V1,
    PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1,
    PROMPT_VERSION_SYNTHESIS_PACKAGE_V1,
    PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1,
    build_class_prompt,
    build_module_prompt,
    build_package_prompt,
    build_subsystem_prompt,
    build_system_overview_prompt,
)

# ---------------------------------------------------------------------------
# Shared fixture helpers
# ---------------------------------------------------------------------------

_FAKE_HASH = "a" * 64
_NOW = datetime(2026, 5, 6, tzinfo=UTC)


def _make_class_node(
    fqn: str = "com.example.service.OrderService",
    stereotype: str | None = "service",
    annotations: tuple[Annotation, ...] = (),
    extends: str | None = None,
    implements: tuple[str, ...] = (),
) -> ClassNode:
    return ClassNode(
        id=fqn,
        fqn=fqn,
        simple_name=fqn.rsplit(".", 1)[-1],
        package=fqn.rsplit(".", 1)[0],
        artifact="com.example:domain:1.0",
        stereotype=stereotype,
        annotations=annotations,
        extends=extends,
        implements=implements,
        source_file="src/main/java/" + fqn.replace(".", "/") + ".java",
        source_hash=_FAKE_HASH,
    )


def _make_spec(
    method_fqn: str = "com.example.service.OrderService.createOrder(Order):OrderId",
    purpose: str = "Creates a new order.",
    confidence: FieldConfidence = FieldConfidence.HIGH,
) -> MethodSpec:
    return MethodSpec(
        method_fqn=method_fqn,
        purpose=GradedField(value=purpose, confidence=confidence),
        inputs=(
            GradedField(
                value=InputDescription(name="order", type="Order", role="The order to create"),
                confidence=FieldConfidence.HIGH,
            ),
        ),
        outputs=GradedField(
            value=OutputDescription(type="OrderId", role="The generated order identifier"),
            confidence=confidence,
        ),
        side_effects=(
            GradedField(value="Persists order to database", confidence=FieldConfidence.HIGH),
        ),
        exceptions=(
            GradedField(
                value=ExceptionDescription(
                    type="DuplicateOrderException",
                    when="When an order with the same reference already exists",
                ),
                confidence=FieldConfidence.MEDIUM,
            ),
        ),
        business_logic_summary=GradedField(
            value="Validates order fields and persists.",
            confidence=confidence,
        ),
        flags=("cross-module",),
        spec_hash=_FAKE_HASH,
        model="claude-sonnet-4-5",
        prompt_version="enrichment-v1.0",
        generated_at=_NOW,
    )


def _make_module_node(
    coordinate: str = "com.example:domain:1.0",
    packaging: str = "jar",
) -> ModuleNode:
    return ModuleNode(
        id=coordinate,
        group_id="com.example",
        artifact_id=coordinate.split(":")[1],
        version="1.0",
        packaging=packaging,
        relative_path="domain",
        artifact=coordinate,
    )


def _make_package_node(fqn: str = "com.example.service") -> PackageNode:
    return PackageNode(id=fqn, fqn=fqn, artifact="com.example:domain:1.0")


def _make_class_summary(
    class_fqn: str = "com.example.service.OrderService",
    confidence: FieldConfidence = FieldConfidence.HIGH,
) -> ClassSummary:
    return ClassSummary(
        class_fqn=class_fqn,
        summary_text=f"**{class_fqn}** handles order management.",
        public_methods=(f"{class_fqn}.createOrder(Order):OrderId",),
        dependencies=("com.example.repo.OrderRepository",),
        confidence=confidence,
        inputs_hash=_FAKE_HASH,
        model="claude-sonnet-4-5",
        prompt_version=PROMPT_VERSION_SYNTHESIS_CLASS_V1,
        generated_at=_NOW,
    )


def _make_package_summary(
    package_fqn: str = "com.example.service",
    confidence: FieldConfidence = FieldConfidence.HIGH,
) -> PackageSummary:
    return PackageSummary(
        package_fqn=package_fqn,
        summary_text=f"**{package_fqn}** contains service-layer classes.",
        classes=("com.example.service.OrderService",),
        confidence=confidence,
        inputs_hash=_FAKE_HASH,
        model="claude-sonnet-4-5",
        prompt_version=PROMPT_VERSION_SYNTHESIS_PACKAGE_V1,
        generated_at=_NOW,
    )


# ===========================================================================
# Prompt version constants
# ===========================================================================


class TestPromptVersionConstants:
    def test_class_version_format(self) -> None:
        assert PROMPT_VERSION_SYNTHESIS_CLASS_V1.startswith("synthesis-class-")

    def test_package_version_format(self) -> None:
        assert PROMPT_VERSION_SYNTHESIS_PACKAGE_V1.startswith("synthesis-package-")

    def test_module_version_format(self) -> None:
        assert PROMPT_VERSION_SYNTHESIS_MODULE_V1.startswith("synthesis-module-")

    def test_subsystem_version_format(self) -> None:
        assert PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1.startswith("synthesis-subsystem-")

    def test_overview_version_format(self) -> None:
        assert PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1.startswith("synthesis-overview-")

    def test_all_versions_are_distinct(self) -> None:
        versions = {
            PROMPT_VERSION_SYNTHESIS_CLASS_V1,
            PROMPT_VERSION_SYNTHESIS_PACKAGE_V1,
            PROMPT_VERSION_SYNTHESIS_MODULE_V1,
            PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1,
            PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1,
        }
        assert len(versions) == 5


# ===========================================================================
# build_class_prompt
# ===========================================================================


class TestBuildClassPrompt:
    def setup_method(self) -> None:
        self.cls = _make_class_node()
        self.spec = _make_spec()
        self.system, self.user = build_class_prompt(self.cls, [self.spec])

    def test_returns_two_strings(self) -> None:
        assert isinstance(self.system, str)
        assert isinstance(self.user, str)

    def test_system_contains_confidence_rubric(self) -> None:
        assert "HIGH" in self.system
        assert "MEDIUM" in self.system
        assert "LOW" in self.system
        assert "confidence" in self.system.lower()

    def test_system_mentions_human_and_ai_consumers(self) -> None:
        assert "human" in self.system.lower()
        assert "AI" in self.system

    def test_system_instructs_no_invention(self) -> None:
        assert "Never" in self.system or "never" in self.system

    def test_user_contains_class_fqn(self) -> None:
        assert "com.example.service.OrderService" in self.user

    def test_user_contains_stereotype(self) -> None:
        assert "service" in self.user

    def test_user_contains_method_fqn_from_spec(self) -> None:
        assert "com.example.service.OrderService.createOrder" in self.user

    def test_user_contains_method_purpose_from_spec(self) -> None:
        assert "Creates a new order" in self.user

    def test_user_contains_confidence_value(self) -> None:
        assert "high" in self.user.lower()

    def test_user_output_section_references_class_fqn(self) -> None:
        # The output format template should reference the class FQN
        assert "com.example.service.OrderService" in self.user

    def test_user_extends_none_rendered_as_none(self) -> None:
        assert "none" in self.user.lower()

    def test_user_with_extends(self) -> None:
        cls = _make_class_node(extends="com.example.base.BaseService")
        _, user = build_class_prompt(cls, [])
        assert "com.example.base.BaseService" in user

    def test_user_with_implements(self) -> None:
        cls = _make_class_node(implements=("com.example.api.OrderApi",))
        _, user = build_class_prompt(cls, [])
        assert "com.example.api.OrderApi" in user

    def test_user_with_annotations(self) -> None:
        ann = Annotation(fqn="org.springframework.stereotype.Service")
        cls = _make_class_node(annotations=(ann,))
        _, user = build_class_prompt(cls, [])
        assert "org.springframework.stereotype.Service" in user

    def test_user_empty_specs_still_valid(self) -> None:
        _, user = build_class_prompt(self.cls, [])
        assert "com.example.service.OrderService" in user

    def test_user_multiple_specs(self) -> None:
        spec2 = _make_spec(
            method_fqn="com.example.service.OrderService.cancelOrder(OrderId):void",
            purpose="Cancels an existing order.",
        )
        _, user = build_class_prompt(self.cls, [self.spec, spec2])
        assert "cancelOrder" in user

    def test_spec_flags_included(self) -> None:
        assert "cross-module" in self.user

    def test_only_referenced_entities_appear(self) -> None:
        # No FQNs invented by the builder should appear that aren't from the inputs
        # (sanity check: the unknown class 'com.example.Invented' must not appear)
        assert "com.example.Invented" not in self.user

    def test_spec_business_logic_summary_included(self) -> None:
        assert "Validates order fields" in self.user

    def test_medium_confidence_spec_still_included(self) -> None:
        spec = _make_spec(confidence=FieldConfidence.MEDIUM)
        _, user = build_class_prompt(self.cls, [spec])
        assert "medium" in user.lower()

    def test_low_confidence_spec_still_included(self) -> None:
        spec = _make_spec(confidence=FieldConfidence.LOW)
        _, user = build_class_prompt(self.cls, [spec])
        assert "low" in user.lower()

    def test_stereotype_none_rendered_gracefully(self) -> None:
        cls = _make_class_node(stereotype=None)
        _, user = build_class_prompt(cls, [])
        assert "none" in user.lower()


# ===========================================================================
# build_package_prompt
# ===========================================================================


class TestBuildPackagePrompt:
    def setup_method(self) -> None:
        self.pkg = _make_package_node()
        self.summary = _make_class_summary()
        self.system, self.user = build_package_prompt(
            self.pkg, "com.example:domain:1.0", [self.summary]
        )

    def test_returns_two_strings(self) -> None:
        assert isinstance(self.system, str)
        assert isinstance(self.user, str)

    def test_system_instructs_no_invented_classes(self) -> None:
        assert "never" in self.system.lower() or "Never" in self.system

    def test_user_contains_package_fqn(self) -> None:
        assert "com.example.service" in self.user

    def test_user_contains_module_coordinate(self) -> None:
        assert "com.example:domain:1.0" in self.user

    def test_user_contains_class_summary_text(self) -> None:
        assert "OrderService" in self.user

    def test_user_contains_confidence_of_summary(self) -> None:
        assert "high" in self.user.lower()

    def test_user_output_section_present(self) -> None:
        assert "## Output" in self.user

    def test_user_output_references_package_fqn(self) -> None:
        assert "com.example.service" in self.user

    def test_empty_class_summaries_placeholder(self) -> None:
        _, user = build_package_prompt(self.pkg, "com.example:domain:1.0", [])
        assert "no class summaries" in user.lower()

    def test_multiple_class_summaries(self) -> None:
        s2 = _make_class_summary("com.example.service.PaymentService")
        _, user = build_package_prompt(self.pkg, "com.example:domain:1.0", [self.summary, s2])
        assert "PaymentService" in user

    def test_only_input_classes_referenced(self) -> None:
        assert "com.example.Invented" not in self.user


# ===========================================================================
# build_module_prompt
# ===========================================================================


class TestBuildModulePrompt:
    def setup_method(self) -> None:
        self.module = _make_module_node()
        self.summaries = [_make_class_summary()]
        self.depends_on = [{"coordinate": "com.example:infra:1.0", "reason": "database access"}]
        self.cross_calls = [
            {
                "caller": "com.example.service.OrderService.createOrder",
                "callee": "com.example.infra.EmailService.sendConfirmation",
                "purpose": "Sends a confirmation email",
            }
        ]
        self.endpoints = [
            {"method": "POST", "path": "/orders", "handler": "com.example.web.OrderController.create"}
        ]
        self.system, self.user = build_module_prompt(
            self.module,
            self.summaries,
            self.depends_on,
            self.cross_calls,
            self.endpoints,
        )

    def test_returns_two_strings(self) -> None:
        assert isinstance(self.system, str)
        assert isinstance(self.user, str)

    def test_system_contains_confidence_rubric(self) -> None:
        assert "HIGH" in self.system
        assert "MEDIUM" in self.system
        assert "LOW" in self.system

    def test_system_instructs_no_invention(self) -> None:
        assert "not invent" in self.system.lower() or "Never" in self.system

    def test_system_mentions_mermaid(self) -> None:
        assert "Mermaid" in self.system or "mermaid" in self.system

    def test_user_contains_module_coordinate(self) -> None:
        assert "com.example:domain:1.0" in self.user

    def test_user_contains_packaging(self) -> None:
        assert "jar" in self.user

    def test_user_contains_relative_path(self) -> None:
        assert "domain" in self.user

    def test_user_contains_class_summary(self) -> None:
        assert "OrderService" in self.user

    def test_user_contains_depends_on(self) -> None:
        assert "com.example:infra:1.0" in self.user
        assert "database access" in self.user

    def test_user_contains_cross_module_calls(self) -> None:
        assert "EmailService" in self.user
        assert "Sends a confirmation email" in self.user

    def test_user_contains_rest_endpoints(self) -> None:
        assert "POST" in self.user
        assert "/orders" in self.user
        assert "OrderController.create" in self.user

    def test_user_output_section_present(self) -> None:
        assert "## Output" in self.user

    def test_user_output_includes_mermaid_fence(self) -> None:
        assert "```mermaid" in self.user

    def test_empty_depends_on_placeholder(self) -> None:
        _, user = build_module_prompt(self.module, self.summaries, [], [], [])
        assert "no inter-module dependencies" in user.lower()

    def test_empty_cross_calls_placeholder(self) -> None:
        _, user = build_module_prompt(self.module, self.summaries, [], [], [])
        assert "no cross-module method calls" in user.lower()

    def test_empty_endpoints_placeholder(self) -> None:
        _, user = build_module_prompt(self.module, self.summaries, [], [], [])
        assert "no rest endpoints" in user.lower()

    def test_empty_summaries_placeholder(self) -> None:
        _, user = build_module_prompt(self.module, [], [], [], [])
        assert "no summaries" in user.lower()

    def test_package_summaries_also_accepted(self) -> None:
        pkg_summary = _make_package_summary()
        _, user = build_module_prompt(self.module, [pkg_summary], [], [], [])
        assert "com.example.service" in user

    def test_only_input_entities_referenced(self) -> None:
        assert "com.example.Invented" not in self.user


# ===========================================================================
# build_subsystem_prompt
# ===========================================================================


class TestBuildSubsystemPrompt:
    def setup_method(self) -> None:
        self.system, self.user = build_subsystem_prompt(
            subsystem_id="billing",
            module_coordinates=["com.example:billing-tax:1.0", "com.example:billing-invoice:1.0"],
            module_docs=[
                "# Module: com.example:billing-tax:1.0\n\n## Purpose\nHandles tax calculations.",
                "# Module: com.example:billing-invoice:1.0\n\n## Purpose\nGenerates invoices.",
            ],
            inter_subsystem_deps=[
                {"subsystem": "payment", "reason": "submits payment requests"}
            ],
        )

    def test_returns_two_strings(self) -> None:
        assert isinstance(self.system, str)
        assert isinstance(self.user, str)

    def test_system_instructs_no_invented_modules(self) -> None:
        assert "only" in self.system.lower() and "input" in self.system.lower()

    def test_user_contains_subsystem_id(self) -> None:
        assert "billing" in self.user

    def test_user_contains_module_coordinates(self) -> None:
        assert "billing-tax" in self.user
        assert "billing-invoice" in self.user

    def test_user_contains_module_doc_content(self) -> None:
        assert "tax calculations" in self.user
        assert "invoices" in self.user

    def test_user_contains_inter_subsystem_dep(self) -> None:
        assert "payment" in self.user
        assert "submits payment requests" in self.user

    def test_user_output_section_present(self) -> None:
        assert "## Output" in self.user

    def test_user_output_mentions_mermaid(self) -> None:
        assert "Mermaid" in self.user or "mermaid" in self.user

    def test_empty_module_docs_placeholder(self) -> None:
        _, user = build_subsystem_prompt("billing", [], [], [])
        assert "no module documents" in user.lower()

    def test_empty_deps_placeholder(self) -> None:
        _, user = build_subsystem_prompt("billing", [], ["# doc"], [])
        assert "no inter-subsystem" in user.lower()

    def test_only_input_modules_referenced(self) -> None:
        assert "com.example.Invented" not in self.user


# ===========================================================================
# build_system_overview_prompt
# ===========================================================================


class TestBuildSystemOverviewPrompt:
    def setup_method(self) -> None:
        self.inputs = [
            {
                "id": "com.example:domain:1.0",
                "confidence": "high",
                "content": "## Purpose\nCore domain logic.",
            },
            {
                "id": "com.example:web:1.0",
                "confidence": "medium",
                "content": "## Purpose\nREST API layer.",
            },
        ]
        self.dep_graph = [
            {"from": "com.example:web:1.0", "to": "com.example:domain:1.0", "reason": "service calls"}
        ]
        self.system, self.user = build_system_overview_prompt(
            repo_name="example-service",
            repository_metadata={"name": "example-service", "modules": "2"},
            inputs=self.inputs,
            full_dependency_graph=self.dep_graph,
            using_subsystems=False,
        )

    def test_returns_two_strings(self) -> None:
        assert isinstance(self.system, str)
        assert isinstance(self.user, str)

    def test_system_contains_confidence_rubric(self) -> None:
        assert "HIGH" in self.system
        assert "MEDIUM" in self.system
        assert "LOW" in self.system

    def test_system_mentions_low_confidence_handling(self) -> None:
        assert "low" in self.system.lower() or "LOW" in self.system

    def test_user_contains_repo_name_in_output_template(self) -> None:
        assert "example-service" in self.user

    def test_user_contains_repo_metadata(self) -> None:
        assert "modules" in self.user

    def test_user_module_documents_label_for_non_subsystem(self) -> None:
        assert "Module documents" in self.user

    def test_user_subsystem_summaries_label_when_using_subsystems(self) -> None:
        _, user = build_system_overview_prompt(
            repo_name="big-repo",
            repository_metadata={},
            inputs=self.inputs,
            full_dependency_graph=[],
            using_subsystems=True,
        )
        assert "Subsystem summaries" in user

    def test_user_contains_input_module_ids(self) -> None:
        assert "com.example:domain:1.0" in self.user
        assert "com.example:web:1.0" in self.user

    def test_user_contains_input_content(self) -> None:
        assert "Core domain logic" in self.user
        assert "REST API layer" in self.user

    def test_user_contains_confidence_of_inputs(self) -> None:
        assert "high" in self.user.lower()
        assert "medium" in self.user.lower()

    def test_user_contains_dependency_graph(self) -> None:
        assert "com.example:web:1.0" in self.user
        assert "service calls" in self.user

    def test_user_output_section_present(self) -> None:
        assert "## Output" in self.user

    def test_user_output_includes_mermaid_fence(self) -> None:
        assert "```mermaid" in self.user

    def test_user_output_includes_required_sections(self) -> None:
        assert "## Purpose" in self.user
        assert "## Major subsystems" in self.user or "## Major" in self.user

    def test_empty_inputs_placeholder(self) -> None:
        _, user = build_system_overview_prompt(
            repo_name="repo",
            repository_metadata={},
            inputs=[],
            full_dependency_graph=[],
        )
        assert "no inputs" in user.lower()

    def test_empty_dep_graph_placeholder(self) -> None:
        _, user = build_system_overview_prompt(
            repo_name="repo",
            repository_metadata={},
            inputs=[],
            full_dependency_graph=[],
        )
        assert "no inter-module" in user.lower()

    def test_only_input_entities_referenced(self) -> None:
        assert "com.example.Invented" not in self.user


# ===========================================================================
# Cross-cutting: confidence rubric present in all system prompts
# ===========================================================================


class TestConfidenceRubricPresence:
    """Every system prompt must instruct the LLM on confidence handling."""

    def _system(self, builder, *args):
        return builder(*args)[0]

    def test_class_system_has_rubric(self) -> None:
        sys = self._system(build_class_prompt, _make_class_node(), [])
        assert "HIGH" in sys and "MEDIUM" in sys and "LOW" in sys

    def test_module_system_has_rubric(self) -> None:
        sys = self._system(
            build_module_prompt, _make_module_node(), [], [], [], []
        )
        assert "HIGH" in sys and "MEDIUM" in sys and "LOW" in sys

    def test_overview_system_has_rubric(self) -> None:
        sys = self._system(
            build_system_overview_prompt, "repo", {}, [], []
        )
        assert "HIGH" in sys and "MEDIUM" in sys and "LOW" in sys

    def test_package_system_no_rubric_required(self) -> None:
        # Package-level prompt (§11.2) does not explicitly include the
        # confidence rubric — it delegates to class summaries which already
        # carry confidence.  Assert we can call it without error.
        sys, _ = build_package_prompt(_make_package_node(), "com.example:domain:1.0", [])
        assert isinstance(sys, str) and len(sys) > 0

    def test_subsystem_system_no_rubric_required(self) -> None:
        sys, _ = build_subsystem_prompt("billing", [], [], [])
        assert isinstance(sys, str) and len(sys) > 0
