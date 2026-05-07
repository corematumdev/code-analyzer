"""Graph models for code-analyzer.

All models are Pydantic v2 BaseModels with ``model_config = ConfigDict(frozen=True)``,
making every instance immutable after construction.

Architecture (Constitution Hard Gate I — Layered Storage):
  Layer 1 — Structural graph (this module): ModuleNode, PackageNode, ClassNode,
             MethodNode, FieldNode, Edge.  Carries only structural data plus
             content-store reference hashes (source_hash, spec_hash).
  Layer 2 — SourceStore : raw Java source files, content-addressed by SHA-256.
  Layer 3 — SpecStore   : MethodSpec objects, keyed by method-source SHA-256.
  Layer 4 — SummaryStore: ClassSummary / PackageSummary / SubsystemSummary,
             recursively content-addressed.

Validation invariants enforced here (data-model.md §8):
  MethodNode  — generated ⇒ not trivial; generated/trivial ⇒ spec_hash=None and
                audit_status=None; audit_status ∈ {None,"passed","failed"};
                visibility ∈ {"public","protected","private","package"}.
  ClassNode   — is_interface ⇒ is_abstract=True and extends=None;
                source_file must start with "src/main/java".
  MethodSpec  — spec_hash is a 64-char lowercase hex string;
                audit_status="failed" ⇒ audit_rationale is not None.
  *Summary    — inputs_hash is a 64-char lowercase hex string.
"""
from __future__ import annotations

import re
from datetime import datetime  # noqa: TC003 — needed at runtime by Pydantic validators
from enum import StrEnum
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_VALID_VISIBILITY: frozenset[str] = frozenset(
    {"public", "protected", "private", "package"}
)
_VALID_AUDIT_STATUS: frozenset[str | None] = frozenset({None, "passed", "failed"})


def _check_hex64(value: str, field_name: str) -> str:
    if not _HEX64_RE.match(value):
        raise ValueError(
            f"{field_name} must be a 64-char lowercase hex string; got {value!r}"
        )
    return value


# ---------------------------------------------------------------------------
# T017a  Part 1 — Confidence + value objects  (data-model.md §3.1–§3.6)
# ---------------------------------------------------------------------------

T = TypeVar("T")


class FieldConfidence(StrEnum):
    """Confidence level attached to every LLM-generated spec field (§3.1)."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class GradedField(BaseModel, Generic[T]):
    """Generic wrapper for any spec field carrying a graded confidence (§3.2).

    Constitution Principle III mandates every content field in MethodSpec is
    wrapped in GradedField; this is not optional.
    """

    model_config = ConfigDict(frozen=True)

    value: T
    confidence: FieldConfidence
    rationale: str | None = None


class Annotation(BaseModel):
    """A single Java annotation instance attached to a class, method, or field."""

    model_config = ConfigDict(frozen=True)

    fqn: str
    attributes: dict[str, str] = Field(default_factory=dict)


class Parameter(BaseModel):
    """A single method parameter including its annotations."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: str
    annotations: tuple[Annotation, ...] = ()


class RequestMapping(BaseModel):
    """HTTP method + path pattern parsed from Spring mapping annotations."""

    model_config = ConfigDict(frozen=True)

    method: str  # "GET" | "POST" | "PUT" | "DELETE" | "PATCH"
    path: str


