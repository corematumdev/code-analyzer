"""Integration test — idempotent enrichment re-run (Feature 002 mirror) — T045.

SC-004, US1 acceptance scenario 4.

Verifies that re-running the Enricher when all method specs are already cached
in the spec store results in ZERO calls to the LLM API.  This is the post-refactor
mirror of Feature 001's test_idempotent_rerun test — it confirms the caching logic
survived the LLM provider abstraction refactor intact.

The test uses the committed multimodule-fixture project, so it requires Maven
and jQAssistant.  No real Anthropic API key is needed: the first enrich pass uses
a respx-mocked LLMClient; the second pass uses a "fail-if-called" mock and asserts
zero calls.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from code_analyzer.config import CostPricing, EnrichmentConfig, LLMConfig, ScanConfig
from code_analyzer.enrichment.enricher import Enricher
from code_analyzer.graph.json_store import JsonGraphStore
from code_analyzer.graph.source_store import FilesystemSourceStore
from code_analyzer.graph.spec_store import FilesystemSpecStore
from code_analyzer.llm.client import LLMClient
from code_analyzer.reporting.cost_tracker import CostTracker
from tests.conftest import ENRICHMENT_SPEC_INPUT, _tool_use_response

# ---------------------------------------------------------------------------
# Fixture project location
# ---------------------------------------------------------------------------

_WORKSPACE_ROOT = Path(__file__).parent.parent.parent
FIXTURE_ROOT = _WORKSPACE_ROOT / "multimodule-fixture"

_CONFIG = LLMConfig(model="claude-sonnet-4-5", api_key_env="ANTHROPIC_API_KEY")
_PRICING = CostPricing(input_per_million=3.00, output_per_million=15.00)

# ---------------------------------------------------------------------------
# T045 — SC-004: re-run produces zero LLM calls
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_rerun_makes_zero_llm_calls(tmp_path: Path) -> None:
    """SC-004, US1 acceptance scenario 4.

    Step 1 — Run the Scanner to populate the graph store and source store.
    Step 2 — Run the Enricher with a respx mock (populate the spec store).
    Step 3 — Run the Enricher again with a "fail-if-called" respx mock.
              Assert the mock received ZERO calls.

    This verifies that the cache-hit path in Enricher works correctly through
    the post-refactor LLMProvider abstraction chain.
    """
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    graph_store = JsonGraphStore(output_path=output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)

    # --- Step 1: Scan -------------------------------------------------------
    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules >= 1, (
        "Scan produced zero modules — check Maven/jQAssistant setup."
    )

    # --- Step 2: First enrich pass (populates spec_store) -------------------
    with respx.mock(
        base_url="https://api.anthropic.com", assert_all_called=False
    ) as mock_first:
        mock_first.post("/v1/messages").mock(
            return_value=httpx.Response(
                200,
                json=_tool_use_response("submit_method_spec", ENRICHMENT_SPEC_INPUT),
            )
        )
        llm_first = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
        enrich_report_first = Enricher(
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=llm_first,
            cost_tracker=CostTracker(),
            config=EnrichmentConfig(),
        ).enrich()

    # Sanity: at least one spec was produced on the first pass.
    assert enrich_report_first.total_methods >= 1, (
        "First enrich pass produced zero methods — fixture may be empty or scan failed."
    )

    # --- Step 3: Second enrich pass (all specs already cached) --------------
    # A mock that would return HTTP 500 if called: if any call reaches it,
    # the LLMClient will raise an error and the assertion below will fail.
    with respx.mock(
        base_url="https://api.anthropic.com", assert_all_called=False
    ) as mock_second:
        mock_second.post("/v1/messages").mock(
            return_value=httpx.Response(
                500,
                json={"type": "error", "error": {"type": "server_error", "message": "SHOULD NOT BE CALLED"}},
            )
        )
        llm_second = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
        enrich_report_second = Enricher(
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=llm_second,
            cost_tracker=CostTracker(),
            config=EnrichmentConfig(),
        ).enrich()

    # The cache-hit path must have short-circuited every method.
    assert mock_second.calls.call_count == 0, (
        f"Expected zero LLM calls on re-run; got {mock_second.calls.call_count}. "
        "The spec-store cache-hit path is broken in the post-refactor code. "
        "SC-004 / US1 acceptance scenario 4 FAILED."
    )

    # Cached count must equal the fresh count from first pass.
    assert enrich_report_second.cached >= enrich_report_first.fresh, (
        f"On re-run, cached={enrich_report_second.cached} < first-run fresh={enrich_report_first.fresh}. "
        "Some specs were not cached."
    )
