"""Auditor — automated grounding check for freshly-generated MethodSpecs.

Implements Constitution Principle III (Grounded Specifications with Confidence):
after bulk enrichment, sample a configurable fraction of freshly-generated
MethodSpecs and verify each one against the source via a second LLM call.

Aggregate results determine whether the run is PASSED / WARNED / FAILED.
Below the fail threshold, downstream synthesis refuses to run without --force.

Contract: contracts/auditor.md
FRs: FR-009 (Audit phase, 10% sampling default), FR-010 (Audit thresholds)
"""

from __future__ import annotations

import json
import math
import random
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog
from pydantic import BaseModel

from code_analyzer.graph.models import MethodNode, MethodSpec
from code_analyzer.llm.client import (
    LLMConnectionError,
    LLMRateLimitError,
    LLMSchemaValidationError,
)
from code_analyzer.logging_events import (
    EVENT_AUDIT_CONNECTION_RETRY,
    EVENT_AUDIT_METHOD_COMPLETED,
    EVENT_AUDIT_METHOD_LLM_CALL_COMPLETED,
    EVENT_AUDIT_METHOD_LLM_CALL_STARTED,
    EVENT_AUDIT_METHOD_SAMPLED,
    EVENT_AUDIT_PHASE_FINISHED,
    EVENT_AUDIT_PHASE_STARTED,
    EVENT_AUDIT_RATE_LIMIT_SLEEP,
    EVENT_AUDIT_THRESHOLD_FAIL_CROSSED,
    EVENT_AUDIT_THRESHOLD_WARN_CROSSED,
    EVENT_ERROR_AUDIT_CONNECTION_FAILED,
    EVENT_ERROR_AUDIT_MISSING_SPEC,
    EVENT_ERROR_AUDIT_RATE_LIMIT_EXHAUSTED,
    EVENT_ERROR_AUDIT_VALIDATION_FAILURE,
)
from code_analyzer.reporting.reports import (
    AuditFailureDetail,
    AuditReportData,
    FieldFinding,
    write_audit_report,
)

if TYPE_CHECKING:
    from pathlib import Path

    from code_analyzer.config import AuditConfig
    from code_analyzer.graph.source_store import SourceStore
    from code_analyzer.graph.spec_store import SpecStore
    from code_analyzer.graph.store import GraphStore
    from code_analyzer.llm.client import LLMCallMetadata, LLMClient
    from code_analyzer.reporting.cost_tracker import CostTracker

logger = structlog.get_logger(__name__)

PROMPT_VERSION_AUDIT_V1 = "audit-v1.0"

_RATE_LIMIT_SLEEP_SECONDS = 30.0
_RATE_LIMIT_MAX_RETRIES = 3
_CONNECT_BACKOFF_BASE = 2.0
_CONNECT_BACKOFF_MAX = 60.0
_CONNECT_MAX_RETRIES = 5


# ---------------------------------------------------------------------------
# LLM tool-call response models
# ---------------------------------------------------------------------------


class AuditFieldFinding(BaseModel):
    """Per-field accuracy finding returned by the LLM auditor."""

    field_name: str
    accurate: bool
    rationale: str


class AuditResult(BaseModel):
    """Top-level LLM audit response for ``submit_audit_result`` tool call."""

    accurate: bool
    field_findings: list[AuditFieldFinding] = []
    overall_rationale: str


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------


