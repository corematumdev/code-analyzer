"""Synthesis prompt builder — T085.

Produces ``(system_prompt, user_prompt)`` pairs for each level of the
hierarchical synthesis cascade:

    class → (optional) package → module → (optional) subsystem → system overview

Each level has a versioned prompt-template identifier so future template
changes are tracked and the ``--force`` flag can trigger regeneration.

All prompts are confidence-aware per data-model.md §7: HIGH-confidence claims
are stated as fact, MEDIUM claims use hedging language, LOW claims are either
omitted or noted as uncertain.

Build prompt references: §11.1 (class), §11.2 (package), §11.3 (module),
§11.4 (subsystem), §11.5 (system overview).
"""

from __future__ import annotations

import json
from typing import Any

from code_analyzer.graph.models import (
    Annotation,
    ClassNode,
    ClassSummary,
    MethodSpec,
    ModuleNode,
    PackageNode,
    PackageSummary,
)

# ---------------------------------------------------------------------------
# Prompt version constants
# ---------------------------------------------------------------------------

PROMPT_VERSION_SYNTHESIS_CLASS_V1 = "synthesis-class-v1.0"
PROMPT_VERSION_SYNTHESIS_PACKAGE_V1 = "synthesis-package-v1.0"
PROMPT_VERSION_SYNTHESIS_MODULE_V1 = "synthesis-module-v1.0"
PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1 = "synthesis-subsystem-v1.0"
PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1 = "synthesis-overview-v1.0"

# ---------------------------------------------------------------------------
# Confidence rubric — shared wording injected into every system prompt
# ---------------------------------------------------------------------------

_CONFIDENCE_RUBRIC = """\
**Confidence handling.** Each input you receive carries graded confidence \
(HIGH, MEDIUM, LOW):
- For HIGH-confidence claims, state them as fact.
- For MEDIUM-confidence claims, state them with hedging language \
("appears to", "based on the source").
- For LOW-confidence claims, omit them or note the uncertainty \
("the source is unclear about …").\
"""

# ---------------------------------------------------------------------------
# System prompts (static per version)
# ---------------------------------------------------------------------------

_SYSTEM_CLASS_V1 = f"""\
You are producing a summary of a Java class for both human engineers and \
AI systems. The summary will be used as input to higher-level (per-module, \
per-package, per-system) synthesis.

For human consumers: write clear narrative prose describing what this class \
does, its role in the architecture, and how its methods work together.

For AI consumers: include explicit structural elements:
- The class's FQN as the heading.
- Spring stereotype (controller, service, repository, etc.) explicitly named.
- A list of public methods with FQNs and one-line purposes (drawn from \
method specs).
- A list of dependencies (other classes this class uses or extends).

Reference only methods, classes, and modules present in the input. Never \
invent components.

{_CONFIDENCE_RUBRIC}"""

_SYSTEM_PACKAGE_V1 = """\
You are summarizing a Java package within a Maven module. You will receive \
summaries of all classes in this package. Produce a package-level summary \
that describes what this package's collective purpose is, what its key \
classes are, and how they relate.

Reference only classes present in the input. Never invent classes."""

_SYSTEM_MODULE_V1 = f"""\
You are producing structured Markdown documentation for a Java Spring Boot \
Maven module. The document serves two consumers: human engineers and AI \
systems. Your output must serve both.

For human consumers: write clear narrative prose that builds a mental model \
of what the module does and how its parts fit together.

For AI consumers: include explicit structural elements:
- Reference every class and method by its fully-qualified name on first \
mention.
- Enumerate public API surfaces explicitly: list every REST endpoint with \
its HTTP method, path, and handler method FQN; list every public service \
method with its FQN and one-line purpose.
- List inter-module relationships explicitly with module coordinates.
- Include Mermaid diagrams where they aid understanding (class relationships, \
request flows, dependency graphs).

Reference only classes, methods, and modules present in the provided \
context. Do not invent components. Hallucinated references are the failure \
mode that degrades both consumers.

{_CONFIDENCE_RUBRIC}"""

_SYSTEM_SUBSYSTEM_V1 = """\
You are summarizing a subsystem within a larger Spring Boot codebase. A \
subsystem is a cluster of related Maven modules. You will receive summaries \
(or full documents) of the modules in this subsystem.

Reference only modules and components present in the input."""

_SYSTEM_OVERVIEW_V1 = f"""\
You are producing a top-level overview of an entire Spring Boot codebase. \
You will receive either module documents (for small repos) or subsystem \
summaries (for larger repos). Produce an executive-level overview that a \
new engineer or AI agent could read to understand the codebase's overall \
shape.

**Confidence handling at the system level.** Each input you receive \
(module document or subsystem summary) carries a rolled-up confidence. \
For modules or subsystems whose documentation is largely LOW-confidence, \
treat them more cautiously — describe their structural role (stereotype, \
dependencies) but caveat any business-logic claims. Modules or subsystems \
with HIGH-confidence documentation can be described more authoritatively. \
Do not omit low-confidence modules from the overview; the user needs to \
know they exist. Do summarize them with the appropriate hedging.

{_CONFIDENCE_RUBRIC}"""


