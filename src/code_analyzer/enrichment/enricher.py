"""Enrichment stage main loop — T068a / T068b / T068c.

T068a — Core ``Enricher`` class.
    Implements the cached / rebound / fresh decision per ``contracts/enricher.md
    §Cached/rebound/fresh decision``:

    1. Compute ``current_spec_hash = SHA-256(get_method_source(...).encode())``.
    2. CACHED  — ``m.spec_hash == current_spec_hash`` AND spec already in store.
    3. REBOUND — spec for ``current_spec_hash`` exists (byte-identical sibling).
    4. FRESH   — call the LLM, write spec, update node.

    Error handling per contract: schema validation → log + skip; rate-limit →
    sleep + one retry; connection error → exponential backoff × 3; auth error →
    abort immediately; missing source_hash → skip + log.

T068b — Cost guardrail + flag handling.
    ``max_cost`` pre-call check raises ``BudgetExceededError`` with partial work
    preserved.  ``dry_run=True`` classifies methods but makes zero LLM calls and
    returns a cost projection.  ``force=True`` promotes every method to FRESH.

T068c — Rich progress bar.
    Shows CACHED/REBOUND/FRESH counters, running USD cost, and ETA.  Updated
    every method (LLM latency makes per-method updates invisible to the user).
"""

from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)

from code_analyzer.enrichment.prompt_builder import (
    PROMPT_VERSION_ENRICHMENT_V1,
    build_enrichment_prompt,
)
from code_analyzer.enrichment.walker import walk_methods
from code_analyzer.graph.models import ClassNode, FieldConfidence, MethodNode, MethodSpec
from code_analyzer.llm.client import (
    LLMAuthError,
    LLMConnectionError,
    LLMRateLimitError,
    LLMSchemaValidationError,
)
from code_analyzer.logging_events import (
    EVENT_COST_BUDGET_EXCEEDED,
    EVENT_ENRICHMENT_CONNECTION_RETRY,
    EVENT_ENRICHMENT_FORCE_REGENERATE,
    EVENT_ENRICHMENT_METHOD_COMPLETED,
    EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED,
    EVENT_ENRICHMENT_METHOD_LLM_CALL_STARTED,
    EVENT_ENRICHMENT_METHOD_LOOKUP_CACHED,
    EVENT_ENRICHMENT_METHOD_LOOKUP_FRESH,
    EVENT_ENRICHMENT_METHOD_LOOKUP_REBOUND,
    EVENT_ENRICHMENT_RATE_LIMIT_SLEEP,
    EVENT_ENRICHMENT_RUN_FINISHED,
    EVENT_ENRICHMENT_RUN_STARTED,
    EVENT_ENRICHMENT_WALKER_STARTED,
    EVENT_ERROR_ENRICHMENT_CONNECTION_FAILED,
    EVENT_ERROR_ENRICHMENT_MISSING_SOURCE,
    EVENT_ERROR_ENRICHMENT_RATE_LIMIT_EXHAUSTED,
    EVENT_ERROR_ENRICHMENT_VALIDATION,
)
from code_analyzer.reporting.cost_tracker import project_enrichment_cost
from code_analyzer.reporting.reports import (
    CostProjectionData,
    EnrichmentFailure,
    EnrichmentReportData,
    ModuleEnrichmentBreakdown,
)

if TYPE_CHECKING:
    from rich.progress import TaskID

    from code_analyzer.config import CostConfig, CostPricing, EnrichmentConfig, TokenEstimate
    from code_analyzer.graph.source_store import SourceStore
    from code_analyzer.graph.spec_store import SpecStore
    from code_analyzer.graph.store import GraphStore
    from code_analyzer.llm.client import LLMCallMetadata, LLMClient
    from code_analyzer.reporting.cost_tracker import CostTracker

logger = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# BudgetExceededError
# ---------------------------------------------------------------------------

_DEFAULT_RATE_LIMIT_SLEEP_S = 60.0
_MAX_CONNECTION_RETRIES = 3
_BACKOFF_BASE_S = 1.0


