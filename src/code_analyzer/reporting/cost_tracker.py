"""CostTracker and cost-projection helpers for reporting.

CostTracker accumulates LLMCallMetadata events, maintains running totals by
stage, and optionally enforces a hard USD budget.  Module-level helpers
``get_tracker()`` and ``reset_tracker()`` provide a shared singleton for
production; unit tests create isolated instances directly.

Three pure projection functions (``project_enrichment_cost``,
``project_audit_cost``, ``project_synthesis_cost``) estimate cost for
``--dry-run`` without making any LLM calls (research.md §9).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from code_analyzer.logging_events import (
    EVENT_COST_BUDGET_CHECKED,
    EVENT_COST_BUDGET_EXCEEDED,
    EVENT_COST_PROJECTION_COMPUTED,
)

if TYPE_CHECKING:
    from code_analyzer.config import CostPricing, SynthesisEstimates, TokenEstimate
    from code_analyzer.llm.client import LLMCallMetadata

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Per-stage running totals
# ---------------------------------------------------------------------------


@dataclass
class StageTotals:
    """Accumulated token and cost totals for a single pipeline stage."""

    tokens_prompt: int = 0
    tokens_response: int = 0
    cost_usd: float = 0.0
    call_count: int = 0


# ---------------------------------------------------------------------------
# CostReport snapshot
# ---------------------------------------------------------------------------


@dataclass
class CostReport:
    """Immutable snapshot of total LLM spend for a pipeline run."""

    total_tokens_prompt: int
    total_tokens_response: int
    total_cost_usd: float
    by_stage: dict[str, StageTotals]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _infer_stage(prompt_version: str) -> str:
    """Derive a stage name from a prompt-version string."""
    for stage in ("enrichment", "audit", "synthesis"):
        if prompt_version.startswith(stage):
            return stage
    return "other"


# ---------------------------------------------------------------------------
# CostTracker
# ---------------------------------------------------------------------------


class CostTracker:
    """Accumulates LLMCallMetadata events and tracks per-stage totals.

    Optionally enforces a hard USD budget; logs a warning after each call
    when the running total approaches or exceeds the limit.

    Args:
        max_cost_usd: Hard budget cap in USD.  ``None`` disables budget
            checking entirely.
        warn_fraction: Fraction of ``max_cost_usd`` at which a pre-limit
            warning is emitted (default 0.80 = 80 %).
    """

    def __init__(
        self,
        max_cost_usd: float | None = None,
        warn_fraction: float = 0.80,
    ) -> None:
        self._total_tokens_prompt: int = 0
        self._total_tokens_response: int = 0
        self._total_cost_usd: float = 0.0
        self._by_stage: dict[str, StageTotals] = {}
        self._max_cost_usd = max_cost_usd
        self._warn_fraction = warn_fraction

    # ------------------------------------------------------------------
    # Core API
    # ------------------------------------------------------------------

    def add_call(self, metadata: LLMCallMetadata) -> None:
        """Record a completed LLM call's telemetry.

        When *metadata.cache_hit* is ``True`` the caller is expected to
        supply ``cost_usd=0.0`` and ``tokens_prompt/response=0``; the
        tracker accumulates whatever values are present without special
        casing — a zero-cost cache hit correctly contributes zero to the
        running totals.
        """
        stage = _infer_stage(metadata.prompt_version)
        if stage not in self._by_stage:
            self._by_stage[stage] = StageTotals()
        st = self._by_stage[stage]
        st.tokens_prompt += metadata.tokens_prompt
        st.tokens_response += metadata.tokens_response
        st.cost_usd += metadata.cost_usd
        st.call_count += 1

        self._total_tokens_prompt += metadata.tokens_prompt
        self._total_tokens_response += metadata.tokens_response
        self._total_cost_usd += metadata.cost_usd

        self._check_budget()

    def total_usd(self) -> float:
        """Return the accumulated cost in USD."""
        return self._total_cost_usd

    def total_tokens_prompt(self) -> int:
        """Return the accumulated prompt-token count."""
        return self._total_tokens_prompt

    def total_tokens_response(self) -> int:
        """Return the accumulated response-token count."""
        return self._total_tokens_response

    def stage_totals(self) -> dict[str, StageTotals]:
        """Return a copy of per-stage running totals keyed by stage name."""
        return dict(self._by_stage)

    def report(self) -> CostReport:
        """Build a :class:`CostReport` snapshot of the current state."""
        return CostReport(
            total_tokens_prompt=self._total_tokens_prompt,
            total_tokens_response=self._total_tokens_response,
            total_cost_usd=self._total_cost_usd,
            by_stage=self.stage_totals(),
        )

    # ------------------------------------------------------------------
    # Budget enforcement
    # ------------------------------------------------------------------

    def _check_budget(self) -> None:
        if self._max_cost_usd is None:
            return
        total = self._total_cost_usd
        max_cost = self._max_cost_usd

        if total >= max_cost:
            logger.warning(
                EVENT_COST_BUDGET_EXCEEDED,
                total_usd=total,
                max_usd=max_cost,
            )
        elif total >= max_cost * self._warn_fraction:
            logger.warning(
                EVENT_COST_BUDGET_CHECKED,
                total_usd=total,
                max_usd=max_cost,
                approaching_budget=True,
            )


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_tracker: CostTracker | None = None


def get_tracker() -> CostTracker:
    """Return the process-wide :class:`CostTracker` singleton."""
    global _tracker  # noqa: PLW0603
    if _tracker is None:
        _tracker = CostTracker()
    return _tracker


def reset_tracker(max_cost_usd: float | None = None) -> CostTracker:
    """Replace the singleton with a fresh instance and return it.

    Intended for test teardown and CLI command entry points that want a
    clean slate for each invocation.
    """
    global _tracker  # noqa: PLW0603
    _tracker = CostTracker(max_cost_usd=max_cost_usd)
    return _tracker


# ---------------------------------------------------------------------------
# Pure cost-projection functions (research.md §9)
# ---------------------------------------------------------------------------


def project_enrichment_cost(
    method_count: int,
    pricing: CostPricing,
    estimates: TokenEstimate,
) -> float:
    """Estimate enrichment cost for *method_count* non-cached methods.

    Formula (research.md §9):
        tokens_prompt  = method_count × estimates.input_tokens
        tokens_response = method_count × estimates.output_tokens
        cost_usd = (tokens_prompt × pricing.input_per_million
                    + tokens_response × pricing.output_per_million) / 1_000_000
    """
    tokens_prompt = method_count * estimates.input_tokens
    tokens_response = method_count * estimates.output_tokens
    return (
        tokens_prompt * pricing.input_per_million
        + tokens_response * pricing.output_per_million
    ) / 1_000_000


def project_audit_cost(
    audit_count: int,
    pricing: CostPricing,
    estimates: TokenEstimate,
) -> float:
    """Estimate audit cost for *audit_count* sampled specs.

    Formula (research.md §9):
        tokens_prompt  = audit_count × estimates.input_tokens
        tokens_response = audit_count × estimates.output_tokens
        cost_usd = (tokens_prompt × pricing.input_per_million
                    + tokens_response × pricing.output_per_million) / 1_000_000
    """
    tokens_prompt = audit_count * estimates.input_tokens
    tokens_response = audit_count * estimates.output_tokens
    return (
        tokens_prompt * pricing.input_per_million
        + tokens_response * pricing.output_per_million
    ) / 1_000_000


def project_synthesis_cost(
    class_count: int,
    package_count: int,
    module_count: int,
    subsystem_count: int,
    system_overview_count: int,
    pricing: CostPricing,
    estimates: SynthesisEstimates,
) -> float:
    """Estimate synthesis cost across all hierarchy levels (research.md §9).

    Pass the number of *fresh* (non-cached) work units at each level.
    Set a level to 0 to exclude it — for example a small project with no
    subsystem layer passes ``subsystem_count=0``.

    Formula (research.md §9, per level):
        tokens_prompt  = count × level_estimates.input_tokens
        tokens_response = count × level_estimates.output_tokens
        cost_usd += (tokens_prompt × pricing.input_per_million
                     + tokens_response × pricing.output_per_million) / 1_000_000
    Summed across: class → package → module → subsystem → system_overview.
    """
    level_pairs: list[tuple[int, TokenEstimate]] = [
        (class_count, estimates.class_),
        (package_count, estimates.package),
        (module_count, estimates.module),
        (subsystem_count, estimates.subsystem),
        (system_overview_count, estimates.system_overview),
    ]
    total = 0.0
    for count, est in level_pairs:
        tokens_p = count * est.input_tokens
        tokens_r = count * est.output_tokens
        total += (
            tokens_p * pricing.input_per_million + tokens_r * pricing.output_per_million
        ) / 1_000_000
    logger.debug(
        EVENT_COST_PROJECTION_COMPUTED,
        class_count=class_count,
        package_count=package_count,
        module_count=module_count,
        subsystem_count=subsystem_count,
        system_overview_count=system_overview_count,
        total_usd=total,
    )
    return total
