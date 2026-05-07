"""Class summary synthesis — T087.

Implements ``synthesize_class``: the lowest rung of the synthesis cascade.

For each class the synthesizer visits:
  1. Collect the enriched ``MethodSpec`` objects for that class.
  2. Compute ``inputs_hash`` per data-model.md §6.3 — a recursive SHA-256
     over sorted spec hashes plus class identity fields.
  3. Cache check: if ``summary_store.has_class(inputs_hash)`` the class was
     already synthesized on the same inputs.  Return the cached summary
     (zero LLM calls — FR-019 idempotence).
  4. Cache miss: build the class-level synthesis prompt via
     ``build_class_prompt``, call the LLM for free-form Markdown, validate
     Mermaid blocks, optionally retry once on failure, and replace
     persistently-invalid blocks with the §11.6 fallback note.
  5. Roll up confidence from constituent spec confidences (data-model.md §7).
  6. Build and store a ``ClassSummary``.

Contract reference: ``contracts/synthesizer.md`` §Cascade order step 1.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog

from code_analyzer.graph.models import (
    ClassNode,
    ClassSummary,
    FieldConfidence,
    MethodSpec,
)
from code_analyzer.graph.summary_store import rollup_confidence
from code_analyzer.logging_events import (
    EVENT_SYNTHESIS_CLASS_COMPLETED,
    EVENT_SYNTHESIS_CLASS_LOOKUP_CACHED,
    EVENT_SYNTHESIS_CLASS_LOOKUP_FRESH,
    EVENT_SYNTHESIS_CLASS_SPEC_LOAD_ERROR,
    EVENT_SYNTHESIS_MERMAID_FALLBACK,
    EVENT_SYNTHESIS_MERMAID_RETRY,
    EVENT_SYNTHESIS_MERMAID_VALIDATED,
)
from code_analyzer.synthesis.mermaid import (
    replace_block_with_fallback,
    validate_markdown,
)
from code_analyzer.synthesis.prompt_builder import (
    PROMPT_VERSION_SYNTHESIS_CLASS_V1,
    build_class_prompt,
)

if TYPE_CHECKING:
    from code_analyzer.graph.spec_store import SpecStore
    from code_analyzer.graph.store import GraphStore
    from code_analyzer.graph.summary_store import SummaryStore
    from code_analyzer.llm.client import LLMClient

logger = structlog.get_logger(__name__)

# Null-byte separator used when concatenating hash inputs (data-model.md §6.3).
_SEP = b"\x00"

# Fallback confidence for classes with no enriched method specs.
_NO_SPEC_CONFIDENCE = FieldConfidence.LOW


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def synthesize_class(
    class_node: ClassNode,
    graph_store: GraphStore,
    spec_store: SpecStore,
    summary_store: SummaryStore,
    llm_client: LLMClient,
) -> ClassSummary:
    """Generate (or retrieve from cache) a ``ClassSummary`` for *class_node*.

    Steps:
      1. Collect enriched ``MethodSpec`` objects for the class.
      2. Compute ``inputs_hash``.
      3. Return the cached ``ClassSummary`` on cache hit (zero LLM calls).
      4. On cache miss: build prompt, call LLM, validate / repair Mermaid,
         build summary, store, and return.

    Args:
        class_node: the class to synthesize.
        graph_store: structural graph — queried for class methods and callees.
        spec_store: enrichment output — queried to load method specs.
        summary_store: synthesis output — cache read/write for class summaries.
        llm_client: LLM integration point — called only on cache miss.

    Returns:
        A ``ClassSummary`` with ``inputs_hash`` set; either loaded from cache
        or freshly generated.
    """
    # Step 1 — collect enriched specs for this class.
    specs = _collect_specs(class_node, graph_store, spec_store)
    spec_hashes = [s.spec_hash for s in specs]

    # Step 2 — inputs hash (cache key).
    inputs_hash = compute_class_inputs_hash(class_node, spec_hashes)

    # Step 3 — cache check.
    if summary_store.has_class(inputs_hash):
        logger.info(
            EVENT_SYNTHESIS_CLASS_LOOKUP_CACHED,
            class_fqn=class_node.fqn,
            inputs_hash=inputs_hash,
        )
        return summary_store.get_class(inputs_hash)

    logger.info(
        EVENT_SYNTHESIS_CLASS_LOOKUP_FRESH,
        class_fqn=class_node.fqn,
        inputs_hash=inputs_hash,
    )

    # Step 4 — build prompt and call LLM.
    system, user = build_class_prompt(class_node, specs)
    markdown_text, metadata = llm_client.complete_text(
        system, user, PROMPT_VERSION_SYNTHESIS_CLASS_V1
    )

    # Step 4b — Mermaid validation with one retry then fallback.
    markdown_text = _validate_and_repair_mermaid(
        markdown_text, system, user, llm_client, class_fqn=class_node.fqn
    )

    # Step 5 — roll up confidence from constituent specs.
    confidence = _rollup_spec_confidences(specs)

    # Step 6 — extract structured lists from the class for the summary.
    public_methods = tuple(
        m.id
        for m in graph_store.get_methods_in_class(class_node.fqn)
        if m.visibility == "public" and not m.is_generated and not m.is_trivial
    )
    dependencies = tuple(_extract_dependencies(class_node, graph_store))

    # Step 7 — build summary.
    summary = ClassSummary(
        class_fqn=class_node.fqn,
        summary_text=markdown_text,
        public_methods=public_methods,
        dependencies=dependencies,
        confidence=confidence,
        inputs_hash=inputs_hash,
        model=metadata.model,
        prompt_version=PROMPT_VERSION_SYNTHESIS_CLASS_V1,
        generated_at=datetime.now(tz=UTC),
    )

    # Store.
    summary_store.put_class(inputs_hash, summary)

    logger.info(
        EVENT_SYNTHESIS_CLASS_COMPLETED,
        class_fqn=class_node.fqn,
        inputs_hash=inputs_hash,
        model=metadata.model,
        tokens_prompt=metadata.tokens_prompt,
        tokens_response=metadata.tokens_response,
        cost_usd=metadata.cost_usd,
        confidence=confidence.value,
    )

    return summary


def compute_class_inputs_hash(
    class_node: ClassNode, spec_hashes: list[str]
) -> str:
    """Compute the ``inputs_hash`` for a class per data-model.md §6.3.

    The hash captures everything the class summary depends on:
    - Sorted spec hashes of enriched methods (method-source content).
    - Class identity: FQN, stereotype, annotations, extends, implements.

    Changing any of these invalidates the cache entry and forces re-synthesis.

    Args:
        class_node: the class whose identity fields contribute to the hash.
        spec_hashes: list of ``spec_hash`` values from enriched methods.

    Returns:
        Lowercase 64-character hex SHA-256 digest.
    """
    parts: list[bytes] = []

    # Sorted spec hashes (method-source addresses).
    for h in sorted(spec_hashes):
        parts.append(h.encode())

    # Class identity fields — order matches data-model.md §6.3.
    parts.append(class_node.fqn.encode())
    parts.append((class_node.stereotype or "").encode())

    for ann_fqn in sorted(a.fqn for a in class_node.annotations):
        parts.append(ann_fqn.encode())

    parts.append((class_node.extends or "").encode())

    for impl in sorted(class_node.implements):
        parts.append(impl.encode())

    return hashlib.sha256(_SEP.join(parts)).hexdigest()


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _collect_specs(
    class_node: ClassNode,
    graph_store: GraphStore,
    spec_store: SpecStore,
) -> list[MethodSpec]:
    """Return the ``MethodSpec`` objects for enriched methods in *class_node*.

    Methods with ``spec_hash=None`` (generated, trivial, or unenriched) are
    silently skipped — they contribute no grounding to the class summary.
    """
    specs: list[MethodSpec] = []
    for method in graph_store.get_methods_in_class(class_node.fqn):
        if method.spec_hash is not None and spec_store.has(method.spec_hash):
            try:
                spec = spec_store.get(method.spec_hash)
                specs.append(spec)
            except Exception:  # noqa: BLE001 -- spec_store.get may raise any store error; logged and skipped so synthesis continues with remaining specs
                logger.warning(
                    EVENT_SYNTHESIS_CLASS_SPEC_LOAD_ERROR,
                    class_fqn=class_node.fqn,
                    method_id=method.id,
                    spec_hash=method.spec_hash,
                )
    return specs


def _spec_overall_confidence(spec: MethodSpec) -> FieldConfidence:
    """Roll up all GradedField confidences in a ``MethodSpec`` to one value.

    The minimum set is {purpose, outputs, business_logic_summary} (always
    present); inputs, side_effects, and exceptions are included when non-empty.
    """
    confidences: list[FieldConfidence] = [
        spec.purpose.confidence,
        spec.outputs.confidence,
        spec.business_logic_summary.confidence,
    ]
    confidences.extend(inp.confidence for inp in spec.inputs)
    confidences.extend(se.confidence for se in spec.side_effects)
    confidences.extend(ex.confidence for ex in spec.exceptions)
    return rollup_confidence(confidences)


def _rollup_spec_confidences(specs: list[MethodSpec]) -> FieldConfidence:
    """Compute the class-level confidence from constituent method specs.

    Falls back to ``LOW`` when no enriched specs are available (no grounding
    data → claims in the summary are speculative at best).
    """
    if not specs:
        return _NO_SPEC_CONFIDENCE
    per_spec = [_spec_overall_confidence(s) for s in specs]
    return rollup_confidence(per_spec)


def _extract_dependencies(
    class_node: ClassNode,
    graph_store: GraphStore,
) -> list[str]:
    """Return a deduplicated list of class FQNs that *class_node* depends on.

    Combines:
    - Superclass (``extends``).
    - Implemented interfaces (``implements``).
    - Class FQNs of callees reached via INVOKES edges from this class's methods.
    """
    deps: set[str] = set()

    if class_node.extends:
        deps.add(class_node.extends)
    deps.update(class_node.implements)

    for method in graph_store.get_methods_in_class(class_node.fqn):
        for callee in graph_store.get_callees(method.id):
            if callee.class_fqn != class_node.fqn:
                deps.add(callee.class_fqn)

    return sorted(deps)


def _validate_and_repair_mermaid(
    markdown_text: str,
    system: str,
    user: str,
    llm_client: LLMClient,
    class_fqn: str,
) -> str:
    """Validate Mermaid blocks; retry once on failure; replace with fallback.

    Per mermaid-validator.md §Retry-and-fallback flow:
      1. Validate each block in the LLM response.
      2. If any block is invalid, retry the LLM call once with the validator
         error appended to the user prompt.
      3. After retry, re-validate.  Any block still invalid is replaced by
         the §11.6 fallback note.

    Args:
        markdown_text: the raw Markdown returned by the first LLM call.
        system: the system prompt (unchanged for retry).
        user: the original user prompt (extended for retry).
        llm_client: used for the retry call.
        class_fqn: used for log context only.

    Returns:
        The (possibly repaired) Markdown string.
    """
    validation_results = validate_markdown(markdown_text)

    if not validation_results:
        # No Mermaid blocks at all — nothing to validate.
        return markdown_text

    invalid_results = [(idx, res) for idx, res in validation_results if not res.is_valid]

    if not invalid_results:
        logger.debug(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            class_fqn=class_fqn,
            blocks=len(validation_results),
        )
        return markdown_text

    # One or more invalid blocks — build a retry prompt.
    retry_instructions = _build_mermaid_retry_instructions(invalid_results)  # type: ignore[arg-type]
    retry_user = f"{user}\n\n---\n\n{retry_instructions}"

    logger.info(
        EVENT_SYNTHESIS_MERMAID_RETRY,
        class_fqn=class_fqn,
        invalid_blocks=len(invalid_results),
    )

    retry_text, _retry_meta = llm_client.complete_text(
        system, retry_user, PROMPT_VERSION_SYNTHESIS_CLASS_V1
    )

    # Re-validate the retried response.
    retry_validation = validate_markdown(retry_text)
    still_invalid = [(idx, res) for idx, res in retry_validation if not res.is_valid]

    if not still_invalid:
        logger.info(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            class_fqn=class_fqn,
            blocks=len(retry_validation),
            via_retry=True,
        )
        return retry_text

    # Still invalid after retry — replace persistent failures with fallback note.
    logger.warning(
        EVENT_SYNTHESIS_MERMAID_FALLBACK,
        class_fqn=class_fqn,
        fallback_blocks=len(still_invalid),
    )
    repaired = retry_text
    # Replace in reverse index order so earlier block offsets stay valid.
    for idx, res in sorted(still_invalid, key=lambda t: t[0], reverse=True):
        repaired = replace_block_with_fallback(repaired, idx, res.errors)
    return repaired


def _build_mermaid_retry_instructions(
    invalid_results: list[tuple[int, object]],
) -> str:
    """Build the retry instruction text injected after the original user prompt."""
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
