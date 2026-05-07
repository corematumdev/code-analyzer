"""Unit tests for CostTracker and cost-projection functions.

Obligations (research.md §9, tasks.md T037):
  - Running totals accumulate correctly across multiple calls.
  - Per-stage breakdown groups calls by the prefix of prompt_version.
  - Budget checking logs EVENT_COST_BUDGET_CHECKED when approaching the limit
    and EVENT_COST_BUDGET_EXCEEDED when over the limit.
  - Cache-hit calls with cost_usd=0 and tokens=0 contribute zero to totals.
  - Singleton helpers get_tracker / reset_tracker share and replace the
    module-level instance.
  - The three projection functions match the formulas in research.md §9.
"""

from __future__ import annotations

import pytest
from structlog.testing import capture_logs

from code_analyzer.config import CostPricing, SynthesisEstimates, TokenEstimate
from code_analyzer.llm.client import LLMCallMetadata
from code_analyzer.logging_events import EVENT_COST_BUDGET_CHECKED, EVENT_COST_BUDGET_EXCEEDED
from code_analyzer.reporting.cost_tracker import (
    CostTracker,
    get_tracker,
    project_audit_cost,
    project_enrichment_cost,
    project_synthesis_cost,
    reset_tracker,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _meta(
    prompt_version: str = "enrichment-v1.0",
    tokens_prompt: int = 100,
    tokens_response: int = 50,
    cost_usd: float = 0.001,
    cache_hit: bool = False,
) -> LLMCallMetadata:
    """Build a minimal LLMCallMetadata for testing."""
    return LLMCallMetadata(
        model="claude-sonnet-4-5",
        tokens_prompt=tokens_prompt,
        tokens_response=tokens_response,
        latency_ms=500,
        cost_usd=cost_usd,
        request_id=None,
        prompt_version=prompt_version,
        cache_hit=cache_hit,
    )


# ---------------------------------------------------------------------------
# Running totals
# ---------------------------------------------------------------------------


class TestRunningTotals:
    def test_single_call_sets_totals(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta(tokens_prompt=200, tokens_response=80, cost_usd=0.003))
        assert tracker.total_tokens_prompt() == 200
        assert tracker.total_tokens_response() == 80
        assert tracker.total_usd() == pytest.approx(0.003)

    def test_accumulates_across_multiple_calls(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta(tokens_prompt=100, tokens_response=50, cost_usd=0.001))
        tracker.add_call(_meta(tokens_prompt=200, tokens_response=80, cost_usd=0.002))
        tracker.add_call(_meta(tokens_prompt=150, tokens_response=60, cost_usd=0.0015))
        assert tracker.total_tokens_prompt() == 450
        assert tracker.total_tokens_response() == 190
        assert tracker.total_usd() == pytest.approx(0.0045)

    def test_fresh_tracker_starts_at_zero(self) -> None:
        tracker = CostTracker()
        assert tracker.total_usd() == 0.0
        assert tracker.total_tokens_prompt() == 0
        assert tracker.total_tokens_response() == 0

    def test_report_matches_totals(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta(tokens_prompt=300, tokens_response=90, cost_usd=0.005))
        tracker.add_call(_meta(tokens_prompt=100, tokens_response=30, cost_usd=0.002))
        r = tracker.report()
        assert r.total_tokens_prompt == 400
        assert r.total_tokens_response == 120
        assert r.total_cost_usd == pytest.approx(0.007)


# ---------------------------------------------------------------------------
# Per-stage breakdown
# ---------------------------------------------------------------------------


class TestStageBreakdown:
    def test_enrichment_stage_grouped(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta("enrichment-v1.0", cost_usd=0.01))
        tracker.add_call(_meta("enrichment-v1.0", cost_usd=0.02))
        stages = tracker.stage_totals()
        assert "enrichment" in stages
        assert stages["enrichment"].call_count == 2
        assert stages["enrichment"].cost_usd == pytest.approx(0.03)

    def test_audit_stage_grouped(self) -> None:
        tracker = CostTracker()
        tracker.add_call(
            _meta("audit-v1.0", tokens_prompt=1500, tokens_response=200, cost_usd=0.005)
        )
        stages = tracker.stage_totals()
        assert stages["audit"].tokens_prompt == 1500
        assert stages["audit"].tokens_response == 200
        assert stages["audit"].call_count == 1

    def test_synthesis_stage_groups_all_levels(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta("synthesis-class-v1.0", cost_usd=0.004))
        tracker.add_call(_meta("synthesis-package-v1.0", cost_usd=0.008))
        tracker.add_call(_meta("synthesis-module-v1.0", cost_usd=0.012))
        stages = tracker.stage_totals()
        assert stages["synthesis"].call_count == 3
        assert stages["synthesis"].cost_usd == pytest.approx(0.024)

    def test_multiple_stages_isolated(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta("enrichment-v1.0", cost_usd=0.01))
        tracker.add_call(_meta("audit-v1.0", cost_usd=0.005))
        tracker.add_call(_meta("synthesis-class-v1.0", cost_usd=0.008))
        stages = tracker.stage_totals()
        assert len(stages) == 3
        assert stages["enrichment"].cost_usd == pytest.approx(0.01)
        assert stages["audit"].cost_usd == pytest.approx(0.005)
        assert stages["synthesis"].cost_usd == pytest.approx(0.008)

    def test_unknown_prompt_version_goes_to_other_stage(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta("unknown-v1.0", cost_usd=0.001))
        stages = tracker.stage_totals()
        assert "other" in stages
        assert stages["other"].call_count == 1

    def test_stage_totals_returns_copy(self) -> None:
        """Mutating the returned dict should not affect internal state."""
        tracker = CostTracker()
        tracker.add_call(_meta("enrichment-v1.0", cost_usd=0.01))
        stages = tracker.stage_totals()
        del stages["enrichment"]
        # Original state is unchanged
        assert "enrichment" in tracker.stage_totals()

    def test_report_by_stage_matches_stage_totals(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta("enrichment-v1.0", cost_usd=0.01))
        tracker.add_call(_meta("audit-v1.0", cost_usd=0.005))
        r = tracker.report()
        assert r.by_stage["enrichment"].cost_usd == pytest.approx(0.01)
        assert r.by_stage["audit"].cost_usd == pytest.approx(0.005)


# ---------------------------------------------------------------------------
# Budget checking
# ---------------------------------------------------------------------------


class TestBudgetChecking:
    def test_no_budget_no_log_events(self) -> None:
        tracker = CostTracker(max_cost_usd=None)
        with capture_logs() as cap:
            tracker.add_call(_meta(cost_usd=999.0))
        assert not any(
            e["event"] in (EVENT_COST_BUDGET_CHECKED, EVENT_COST_BUDGET_EXCEEDED)
            for e in cap
        )

    def test_approaching_budget_logs_checked_warning(self) -> None:
        tracker = CostTracker(max_cost_usd=1.00, warn_fraction=0.80)
        with capture_logs() as cap:
            # 0.85 USD = 85 % → crosses 80 % warn threshold
            tracker.add_call(_meta(cost_usd=0.85))
        events = [e["event"] for e in cap]
        assert EVENT_COST_BUDGET_CHECKED in events
        assert EVENT_COST_BUDGET_EXCEEDED not in events

    def test_at_warn_threshold_exact_logs_checked(self) -> None:
        tracker = CostTracker(max_cost_usd=1.00, warn_fraction=0.80)
        with capture_logs() as cap:
            tracker.add_call(_meta(cost_usd=0.80))
        events = [e["event"] for e in cap]
        assert EVENT_COST_BUDGET_CHECKED in events

    def test_below_warn_threshold_no_log_events(self) -> None:
        tracker = CostTracker(max_cost_usd=1.00, warn_fraction=0.80)
        with capture_logs() as cap:
            tracker.add_call(_meta(cost_usd=0.50))
        assert not any(
            e["event"] in (EVENT_COST_BUDGET_CHECKED, EVENT_COST_BUDGET_EXCEEDED)
            for e in cap
        )

    def test_exceeding_budget_logs_exceeded(self) -> None:
        tracker = CostTracker(max_cost_usd=1.00)
        with capture_logs() as cap:
            tracker.add_call(_meta(cost_usd=1.01))
        events = [e["event"] for e in cap]
        assert EVENT_COST_BUDGET_EXCEEDED in events

    def test_exactly_at_budget_logs_exceeded(self) -> None:
        tracker = CostTracker(max_cost_usd=1.00)
        with capture_logs() as cap:
            tracker.add_call(_meta(cost_usd=1.00))
        events = [e["event"] for e in cap]
        assert EVENT_COST_BUDGET_EXCEEDED in events

    def test_exceeded_event_carries_total_and_max(self) -> None:
        tracker = CostTracker(max_cost_usd=0.50)
        with capture_logs() as cap:
            tracker.add_call(_meta(cost_usd=0.60))
        exceeded = [e for e in cap if e["event"] == EVENT_COST_BUDGET_EXCEEDED]
        assert len(exceeded) == 1
        assert exceeded[0]["total_usd"] == pytest.approx(0.60)
        assert exceeded[0]["max_usd"] == pytest.approx(0.50)

    def test_accumulation_across_calls_triggers_exceeded(self) -> None:
        tracker = CostTracker(max_cost_usd=0.30)
        tracker.add_call(_meta(cost_usd=0.10))
        tracker.add_call(_meta(cost_usd=0.10))
        with capture_logs() as cap:
            tracker.add_call(_meta(cost_usd=0.15))  # cumulative 0.35 > 0.30
        events = [e["event"] for e in cap]
        assert EVENT_COST_BUDGET_EXCEEDED in events


# ---------------------------------------------------------------------------
# Cache-hit zero cost
# ---------------------------------------------------------------------------


class TestCacheHit:
    def test_cache_hit_zero_cost_does_not_affect_totals(self) -> None:
        tracker = CostTracker()
        tracker.add_call(_meta(tokens_prompt=100, tokens_response=50, cost_usd=0.01))
        tracker.add_call(
            _meta(tokens_prompt=0, tokens_response=0, cost_usd=0.0, cache_hit=True)
        )
        assert tracker.total_usd() == pytest.approx(0.01)
        assert tracker.total_tokens_prompt() == 100
        assert tracker.total_tokens_response() == 50

    def test_cache_hit_counted_in_stage_call_count(self) -> None:
        """cache_hit calls still increment call_count (they were attempted)."""
        tracker = CostTracker()
        tracker.add_call(_meta("enrichment-v1.0", cost_usd=0.01))
        tracker.add_call(
            _meta(
                "enrichment-v1.0", tokens_prompt=0, tokens_response=0, cost_usd=0.0, cache_hit=True
            )
        )
        stages = tracker.stage_totals()
        assert stages["enrichment"].call_count == 2
        assert stages["enrichment"].cost_usd == pytest.approx(0.01)


# ---------------------------------------------------------------------------
# Singleton helpers
# ---------------------------------------------------------------------------


class TestSingleton:
    def test_get_tracker_returns_same_instance(self) -> None:
        reset_tracker()
        t1 = get_tracker()
        t2 = get_tracker()
        assert t1 is t2

    def test_reset_tracker_returns_fresh_instance(self) -> None:
        t1 = get_tracker()
        t2 = reset_tracker()
        assert t1 is not t2

    def test_get_tracker_after_reset_returns_new_instance(self) -> None:
        reset_tracker()
        t1 = get_tracker()
        reset_tracker()
        t2 = get_tracker()
        assert t1 is not t2

    def test_reset_tracker_accepts_budget(self) -> None:
        t = reset_tracker(max_cost_usd=5.00)
        assert t._max_cost_usd == pytest.approx(5.00)  # noqa: SLF001

    def test_fresh_singleton_starts_at_zero(self) -> None:
        t = reset_tracker()
        assert t.total_usd() == 0.0


# ---------------------------------------------------------------------------
# project_enrichment_cost
# ---------------------------------------------------------------------------


class TestProjectEnrichmentCost:
    def test_formula_with_default_estimates_and_pricing(self) -> None:
        # 100 methods × (2500 input × $3/M + 800 output × $15/M)
        # = (250000 × 3 + 80000 × 15) / 1_000_000
        # = (750000 + 1200000) / 1_000_000 = 1.95
        pricing = CostPricing()
        estimates = TokenEstimate(input_tokens=2500, output_tokens=800)
        result = project_enrichment_cost(100, pricing, estimates)
        assert result == pytest.approx(1.95)

    def test_zero_methods_yields_zero_cost(self) -> None:
        result = project_enrichment_cost(
            0, CostPricing(), TokenEstimate(input_tokens=2500, output_tokens=800)
        )
        assert result == pytest.approx(0.0)

    def test_single_method(self) -> None:
        # 1 × (2500 × 3 + 800 × 15) / 1e6 = (7500 + 12000) / 1e6 = 0.0195
        pricing = CostPricing()
        estimates = TokenEstimate(input_tokens=2500, output_tokens=800)
        result = project_enrichment_cost(1, pricing, estimates)
        assert result == pytest.approx(0.0195)

    def test_custom_pricing(self) -> None:
        # 10 methods × (1000 input × $2/M + 500 output × $10/M)
        # = (10000 × 2 + 5000 × 10) / 1_000_000
        # = (20000 + 50000) / 1_000_000 = 0.07
        pricing = CostPricing(input_per_million=2.00, output_per_million=10.00)
        estimates = TokenEstimate(input_tokens=1000, output_tokens=500)
        result = project_enrichment_cost(10, pricing, estimates)
        assert result == pytest.approx(0.07)

    def test_scaling_is_linear(self) -> None:
        pricing = CostPricing()
        estimates = TokenEstimate(input_tokens=2500, output_tokens=800)
        cost_10 = project_enrichment_cost(10, pricing, estimates)
        cost_100 = project_enrichment_cost(100, pricing, estimates)
        assert cost_100 == pytest.approx(cost_10 * 10)


# ---------------------------------------------------------------------------
# project_audit_cost
# ---------------------------------------------------------------------------


class TestProjectAuditCost:
    def test_formula_with_default_estimates_and_pricing(self) -> None:
        # 50 audits × (1500 input × $3/M + 200 output × $15/M)
        # = (75000 × 3 + 10000 × 15) / 1_000_000
        # = (225000 + 150000) / 1_000_000 = 0.375
        pricing = CostPricing()
        estimates = TokenEstimate(input_tokens=1500, output_tokens=200)
        result = project_audit_cost(50, pricing, estimates)
        assert result == pytest.approx(0.375)

    def test_zero_audits_yields_zero_cost(self) -> None:
        result = project_audit_cost(
            0, CostPricing(), TokenEstimate(input_tokens=1500, output_tokens=200)
        )
        assert result == pytest.approx(0.0)

    def test_single_audit(self) -> None:
        # 1 × (1500 × 3 + 200 × 15) / 1e6 = (4500 + 3000) / 1e6 = 0.0075
        pricing = CostPricing()
        estimates = TokenEstimate(input_tokens=1500, output_tokens=200)
        result = project_audit_cost(1, pricing, estimates)
        assert result == pytest.approx(0.0075)

    def test_custom_pricing_and_estimates(self) -> None:
        # 20 audits × (2000 × $4/M + 400 × $12/M)
        # = (40000 × 4 + 8000 × 12) / 1_000_000
        # = (160000 + 96000) / 1_000_000 = 0.256
        pricing = CostPricing(input_per_million=4.00, output_per_million=12.00)
        estimates = TokenEstimate(input_tokens=2000, output_tokens=400)
        result = project_audit_cost(20, pricing, estimates)
        assert result == pytest.approx(0.256)


# ---------------------------------------------------------------------------
# project_synthesis_cost
# ---------------------------------------------------------------------------


class TestProjectSynthesisCost:
    def test_formula_single_level_class_only(self) -> None:
        # 10 classes × (1500 × $3/M + 600 × $15/M)
        # = 10 × (4500 + 9000) / 1_000_000
        # = 10 × 13500 / 1_000_000 = 0.135
        pricing = CostPricing()
        estimates = SynthesisEstimates()
        result = project_synthesis_cost(10, 0, 0, 0, 0, pricing, estimates)
        assert result == pytest.approx(0.135)

    def test_formula_multi_level(self) -> None:
        # classes: 10 × (1500×3 + 600×15)/1e6  = 10 × 0.0135 = 0.135
        # packages:  2 × (4000×3 + 1200×15)/1e6 = 2 × 0.030 = 0.060
        # overview:  1 × (16000×3 + 5000×15)/1e6 = 1 × 0.123 = 0.123
        # total = 0.318
        pricing = CostPricing()
        estimates = SynthesisEstimates()
        result = project_synthesis_cost(10, 2, 0, 0, 1, pricing, estimates)
        assert result == pytest.approx(0.318)

    def test_all_levels_zero_yields_zero(self) -> None:
        result = project_synthesis_cost(0, 0, 0, 0, 0, CostPricing(), SynthesisEstimates())
        assert result == pytest.approx(0.0)

    def test_subsystem_level_formula(self) -> None:
        # 3 subsystems × (12000×3 + 4000×15)/1e6 = 3 × (36000+60000)/1e6 = 3 × 0.096 = 0.288
        pricing = CostPricing()
        estimates = SynthesisEstimates()
        result = project_synthesis_cost(0, 0, 0, 3, 0, pricing, estimates)
        assert result == pytest.approx(0.288)

    def test_module_level_formula(self) -> None:
        # 5 modules × (8000×3 + 3000×15)/1e6 = 5 × (24000+45000)/1e6 = 5 × 0.069 = 0.345
        pricing = CostPricing()
        estimates = SynthesisEstimates()
        result = project_synthesis_cost(0, 0, 5, 0, 0, pricing, estimates)
        assert result == pytest.approx(0.345)

    def test_custom_pricing_all_levels(self) -> None:
        pricing = CostPricing(input_per_million=6.00, output_per_million=30.00)
        estimates = SynthesisEstimates()
        # 1 class: (1500×6 + 600×30)/1e6 = (9000+18000)/1e6 = 0.027
        result = project_synthesis_cost(1, 0, 0, 0, 0, pricing, estimates)
        assert result == pytest.approx(0.027)

    def test_system_overview_alone(self) -> None:
        # 1 × (16000×3 + 5000×15)/1e6 = (48000+75000)/1e6 = 0.123
        pricing = CostPricing()
        estimates = SynthesisEstimates()
        result = project_synthesis_cost(0, 0, 0, 0, 1, pricing, estimates)
        assert result == pytest.approx(0.123)