def _build_audit_system_prompt() -> str:
    schema = json.dumps(AuditResult.model_json_schema(), indent=2)
    return (
        "You are an expert Java code auditor. Your task is to verify whether "
        "a generated method specification accurately reflects the given source code.\n\n"
        "For each field in the specification, assess whether the claim is accurate "
        "based on the source code. The source includes all of: method body, method "
        "signature, annotations, and Javadoc/inline comments. Javadoc comments are "
        "authoritative documentation and claims they describe ARE verifiable. "
        "Do NOT hallucinate details not supported by any part of the source.\n\n"
        "For delegate methods (a single statement that forwards to another method), "
        "it is acceptable for the spec to describe behaviour documented in Javadoc "
        "even if that behaviour is implemented inside the delegated-to method.\n\n"
        "Respond by calling the `submit_audit_result` tool with the following schema:\n\n"
        f"```json\n{schema}\n```\n\n"
        "Accuracy criteria per field:\n"
        "- `purpose`: The one-sentence summary must correctly describe what the method does.\n"
        "- `business_logic_summary`: The paragraph must accurately summarize the logic "
        "as documented in the code (body + Javadoc).\n"
        "- `inputs`: Each stated input description must match the actual parameters and usage.\n"
        "- `outputs`: The output description must match what the method actually returns.\n"
        "- `side_effects`: Side effects (DB writes, network calls, file I/O, mutations) "
        "must match what the source code actually does.\n"
        "- `exceptions`: Only exceptions that the code can actually raise should be listed.\n\n"
        "Set `accurate=true` only if ALL provided fields are individually accurate. "
        "Set `accurate=false` if ANY field is inaccurate or significantly misleading."
    )


def _build_audit_user_prompt(
    method: MethodNode,
    spec: MethodSpec,
    source: str,
) -> str:
    lines: list[str] = [
        f"## Method: `{method.fqn}`",
        f"Class: `{method.class_fqn}`",
        f"Module: `{method.artifact}`",
        "",
        "## Source Code",
        "```java",
        source,
        "```",
        "",
        "## Specification to Audit",
        "",
    ]

    def _graded(label: str, field: object) -> str:
        if hasattr(field, "value") and hasattr(field, "confidence"):
            return f"**{label}** (confidence: {field.confidence}): {field.value}"
        return f"**{label}**: {field}"

    lines += [
        _graded("Purpose", spec.purpose),
        _graded("Business logic summary", spec.business_logic_summary),
        "",
    ]

    if spec.inputs:
        inputs_text = "; ".join(
            f"{gf.value}" for gf in spec.inputs
        )
        lines += [f"**Inputs**: {inputs_text}", ""]

    if spec.outputs is not None:
        lines += [_graded("Outputs", spec.outputs), ""]

    if spec.side_effects:
        effects_text = "; ".join(
            f"{gf.value} (confidence: {gf.confidence})" for gf in spec.side_effects
        )
        lines += [f"**Side effects**: {effects_text}", ""]

    if spec.exceptions:
        exc_text = "; ".join(f"{gf.value} (confidence: {gf.confidence})" for gf in spec.exceptions)
        lines += [f"**Exceptions**: {exc_text}", ""]

    lines += [
        "",
        "Please verify each field above against the source code and call "
        "`submit_audit_result` with your findings.",
    ]

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Sampling helpers
# ---------------------------------------------------------------------------


def _compute_seed_from_timestamp() -> int:
    """Derive a stable int seed from the current wall-clock time."""
    return int(time.time() * 1000) % (2**31)


def _sample_pool(
    pool: list[MethodNode],
    ratio: float,
    seed: int,
    re_audit: bool,
) -> list[MethodNode]:
    """Deterministically sample *pool* using *ratio* and *seed*.

    When *re_audit* is False, already-audited methods are excluded from
    the eligible pool before sampling.
    """
    eligible = pool if re_audit else [m for m in pool if m.audit_status is None]
    if not eligible:
        return []
    count = math.ceil(ratio * len(eligible))
    count = min(count, len(eligible))
    rng = random.Random(seed)  # noqa: S311 -- reproducible sampling, not cryptographic use
    return rng.sample(eligible, count)


def _spec_overall_confidence(spec: MethodSpec) -> str:
    """Return the lowest confidence level across all GradedFields.

    Used to build the confidence-accuracy crosstab in the audit report.
    """
    order = ["LOW", "MEDIUM", "HIGH"]
    levels = []
    # Collect all graded scalar fields; skip tuples (iterated separately)
    scalar_fields = [spec.purpose, spec.business_logic_summary, spec.outputs]
    tuple_fields = list(spec.inputs) + list(spec.side_effects) + list(spec.exceptions)
    for field_val in scalar_fields + tuple_fields:
        if field_val is not None and hasattr(field_val, "confidence"):
            levels.append(str(field_val.confidence).upper())

    if not levels:
        return "LOW"

    ranked = [lvl for lvl in order if lvl in levels]
    return ranked[0] if ranked else "LOW"