# ---------------------------------------------------------------------------
# Public API — build_* functions
# ---------------------------------------------------------------------------


def build_class_prompt(
    class_node: ClassNode,
    specs: list[MethodSpec],
) -> tuple[str, str]:
    """Build the (system, user) prompt pair for a single class summary.

    *specs* is the list of ``MethodSpec`` objects for the enriched methods of
    *class_node*.  Methods that were not enriched (generated / trivial /
    source-missing) are omitted from this list by the caller.

    Build prompt §11.1.
    """
    system = _SYSTEM_CLASS_V1

    annotations_str = _format_annotations(class_node.annotations)
    extends_str = class_node.extends or "none"
    implements_str = (
        ", ".join(class_node.implements) if class_node.implements else "none"
    )
    stereotype_str = class_node.stereotype or "none"

    specs_json = json.dumps(
        [_spec_to_dict(s) for s in specs],
        indent=2,
        ensure_ascii=False,
    )

    user = f"""\
## Class
FQN: {class_node.fqn}
Stereotype: {stereotype_str}
Annotations: {annotations_str}
Extends: {extends_str}
Implements: {implements_str}

## Methods (with their enriched specs and confidence scores)
{specs_json}

## Output
Produce a Markdown summary of the class in the format:

### {class_node.fqn}

**Stereotype:** {stereotype_str}

(one or two paragraphs of narrative description, with appropriate hedging \
on lower-confidence claims)

**Public methods:**
- `{{methodFqn1}}` — {{one-line purpose}}
- `{{methodFqn2}}` — {{one-line purpose}}

**Dependencies:** {{list of FQNs of other classes this depends on}}

(If applicable: a brief note on cross-module relationships)\
"""
    return system, user


def build_package_prompt(
    package_node: PackageNode,
    module_coordinate: str,
    class_summaries: list[ClassSummary],
) -> tuple[str, str]:
    """Build the (system, user) prompt pair for a single package summary.

    *class_summaries* are the already-computed ``ClassSummary`` objects for
    all classes in *package_node*.

    Build prompt §11.2.
    """
    system = _SYSTEM_PACKAGE_V1

    summaries_text = _format_class_summaries(class_summaries)

    user = f"""\
## Package
FQN: {package_node.fqn}
Containing module: {module_coordinate}

## Classes in this package (with their summaries)
{summaries_text}

## Output
Produce a Markdown summary in the format:

### Package: {package_node.fqn}

(one or two paragraphs describing the package's purpose)

**Key classes:**
- `{{class_fqn1}}` — {{brief role description}}
- `{{class_fqn2}}` — {{brief role description}}

**Relationships within this package:**
(brief description of how the classes work together)\
"""
    return system, user


def build_module_prompt(
    module_node: ModuleNode,
    summaries: list[ClassSummary] | list[PackageSummary],
    depends_on: list[dict[str, str]],
    cross_module_calls: list[dict[str, str]],
    rest_endpoints: list[dict[str, str]],
) -> tuple[str, str]:
    """Build the (system, user) prompt pair for a module architecture document.

    *summaries* is either a list of ``ClassSummary`` (collapsed mode, for
    modules below the package threshold) or ``PackageSummary`` (package-level
    mode, for modules above the threshold).

    *depends_on* — list of ``{"coordinate": ..., "reason": ...}`` dicts.
    *cross_module_calls* — list of ``{"caller": ..., "callee": ..., "purpose": ...}`` dicts.
    *rest_endpoints* — list of ``{"method": ..., "path": ..., "handler": ...}`` dicts.

    Build prompt §11.3.
    """
    system = _SYSTEM_MODULE_V1

    summaries_text = _format_summaries_for_module(summaries)
    depends_on_text = _format_depends_on(depends_on)
    cross_calls_text = _format_cross_module_calls(cross_module_calls)
    endpoints_text = _format_rest_endpoints(rest_endpoints)

    user = f"""\
## Module
Coordinate: {module_node.id}
Packaging: {module_node.packaging}
Relative path: {module_node.relative_path}

## Class summaries (or package summaries, for large modules)
{summaries_text}

## Inter-module dependencies
{depends_on_text}

## Cross-module method calls
{cross_calls_text}

## REST endpoints (extracted from controllers in this module)
{endpoints_text}

## Output
Produce a Markdown document with these sections:

# Module: {module_node.id}

## Purpose
(One or two paragraphs of narrative prose)

## Components

### Controllers
(For each, with FQN heading, purpose, and handler list. Omit section if no controllers.)

### Services
(For each, with FQN, purpose, public methods. Omit if none.)

### Repositories
(For each, with FQN, purpose, persisted entities. Omit if none.)

### Other components
(Configurations, utility classes. Omit if none.)

## Architecture diagram

```mermaid
{{generate a class-relationship diagram showing how the components in this
module connect, using actual FQNs}}
```

## Dependencies on other modules
(List with explicit module coordinates and one-sentence reasons.)

## Cross-module interactions
(List of caller FQN → callee FQN with one-line purposes. Omit if none.)

## Public API
(For each REST endpoint: method, path, handler FQN, request/response shape.
For each significant public service method: FQN, purpose. Or "no public API"
if applicable.)\
"""
    return system, user