class BudgetExceededError(Exception):
    """Raised when the cost guardrail fires before a planned LLM call.

    ``partial_report`` contains the ``EnrichmentReportData`` built so far;
    all completed graph writes have been committed (FR-025 / SC-011).

    ``methods_remaining`` is the count of methods that would have been
    processed if the budget had not been hit.
    """

    def __init__(
        self,
        message: str,
        partial_report: EnrichmentReportData | None = None,
        methods_remaining: int = 0,
    ) -> None:
        super().__init__(message)
        self.partial_report = partial_report
        self.methods_remaining = methods_remaining


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _compute_spec_hash(source: str) -> str:
    """SHA-256 of the method source bytes (UTF-8 encoded)."""
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def _collect_confidence_counts(
    spec: MethodSpec, dist: dict[str, int]
) -> None:
    """Tally HIGH / MEDIUM / LOW counts from a MethodSpec into *dist*."""
    graded_fields: list[FieldConfidence] = [
        spec.purpose.confidence,
        spec.outputs.confidence,
        spec.business_logic_summary.confidence,
    ]
    for inp in spec.inputs:
        graded_fields.append(inp.confidence)
    for se in spec.side_effects:
        graded_fields.append(se.confidence)
    for exc in spec.exceptions:
        graded_fields.append(exc.confidence)

    for conf in graded_fields:
        key = conf.name  # "HIGH", "MEDIUM", or "LOW"
        dist[key] = dist.get(key, 0) + 1


def _commit_if_possible(graph_store: GraphStore) -> None:
    """Flush in-memory writes to disk for file-backed stores.

    Neo4jGraphStore writes are immediate (no commit needed).  JsonGraphStore
    buffers everything until ``commit()`` is called.  This helper calls
    ``commit()`` when the store supports it, satisfying the contract requirement
    that partial work is persisted on budget exceeded / abort (FR-025 SC-011).
    """
    if hasattr(graph_store, "commit"):
        graph_store.commit()


def _avg_call_cost(cost_tracker: CostTracker, fresh_count: int) -> float:
    """Return the average cost-per-LLM-call so far (0 if no calls yet)."""
    if fresh_count == 0:
        return 0.0
    return cost_tracker.total_usd() / fresh_count


# ---------------------------------------------------------------------------
# Enricher
# ---------------------------------------------------------------------------


