"""Enrichment prompt builder — T066.

Produces ``(system_prompt, user_prompt)`` for a single Java method.
The system prompt is constant for a given ``PROMPT_VERSION_ENRICHMENT_V1``
and instructs the model on structured output, grounding discipline, and the
confidence rubric.  The user prompt is per-method and contains all context
the model needs: source code, class context, callee context (with
already-computed specs where available), caller context, and annotations.

Versioned via ``PROMPT_VERSION_ENRICHMENT_V1`` so future template changes are
tracked and ``--force`` can be used to regenerate specs after a template bump.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from code_analyzer.graph.models import ClassNode, FieldNode, MethodNode, MethodSpec

if TYPE_CHECKING:
    from code_analyzer.graph.source_store import SourceStore
    from code_analyzer.graph.spec_store import SpecStore
    from code_analyzer.graph.store import GraphStore

# ---------------------------------------------------------------------------
# Prompt version constant (contracts/enricher.md §Prompt building)
# ---------------------------------------------------------------------------

PROMPT_VERSION_ENRICHMENT_V1 = "enrichment-v1.0"

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def build_enrichment_prompt(
    method: MethodNode,
    graph_store: GraphStore,
    source_store: SourceStore,
    spec_store: SpecStore,
) -> tuple[str, str]:
    """Build ``(system_prompt, user_prompt)`` for enriching *method*.

    Args:
        method: The ``MethodNode`` to enrich.
        graph_store: Graph backend for structural context (class, callees,
            callers, sibling methods, fields).
        source_store: Content-addressed store for raw Java source lines.
        spec_store: Content-addressed store for already-computed
            ``MethodSpec`` objects (used to include callee ``purpose``).

    Returns:
        A two-tuple ``(system_prompt, user_prompt)`` ready to pass to
        ``llm_client.complete_with_tool``.

    Raises:
        KeyError: If the method's class node is missing from the graph, or
            the class's ``source_hash`` is not in the source store.
        ValueError: If ``source_start_line`` / ``source_end_line`` are out of
            bounds for the file (mutated source between scan and enrich).
    """
    system = _build_system_prompt()
    user = _build_user_prompt(method, graph_store, source_store, spec_store)
    return system, user


# ---------------------------------------------------------------------------
# System prompt (constant per PROMPT_VERSION_ENRICHMENT_V1)
# ---------------------------------------------------------------------------


def _build_system_prompt() -> str:
    spec_schema = json.dumps(MethodSpec.model_json_schema(), indent=2)
    return f"""\
You are an expert Java code analyst. Your task is to produce a structured
specification for a single Java method.

## Output format

You MUST call the `submit_method_spec` tool with a JSON object that validates
against the schema below. Do NOT produce plain text — only the tool call.

Tool name: submit_method_spec
Schema:
{spec_schema}

## Grounding discipline

Every claim you make MUST be directly supported by the source code, the class
context, or the callee summaries provided. Do not infer behavior beyond what
the evidence supports. When evidence is insufficient, assign LOW confidence and
state why in the `rationale` field rather than fabricating content.

## Confidence rubric

- HIGH: Direct, unambiguous evidence in the source code or context.
- MEDIUM: Strongly inferable from the code but not explicitly stated.
- LOW: Uncertain, insufficient evidence, or the claim requires assumptions.

## Confidence assignment rules

- Assign confidence per field independently.
- If you are unsure whether a side effect exists, prefer omitting it over
  listing it with fabricated detail.
- For `business_logic_summary`: use plain Markdown prose. This field is read
  by both technical developers and non-technical stakeholders.

## What to ignore

- Do NOT use the caller list to infer the method's purpose — callers are
  provided for context only, not as grounding evidence.
- Do NOT include implementation details in `business_logic_summary` unless
  they directly explain the business rule.