def build_subsystem_prompt(
    subsystem_id: str,
    module_coordinates: list[str],
    module_docs: list[str],
    inter_subsystem_deps: list[dict[str, str]],
) -> tuple[str, str]:
    """Build the (system, user) prompt pair for a subsystem summary.

    *module_docs* is a list of already-generated module architecture Markdown
    documents (one per module in the subsystem).

    *inter_subsystem_deps* — list of ``{"subsystem": ..., "reason": ...}`` dicts.

    Build prompt §11.4.
    """
    system = _SYSTEM_SUBSYSTEM_V1

    coords_str = ", ".join(module_coordinates) if module_coordinates else "none"
    docs_text = "\n\n---\n\n".join(module_docs) if module_docs else "(no module documents)"
    deps_text = _format_inter_subsystem_deps(inter_subsystem_deps)

    user = f"""\
## Subsystem
Identifier: {subsystem_id}
Modules in this subsystem: {coords_str}

## Module documents (or summaries)
{docs_text}

## Inter-subsystem dependencies
{deps_text}

## Output
Produce a Markdown summary describing what this subsystem does, what its \
key modules are, and how they collaborate. Include a Mermaid dependency \
diagram showing the modules within this subsystem.\
"""
    return system, user


def build_system_overview_prompt(
    repo_name: str,
    repository_metadata: dict[str, str],
    inputs: list[dict[str, str]],
    full_dependency_graph: list[dict[str, str]],
    using_subsystems: bool = False,
) -> tuple[str, str]:
    """Build the (system, user) prompt pair for the system overview.

    *inputs* is a list of dicts, each representing either a module document
    or a subsystem summary.  Every dict must have at least:
        ``{"id": ..., "confidence": ..., "content": ...}``

    *full_dependency_graph* is a list of ``{"from": ..., "to": ..., "reason": ...}``
    dicts representing the full inter-module dependency graph.

    *using_subsystems* controls the section label in the user prompt.

    Build prompt §11.5.
    """
    system = _SYSTEM_OVERVIEW_V1

    meta_text = _format_repository_metadata(repository_metadata)
    inputs_label = "Subsystem summaries" if using_subsystems else "Module documents"
    inputs_text = _format_overview_inputs(inputs)
    dep_graph_text = _format_full_dependency_graph(full_dependency_graph)

    user = f"""\
## Repository
{meta_text}

## {inputs_label}
{inputs_text}

## All inter-module dependencies (full graph)
{dep_graph_text}

## Output
Produce a Markdown system overview with:

# System Overview: {repo_name}

## Purpose
(What this codebase does, in business terms. Where the inputs include \
mostly HIGH-confidence content, state confidently. Where MEDIUM or LOW, \
hedge appropriately.)

## Major subsystems / modules
(Brief description of each, with link to its document. Note confidence \
where it materially affects how readers should treat the description.)

## Architecture diagram

```mermaid
{{a top-level dependency diagram showing all modules or subsystems and their
relationships}}
```

## Key patterns and conventions
(Architectural patterns observed across the codebase: layering, DI patterns, \
data flow patterns. Grounded in what's actually visible in the modules. \
Limit this section to patterns observable in HIGH and MEDIUM confidence \
inputs; don't generalize from LOW-confidence material.)

## Central modules
(Modules with the highest in-degree or out-degree, with brief explanation \
of why they matter.)\
"""
    return system, user


# ---------------------------------------------------------------------------
# Private formatting helpers
# ---------------------------------------------------------------------------


def _format_annotations(annotations: list[Annotation] | tuple[Annotation, ...]) -> str:
    if not annotations:
        return "none"
    return ", ".join(a.fqn for a in annotations)


