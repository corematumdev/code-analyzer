"""Package summary synthesis — T088.

Implements ``synthesize_package``: the second rung of the synthesis cascade,
sitting between class summaries and the module document.

A package summary is only generated when the owning module exceeds the
package-level threshold (default 30 classes — synthesizer.md §Adaptive
hierarchy).  Below that threshold the synthesizer collapses directly from
class summaries to the module document.

For each qualifying package the synthesizer calls this function:
  1. Receive the already-computed ``ClassSummary`` objects for the package.
  2. Compute ``inputs_hash`` — SHA-256 over sorted class summary
     ``inputs_hash`` values plus package identity fields (data-model.md §6.3).
  3. Cache check: ``summary_store.has_package(inputs_hash)`` → return cached
     ``PackageSummary`` (zero LLM calls, FR-019 idempotence).
  4. Cache miss: build prompt, call LLM for Markdown, validate / repair Mermaid,
     roll up confidence from constituent class confidences, build and store a
     ``PackageSummary``.

Contract reference: ``contracts/synthesizer.md`` §Cascade order step 2.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog

from code_analyzer.graph.models import (
    ClassSummary,
    FieldConfidence,
    PackageNode,
    PackageSummary,
)
from code_analyzer.graph.summary_store import rollup_confidence
from code_analyzer.logging_events import (
    EVENT_SYNTHESIS_MERMAID_FALLBACK,
    EVENT_SYNTHESIS_MERMAID_RETRY,
    EVENT_SYNTHESIS_MERMAID_VALIDATED,
    EVENT_SYNTHESIS_PACKAGE_COMPLETED,
    EVENT_SYNTHESIS_PACKAGE_LOOKUP_CACHED,
    EVENT_SYNTHESIS_PACKAGE_LOOKUP_FRESH,
)
from code_analyzer.synthesis.mermaid import (
    replace_block_with_fallback,
    validate_markdown,
)
from code_analyzer.synthesis.prompt_builder import (
    PROMPT_VERSION_SYNTHESIS_PACKAGE_V1,
    build_package_prompt,
)

if TYPE_CHECKING:
    from code_analyzer.graph.summary_store import SummaryStore
    from code_analyzer.llm.client import LLMClient

logger = structlog.get_logger(__name__)

_SEP = b"\x00"
_NO_CLASS_CONFIDENCE = FieldConfidence.LOW

_EVENT_PACKAGE_CACHED = EVENT_SYNTHESIS_PACKAGE_LOOKUP_CACHED
_EVENT_PACKAGE_FRESH = EVENT_SYNTHESIS_PACKAGE_LOOKUP_FRESH


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def synthesize_package(
    package_node: PackageNode,
    module_coordinate: str,
    class_summaries: list[ClassSummary],
    summary_store: SummaryStore,
    llm_client: LLMClient,
) -> PackageSummary:
    """Generate (or retrieve from cache) a ``PackageSummary`` for *package_node*.

    Args:
        package_node: the package to summarize.
        module_coordinate: the Maven coordinate of the owning module, included
            in the prompt for grounding context.
        class_summaries: already-computed ``ClassSummary`` objects for all
            classes in this package.  May be empty (edge case; produces a
            LOW-confidence stub summary).
        summary_store: synthesis output — cache read/write for package summaries.
        llm_client: LLM integration point — called only on cache miss.

    Returns:
        A ``PackageSummary`` with ``inputs_hash`` set; either loaded from cache
        or freshly generated.
    """
    # Step 1 — compute inputs hash.
    inputs_hash = compute_package_inputs_hash(package_node, class_summaries)

    # Step 2 — cache check.
    if summary_store.has_package(inputs_hash):
        logger.info(
            _EVENT_PACKAGE_CACHED,
            package_fqn=package_node.fqn,
            inputs_hash=inputs_hash,
        )
        return summary_store.get_package(inputs_hash)

    logger.info(
        _EVENT_PACKAGE_FRESH,
        package_fqn=package_node.fqn,
        inputs_hash=inputs_hash,
    )

    # Step 3 — build prompt and call LLM.
    system, user = build_package_prompt(package_node, module_coordinate, class_summaries)
    markdown_text, metadata = llm_client.complete_text(
        system, user, PROMPT_VERSION_SYNTHESIS_PACKAGE_V1
    )

    # Step 4 — Mermaid validation with one retry then fallback.
    markdown_text = _validate_and_repair_mermaid(
        markdown_text, system, user, llm_client, package_fqn=package_node.fqn
    )

    # Step 5 — roll up confidence from constituent class summaries.
    confidence = _rollup_class_confidences(class_summaries)

    # Step 6 — build summary.
    classes = tuple(cs.class_fqn for cs in class_summaries)
    summary = PackageSummary(
        package_fqn=package_node.fqn,
        summary_text=markdown_text,
        classes=classes,
        confidence=confidence,
        inputs_hash=inputs_hash,
        model=metadata.model,
        prompt_version=PROMPT_VERSION_SYNTHESIS_PACKAGE_V1,
        generated_at=datetime.now(tz=UTC),
    )

    # Store.
    summary_store.put_package(inputs_hash, summary)

    logger.info(
        EVENT_SYNTHESIS_PACKAGE_COMPLETED,
        package_fqn=package_node.fqn,
        inputs_hash=inputs_hash,
        model=metadata.model,
        tokens_prompt=metadata.tokens_prompt,
        tokens_response=metadata.tokens_response,
        cost_usd=metadata.cost_usd,
        confidence=confidence.value,
    )

    return summary


def compute_package_inputs_hash(
    package_node: PackageNode,
    class_summaries: list[ClassSummary],
) -> str:
    """Compute the ``inputs_hash`` for a package per data-model.md §6.3.

    Captures:
    - Sorted ``inputs_hash`` values of the constituent class summaries.
    - Package identity: FQN, artifact (owning module coordinate).

    Args:
        package_node: the package whose identity contributes to the hash.
        class_summaries: class summaries for classes in this package.

    Returns:
        Lowercase 64-character hex SHA-256 digest.
    """
    parts: list[bytes] = []

    for h in sorted(cs.inputs_hash for cs in class_summaries):
        parts.append(h.encode())

    parts.append(package_node.fqn.encode())
    parts.append(package_node.artifact.encode())

    return hashlib.sha256(_SEP.join(parts)).hexdigest()


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _rollup_class_confidences(class_summaries: list[ClassSummary]) -> FieldConfidence:
    """Roll up class summary confidences into one package-level confidence.

    Falls back to ``LOW`` when no class summaries are available.
    """
    if not class_summaries:
        return _NO_CLASS_CONFIDENCE
    return rollup_confidence([cs.confidence for cs in class_summaries])


def _validate_and_repair_mermaid(
    markdown_text: str,
    system: str,
    user: str,
    llm_client: LLMClient,
    package_fqn: str,
) -> str:
    """Validate Mermaid blocks; retry once on failure; replace with fallback.

    Mirrors the same logic in ``class_summary._validate_and_repair_mermaid``.
    """
    validation_results = validate_markdown(markdown_text)

    if not validation_results:
        return markdown_text

    invalid_results = [(idx, res) for idx, res in validation_results if not res.is_valid]

    if not invalid_results:
        logger.debug(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            package_fqn=package_fqn,
            blocks=len(validation_results),
        )
        return markdown_text

    # One or more invalid blocks — retry with error details appended.
    retry_instructions = _build_mermaid_retry_instructions(invalid_results)  # type: ignore[arg-type]
    retry_user = f"{user}\n\n---\n\n{retry_instructions}"

    logger.info(
        EVENT_SYNTHESIS_MERMAID_RETRY,
        package_fqn=package_fqn,
        invalid_blocks=len(invalid_results),
    )

    retry_text, _retry_meta = llm_client.complete_text(
        system, retry_user, PROMPT_VERSION_SYNTHESIS_PACKAGE_V1
    )

    retry_validation = validate_markdown(retry_text)
    still_invalid = [(idx, res) for idx, res in retry_validation if not res.is_valid]

    if not still_invalid:
        logger.info(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            package_fqn=package_fqn,
            blocks=len(retry_validation),
            via_retry=True,
        )
        return retry_text

    # Still invalid — replace persistent failures with fallback note.
    logger.warning(
        EVENT_SYNTHESIS_MERMAID_FALLBACK,
        package_fqn=package_fqn,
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