class InputDescription(BaseModel):
    """Structured description of one method input parameter (§3.6)."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: str
    role: str  # one-line description of what this parameter does


class OutputDescription(BaseModel):
    """Structured description of a method return value (§3.6)."""

    model_config = ConfigDict(frozen=True)

    type: str
    role: str  # what the return value represents


class ExceptionDescription(BaseModel):
    """Structured description of one exception a method may raise (§3.6)."""

    model_config = ConfigDict(frozen=True)

    type: str  # exception class FQN
    when: str  # one-sentence trigger condition


# ---------------------------------------------------------------------------
# T017b  Part 2 — Graph node models, Edge, AnyNode union  (data-model.md §1–§2)
# ---------------------------------------------------------------------------


class ModuleNode(BaseModel):
    """A Maven module discovered in the project reactor (§1.1)."""

    model_config = ConfigDict(frozen=True)

    id: str  # groupId:artifactId:version — primary key
    group_id: str
    artifact_id: str
    version: str
    packaging: str  # "jar" | "pom" | "war"
    relative_path: str
    artifact: str  # denormalised copy of id, used for cross-entity joins
    java_version: str | None = None  # "17", "21", or None
    spring_boot_version: str | None = None


class PackageNode(BaseModel):
    """A Java package within a module (§1.2)."""

    model_config = ConfigDict(frozen=True)

    id: str  # fully-qualified package name — primary key
    fqn: str  # same as id, denormalised
    artifact: str  # owning module coordinate


class ClassNode(BaseModel):
    """A Java class or interface (§1.3).

    Invariants (§8.2):
      • is_interface=True  ⇒  is_abstract=True  and  extends=None
      • source_file must start with "src/main/java"
    """

    model_config = ConfigDict(frozen=True)

    id: str  # FQN — primary key
    fqn: str
    simple_name: str
    package: str  # FQN of containing PackageNode
    artifact: str
    stereotype: str | None = None  # "controller"|"service"|"repository"|"component"|
    #   "configuration"|"entity"|"value_object" or None
    annotations: tuple[Annotation, ...] = ()
    is_abstract: bool = False
    is_interface: bool = False
    extends: str | None = None  # FQN of superclass; None for Object or interfaces
    implements: tuple[str, ...] = ()  # FQNs of implemented interfaces
    source_file: str  # module-relative path to .java file
    source_hash: str  # SHA-256 of file content — reference into SourceStore

    @field_validator("source_file")
    @classmethod
    def _source_file_under_main(cls, v: str) -> str:
        if not v.startswith("src/main/java"):
            raise ValueError(
                f"source_file must be under src/main/java; got {v!r}"
            )
        return v

    @field_validator("source_hash")
    @classmethod
    def _source_hash_hex64(cls, v: str) -> str:
        return _check_hex64(v, "source_hash")

    @model_validator(mode="after")
    def _interface_constraints(self) -> ClassNode:
        if self.is_interface:
            if not self.is_abstract:
                raise ValueError(
                    "is_interface=True requires is_abstract=True (§8.2)"
                )
            if self.extends is not None:
                raise ValueError(
                    "is_interface=True requires extends=None (§8.2)"
                )
        return self


class MethodNode(BaseModel):
    """A Java method or constructor (§1.4).

    Invariants (§8.1):
      • is_generated=True  ⇒  is_trivial=False
      • is_generated=True or is_trivial=True  ⇒  spec_hash=None and audit_status=None
      • audit_status  ∈  {None, "passed", "failed"}
      • visibility    ∈  {"public", "protected", "private", "package"}
    """

    model_config = ConfigDict(frozen=True)

    id: str  # FQN-with-signature, e.g. "com.example.Foo.bar(int,String):void"
    fqn: str  # FQN without signature
    simple_name: str  # method name only
    class_fqn: str  # owning ClassNode FQN
    artifact: str  # owning module coordinate
    visibility: str
    is_static: bool = False
    is_abstract: bool = False
    parameters: tuple[Parameter, ...] = ()
    return_type: str
    annotations: tuple[Annotation, ...] = ()
    request_mapping: RequestMapping | None = None
    source_start_line: int  # 1-indexed; re-extracted each scan — never cached
    source_end_line: int  # 1-indexed
    is_synthetic: bool = False  # jQAssistant m.synthetic; used by generated_detector signal 4
    is_generated: bool = False
    generated_by: str | None = None  # "lombok"|"mapstruct"|"jpa_metamodel"|
    #   "annotated_generated"|"unknown_synthetic" or None
    is_trivial: bool = False
    trivial_reason: str | None = None  # "a" through "e" or None (see §1.4)
    spec_hash: str | None = None  # SHA-256 of method source bytes; None until enriched
    audit_status: str | None = None  # "passed"|"failed"|None

    @field_validator("visibility")
    @classmethod
    def _visibility_valid(cls, v: str) -> str:
        if v not in _VALID_VISIBILITY:
            raise ValueError(
                f"visibility must be one of {sorted(_VALID_VISIBILITY)}; got {v!r}"
            )
        return v

    @field_validator("audit_status")
    @classmethod
    def _audit_status_valid(cls, v: str | None) -> str | None:
        if v not in _VALID_AUDIT_STATUS:
            raise ValueError(
                f"audit_status must be None, 'passed', or 'failed'; got {v!r}"
            )
        return v

    @model_validator(mode="after")
    def _generated_not_trivial(self) -> MethodNode:
        if self.is_generated and self.is_trivial:
            raise ValueError(
                "is_generated=True implies is_trivial=False (§8.1): "
                "a generated method cannot also be marked trivial"
            )
        return self

    @model_validator(mode="after")
    def _generated_or_trivial_no_spec(self) -> MethodNode:
        if self.is_generated or self.is_trivial:
            if self.spec_hash is not None:
                raise ValueError(
                    "Generated/trivial methods must have spec_hash=None "
                    "(they are skipped by the enricher, §8.1)"
                )
            if self.audit_status is not None:
                raise ValueError(
                    "Generated/trivial methods must have audit_status=None "
                    "(they are never audited, §8.1)"
                )
        return self


class FieldNode(BaseModel):
    """A Java class field (§1.5)."""

    model_config = ConfigDict(frozen=True)

    id: str  # FQN of the field
    fqn: str
    simple_name: str
    class_fqn: str
    artifact: str
    type: str  # field type name
    annotations: tuple[Annotation, ...] = ()
    visibility: str
    is_static: bool = False
    is_final: bool = False

    @field_validator("visibility")
    @classmethod
    def _visibility_valid(cls, v: str) -> str:
        if v not in _VALID_VISIBILITY:
            raise ValueError(
                f"visibility must be one of {sorted(_VALID_VISIBILITY)}; got {v!r}"
            )
        return v


class Edge(BaseModel):
    """A typed directed edge between two graph nodes (§2).

    Permissible kinds: CONTAINS, DEPENDS_ON, EXTENDS, IMPLEMENTS,
                       INVOKES, ACCESSES, INJECTS.
    """

    model_config = ConfigDict(frozen=True)

    source: str  # source node id
    target: str  # target node id
    kind: str  # edge kind string (see data-model.md §2)
    attributes: dict[str, str] = Field(default_factory=dict)


# Union of all structural node types — used by GraphStore protocol
AnyNode = ModuleNode | PackageNode | ClassNode | MethodNode | FieldNode


# ---------------------------------------------------------------------------
# T017c  Part 3 — MethodSpec, summary models, §8 validators
#         (data-model.md §3.3, §5)
# ---------------------------------------------------------------------------


class MethodSpec(BaseModel):
    """The structured per-method specification produced by the enricher (§3.3).

    Stored in SpecStore, keyed by spec_hash (SHA-256 of method source bytes).

    Invariants (§8.3):
      • spec_hash is a 64-char lowercase hex string.
      • audit_status ∈ {None, "passed", "failed"}.
      • audit_status="failed"  ⇒  audit_rationale is not None.
    """

    model_config = ConfigDict(frozen=True)

    method_fqn: str
    purpose: GradedField[str]  # one or two sentences
    inputs: tuple[GradedField[InputDescription], ...] = ()
    outputs: GradedField[OutputDescription]
    side_effects: tuple[GradedField[str], ...] = ()
    exceptions: tuple[GradedField[ExceptionDescription], ...] = ()
    business_logic_summary: GradedField[str]  # one paragraph
    flags: tuple[str, ...] = ()  # "cross-module", "trivial", "generated", …

    # Reproducibility metadata — Constitution Principle V
    spec_hash: str  # SHA-256 of method source bytes
    model: str  # Anthropic model identifier, e.g. "claude-sonnet-4-5"
    prompt_version: str  # versioned prompt template id
    generated_at: datetime
    audit_status: str | None = None
    audit_rationale: str | None = None  # required when audit_status="failed"

    @field_validator("spec_hash")
    @classmethod
    def _spec_hash_hex64(cls, v: str) -> str:
        return _check_hex64(v, "spec_hash")

    @field_validator("audit_status")
    @classmethod
    def _audit_status_valid(cls, v: str | None) -> str | None:
        if v not in _VALID_AUDIT_STATUS:
            raise ValueError(
                f"audit_status must be None, 'passed', or 'failed'; got {v!r}"
            )
        return v

    @model_validator(mode="after")
    def _failed_audit_needs_rationale(self) -> MethodSpec:
        if self.audit_status == "failed" and self.audit_rationale is None:
            raise ValueError(
                "audit_status='failed' requires audit_rationale to be set (§8.3)"
            )
        return self


class ClassSummary(BaseModel):
    """Narrative summary of a class produced by the synthesizer (§5.1).

    Invariants (§8.4): inputs_hash is a 64-char lowercase hex string.
    """

    model_config = ConfigDict(frozen=True)

    class_fqn: str
    summary_text: str  # Markdown body
    public_methods: tuple[str, ...] = ()  # FQNs of public methods
    dependencies: tuple[str, ...] = ()  # FQNs of classes this class depends on
    confidence: FieldConfidence  # rolled up from constituent MethodSpec confidences
    inputs_hash: str  # SHA-256 of inputs; see data-model.md §6.3
    model: str
    prompt_version: str
    generated_at: datetime

    @field_validator("inputs_hash")
    @classmethod
    def _inputs_hash_hex64(cls, v: str) -> str:
        return _check_hex64(v, "inputs_hash")


class PackageSummary(BaseModel):
    """Narrative summary of a package produced by the synthesizer (§5.2).

    Invariants (§8.4): inputs_hash is a 64-char lowercase hex string.
    """

    model_config = ConfigDict(frozen=True)

    package_fqn: str
    summary_text: str
    classes: tuple[str, ...] = ()  # FQNs of classes in this package
    confidence: FieldConfidence
    inputs_hash: str
    model: str
    prompt_version: str
    generated_at: datetime

    @field_validator("inputs_hash")
    @classmethod
    def _inputs_hash_hex64(cls, v: str) -> str:
        return _check_hex64(v, "inputs_hash")


class SubsystemSummary(BaseModel):
    """Narrative summary of a subsystem (cluster of related modules) (§5.3).

    Invariants (§8.4): inputs_hash is a 64-char lowercase hex string.
    """

    model_config = ConfigDict(frozen=True)

    subsystem_id: str  # synthesised identifier from naming-prefix clustering
    summary_text: str
    modules: tuple[str, ...] = ()  # module coordinates in this subsystem
    confidence: FieldConfidence
    inputs_hash: str
    model: str
    prompt_version: str
    generated_at: datetime

    @field_validator("inputs_hash")
    @classmethod
    def _inputs_hash_hex64(cls, v: str) -> str:
        return _check_hex64(v, "inputs_hash")
