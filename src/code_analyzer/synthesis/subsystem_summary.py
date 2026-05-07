"""Subsystem summary synthesis — T090.

Implements ``synthesize_subsystem``: the optional fourth rung of the synthesis
cascade, active only when the project contains more than the subsystem
threshold (default 10) modules.

A *subsystem* is a cluster of related Maven modules identified by a shared
naming-prefix heuristic (research.md §7).  The synthesizer groups modules by
their longest common coordinate prefix and synthesizes one narrative summary
per group.

Inputs:
  * ``subsystem_id: str`` — the synthesized subsystem identifier (e.g.
    ``"com.example.order"`` derived from coordinate prefix matching).
  * ``module_coordinates: list[str]`` — Maven coordinates of modules in this
    subsystem.
  * ``module_docs: list[str]`` — already-generated Markdown text of each
    module's ``architecture.md`` document.
  * ``inter_subsystem_deps: list[dict[str, str]]`` — cross-subsystem
    dependencies, each ``{"subsystem": <id>}`` (reason text not yet
    available structurally).
  * ``module_confidences: list[FieldConfidence] | None`` — optional per-module
    confidence values to roll up into the subsystem confidence.  When ``None``
    defaults to ``MEDIUM`` (module docs carry no structured confidence).
  * ``summary_store: SummaryStore`` — cache read/write for subsystem summaries.
  * ``output_root: Path`` — root of the output directory tree.
  * ``llm_client: LLMClient`` — called only on cache miss.

Output:
  * Structured: ``SubsystemSummary`` stored in ``summary_store``.
  * Filesystem: ``output_root/docs/subsystems/<subsystem_id>.md``.

Contract reference: ``contracts/synthesizer.md`` §Cascade order step 4.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from code_analyzer.graph.models import (
    FieldConfidence,
    SubsystemSummary,
)
from code_analyzer.graph.summary_store import rollup_confidence
from code_analyzer.logging_events import (
    EVENT_SYNTHESIS_MERMAID_FALLBACK,
    EVENT_SYNTHESIS_MERMAID_RETRY,
    EVENT_SYNTHESIS_MERMAID_VALIDATED,
    EVENT_SYNTHESIS_SUBSYSTEM_COMPLETED,
    EVENT_SYNTHESIS_SUBSYSTEM_LOOKUP_CACHED,
    EVENT_SYNTHESIS_SUBSYSTEM_LOOKUP_FRESH,
)
from code_analyzer.synthesis.mermaid import (
    replace_block_with_fallback,
    validate_markdown,
)
from code_analyzer.synthesis.prompt_builder import (
    PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1,
    build_subsystem_prompt,
)
from code_analyzer.synthesis.writer import ensure_dir, write_markdown_atomic

if TYPE_CHECKING:
    from code_analyzer.graph.summary_store import SummaryStore
    from code_analyzer.llm.client import LLMClient

logger = structlog.get_logger(__name__)

_SEP = b"\x00"

# Fallback confidence when no per-module confidence values are available.
_DEFAULT_CONFIDENCE = FieldConfidence.MEDIUM

_EVENT_SUBSYSTEM_CACHED = EVENT_SYNTHESIS_SUBSYSTEM_LOOKUP_CACHED
_EVENT_SUBSYSTEM_FRESH = EVENT_SYNTHESIS_SUBSYSTEM_LOOKUP_FRESH


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def synthesize_subsystem(
    subsystem_id: str,
    module_coordinates: list[str],
    module_docs: list[str],
    inter_subsystem_deps: list[dict[str, str]],
    summary_store: SummaryStore,
    output_root: Path,
    llm_client: LLMClient,
    module_confidences: list[FieldConfidence] | None = None,
) -> SubsystemSummary:
    """Generate (or retrieve from cache) a ``SubsystemSummary``.

    The Markdown is also written to::

        output_root/docs/subsystems/<subsystem_id>.md

    Args:
        subsystem_id: synthesized identifier for this cluster of modules.
        module_coordinates: Maven coordinates of modules in the subsystem.
        module_docs: already-generated Markdown texts of the module documents.
        inter_subsystem_deps: cross-subsystem dependencies, each
            ``{"subsystem": <id>}``.
        summary_store: synthesis output — cache read/write for subsystem
            summaries.
        output_root: root of the output directory tree.
        llm_client: LLM integration point — called only on cache miss.
        module_confidences: optional per-module confidence values to roll up.
            When ``None``, the subsystem confidence defaults to ``MEDIUM``.

    Returns:
        A ``SubsystemSummary`` with ``inputs_hash`` set; either loaded from
        cache or freshly generated.
    """
    # Compute inputs hash.
    inputs_hash = compute_subsystem_inputs_hash(subsystem_id, module_coordinates, module_docs)

    # Cache check.
    if summary_store.has_subsystem(inputs_hash):
        logger.info(
            _EVENT_SUBSYSTEM_CACHED,
            subsystem_id=subsystem_id,
            inputs_hash=inputs_hash,
        )
        return summary_store.get_subsystem(inputs_hash)

    logger.info(
        _EVENT_SUBSYSTEM_FRESH,
        subsystem_id=subsystem_id,
        inputs_hash=inputs_hash,
    )

    # Build prompt and call LLM.
    system, user = build_subsystem_prompt(
        subsystem_id, module_coordinates, module_docs, inter_subsystem_deps
    )
    markdown_text, metadata = llm_client.complete_text(
        system, user, PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1
    )

    # Mermaid validation with one retry then fallback.
    markdown_text = _validate_and_repair_mermaid(
        markdown_text, system, user, llm_client, subsystem_id=subsystem_id
    )

    # Confidence — roll up module confidences if provided, else default.
    confidence = (
        rollup_confidence(module_confidences)
        if module_confidences
        else _DEFAULT_CONFIDENCE
    )

    # Write Markdown to disk atomically.
    out_dir = output_root / "docs" / "subsystems"
    ensure_dir(out_dir)
    out_path = out_dir / f"{subsystem_id}.md"
    write_markdown_atomic(out_path, markdown_text)

    # Build and store SubsystemSummary.
    summary = SubsystemSummary(
        subsystem_id=subsystem_id,
        summary_text=markdown_text,
        modules=tuple(module_coordinates),
        confidence=confidence,
        inputs_hash=inputs_hash,
        model=metadata.model,
        prompt_version=PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1,
        generated_at=datetime.now(tz=UTC),
    )
    summary_store.put_subsystem(inputs_hash, summary)

    logger.info(
        EVENT_SYNTHESIS_SUBSYSTEM_COMPLETED,
        subsystem_id=subsystem_id,
        inputs_hash=inputs_hash,
        model=metadata.model,
        tokens_prompt=metadata.tokens_prompt,
        tokens_response=metadata.tokens_response,
        cost_usd=metadata.cost_usd,
        confidence=confidence.value,
        output_path=str(out_path),
    )

    return summary


def compute_subsystem_inputs_hash(
    subsystem_id: str,
    module_coordinates: list[str],
    module_docs: list[str],
) -> str:
    """Compute the ``inputs_hash`` for a subsystem summary per data-model.md §6.3.

    Captures:
    - Sorted SHA-256 digests of each module document's UTF-8 content.
    - Subsystem identity: id.
    - Sorted module coordinates (membership).

    Sorting ensures the hash is invariant to the order in which modules are
    passed while remaining sensitive to any change in the document content or
    membership.

    Args:
        subsystem_id: the synthesized subsystem identifier.
        module_coordinates: Maven coordinates of modules in the subsystem.
        module_docs: Markdown texts of the module architecture documents.

    Returns:
        Lowercase 64-character hex SHA-256 digest.
    """
    parts: list[bytes] = []

    # Sorted hashes of individual module doc content.
    doc_hashes = sorted(
        hashlib.sha256(doc.encode()).hexdigest() for doc in module_docs
    )
    for h in doc_hashes:
        parts.append(h.encode())

    parts.append(subsystem_id.encode())

    for coord in sorted(module_coordinates):
        parts.append(coord.encode())

    return hashlib.sha256(_SEP.join(parts)).hexdigest()


# ---------------------------------------------------------------------------
# Private helpers — Mermaid validation / repair
# ---------------------------------------------------------------------------


def _validate_and_repair_mermaid(
    markdown_text: str,
    system: str,
    user: str,
    llm_client: LLMClient,
    subsystem_id: str,
) -> str:
    """Validate Mermaid blocks; retry once on failure; replace with fallback.

    Mirrors the same logic in class_summary, package_summary, and module_doc.
    """
    validation_results = validate_markdown(markdown_text)

    if not validation_results:
        return markdown_text

    invalid_results = [(idx, res) for idx, res in validation_results if not res.is_valid]

    if not invalid_results:
        logger.debug(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            subsystem_id=subsystem_id,
            blocks=len(validation_results),
        )
        return markdown_text

    retry_instructions = _build_mermaid_retry_instructions(invalid_results)  # type: ignore[arg-type]
    retry_user = f"{user}\n\n---\n\n{retry_instructions}"

    logger.info(
        EVENT_SYNTHESIS_MERMAID_RETRY,
        subsystem_id=subsystem_id,
        invalid_blocks=len(invalid_results),
    )

    retry_text, _meta = llm_client.complete_text(
        system, retry_user, PROMPT_VERSION_SYNTHESIS_SUBSYSTEM_V1
    )

    retry_validation = validate_markdown(retry_text)
    still_invalid = [(idx, res) for idx, res in retry_validation if not res.is_valid]

    if not still_invalid:
        logger.info(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            subsystem_id=subsystem_id,
            blocks=len(retry_validation),
            via_retry=True,
        )
        return retry_text

    logger.warning(
        EVENT_SYNTHESIS_MERMAID_FALLBACK,
        subsystem_id=subsystem_id,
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