def _spec_to_dict(spec: MethodSpec) -> dict[str, Any]:
    """Serialise a MethodSpec to a plain dict for inclusion in prompts.

    Only the fields useful for synthesis are included; reproducibility
    metadata (generated_at, model, prompt_version) is omitted to keep
    the prompt concise.

    Pydantic-model values (InputDescription, OutputDescription,
    ExceptionDescription) are serialised via ``model_dump()`` so that
    ``json.dumps`` can handle them.
    """
    from pydantic import BaseModel as _BaseModel

    def _value(v: object) -> object:
        return v.model_dump() if isinstance(v, _BaseModel) else v

    def _graded(gf: Any) -> dict[str, Any]:
        d: dict[str, Any] = {"value": _value(gf.value), "confidence": gf.confidence.value}
        if gf.rationale:
            d["rationale"] = gf.rationale
        return d

    return {
        "method_fqn": spec.method_fqn,
        "purpose": _graded(spec.purpose),
        "inputs": [_graded(i) for i in spec.inputs],
        "outputs": _graded(spec.outputs),
        "side_effects": [_graded(s) for s in spec.side_effects],
        "exceptions": [_graded(e) for e in spec.exceptions],
        "business_logic_summary": _graded(spec.business_logic_summary),
        "flags": list(spec.flags),
        "audit_status": spec.audit_status,
    }


def _format_class_summaries(summaries: list[ClassSummary]) -> str:
    if not summaries:
        return "(no class summaries available)"
    parts = []
    for cs in summaries:
        parts.append(
            f"### {cs.class_fqn} (confidence: {cs.confidence.value})\n"
            f"{cs.summary_text}"
        )
    return "\n\n".join(parts)


def _format_summaries_for_module(summaries: list[Any]) -> str:
    """Format either ClassSummary or PackageSummary objects for the module prompt."""
    if not summaries:
        return "(no summaries available)"
    parts = []
    for s in summaries:
        # ClassSummary has class_fqn; PackageSummary has package_fqn
        label = getattr(s, "class_fqn", None) or getattr(s, "package_fqn", "unknown")
        parts.append(
            f"### {label} (confidence: {s.confidence.value})\n"
            f"{s.summary_text}"
        )
    return "\n\n".join(parts)


def _format_depends_on(depends_on: list[dict[str, str]]) -> str:
    if not depends_on:
        return "(no inter-module dependencies)"
    lines = []
    for dep in depends_on:
        coord = dep.get("coordinate", "unknown")
        reason = dep.get("reason", "")
        lines.append(f"- {coord}: {reason}" if reason else f"- {coord}")
    return "\n".join(lines)


def _format_cross_module_calls(calls: list[dict[str, str]]) -> str:
    if not calls:
        return "(no cross-module method calls)"
    lines = []
    for call in calls:
        caller = call.get("caller", "unknown")
        callee = call.get("callee", "unknown")
        purpose = call.get("purpose", "")
        if purpose:
            lines.append(f"- `{caller}` → `{callee}`: {purpose}")
        else:
            lines.append(f"- `{caller}` → `{callee}`")
    return "\n".join(lines)


def _format_rest_endpoints(endpoints: list[dict[str, str]]) -> str:
    if not endpoints:
        return "(no REST endpoints)"
    lines = []
    for ep in endpoints:
        method = ep.get("method", "")
        path = ep.get("path", "")
        handler = ep.get("handler", "")
        lines.append(f"- {method} {path} — `{handler}`")
    return "\n".join(lines)


def _format_inter_subsystem_deps(deps: list[dict[str, str]]) -> str:
    if not deps:
        return "(no inter-subsystem dependencies)"
    lines = []
    for dep in deps:
        subsystem = dep.get("subsystem", "unknown")
        reason = dep.get("reason", "")
        lines.append(f"- {subsystem}: {reason}" if reason else f"- {subsystem}")
    return "\n".join(lines)


def _format_repository_metadata(meta: dict[str, str]) -> str:
    if not meta:
        return "(no repository metadata)"
    return "\n".join(f"{k}: {v}" for k, v in meta.items())


def _format_overview_inputs(inputs: list[dict[str, str]]) -> str:
    if not inputs:
        return "(no inputs)"
    parts = []
    for inp in inputs:
        id_ = inp.get("id", "unknown")
        confidence = inp.get("confidence", "unknown")
        content = inp.get("content", "")
        parts.append(f"### {id_} (confidence: {confidence})\n{content}")
    return "\n\n".join(parts)


def _format_full_dependency_graph(deps: list[dict[str, str]]) -> str:
    if not deps:
        return "(no inter-module dependencies)"
    lines = []
    for dep in deps:
        from_ = dep.get("from", "unknown")
        to = dep.get("to", "unknown")
        reason = dep.get("reason", "")
        if reason:
            lines.append(f"- `{from_}` → `{to}`: {reason}")
        else:
            lines.append(f"- `{from_}` → `{to}`")
    return "\n".join(lines)