# ---------------------------------------------------------------------------
# Auditor
# ---------------------------------------------------------------------------


class Auditor:
    """Automated grounding check for freshly-generated MethodSpecs.

    Sampling is deterministic: the same seed always produces the same sample,
    enabling re-audit runs that cover exactly the same methods.  Tests inject
    a fixed seed via the ``_seed`` parameter.

    Args:
        graph_store: Structural graph backend.
        source_store: Content-addressed Java source store.
        spec_store: Content-addressed MethodSpec store.
        llm_client: Anthropic API adapter.
        cost_tracker: Accumulated cost and budget enforcement.
        config: Audit defaults from ``[audit]`` in ``config.toml``.
        output_dir: Directory where the audit report is written.
        _seed: Optional fixed seed for testing (bypasses timestamp derivation).
    """

    def __init__(
        self,
        graph_store: GraphStore,
        source_store: SourceStore,
        spec_store: SpecStore,
        llm_client: LLMClient,
        cost_tracker: CostTracker,
        config: AuditConfig,
        output_dir: Path | None = None,
        *,
        _seed: int | None = None,
    ) -> None:
        self._graph_store = graph_store
        self._source_store = source_store
        self._spec_store = spec_store
        self._llm_client = llm_client
        self._cost_tracker = cost_tracker
        self._config = config
        self._output_dir = output_dir
        self._seed: int = _seed if _seed is not None else _compute_seed_from_timestamp()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def audit(
        self,
        sample_pool: Iterable[MethodNode] | None = None,
        ratio: float | None = None,
        warn_threshold: float | None = None,
        fail_threshold: float | None = None,
        re_audit: bool = False,
        dry_run: bool = False,
        max_cost: float | None = None,
    ) -> AuditReportData:
        """Run the audit phase.

        Embedded mode (default of ``enrich`` command):
            ``sample_pool`` is the methods that received FRESH spec generation
            in this run.

        Standalone mode (``audit`` CLI command):
            ``sample_pool=None`` — the full SpecStore (all methods with a
            stored spec_hash) is used as the pool.

        Args:
            sample_pool: Explicit pool of MethodNodes to sample from.
                ``None`` triggers standalone mode (entire SpecStore).
            ratio: Fraction of eligible methods to sample (overrides config).
            warn_threshold: Pass-rate below which a warning is issued.
            fail_threshold: Pass-rate below which the run is FAILED.
            re_audit: When True, includes already-audited methods in the pool.
            dry_run: Compute a cost projection without making any LLM calls.
            max_cost: Hard USD budget; raises ``BudgetExceededError`` on breach.

        Returns:
            ``AuditReportData`` — the complete audit result.  Written to disk
            if ``self._output_dir`` is set and ``dry_run=False``.
        """
        effective_ratio = ratio if ratio is not None else self._config.ratio
        effective_warn = (
            warn_threshold if warn_threshold is not None else self._config.warn_threshold
        )
        effective_fail = (
            fail_threshold if fail_threshold is not None else self._config.fail_threshold
        )

        run_started_at = datetime.now(tz=UTC)

        # Resolve pool ----------------------------------------------------------
        pool_list = self._resolve_pool(sample_pool)

        logger.info(
            EVENT_AUDIT_PHASE_STARTED,
            pool_size=len(pool_list),
            ratio=effective_ratio,
            seed=self._seed,
            re_audit=re_audit,
            dry_run=dry_run,
        )

        sampled = _sample_pool(pool_list, effective_ratio, self._seed, re_audit)

        for method in sampled:
            logger.info(EVENT_AUDIT_METHOD_SAMPLED, method_fqn=method.fqn)

        # Dry-run — no LLM calls; return a projected report --------------------
        if dry_run:
            return self._dry_run_report(
                pool_list=pool_list,
                sampled=sampled,
                ratio=effective_ratio,
                warn_threshold=effective_warn,
                fail_threshold=effective_fail,
                generated_at=run_started_at,
            )

        # Per-method audit loop ------------------------------------------------
        passed_count = 0
        failed_count = 0
        skipped_count = 0
        failure_details: list[AuditFailureDetail] = []
        crosstab: dict[str, dict[str, int]] = {}

        for method in sampled:
            outcome = self._audit_method(method, max_cost)
            if outcome is None:
                # Skipped (missing spec or validation failure)
                skipped_count += 1
                continue

            result, spec = outcome
            confidence = _spec_overall_confidence(spec)

            if result.accurate:
                passed_count += 1
                crosstab.setdefault(confidence, {"passed": 0, "failed": 0})
                crosstab[confidence]["passed"] += 1
            else:
                failed_count += 1
                crosstab.setdefault(confidence, {"passed": 0, "failed": 0})
                crosstab[confidence]["failed"] += 1
                failure_details.append(
                    AuditFailureDetail(
                        method_fqn=method.fqn,
                        overall_rationale=result.overall_rationale,
                        field_findings=[
                            FieldFinding(
                                field_name=ff.field_name,
                                accurate=ff.accurate,
                                rationale=ff.rationale,
                            )
                            for ff in result.field_findings
                        ],
                    )
                )
                # Persist audit rationale on the spec (§contract per-method step 6)
                self._write_audit_rationale_to_spec(method, spec, result)

            logger.info(
                EVENT_AUDIT_METHOD_COMPLETED,
                method_fqn=method.fqn,
                accurate=result.accurate,
                cost_usd=self._cost_tracker.total_usd(),
            )

        # Aggregate threshold logic (T070b) ------------------------------------
        total_audited = passed_count + failed_count
        classification, pass_rate = self._classify(
            total_audited=total_audited,
            passed_count=passed_count,
            warn_threshold=effective_warn,
            fail_threshold=effective_fail,
        )

        logger.info(
            EVENT_AUDIT_PHASE_FINISHED,
            total_audited=total_audited,
            passed=passed_count,
            failed=failed_count,
            skipped=skipped_count,
            pass_rate=pass_rate,
            classification=classification,
        )

        report_data = AuditReportData(
            generated_at=run_started_at,
            total_audited=total_audited,
            passed_count=passed_count,
            failed_count=failed_count,
            pass_rate=pass_rate,
            classification=classification,
            sampling_ratio=effective_ratio,
            sampling_seed=self._seed,
            sample_pool_size=len(pool_list),
            warn_threshold=effective_warn,
            fail_threshold=effective_fail,
            failure_details=failure_details,
            confidence_accuracy_crosstab=crosstab,
        )

        if self._output_dir is not None:
            write_audit_report(report_data, self._output_dir)

        return report_data

    # ------------------------------------------------------------------
    # Private helpers — pool resolution
    # ------------------------------------------------------------------

    def _resolve_pool(self, sample_pool: Iterable[MethodNode] | None) -> list[MethodNode]:
        """Return the full pool of MethodNodes eligible for sampling.

        Embedded mode: *sample_pool* provided — use as-is.
        Standalone mode: *sample_pool* is None — all MethodNodes with
        a stored spec_hash are included.
        """
        if sample_pool is not None:
            return list(sample_pool)

        # Standalone: iterate graph for all methods with spec_hash set
        pool: list[MethodNode] = []
        for node in self._graph_store.get_nodes_by_kind("MethodNode"):
            if isinstance(node, MethodNode) and node.spec_hash is not None:
                pool.append(node)
        return pool

    # ------------------------------------------------------------------
    # Private helpers — per-method audit (T070a)
    # ------------------------------------------------------------------

    def _audit_method(
        self,
        method: MethodNode,
        max_cost: float | None,
    ) -> tuple[AuditResult, MethodSpec] | None:
        """Run the LLM audit for a single method.

        Returns:
            ``(AuditResult, MethodSpec)`` on success.
            ``None`` when the method is skipped (missing spec or validation
            failure after LLM retry exhausted).
        """
        # Validate spec exists
        if method.spec_hash is None or not self._spec_store.has(method.spec_hash):
            logger.warning(
                EVENT_ERROR_AUDIT_MISSING_SPEC,
                method_fqn=method.fqn,
                spec_hash=method.spec_hash,
            )
            return None

        spec = self._spec_store.get(method.spec_hash)

        # Retrieve source by looking up the ClassNode for its source_hash
        try:
            from code_analyzer.graph.models import ClassNode

            class_node = self._graph_store.get_node(method.class_fqn)
            if not isinstance(class_node, ClassNode):
                raise KeyError(method.class_fqn)
            # Abstract / interface methods have no body (source_start_line=-1).
            # Fall back to the full class file so the audit LLM has context.
            if method.source_start_line < 1:
                source = self._source_store.get_file(class_node.source_hash)
            else:
                # Extend the window upward to include the method signature and
                # any annotations above the body start line.  jQAssistant's
                # firstLineNumber points to the first line of the *body*, not
                # the declaration, so without this the audit LLM only sees the
                # body and cannot verify annotation- or signature-related claims.
                _SIGNATURE_CONTEXT_LINES = 10
                context_start = max(
                    1, method.source_start_line - _SIGNATURE_CONTEXT_LINES
                )
                source = self._source_store.get_method_source(
                    class_node.source_hash,
                    context_start,
                    method.source_end_line,
                )
        except KeyError:
            logger.warning(
                EVENT_ERROR_AUDIT_MISSING_SPEC,
                method_fqn=method.fqn,
                reason="source_not_found",
            )
            return None

        system_prompt = _build_audit_system_prompt()
        user_prompt = _build_audit_user_prompt(method, spec, source)

        logger.info(
            EVENT_AUDIT_METHOD_LLM_CALL_STARTED,
            method_fqn=method.fqn,
        )

        result = self._call_llm_with_retries(method, system_prompt, user_prompt, max_cost)
        if result is None:
            return None

        audit_result, metadata = result

        self._cost_tracker.add_call(metadata)

        logger.info(
            EVENT_AUDIT_METHOD_LLM_CALL_COMPLETED,
            method_fqn=method.fqn,
            tokens_prompt=metadata.tokens_prompt,
            tokens_response=metadata.tokens_response,
            cost_usd=metadata.cost_usd,
        )

        # Update graph node audit_status
        updated_method = method.model_copy(
            update={"audit_status": "passed" if audit_result.accurate else "failed"}
        )
        self._graph_store.update_node(updated_method)

        return audit_result, spec

    def _call_llm_with_retries(
        self,
        method: MethodNode,
        system_prompt: str,
        user_prompt: str,
        max_cost: float | None,
    ) -> tuple[AuditResult, LLMCallMetadata] | None:
        """Call LLM with retry logic for rate-limits and transient errors.

        Returns ``(AuditResult, LLMCallMetadata)`` or ``None`` on skip.
        """
        from code_analyzer.enrichment.enricher import BudgetExceededError

        if max_cost is not None and self._cost_tracker.total_usd() >= max_cost:
            raise BudgetExceededError(
                f"Audit budget ${max_cost:.4f} exceeded at "
                f"${self._cost_tracker.total_usd():.4f}",
                partial_report=None,
            )

        rate_retries = 0
        connect_retries = 0
        backoff = _CONNECT_BACKOFF_BASE

        while True:
            try:
                return self._llm_client.complete_with_tool(
                    system=system_prompt,
                    user=user_prompt,
                    tool_name="submit_audit_result",
                    tool_input_schema=AuditResult.model_json_schema(),
                    response_model=AuditResult,
                    prompt_version=PROMPT_VERSION_AUDIT_V1,
                )

            except LLMSchemaValidationError:
                logger.error(
                    EVENT_ERROR_AUDIT_VALIDATION_FAILURE,
                    method_fqn=method.fqn,
                )
                return None

            except LLMRateLimitError:
                rate_retries += 1
                if rate_retries > _RATE_LIMIT_MAX_RETRIES:
                    logger.error(
                        EVENT_ERROR_AUDIT_RATE_LIMIT_EXHAUSTED,
                        method_fqn=method.fqn,
                    )
                    raise
                logger.warning(
                    EVENT_AUDIT_RATE_LIMIT_SLEEP,
                    method_fqn=method.fqn,
                    sleep_seconds=_RATE_LIMIT_SLEEP_SECONDS,
                    attempt=rate_retries,
                )
                time.sleep(_RATE_LIMIT_SLEEP_SECONDS)

            except LLMConnectionError:
                connect_retries += 1
                if connect_retries > _CONNECT_MAX_RETRIES:
                    logger.error(
                        EVENT_ERROR_AUDIT_CONNECTION_FAILED,
                        method_fqn=method.fqn,
                        attempts=connect_retries,
                    )
                    raise
                logger.warning(
                    EVENT_AUDIT_CONNECTION_RETRY,
                    method_fqn=method.fqn,
                    attempt=connect_retries,
                    backoff_seconds=backoff,
                )
                time.sleep(backoff)
                backoff = min(backoff * 2, _CONNECT_BACKOFF_MAX)

    def _write_audit_rationale_to_spec(
        self,
        method: MethodNode,
        spec: MethodSpec,
        result: AuditResult,
    ) -> None:
        """Persist audit rationale onto the failed spec in the SpecStore."""
        updated_spec = MethodSpec.model_validate(
            {
                **spec.model_dump(),
                "audit_status": "failed",
                "audit_rationale": result.overall_rationale,
            }
        )
        try:
            self._spec_store.put(spec.spec_hash, updated_spec)
        except Exception:  # noqa: BLE001 -- spec store write is best-effort; audit result is still recorded on the graph node
            logger.warning(
                EVENT_ERROR_AUDIT_VALIDATION_FAILURE,
                method_fqn=method.fqn,
                reason="spec_rationale_write_failed",
            )

    # ------------------------------------------------------------------
    # Private helpers — aggregate threshold logic (T070b)
    # ------------------------------------------------------------------

    def _classify(
        self,
        total_audited: int,
        passed_count: int,
        warn_threshold: float,
        fail_threshold: float,
    ) -> tuple[str, float]:
        """Compute pass_rate and classification.

        Returns:
            ``(classification, pass_rate)`` where classification is one of
            ``"PASSED"``, ``"WARNED"``, ``"FAILED"``, ``"N/A"``.
            ``pass_rate`` is -1.0 when N/A (zero audited specs).
        """
        if total_audited == 0:
            logger.warning(
                EVENT_AUDIT_PHASE_FINISHED,
                note="zero_audited_specs",
                classification="N/A",
            )
            return "N/A", -1.0

        pass_rate = passed_count / total_audited

        if pass_rate >= warn_threshold:
            classification = "PASSED"
        elif pass_rate >= fail_threshold:
            classification = "WARNED"
            logger.warning(
                EVENT_AUDIT_THRESHOLD_WARN_CROSSED,
                pass_rate=pass_rate,
                warn_threshold=warn_threshold,
            )
        else:
            classification = "FAILED"
            logger.error(
                EVENT_AUDIT_THRESHOLD_FAIL_CROSSED,
                pass_rate=pass_rate,
                fail_threshold=fail_threshold,
            )

        return classification, pass_rate

    # ------------------------------------------------------------------
    # Private helpers — dry-run projection (T070b)
    # ------------------------------------------------------------------

    def _dry_run_report(
        self,
        pool_list: list[MethodNode],
        sampled: list[MethodNode],
        ratio: float,
        warn_threshold: float,
        fail_threshold: float,
        generated_at: datetime,
    ) -> AuditReportData:
        """Return a projected AuditReportData without making LLM calls."""
        return AuditReportData(
            generated_at=generated_at,
            total_audited=0,
            passed_count=0,
            failed_count=0,
            pass_rate=-1.0,
            classification="N/A",
            sampling_ratio=ratio,
            sampling_seed=self._seed,
            sample_pool_size=len(pool_list),
            warn_threshold=warn_threshold,
            fail_threshold=fail_threshold,
            failure_details=[],
            confidence_accuracy_crosstab={},
        )
