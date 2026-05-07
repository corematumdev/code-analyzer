"""Integration test: full pipeline (scan → enrich → synthesize) — T107.

SC-014 verification (mocked): runs all three stages against the committed
multimodule-fixture project with mocked LLMs and asserts that each stage
produced its expected output.  No real API key required.

Markers
-------
``@pytest.mark.requires_jqassistant``
    Auto-skipped when jQAssistant binary is absent.
``@pytest.mark.requires_maven``
    Auto-skipped when ``mvn`` binary is absent from PATH.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Fixture project location
# ---------------------------------------------------------------------------

_WORKSPACE_ROOT = Path(__file__).parent.parent.parent
FIXTURE_ROOT = _WORKSPACE_ROOT / "multimodule-fixture"

PARENT_ID = "com.example:multimodule-fixture:1.0.0"
DOMAIN_ID = "com.example:domain:1.0.0"
WEB_ID = "com.example:web:1.0.0"


# ---------------------------------------------------------------------------
# T107 — SC-014 mocked end-to-end verification
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_run_all_multimodule_fixture(
    tmp_path: Path,
    mocked_llm_enrichment: object,
    mocked_llm_synthesis: object,
) -> None:
    """Full pipeline against the committed fixture with mocked LLMs.

    SC-014 verification (mocked): asserts all three stages complete
    successfully and produce their expected on-disk artefacts.

    Assertions
    ----------
    1. Scan produces a VerificationReport with ≥ 1 module and writes it to
       ``output/reports/scan-*.md``.
    2. SourceStore is populated (at least one source file written).
    3. Enrich produces an EnrichmentReport with fresh > 0 specs; mocked LLM
       was called at least once.
    4. EnrichmentReport written to ``output/reports/enrich-*.md``.
    5. Synthesize produces a SynthesisReport; mocked LLM was called.
    6. ``output/docs/system-overview.md`` exists and is non-empty.
    7. Module docs exist for domain and web; NOT for the pom parent.
    8. SynthesisReport written to ``output/reports/synthesis-*.md``.
    9. No uncaught exception from any stage (exit 0 equivalent).
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.json_store import JsonGraphStore
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.reporting.reports import (
        write_enrichment_report,
        write_synthesis_report,
    )
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    graph_store = JsonGraphStore(output_path=output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)
    summary_store = FilesystemSummaryStore(output_root=output_dir)
    cost_tracker = CostTracker()

    # -------------------------------------------------------------------
    # Stage 1 — Scan
    # -------------------------------------------------------------------
    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    # 1. At least one module scanned
    assert scan_report.total_modules >= 1, (
        f"Scan produced zero modules.  Compile failures: {scan_report.compile_failures}"
    )

    # 2. SourceStore populated
    assert scan_report.source_files_written >= 1, (
        "No source files written by the scan stage.  "
        "Check that FilesystemSourceStore is wired to Scanner."
    )

    # Scan report on disk
    from code_analyzer.scanner.scanner import _write_report as _write_scan_report
    scan_report_path = _write_scan_report(scan_report)
    assert scan_report_path.exists(), f"Scan report not found at {scan_report_path}"

    # -------------------------------------------------------------------
    # Stage 2 — Enrich
    # -------------------------------------------------------------------
    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=cost_tracker,
        config=EnrichmentConfig(),
    ).enrich()

    # 3. Fresh specs produced; mock was called
    assert enrich_report.fresh >= 1, (
        "Enrichment produced no FRESH specs.  "
        "Either all methods were trivial/generated, or the mock was not called."
    )
    assert enrich_report.total_methods >= 1

    # 4. EnrichmentReport on disk
    enrich_report_path = write_enrichment_report(enrich_report, output_dir)
    assert enrich_report_path.exists(), f"Enrich report not found at {enrich_report_path}"

    # -------------------------------------------------------------------
    # Stage 3 — Synthesize
    # -------------------------------------------------------------------
    synthesis_config = SynthesisConfig()
    synth_report = Synthesizer(
        graph_store=graph_store,
        spec_store=spec_store,
        summary_store=summary_store,
        llm_client=mocked_llm_synthesis,
        cost_tracker=cost_tracker,
        config=synthesis_config,
        output_root=output_dir,
    ).synthesize()

    # 5. Synthesis mock was called
    assert mocked_llm_synthesis.complete_text.call_count >= 1, (  # type: ignore[union-attr]
        "Synthesis mock LLM was never called — the cascade did not run."
    )

    # 6. system-overview.md exists and is non-empty
    overview = output_dir / "docs" / "system-overview.md"
    assert overview.exists(), f"system-overview.md not found at {overview}"
    assert overview.stat().st_size > 0, "system-overview.md is empty"

    # 7. Module docs for domain and web exist; parent (pom) has none
    def _module_doc(module_id: str) -> Path:
        return output_dir / "docs" / "modules" / safe_coordinate(module_id) / "architecture.md"

    assert _module_doc(DOMAIN_ID).exists(), "domain architecture.md missing"
    assert _module_doc(WEB_ID).exists(), "web architecture.md missing"
    assert not _module_doc(PARENT_ID).exists(), (
        "parent (pom) module must NOT have an architecture.md (FR-018 aggregator passthrough)"
    )

    # 8. SynthesisReport on disk
    synth_report_path = write_synthesis_report(synth_report, output_dir)
    assert synth_report_path.exists(), f"Synthesis report not found at {synth_report_path}"

    # 9. No exceptions above means "exit 0"
    assert synth_report is not None
