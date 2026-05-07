"""System overview synthesis — T091.

Implements ``synthesize_system_overview``: the top rung of the synthesis
cascade.  A single LLM call produces a repository-wide Markdown document that
summarises the entire codebase, its architecture, key patterns, and central
modules.

Inputs vary depending on which cascade path was taken:
  * Subsystems active (project > subsystem_threshold modules):
    ``inputs`` are subsystem summary dicts — ``{"id": <subsystem_id>,
    "confidence": <value>, "content": <summary_text>}``.
  * Subsystems inactive (small project):
    ``inputs`` are module document dicts — ``{"id": <module_coord>,
    "confidence": <value>, "content": <architecture_md_text>}``.

Output path: ``output_root/docs/system-overview.md``

Caching strategy: same sidecar-hash pattern as module_doc.py — a
``system-overview.hash`` file alongside the Markdown.  There is no
``SystemOverviewSummary`` model in ``SummaryStore``; the overview is a
one-of-a-kind document rather than a member of a typed collection.

Contract reference: ``contracts/synthesizer.md`` §Cascade order step 5.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from code_analyzer.logging_events import (
    EVENT_SYNTHESIS_MERMAID_FALLBACK,
    EVENT_SYNTHESIS_MERMAID_RETRY,
    EVENT_SYNTHESIS_MERMAID_VALIDATED,
    EVENT_SYNTHESIS_SYSTEM_OVERVIEW_COMPLETED,
    EVENT_SYNTHESIS_SYSTEM_OVERVIEW_LOOKUP_CACHED,
    EVENT_SYNTHESIS_SYSTEM_OVERVIEW_LOOKUP_FRESH,
)
from code_analyzer.synthesis.mermaid import (
    replace_block_with_fallback,
    validate_markdown,
)
from code_analyzer.synthesis.prompt_builder import (
    PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1,
    build_system_overview_prompt,
)
from code_analyzer.synthesis.writer import ensure_dir, write_markdown_with_hash

if TYPE_CHECKING:
    from code_analyzer.llm.client import LLMClient

logger = structlog.get_logger(__name__)

_SEP = b"\x00"
_DOC_FILENAME = "system-overview.md"
_HASH_SIDECAR = "system-overview.hash"

_EVENT_OVERVIEW_CACHED = EVENT_SYNTHESIS_SYSTEM_OVERVIEW_LOOKUP_CACHED
_EVENT_OVERVIEW_FRESH = EVENT_SYNTHESIS_SYSTEM_OVERVIEW_LOOKUP_FRESH


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def synthesize_system_overview(
    repo_name: str,
    repository_metadata: dict[str, str],
    inputs: list[dict[str, str]],
    full_dependency_graph: list[dict[str, str]],
    output_root: Path,
    llm_client: LLMClient,
    using_subsystems: bool = False,
) -> str:
    """Generate (or retrieve from cache) the system overview document.

    The Markdown is written to ``output_root/docs/system-overview.md``.

    Args:
        repo_name: display name of the repository, used as the document title.
        repository_metadata: key/value pairs about the repo (e.g. Java version,
            Spring Boot version, total modules).  Included verbatim in the
            prompt.
        inputs: list of input dicts, one per subsystem or module depending on
            ``using_subsystems``.  Each must have keys ``"id"``,
            ``"confidence"``, and ``"content"`` (the Markdown text).
        full_dependency_graph: list of ``{"from": ..., "to": ..., "reason": ...}``
            dicts representing all inter-module DEPENDS_ON edges.
        output_root: root of the output directory tree.
        llm_client: LLM integration point — called only on cache miss.
        using_subsystems: ``True`` when the project is above the subsystem
            threshold; controls the section label in the prompt.

    Returns:
        The Markdown content of the system overview document.
    """
    doc_dir = output_root / "docs"
    doc_path = doc_dir / _DOC_FILENAME
    hash_path = doc_dir / _HASH_SIDECAR

    # Compute inputs hash.
    inputs_hash = compute_system_overview_inputs_hash(
        repo_name, inputs, using_subsystems
    )

    # Cache check.
    if doc_path.exists() and hash_path.exists():
        stored_hash = hash_path.read_text(encoding="utf-8").strip()
        if stored_hash == inputs_hash:
            logger.info(
                _EVENT_OVERVIEW_CACHED,
                repo_name=repo_name,
                inputs_hash=inputs_hash,
            )
            return doc_path.read_text(encoding="utf-8")

    logger.info(
        _EVENT_OVERVIEW_FRESH,
        repo_name=repo_name,
        inputs_hash=inputs_hash,
        using_subsystems=using_subsystems,
    )

    # Build prompt and call LLM.
    system, user = build_system_overview_prompt(
        repo_name,
        repository_metadata,
        inputs,
        full_dependency_graph,
        using_subsystems=using_subsystems,
    )
    markdown_text, metadata = llm_client.complete_text(
        system, user, PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1
    )

    # Mermaid validation with one retry then fallback.
    markdown_text = _validate_and_repair_mermaid(
        markdown_text, system, user, llm_client, repo_name=repo_name
    )

    # Write output files atomically.
    ensure_dir(doc_dir)
    write_markdown_with_hash(doc_path, hash_path, markdown_text, inputs_hash)

    logger.info(
        EVENT_SYNTHESIS_SYSTEM_OVERVIEW_COMPLETED,
        repo_name=repo_name,
        inputs_hash=inputs_hash,
        using_subsystems=using_subsystems,
        model=metadata.model,
        tokens_prompt=metadata.tokens_prompt,
        tokens_response=metadata.tokens_response,
        cost_usd=metadata.cost_usd,
        output_path=str(doc_path),
    )

    return markdown_text


def compute_system_overview_inputs_hash(
    repo_name: str,
    inputs: list[dict[str, str]],
    using_subsystems: bool,
) -> str:
    """Compute the ``inputs_hash`` for the system overview per data-model.md §6.3.

    Captures:
    - Sorted SHA-256 digests of each input's ``"content"`` field.
    - Repo name (changes title; should invalidate cache).
    - ``using_subsystems`` flag (changes prompt structure).

    Args:
        repo_name: repository display name.
        inputs: list of ``{"id": ..., "confidence": ..., "content": ...}`` dicts.
        using_subsystems: whether subsystem level is active.

    Returns:
        Lowercase 64-character hex SHA-256 digest.
    """
    parts: list[bytes] = []

    content_hashes = sorted(
        hashlib.sha256(inp.get("content", "").encode()).hexdigest()
        for inp in inputs
    )
    for h in content_hashes:
        parts.append(h.encode())

    parts.append(repo_name.encode())
    parts.append(b"subsystems" if using_subsystems else b"modules")

    return hashlib.sha256(_SEP.join(parts)).hexdigest()


# ---------------------------------------------------------------------------
# Private helpers — Mermaid validation / repair
# ---------------------------------------------------------------------------


def _validate_and_repair_mermaid(
    markdown_text: str,
    system: str,
    user: str,
    llm_client: LLMClient,
    repo_name: str,
) -> str:
    """Validate Mermaid blocks; retry once on failure; replace with fallback."""
    validation_results = validate_markdown(markdown_text)

    if not validation_results:
        return markdown_text

    invalid_results = [(idx, res) for idx, res in validation_results if not res.is_valid]

    if not invalid_results:
        logger.debug(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            repo_name=repo_name,
            blocks=len(validation_results),
        )
        return markdown_text

    retry_instructions = _build_mermaid_retry_instructions(invalid_results)  # type: ignore[arg-type]
    retry_user = f"{user}\n\n---\n\n{retry_instructions}"

    logger.info(
        EVENT_SYNTHESIS_MERMAID_RETRY,
        repo_name=repo_name,
        invalid_blocks=len(invalid_results),
    )

    retry_text, _meta = llm_client.complete_text(
        system, retry_user, PROMPT_VERSION_SYNTHESIS_OVERVIEW_V1
    )

    retry_validation = validate_markdown(retry_text)
    still_invalid = [(idx, res) for idx, res in retry_validation if not res.is_valid]

    if not still_invalid:
        logger.info(
            EVENT_SYNTHESIS_MERMAID_VALIDATED,
            repo_name=repo_name,
            blocks=len(retry_validation),
            via_retry=True,
        )
        return retry_text

    logger.warning(
        EVENT_SYNTHESIS_MERMAID_FALLBACK,
        repo_name=repo_name,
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