"""


# ---------------------------------------------------------------------------
# User prompt (per-method)
# ---------------------------------------------------------------------------


def _build_user_prompt(
    method: MethodNode,
    graph_store: GraphStore,
    source_store: SourceStore,
    spec_store: SpecStore,
) -> str:
    sections: list[str] = []

    # 1. Method header
    sections.append(_method_header_section(method))

    # 2. Source code
    sections.append(_source_section(method, graph_store, source_store))

    # 3. Class context
    sections.append(_class_context_section(method, graph_store))

    # 4. Callee context (with specs where available)
    sections.append(_callee_context_section(method, graph_store, spec_store))

    # 5. Caller context
    sections.append(_caller_context_section(method, graph_store))

    # 6. Module / package context
    sections.append(_module_package_section(method))

    return "\n\n".join(s for s in sections if s.strip())


# ---------------------------------------------------------------------------
# Section builders
# ---------------------------------------------------------------------------


def _method_header_section(method: MethodNode) -> str:
    modifiers: list[str] = [method.visibility]
    if method.is_static:
        modifiers.append("static")
    if method.is_abstract:
        modifiers.append("abstract")

    params = ", ".join(
        f"{p.type} {p.name}" for p in method.parameters
    )
    signature = f"{method.simple_name}({params}): {method.return_type}"

    ann_lines = _format_annotations(method)
    ann_block = "\n".join(f"  {a}" for a in ann_lines)

    lines = [
        f"## Method: `{method.fqn}`",
        "",
        f"**Full ID**: `{method.id}`",
        f"**Signature**: `{signature}`",
        f"**Modifiers**: `{' '.join(modifiers)}`",
    ]
    if ann_block:
        lines.append(f"**Annotations**:\n{ann_block}")

    return "\n".join(lines)


def _source_section(
    method: MethodNode,
    graph_store: GraphStore,
    source_store: SourceStore,
) -> str:
    try:
        class_node = graph_store.get_node(method.class_fqn)
        if not isinstance(class_node, ClassNode):
            return "## Source Code\n\n*(class node not found)*"

        # Abstract / interface methods have no body; jQAssistant returns
        # firstLineNumber=-1.  Fall back to the full class file so the LLM
        # has the complete interface declaration as context.
        if method.source_start_line < 1:
            full_source = source_store.get_file(class_node.source_hash)
            return (
                "## Source Code\n\n"
                "*(abstract method — showing full class file)*\n\n"
                f"```java\n{full_source}\n```"
            )

        source = source_store.get_method_source(
            class_node.source_hash,
            method.source_start_line,
            method.source_end_line,
        )
        return f"## Source Code\n\n```java\n{source}\n```"
    except (KeyError, ValueError) as exc:
        return f"## Source Code\n\n*(unavailable: {exc})*"


def _class_context_section(method: MethodNode, graph_store: GraphStore) -> str:
    lines = ["## Class Context"]

    try:
        class_node = graph_store.get_node(method.class_fqn)
    except KeyError:
        return "## Class Context\n\n*(class node not found)*"

    if not isinstance(class_node, ClassNode):
        return "## Class Context\n\n*(unexpected node type)*"

    lines.append(f"\n**Class FQN**: `{class_node.fqn}`")

    if class_node.stereotype:
        lines.append(f"**Stereotype**: `{class_node.stereotype}`")

    if class_node.is_interface:
        kind = "interface"
    elif class_node.is_abstract:
        kind = "abstract class"
    else:
        kind = "class"
    lines.append(f"**Kind**: {kind}")

    if class_node.extends:
        lines.append(f"**Extends**: `{class_node.extends}`")

    if class_node.implements:
        impl_list = ", ".join(f"`{i}`" for i in sorted(class_node.implements))
        lines.append(f"**Implements**: {impl_list}")

    ann_lines = _format_annotations(class_node)
    if ann_lines:
        lines.append("**Class annotations**: " + ", ".join(ann_lines))

    # Fields declared in this class
    fields = sorted(
        (
            node
            for edge in graph_store.get_edges(source=class_node.fqn, kind="CONTAINS")
            if isinstance((node := graph_store.get_node(edge.target)), FieldNode)
        ),
        key=lambda f: f.simple_name,
    )
    if fields:
        field_lines = [f"  - `{f.type} {f.simple_name}` ({f.visibility})" for f in fields]
        lines.append("**Declared fields**:\n" + "\n".join(field_lines))

    # Sibling methods (all methods in the class except this one)
    siblings = sorted(
        (
            m
            for m in graph_store.get_methods_in_class(class_node.fqn)
            if m.id != method.id
        ),
        key=lambda m: m.fqn,
    )
    if siblings:
        sib_lines = [f"  - `{m.simple_name}` ({m.visibility})" for m in siblings]
        lines.append("**Sibling methods**:\n" + "\n".join(sib_lines))

    return "\n".join(lines)


def _callee_context_section(
    method: MethodNode,
    graph_store: GraphStore,
    spec_store: SpecStore,
) -> str:
    callees = sorted(
        graph_store.get_callees(method.id),
        key=lambda m: m.fqn,
    )
    if not callees:
        return "## Callee Context\n\nThis method makes no calls to other project methods."

    lines = ["## Callee Context", ""]
    lines.append("Methods invoked by this method (listed as FQN → purpose if already spec'd):")
    lines.append("")

    for callee in callees:
        purpose: str | None = None
        if callee.spec_hash and spec_store.has(callee.spec_hash):
            try:
                spec: MethodSpec = spec_store.get(callee.spec_hash)
                purpose = spec.purpose.value
            except (KeyError, Exception):  # noqa: BLE001 -- spec_store.get may raise any store error; purpose is optional context
                purpose = None

        if purpose:
            lines.append(f"- `{callee.fqn}` — {purpose}")
        else:
            lines.append(f"- `{callee.fqn}` *(not yet spec'd)*")

    return "\n".join(lines)


def _caller_context_section(method: MethodNode, graph_store: GraphStore) -> str:
    callers = sorted(
        graph_store.get_callers(method.id),
        key=lambda m: m.fqn,
    )
    if not callers:
        return (
            "## Caller Context\n\n"
            "No project methods call this method directly (it may be called "
            "externally, via reflection, or be an entry point)."
        )

    lines = ["## Caller Context", ""]
    lines.append(
        "The following methods call this method. "
        "Use this for context only — do NOT infer this method's purpose from its callers."
    )
    lines.append("")
    for caller in callers:
        lines.append(f"- `{caller.fqn}`")

    return "\n".join(lines)


def _module_package_section(method: MethodNode) -> str:
    # Derive package from class FQN (everything before the last dot)
    parts = method.class_fqn.rsplit(".", 1)
    package = parts[0] if len(parts) > 1 else "(default package)"

    return (
        f"## Module / Package Context\n\n"
        f"**Maven module**: `{method.artifact}`\n"
        f"**Java package**: `{package}`\n\n"
        f"Use this context to understand the role of this method within the "
        f"overall application architecture."
    )


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def _format_annotations(node: MethodNode | ClassNode) -> list[str]:
    """Return a sorted list of annotation strings like ``@RestController``."""
    result = []
    for ann in node.annotations:
        parts = ann.fqn.rsplit(".", 1)
        short = parts[-1] if parts else ann.fqn
        if ann.attributes:
            attrs = ", ".join(f'{k}="{v}"' for k, v in sorted(ann.attributes.items()))
            result.append(f"@{short}({attrs})")
        else:
            result.append(f"@{short}")
    return sorted(result)
