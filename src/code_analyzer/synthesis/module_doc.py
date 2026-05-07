"""Module document synthesis — T089.

Implements ``synthesize_module``: the third rung of the synthesis cascade,
producing a per-module ``architecture.md`` that becomes the human-readable
reference for each Maven module in the project.

Inputs:
  * ``ModuleNode`` — the module to document.
  * ``list[ClassSummary] | list[PackageSummary]`` — already-computed summaries
    (collapsed mode: class summaries directly; package-level mode: package
    summaries for modules above the package threshold).
  * ``GraphStore`` — queried for DEPENDS_ON edges, cross-module INVOKES edges,
    and REST endpoint metadata.
  * ``output_root: Path`` — root of the output directory tree.
  * ``LLMClient`` — called only on cache miss.

Output path: ``output_root/docs/modules/<safe-coord>/architecture.md``
where ``safe-coord`` is ``module_node.id`` with ``:`` replaced by ``--``
(contracts/synthesizer.md §Cascade order step 3).

Caching strategy: a sidecar ``architecture.hash`` file sits alongside the
Markdown output.  If both files exist and the hash file content matches the
computed ``inputs_hash``, the function returns the cached Markdown with zero
LLM calls (FR-019 idempotence / FR-020 incrementality).

Contract reference: ``contracts/synthesizer.md`` §Cascade order step 3.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from code_analyzer.graph.models import (
    ClassSummary,
    ModuleNode,
    PackageSummary,
)
from code_analyzer.logging_events import (
    EVENT_SYNTHESIS_MERMAID_FALLBACK,
    EVENT_SYNTHESIS_MERMAID_RETRY,
    EVENT_SYNTHESIS_MERMAID_VALIDATED,
    EVENT_SYNTHESIS_MODULE_COMPLETED,
    EVENT_SYNTHESIS_MODULE_LOOKUP_CACHED,
    EVENT_SYNTHESIS_MODULE_LOOKUP_FRESH,
)
from code_analyzer.synthesis.mermaid import (
    replace_block_with_fallback,
    validate_markdown,
)
from code_analyzer.synthesis.prompt_builder import (
    PROMPT_VERSION_SYNTHESIS_MODULE_V1,
    build_module_prompt,
)
from code_analyzer.synthesis.writer import (
    ensure_dir,
    safe_coordinate,
    write_markdown_with_hash,
)

if TYPE_CHECKING:
    from code_analyzer.graph.store import GraphStore
    from code_analyzer.llm.client import LLMClient

logger = structlog.get_logger(__name__)

_SEP = b"\x00"

# Sidecar filename that stores the inputs_hash of the last successful run.
_HASH_SIDECAR = "architecture.hash"
_DOC_FILENAME = "architecture.md"

_EVENT_MODULE_CACHED = EVENT_SYNTHESIS_MODULE_LOOKUP_CACHED
_EVENT_MODULE_FRESH = EVENT_SYNTHESIS_MODULE_LOOKUP_FRESH

# Type alias for accepted summary union.
SummaryList = list[ClassSummary] | list[PackageSummary]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def synthesize_module(
    module_node: ModuleNode,
    summaries: SummaryList,
    graph_store: GraphStore,
    output_root: Path,
    llm_client: LLMClient,
) -> str:
    """Generate (or retrieve from cache) the architecture document for *module_node*.

    The Markdown is written to::

        output_root/docs/modules/<safe-coord>/architecture.md

    where ``safe-coord`` replaces ``:`` with ``--``.

    Args:
        module_node: the module to document.
        summaries: class summaries (collapsed mode) or package summaries
            (package-level mode).  The type of the first element (when
            non-empty) determines which mode is logged.
        graph_store: structural graph — queried for DEPENDS_ON edges,
            cross-module INVOKES edges, and REST endpoint mappings.
        output_root: root of the output directory tree (e.g. ``Path("output")``).
        llm_client: LLM integration point — called only on cache miss.

    Returns:
        The Markdown content of the module architecture document.
    """
    # Determine output paths.
    safe_coord = safe_coordinate(module_node.id)
    doc_dir = output_root / "docs" / "modules" / safe_coord
    doc_path = doc_dir / _DOC_FILENAME
    hash_path = doc_dir / _HASH_SIDECAR

    # Compute inputs hash.
    inputs_hash = compute_module_inputs_hash(module_node, summaries)

    # Cache check — both the Markdown and the sidecar hash must exist and match.
    if doc_path.exists() and hash_path.exists():
        stored_hash = hash_path.read_text(encoding="utf-8").strip()
        if stored_hash == inputs_hash:
            logger.info(
                _EVENT_MODULE_CACHED,
                module_id=module_node.id,
                inputs_hash=inputs_hash,
            )
            return doc_path.read_text(encoding="utf-8")

    logger.info(
        _EVENT_MODULE_FRESH,
        module_id=module_node.id,
        inputs_hash=inputs_hash,
    )

    # Derive grounding data from the graph.
    depends_on = _get_depends_on(module_node, graph_store)
    cross_module_calls = _get_cross_module_calls(module_node, graph_store)
    rest_endpoints = _get_rest_endpoints(module_node, graph_store)

    # Build prompt and call LLM.
    system, user = build_module_prompt(
        module_node, summaries, depends_on, cross_module_calls, rest_endpoints
    )
    markdown_text, metadata = llm_client.complete_text(
        system, user, PROMPT_VERSION_SYNTHESIS_MODULE_V1
    )

    # Mermaid validation with one retry then fallback.
    markdown_text = _validate_and_repair_mermaid(
        markdown_text, system, user, llm_client, module_id=module_node.id
    )

    # Determine which synthesis level was used for the log.
    level_used = _detect_level(summaries)

    # Write output files atomically.
    ensure_dir(doc_dir)
    write_markdown_with_hash(doc_path, hash_path, markdown_text, inputs_hash)

    logger.info(
        EVENT_SYNTHESIS_MODULE_COMPLETED,
        module_id=module_node.id,
        inputs_hash=inputs_hash,
        level_used=level_used,
        model=metadata.model,
        tokens_prompt=metadata.tokens_prompt,
        tokens_response=metadata.tokens_response,
        cost_usd=metadata.cost_usd,
        output_path=str(doc_path),
    )

    return markdown_text


def compute_module_inputs_hash(
    module_node: ModuleNode,
    summaries: SummaryList,
) -> str:
    """Compute the ``inputs_hash`` for a module document per data-model.md §6.3.

    Captures:
    - Sorted ``inputs_hash`` values of the constituent class or package summaries.
    - Module identity: id (coordinate), packaging.

    Args:
        module_node: the module whose identity contributes to the hash.
        summaries: class or package summaries that feed the module prompt.

    Returns:
        Lowercase 64-character hex SHA-256 digest.
    """
    parts: list[bytes] = []

    for h in sorted(s.inputs_hash for s in summaries):
        parts.append(h.encode())

    parts.append(module_node.id.encode())
    parts.append(module_node.packaging.encode())

    return hashlib.sha256(_SEP.join(parts)).hexdigest()


# ---------------------------------------------------------------------------
# Private helpers — graph data extraction
# ---------------------------------------------------------------------------


def _get_depends_on(
    module_node: ModuleNode,
    graph_store: GraphStore,
) -> list[dict[str, str]]:
    """Return DEPENDS_ON targets for *module_node* as prompt-ready dicts.

    Each entry is ``{"coordinate": <target-module-id>}``.
    The structural graph does not record "reason" text for DEPENDS_ON edges;
    the LLM is expected to infer reasons from the class/package summary inputs.
    """
    result: list[dict[str, str]] = []
    for edge in graph_store.get_edges(source=module_node.id, kind="DEPENDS_ON"):
        result.append({"coordinate": edge.target})
    return result


def _get_cross_module_calls(
    module_node: ModuleNode,
    graph_store: GraphStore,
) -> list[dict[str, str]]:
    """Return INVOKES edges that cross module boundaries.

    Iterates all classes in *module_node*, then all methods in each class,
    then all callees of each method.  Any callee whose ``artifact`` differs
    from ``module_node.id`` is a cross-module call.

    Each entry is ``{"caller": <method-id>, "callee": <method-id>}``.
    Deduplicates on (caller, callee) pairs to avoid repeated entries when a
    method is called multiple times.
    """
    seen: set[tuple[str, str]] = set()
    result: list[dict[str, str]] = []

    for cls in graph_store.get_classes_in_module(module_node.id):
        for method in graph_store.get_methods_in_class(cls.fqn):
            for callee in graph_store.get_callees(method.id):
                if callee.artifact != module_node.id:
                    key = (method.id, callee.id)
                    if key not in seen:
                        seen.add(key)
                        result.append({"caller": method.id, "callee": callee.id})
    return result


def _get_rest_endpoints(
    module_node: ModuleNode,
    graph_store: GraphStore,
) -> list[dict[str, str]]:
    """Return REST endpoints declared in *module_node*.

    A method contributes an endpoint when ``method.request_mapping is not None``.

    Each entry is ``{"method": "GET", "path": "/api/...", "handler": <method-id>}``.
    """
    result: list[dict[str, str]] = []
    for cls in graph_store.get_classes_in_module(module_node.id):
        for method in graph_store.get_methods_in_class(cls.fqn):
            if method.request_mapping is not None:
                result.append(
                    {
                        "method": method.request_mapping.method,
                        "path": method.request_mapping.path,
                        "handler": method.id,
                    }
                )
    return result


def _detect_level(summaries: SummaryList) -> str:
    """Return ``"package"`` if the first element is a PackageSummary, else ``"collapsed"``."""
    if summaries and isinstance(summaries[0], PackageSummary):
        return "package"
    return "collapsed"


# ---------------------------------------------------------------------------
# Private helpers — Mermaid validation / repair
# ---------------------------------------------------------------------------


def _validate_and_repair_mermaid(
    markdown_text: str,
    system: str,
    user: str,
    llm_client: LLMClient,
    module_id: str,
) -> str:
    """Validate Mermaid blocks; retry once on failure; replace with fallback.

    Mirrors the same logic in ``class_summary`` and ``package_summary``.
    """
    validation_results = validate_markdown(markdown_text)

    if not validation_results:
        return markdown_text

    invalid_results = [(idx, res) for idx, res in validation_results if not res.is_valid]

    if not invalid_results:
        logger.debug(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            module_id=module_id,
            blocks=len(validation_results),
        )
        return markdown_text

    retry_instructions = _build_mermaid_retry_instructions(invalid_results)  # type: ignore[arg-type]
    retry_user = f"{user}\n\n---\n\n{retry_instructions}"

    logger.info(
        EVENT_SYNTHESIS_MERMAID_RETRY,
        module_id=module_id,
        invalid_blocks=len(invalid_results),
    )

    retry_text, _meta = llm_client.complete_text(
        system, retry_user, PROMPT_VERSION_SYNTHESIS_MODULE_V1
    )

    retry_validation = validate_markdown(retry_text)
    still_invalid = [(idx, res) for idx, res in retry_validation if not res.is_valid]

    if not still_invalid:
        logger.info(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            module_id=module_id,
            blocks=len(retry_validation),
            via_retry=True,
        )
        return retry_text

    logger.warning(
        EVENT_SYNTHESIS_MERMAID_FALLBACK,
        module_id=module_id,
        fallback_blocks=len(still_invalid),
    )
    repaired = retry_text
    for idx, res in sorted(still_invalid, key=lambda t: t[0], reverse=True):
        repaired = replace_block_with_fallback(repaired, idx, res.errors)
    return repaired


def _build_mermaid_retry_instructions(
    invalid_results: list[tuple[int, object]],
) -> str:
    """Build the retry instruction text appended after the original user prompt."""
    lines = [
        "Your previous response contained invalid Mermaid syntax. "
        "The validator reported the following errors:",
        "",
    ]
    for _idx, res in invalid_results:
        diagram_type = getattr(res, "diagram_type", None) or "unknown"
        errors = getattr(res, "errors", [])
        lines.append(
            f"Diagram type: {diagram_type}\n"
            + "\n".join(f"  - {e}" for e in errors)
        )
    lines += [
        "",
        "Please regenerate the document with valid Mermaid syntax for "
        "the affected diagram(s).",
    ]
    return "\n".join(lines)