class Enricher:
    """Enrichment stage main loop.

    Args:
        graph_store:   Structural graph backend (Constitution Hard Gate II).
        source_store:  Content-addressed store for raw Java source files.
        spec_store:    Content-addressed store for ``MethodSpec`` objects.
        llm_client:    Single LLM integration point.
        cost_tracker:  Accumulates call telemetry and enforces hard budget cap.
        config:        Enrichment-stage settings (prompt_version, etc.).
        cost_config:   Pricing and token estimates for ``project_cost`` /
                       dry-run projections.  When ``None``, default config
                       values are used.
    """

    def __init__(
        self,
        graph_store: GraphStore,
        source_store: SourceStore,
        spec_store: SpecStore,
        llm_client: LLMClient,
        cost_tracker: CostTracker,
        config: EnrichmentConfig,
        cost_config: CostConfig | None = None,
    ) -> None:
        self._graph_store = graph_store
        self._source_store = source_store
        self._spec_store = spec_store
        self._llm_client = llm_client
        self._cost_tracker = cost_tracker
        self._config = config
        self._cost_config = cost_config

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def enrich(
        self,
        dry_run: bool = False,
        max_cost: float | None = None,
        module_filter: str | None = None,
        force: bool = False,
    ) -> EnrichmentReportData:
        """Run enrichment over the graph.

        Args:
            dry_run:       When ``True``, classifies all methods but makes zero
                           LLM calls.  Returns ``EnrichmentReportData`` with
                           ``projected_cost_usd`` populated.
            max_cost:      Hard USD budget cap.  Before each FRESH LLM call the
                           enricher checks the running total; if a call would
                           exceed this value, ``BudgetExceededError`` is raised.
            module_filter: Substring filter applied to ``method.artifact``.
                           Cross-module callees still appear in prompts.
            force:         When ``True``, all non-trivial non-generated methods
                           are treated as FRESH (cache and rebind skipped).

        Returns:
            ``EnrichmentReportData`` — includes counters, per-module
            breakdown, failures, and cost totals.  For ``dry_run=True``,
            ``projected_cost_usd`` is set and all LLM-related counters are
            zero.

        Raises:
            BudgetExceededError: Budget cap exceeded before all FRESH methods
                were processed.  ``partial_report`` carries completed work.
            LLMAuthError:        Authentication failure — abort immediately.
            LLMConnectionError:  Persistent network failure after 3 retries.
        """
        started_at = datetime.now(tz=UTC)

        if force:
            logger.info(EVENT_ENRICHMENT_FORCE_REGENERATE, module_filter=module_filter)

        logger.info(
            EVENT_ENRICHMENT_RUN_STARTED,
            dry_run=dry_run,
            max_cost=max_cost,
            module_filter=module_filter,
            force=force,
        )

        logger.info(EVENT_ENRICHMENT_WALKER_STARTED, module_filter=module_filter)
        methods = list(walk_methods(self._graph_store, module_filter))
        total = len(methods)

        # Per-run accumulators
        cached = rebound = fresh = 0
        fresh_method_ids: list[str] = []
        failures: list[EnrichmentFailure] = []
        module_breakdown: dict[str, ModuleEnrichmentBreakdown] = {}
        confidence_dist: dict[str, int] = {}
        total_tokens_prompt = total_tokens_response = 0
        total_cost_usd = 0.0

        def _get_or_create_module_stat(artifact: str) -> ModuleEnrichmentBreakdown:
            if artifact not in module_breakdown:
                module_breakdown[artifact] = ModuleEnrichmentBreakdown(
                    module_id=artifact,
                    total_methods=0,
                )
            return module_breakdown[artifact]

        progress, task_id, stats_task_id = _make_progress_bar(total, dry_run=dry_run)
        with progress:
            for idx, method in enumerate(methods):
                mod_stat = _get_or_create_module_stat(method.artifact)
                mod_stat.total_methods += 1

                # --- Compute current spec hash ---
                current_spec_hash = self._compute_method_spec_hash(method, failures)
                if current_spec_hash is None:
                    progress.advance(task_id)
                    _update_stats_task(
                        progress, stats_task_id, cached, rebound, fresh, total_cost_usd
                    )
                    continue

                # --- Classify: CACHED / REBOUND / FRESH ---
                classification = self._classify(method, current_spec_hash, force)

                if classification == "CACHED":
                    cached += 1
                    mod_stat.cached += 1
                    logger.debug(
                        EVENT_ENRICHMENT_METHOD_LOOKUP_CACHED,
                        method_fqn=method.fqn,
                    )
                    progress.advance(task_id)
                    _update_stats_task(
                        progress, stats_task_id, cached, rebound, fresh, total_cost_usd
                    )
                    continue

                if classification == "REBOUND":
                    # Update the graph node to point to the existing spec
                    updated = MethodNode(**{**method.model_dump(), "spec_hash": current_spec_hash})
                    self._graph_store.update_node(updated)
                    rebound += 1
                    mod_stat.rebound += 1
                    logger.debug(
                        EVENT_ENRICHMENT_METHOD_LOOKUP_REBOUND,
                        method_fqn=method.fqn,
                        spec_hash=current_spec_hash,
                    )
                    progress.advance(task_id)
                    _update_stats_task(
                        progress, stats_task_id, cached, rebound, fresh, total_cost_usd
                    )
                    continue

                # --- FRESH ---
                logger.debug(
                    EVENT_ENRICHMENT_METHOD_LOOKUP_FRESH,
                    method_fqn=method.fqn,
                )

                if dry_run:
                    # Classify only — no LLM call
                    fresh += 1
                    mod_stat.fresh += 1
                    progress.advance(task_id)
                    _update_stats_task(
                        progress, stats_task_id, cached, rebound, fresh, total_cost_usd
                    )
                    continue

                # --- Budget check before LLM call ---
                if max_cost is not None:
                    avg_cost = _avg_call_cost(self._cost_tracker, fresh)
                    if self._cost_tracker.total_usd() + avg_cost > max_cost:
                        logger.warning(
                            EVENT_COST_BUDGET_EXCEEDED,
                            total_usd=self._cost_tracker.total_usd(),
                            max_usd=max_cost,
                            methods_remaining=total - idx,
                        )
                        _commit_if_possible(self._graph_store)
                        partial_report = self._build_report(
                            started_at=started_at,
                            total=total,
                            cached=cached,
                            rebound=rebound,
                            fresh=fresh,
                            fresh_method_ids=fresh_method_ids,
                            failures=failures,
                            module_breakdown=module_breakdown,
                            confidence_dist=confidence_dist,
                            total_tokens_prompt=total_tokens_prompt,
                            total_tokens_response=total_tokens_response,
                            total_cost_usd=total_cost_usd,
                            projected_cost_usd=None,
                        )
                        raise BudgetExceededError(
                            f"Budget cap ${max_cost:.4f} reached after "
                            f"${self._cost_tracker.total_usd():.4f} spent; "
                            f"{total - idx} methods remaining.",
                            partial_report=partial_report,
                            methods_remaining=total - idx,
                        )

                # --- Build prompts & call LLM ---
                spec, metadata = self._call_llm_with_retry(method, failures)

                if spec is None or metadata is None:
                    # Error already logged and added to failures by _call_llm_with_retry
                    progress.advance(task_id)
                    _update_stats_task(
                        progress, stats_task_id, cached, rebound, fresh, total_cost_usd
                    )
                    continue

                # Accumulate telemetry
                self._cost_tracker.add_call(metadata)
                total_tokens_prompt += metadata.tokens_prompt
                total_tokens_response += metadata.tokens_response
                total_cost_usd += metadata.cost_usd
                mod_stat.tokens_prompt += metadata.tokens_prompt
                mod_stat.tokens_response += metadata.tokens_response
                mod_stat.cost_usd += metadata.cost_usd

                # Build authoritative MethodSpec with correct metadata
                spec_final = MethodSpec.model_validate({
                    **spec.model_dump(),
                    "method_fqn": method.fqn,
                    "spec_hash": current_spec_hash,
                    "model": metadata.model,
                    "prompt_version": PROMPT_VERSION_ENRICHMENT_V1,
                    "generated_at": datetime.now(tz=UTC),
                    "audit_status": None,
                    "audit_rationale": None,
                })

                # Write spec to store
                self._spec_store.put(current_spec_hash, spec_final)

                # Update graph node with new spec_hash
                updated = MethodNode(**{**method.model_dump(), "spec_hash": current_spec_hash})
                self._graph_store.update_node(updated)

                # Accumulate confidence distribution
                _collect_confidence_counts(spec_final, confidence_dist)

                fresh += 1
                mod_stat.fresh += 1
                fresh_method_ids.append(method.id)

                logger.info(
                    EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED,
                    method_fqn=method.fqn,
                    model=metadata.model,
                    tokens_prompt=metadata.tokens_prompt,
                    tokens_response=metadata.tokens_response,
                    cost_usd=metadata.cost_usd,
                    latency_ms=metadata.latency_ms,
                )
                logger.debug(EVENT_ENRICHMENT_METHOD_COMPLETED, method_fqn=method.fqn)

                progress.advance(task_id)
                _update_stats_task(progress, stats_task_id, cached, rebound, fresh, total_cost_usd)

        # Persist any in-memory writes
        _commit_if_possible(self._graph_store)

        # For dry run: compute projected cost
        projected_cost_usd: float | None = None
        if dry_run:
            projected_cost_usd = self._project_fresh_cost(fresh)

        report = self._build_report(
            started_at=started_at,
            total=total,
            cached=cached,
            rebound=rebound,
            fresh=fresh,
            fresh_method_ids=fresh_method_ids,
            failures=failures,
            module_breakdown=module_breakdown,
            confidence_dist=confidence_dist,
            total_tokens_prompt=total_tokens_prompt,
            total_tokens_response=total_tokens_response,
            total_cost_usd=total_cost_usd,
            projected_cost_usd=projected_cost_usd,
        )

        logger.info(
            EVENT_ENRICHMENT_RUN_FINISHED,
            dry_run=dry_run,
            total=total,
            cached=cached,
            rebound=rebound,
            fresh=fresh,
            failures=len(failures),
            total_cost_usd=total_cost_usd,
        )
        return report

    def project_cost(self, module_filter: str | None = None) -> CostProjectionData:
        """Compute cost projection for an upcoming enrichment run.

        Classifies methods as CACHED / REBOUND / FRESH without calling the LLM,
        then returns a ``CostProjectionData`` with projected token and USD totals.

        Used by ``--dry-run`` (internally calls :meth:`enrich` with
        ``dry_run=True``) and also available as a standalone pre-flight check.
        """
        report = self.enrich(dry_run=True, module_filter=module_filter)

        pricing, estimates = self._get_pricing_and_estimates()

        model_name = (
            next(iter(self._cost_config.pricing.keys()))
            if self._cost_config and self._cost_config.pricing
            else "claude-sonnet-4-5"
        )
        return CostProjectionData(
            generated_at=report.generated_at,
            stage="enrichment",
            model=model_name,
            pricing_input_per_million=pricing.input_per_million,
            pricing_output_per_million=pricing.output_per_million,
            fresh_count=report.fresh,
            cached_count=report.cached + report.rebound,
            estimated_tokens_prompt=estimates.input_tokens * report.fresh,
            estimated_tokens_response=estimates.output_tokens * report.fresh,
            estimated_cost_usd=report.projected_cost_usd or 0.0,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _compute_method_spec_hash(
        self,
        method: MethodNode,
        failures: list[EnrichmentFailure],
    ) -> str | None:
        """Compute ``spec_hash`` from the method's source bytes.

        Returns ``None`` and appends to *failures* when the source is
        unavailable (missing ``source_hash`` on class node, or line-range
        out of bounds — both indicate scan / source-mutation problems).
        """
        try:
            class_node = self._graph_store.get_node(method.class_fqn)
        except KeyError:
            logger.error(
                EVENT_ERROR_ENRICHMENT_MISSING_SOURCE,
                method_fqn=method.fqn,
                reason="class_node_not_found",
            )
            failures.append(EnrichmentFailure(method.fqn, "class_node_not_found"))
            return None

        if not isinstance(class_node, ClassNode) or not class_node.source_hash:
            logger.error(
                EVENT_ERROR_ENRICHMENT_MISSING_SOURCE,
                method_fqn=method.fqn,
                reason="missing_source_hash",
            )
            failures.append(EnrichmentFailure(method.fqn, "missing_source_hash"))
            return None

        # Abstract / interface methods have no body so jQAssistant returns
        # firstLineNumber=-1.  Fall back to the full class source file; derive
        # a per-method stable hash from FQN + class-file hash so that
        # (a) each method has a unique spec_hash, and
        # (b) the spec is invalidated whenever the class file changes.
        if method.source_start_line < 1:
            try:
                self._source_store.get_file(class_node.source_hash)
            except KeyError:
                logger.error(
                    EVENT_ERROR_ENRICHMENT_MISSING_SOURCE,
                    method_fqn=method.fqn,
                    reason="source_hash_not_in_store",
                )
                failures.append(
                    EnrichmentFailure(method.fqn, "source_hash_not_in_store")
                )
                return None
            stable_key = f"abstract:{class_node.source_hash}:{method.fqn}"
            return hashlib.sha256(stable_key.encode("utf-8")).hexdigest()

        try:
            source = self._source_store.get_method_source(
                class_node.source_hash,
                method.source_start_line,
                method.source_end_line,
            )
        except KeyError:
            logger.error(
                EVENT_ERROR_ENRICHMENT_MISSING_SOURCE,
                method_fqn=method.fqn,
                reason="source_hash_not_in_store",
            )
            failures.append(EnrichmentFailure(method.fqn, "source_hash_not_in_store"))
            return None
        except ValueError as exc:
            logger.error(
                EVENT_ERROR_ENRICHMENT_MISSING_SOURCE,
                method_fqn=method.fqn,
                reason=f"line_range_out_of_bounds: {exc}",
            )
            failures.append(
                EnrichmentFailure(method.fqn, f"line_range_out_of_bounds: {exc}")
            )
            return None

        return _compute_spec_hash(source)

    def _classify(
        self,
        method: MethodNode,
        current_spec_hash: str,
        force: bool,
    ) -> str:
        """Return "CACHED", "REBOUND", or "FRESH"."""
        if not force:
            if (
                method.spec_hash == current_spec_hash
                and self._spec_store.has(current_spec_hash)
            ):
                return "CACHED"
            if self._spec_store.has(current_spec_hash):
                return "REBOUND"
        return "FRESH"

    def _call_llm_with_retry(
        self,
        method: MethodNode,
        failures: list[EnrichmentFailure],
    ) -> tuple[MethodSpec | None, LLMCallMetadata | None]:
        """Call the LLM for a FRESH method, with rate-limit and connection retries.

        Returns ``(spec, metadata)`` on success, or ``(None, None)`` when the
        method is skipped due to a non-fatal error (schema validation, exhausted
        rate-limit retries).

        Raises ``LLMAuthError`` immediately (fatal).  Raises
        ``LLMConnectionError`` after exhausting retries (also fatal — surfaces
        persistent failure per Constitution Principle X).
        """
        system_prompt, user_prompt = build_enrichment_prompt(
            method, self._graph_store, self._source_store, self._spec_store
        )

        logger.info(EVENT_ENRICHMENT_METHOD_LLM_CALL_STARTED, method_fqn=method.fqn)

        rate_limit_attempts = 0
        connection_attempts = 0

        while True:
            try:
                spec, metadata = self._llm_client.complete_with_tool(
                    system=system_prompt,
                    user=user_prompt,
                    tool_name="submit_method_spec",
                    tool_input_schema=MethodSpec.model_json_schema(),
                    response_model=MethodSpec,
                    prompt_version=PROMPT_VERSION_ENRICHMENT_V1,
                )
                return spec, metadata

            except LLMAuthError:
                raise  # Fatal — abort immediately

            except LLMSchemaValidationError as exc:
                logger.error(
                    EVENT_ERROR_ENRICHMENT_VALIDATION,
                    method_fqn=method.fqn,
                    original_error=str(exc.original_error),
                    retry_error=str(exc.retry_error),
                )
                failures.append(
                    EnrichmentFailure(
                        method.fqn,
                        f"schema_validation_failed: {exc}",
                    )
                )
                return None, None

            except LLMRateLimitError as exc:
                rate_limit_attempts += 1
                if rate_limit_attempts > 1:
                    # Second rate-limit failure — skip method
                    logger.error(
                        EVENT_ERROR_ENRICHMENT_RATE_LIMIT_EXHAUSTED,
                        method_fqn=method.fqn,
                    )
                    failures.append(
                        EnrichmentFailure(method.fqn, "rate_limit_retries_exhausted")
                    )
                    return None, None
                sleep_secs = exc.retry_after or _DEFAULT_RATE_LIMIT_SLEEP_S
                logger.warning(
                    EVENT_ENRICHMENT_RATE_LIMIT_SLEEP,
                    method_fqn=method.fqn,
                    sleep_seconds=sleep_secs,
                )
                time.sleep(sleep_secs)
                # Loop back and retry

            except LLMConnectionError as exc:
                connection_attempts += 1
                if connection_attempts > _MAX_CONNECTION_RETRIES:
                    logger.error(
                        EVENT_ERROR_ENRICHMENT_CONNECTION_FAILED,
                        method_fqn=method.fqn,
                        attempts=connection_attempts,
                    )
                    raise  # Persistent failure — surface it (Principle X)
                backoff = _BACKOFF_BASE_S * (2 ** (connection_attempts - 1))
                logger.warning(
                    EVENT_ENRICHMENT_CONNECTION_RETRY,
                    method_fqn=method.fqn,
                    attempt=connection_attempts,
                    backoff_seconds=backoff,
                    error=str(exc),
                )
                time.sleep(backoff)
                # Loop back and retry

    def _project_fresh_cost(self, fresh_count: int) -> float:
        """Estimate USD cost for *fresh_count* LLM calls using configured estimates."""
        pricing, estimates = self._get_pricing_and_estimates()
        return project_enrichment_cost(fresh_count, pricing, estimates)

    def _get_pricing_and_estimates(self) -> tuple[CostPricing, TokenEstimate]:
        """Return ``(CostPricing, TokenEstimate)`` from cost_config or defaults."""
        from code_analyzer.config import CostConfig  # local import to avoid circular

        cfg = self._cost_config or CostConfig()
        model_name = "claude-sonnet-4-5"
        pricing = cfg.pricing_for(model_name)
        estimates = cfg.estimates.enrichment
        return pricing, estimates

    def _build_report(
        self,
        *,
        started_at: datetime,
        total: int,
        cached: int,
        rebound: int,
        fresh: int,
        fresh_method_ids: list[str],
        failures: list[EnrichmentFailure],
        module_breakdown: dict[str, ModuleEnrichmentBreakdown],
        confidence_dist: dict[str, int],
        total_tokens_prompt: int,
        total_tokens_response: int,
        total_cost_usd: float,
        projected_cost_usd: float | None,
    ) -> EnrichmentReportData:
        return EnrichmentReportData(
            generated_at=started_at,
            total_methods=total,
            fresh=fresh,
            rebound=rebound,
            cached=cached,
            total_tokens_prompt=total_tokens_prompt,
            total_tokens_response=total_tokens_response,
            total_cost_usd=total_cost_usd,
            module_breakdowns=list(module_breakdown.values()),
            failures=failures,
            confidence_distribution=confidence_dist,
            projected_cost_usd=projected_cost_usd,
            fresh_method_ids=fresh_method_ids,
        )


# ---------------------------------------------------------------------------
# Rich progress bar helpers (T068c)
# ---------------------------------------------------------------------------

_STATS_DESCRIPTION_FMT = (
    "[cyan]C:{cached}[/] [yellow]R:{rebound}[/] [green]F:{fresh}[/]  [bold]${cost:.4f}[/]"
)


def _make_progress_bar(
    total: int, *, dry_run: bool
) -> tuple[Progress, TaskID, TaskID]:
    """Build a Rich ``Progress`` instance for the enrichment loop.

    Returns ``(progress, task_id, stats_task_id)``.  The caller uses the
    Progress object as a context manager (``with progress: ...``) and advances
    both tasks inside the loop.

    The dry-run label uses "(dry)" suffix to signal no LLM calls.
    """
    label = "Enriching (dry)" if dry_run else "Enriching"
    progress = Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        TextColumn("{task.fields[stats]}"),
        transient=False,
    )
    task_id = progress.add_task(label, total=total, stats="")
    stats_task_id = progress.add_task("", total=None, stats="")
    return progress, task_id, stats_task_id


def _update_stats_task(
    progress: Progress,
    stats_task_id: TaskID,
    cached: int,
    rebound: int,
    fresh: int,
    cost: float,
) -> None:
    progress.update(
        stats_task_id,
        stats=_STATS_DESCRIPTION_FMT.format(
            cached=cached, rebound=rebound, fresh=fresh, cost=cost
        ),
    )
