"""Integration tests against the user's real project — T108, T109, T110.

These tests are gated behind environment variables and pytest flags so they
never run in CI without explicit opt-in.

Gating summary
--------------
``CODE_ANALYZER_TEST_PROJECT``
    Path to the user's Maven project root (must contain a ``pom.xml``).
    All three tests skip when this variable is unset.

``ANTHROPIC_API_KEY``
    Live Anthropic API key.  Required for T109 and T110 only.

``--live-llm``
    Pytest flag (registered in ``tests/conftest.py``).  Required for T109
    and T110 only.

``requires_maven`` / ``requires_jqassistant``
    Auto-skipped by ``tests/integration/conftest.py`` when the binaries
    are absent.

Running locally
---------------
Scan only (T108)::

    CODE_ANALYZER_TEST_PROJECT=/path/to/project \\
    pytest tests/integration/test_user_project.py::test_scan_user_project -v

Full pipeline with live LLM (T109 + T110)::

    CODE_ANALYZER_TEST_PROJECT=/path/to/project \\
    ANTHROPIC_API_KEY=sk-ant-... \\
    pytest tests/integration/test_user_project.py --live-llm -v
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Skip helpers
# ---------------------------------------------------------------------------

_TEST_PROJECT_ENV = "CODE_ANALYZER_TEST_PROJECT"
_ANTHROPIC_KEY_ENV = "ANTHROPIC_API_KEY"

_SKIP_NO_PROJECT = pytest.mark.skipif(
    not os.environ.get(_TEST_PROJECT_ENV),
    reason=(
        f"{_TEST_PROJECT_ENV} environment variable is not set.  "
        "Point it to a Maven project root (directory containing pom.xml) "
        "to enable user-project integration tests."
    ),
)

_SKIP_NO_API_KEY = pytest.mark.skipif(
    not os.environ.get(_ANTHROPIC_KEY_ENV),
    reason=(
        f"{_ANTHROPIC_KEY_ENV} environment variable is not set.  "
        "A live Anthropic API key is required for this test."
    ),
)


def _project_path() -> Path:
    """Return the user's test project path (caller must ensure env var is set)."""
    return Path(os.environ[_TEST_PROJECT_ENV])


# ---------------------------------------------------------------------------
# T108 — scan against the user's real project (no LLM required)
# ---------------------------------------------------------------------------


@_SKIP_NO_PROJECT
@pytest.mark.requires_maven
@pytest.mark.requires_jqassistant
def test_scan_user_project(tmp_path: Path) -> None:
    """Scan the user's real project and assert structural properties.

    No LLM key required.  Verifies FR-026 preconditions.

    Assertions
    ----------
    1. At least one ModuleNode in the graph.
    2. At least one class with a Spring stereotype
       (controller / service / repository).
    3. At least one method flagged as generated (is_generated=True).
    4. SourceStore populated (source_files_written ≥ 1).
    5. Verification report written to output/reports/scan-*.md.
    """
    from code_analyzer.config import ScanConfig
    from code_analyzer.graph.json_store import JsonGraphStore
    from code_analyzer.graph.models import ClassNode
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.scanner.scanner import _write_report as _write_scan_report

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    project = _project_path()
    assert (project / "pom.xml").exists(), (
        f"{_TEST_PROJECT_ENV}={project} does not contain a pom.xml.  "
        "Point the variable to the Maven project root."
    )

    graph_store = JsonGraphStore(output_path=output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(project.resolve(), reset=True)

    # 1. At least one module
    assert scan_report.total_modules >= 1, (
        f"Scan of {project} produced zero modules.  "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # 2. At least one Spring-stereotyped class
    spring_stereotypes = {"controller", "service", "repository", "component"}
    found_stereotype = False
    for module in graph_store.get_modules():
        for cls in graph_store.get_classes_in_module(module.id):
            node = graph_store.get_node(cls.id)
            if isinstance(node, ClassNode):
                annotations = {a.name.lower() for a in (node.annotations or [])}
                if annotations & spring_stereotypes:
                    found_stereotype = True
                    break
        if found_stereotype:
            break

    assert found_stereotype, (
        "No Spring-stereotyped class (Controller/Service/Repository/Component) "
        f"found in {project}.  The project may not be a Spring Boot project, "
        "or the scanner did not translate annotation metadata."
    )

    # 3. At least one generated method
    from code_analyzer.graph.models import MethodNode

    found_generated = False
    for module in graph_store.get_modules():
        for cls in graph_store.get_classes_in_module(module.id):
            for method in graph_store.get_methods_in_class(cls.id):
                node = graph_store.get_node(method.id)
                if isinstance(node, MethodNode) and node.is_generated:
                    found_generated = True
                    break
            if found_generated:
                break
        if found_generated:
            break

    assert found_generated, (
        "No generated method (is_generated=True) found in the scanned graph.  "
        "Expected Lombok-generated or Spring Data JPA methods."
    )

    # 4. SourceStore populated
    assert scan_report.source_files_written >= 1, (
        "No source files written to SourceStore.  "
        "Check that the source_loader stage ran successfully."
    )

    # 5. Scan report on disk
    report_path = _write_scan_report(scan_report)
    assert report_path.exists(), f"Scan report not found at {report_path}"

    # Surface the report location for diagnostic visibility
    print(f"\nScan report: {report_path}")
    print(
        f"Modules: {scan_report.total_modules}, "
        f"Classes: {scan_report.total_classes}, "
        f"Methods: {scan_report.total_methods}"
    )


# ---------------------------------------------------------------------------
# T109 — full pipeline with live LLM (SC-014 live verification)
# ---------------------------------------------------------------------------


@_SKIP_NO_PROJECT
@_SKIP_NO_API_KEY
@pytest.mark.live_llm
@pytest.mark.requires_maven
@pytest.mark.requires_jqassistant
def test_full_pipeline_live_llm(tmp_path: Path) -> None:
    """Full pipeline against the user's project with the live Anthropic API.

    SC-014 live verification: scan → enrich (with embedded audit) → synthesize.

    Assertions
    ----------
    1. Scan completes with ≥ 1 module and 0 hard failures.
    2. Enrich produces fresh MethodSpecs (> 0 FRESH).
    3. Audit classifies as PASSED or WARNED (not FAILED).
    4. Synthesize produces a SynthesisReport; system-overview.md is non-empty.
    5. No uncaught exception from any stage (exit 0 equivalent).
    """
    from code_analyzer.config import (
        AuditConfig,
        EnrichmentConfig,
        LLMConfig,
        ScanConfig,
        SynthesisConfig,
    )
    from code_analyzer.enrichment.auditor import Auditor
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.json_store import JsonGraphStore
    from code_analyzer.graph.models import MethodNode
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.llm.client import LLMClient
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.reporting.reports import (
        write_enrichment_report,
        write_synthesis_report,
    )
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer

    output_dir = tmp_path / "output"
    output_dir.mkdir()
    project = _project_path()

    # Shared infrastructure
    graph_store = JsonGraphStore(output_path=output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)
    summary_store = FilesystemSummaryStore(output_root=output_dir)
    cost_tracker = CostTracker()

    llm_config = LLMConfig()
    from code_analyzer.config import CostConfig
    pricing = CostConfig().pricing_for(llm_config.model)
    llm_client = LLMClient(config=llm_config, cost_pricing=pricing)

    # Stage 1 — Scan
    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(project.resolve(), reset=True)

    assert scan_report.total_modules >= 1, (
        f"Scan of {project} produced zero modules.  "
        f"Compile failures: {scan_report.compile_failures}"
    )
    assert len(scan_report.compile_failures) == 0, (
        f"Hard compile failure(s): {scan_report.compile_failures}"
    )

    # Stage 2 — Enrich
    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=EnrichmentConfig(),
    ).enrich()

    assert enrich_report.fresh >= 1, "Enrich produced no FRESH specs."
    write_enrichment_report(enrich_report, output_dir)

    # Stage 2b — Audit (embedded)
    sample_pool: list[MethodNode] = []
    for method_id in enrich_report.fresh_method_ids[:20]:  # cap at 20 for speed
        try:
            node = graph_store.get_node(method_id)
            if isinstance(node, MethodNode):
                sample_pool.append(node)
        except KeyError:
            pass

    if sample_pool:
        audit_report = Auditor(
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=llm_client,
            cost_tracker=cost_tracker,
            config=AuditConfig(),
            output_dir=output_dir,
        ).audit(
            sample_pool=iter(sample_pool),
            ratio=0.10,
        )
        assert audit_report.classification != "FAILED", (
            f"Audit FAILED (pass_rate={audit_report.pass_rate:.1%}).  "
            "Confidence grading may be poorly calibrated for this project."
        )
        print(
            f"\nAudit: {audit_report.total_audited} sampled, "
            f"pass_rate={audit_report.pass_rate:.1%}, "
            f"classification={audit_report.classification}"
        )

    # Stage 3 — Synthesize
    synth_report = Synthesizer(
        graph_store=graph_store,
        spec_store=spec_store,
        summary_store=summary_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=SynthesisConfig(),
        output_root=output_dir,
    ).synthesize()

    # system-overview.md must exist and be non-empty
    overview = output_dir / "docs" / "system-overview.md"
    assert overview.exists(), f"system-overview.md not found at {overview}"
    assert overview.stat().st_size > 0, "system-overview.md is empty"

    synth_path = write_synthesis_report(synth_report, output_dir)
    assert synth_path.exists()

    print(
        f"\nPipeline complete.  "
        f"Total cost: ${cost_tracker.total_usd():.4f} USD.  "
        f"Synthesis report: {synth_path}"
    )


# ---------------------------------------------------------------------------
# T110 — performance budgets (FR-026, FR-027, FR-028, SC-001–003, G-3)
# ---------------------------------------------------------------------------

_SCAN_BUDGET_SECONDS = 30 * 60          # FR-026 / SC-001: scan ≤ 30 min
_SYNTH_BUDGET_SECONDS = 30 * 60         # FR-027 / SC-003: synth ≤ 30 min
_ENRICH_MIN_METHODS_PER_HOUR = 1_000    # FR-028 / SC-002: ≥ 1,000 methods/hour


@_SKIP_NO_PROJECT
@_SKIP_NO_API_KEY
@pytest.mark.live_llm
@pytest.mark.requires_maven
@pytest.mark.requires_jqassistant
def test_performance_budgets(tmp_path: Path) -> None:
    """Verify per-stage performance budgets against the user's real project.

    FR-026 / SC-001: scan ≤ 30 min.
    FR-028 / SC-002: enrich throughput ≥ 1,000 methods/hour (averaged).
    FR-027 / SC-003: synthesize ≤ 30 min.
    G-3 verification: timings recorded to output/reports/performance-*.md.
    """
    from code_analyzer.config import (
        CostConfig,
        EnrichmentConfig,
        LLMConfig,
        ScanConfig,
        SynthesisConfig,
    )
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.json_store import JsonGraphStore
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.llm.client import LLMClient
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer

    output_dir = tmp_path / "output"
    output_dir.mkdir()
    project = _project_path()

    graph_store = JsonGraphStore(output_path=output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)
    summary_store = FilesystemSummaryStore(output_root=output_dir)
    cost_tracker = CostTracker()

    llm_config = LLMConfig()
    pricing = CostConfig().pricing_for(llm_config.model)
    llm_client = LLMClient(config=llm_config, cost_pricing=pricing)

    # -------------------------------------------------------------------
    # Stage 1 — Scan (FR-026 / SC-001)
    # -------------------------------------------------------------------
    t0_scan = time.monotonic()
    Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(project.resolve(), reset=True)
    t1_scan = time.monotonic()
    scan_elapsed = t1_scan - t0_scan

    assert scan_elapsed <= _SCAN_BUDGET_SECONDS, (
        f"FR-026 / SC-001 VIOLATED: scan took {scan_elapsed:.1f}s "
        f"(budget: {_SCAN_BUDGET_SECONDS}s / 30 min).  "
        f"Project may be too large, or jQAssistant is slow."
    )

    # -------------------------------------------------------------------
    # Stage 2 — Enrich (FR-028 / SC-002)
    # -------------------------------------------------------------------
    t0_enrich = time.monotonic()
    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=EnrichmentConfig(),
    ).enrich()
    t1_enrich = time.monotonic()
    enrich_elapsed = t1_enrich - t0_enrich

    fresh_count = enrich_report.fresh
    if fresh_count > 0 and enrich_elapsed > 0:
        methods_per_hour = (fresh_count / enrich_elapsed) * 3600
        assert methods_per_hour >= _ENRICH_MIN_METHODS_PER_HOUR, (
            f"FR-028 / SC-002 VIOLATED: enrich throughput "
            f"{methods_per_hour:.0f} methods/hour < {_ENRICH_MIN_METHODS_PER_HOUR}.  "
            f"({fresh_count} fresh methods in {enrich_elapsed:.1f}s)"
        )
    else:
        methods_per_hour = 0.0

    # -------------------------------------------------------------------
    # Stage 3 — Synthesize (FR-027 / SC-003)
    # -------------------------------------------------------------------
    t0_synth = time.monotonic()
    Synthesizer(
        graph_store=graph_store,
        spec_store=spec_store,
        summary_store=summary_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=SynthesisConfig(),
        output_root=output_dir,
    ).synthesize()
    t1_synth = time.monotonic()
    synth_elapsed = t1_synth - t0_synth

    assert synth_elapsed <= _SYNTH_BUDGET_SECONDS, (
        f"FR-027 / SC-003 VIOLATED: synthesize took {synth_elapsed:.1f}s "
        f"(budget: {_SYNTH_BUDGET_SECONDS}s / 30 min)."
    )

    # -------------------------------------------------------------------
    # Write performance report (G-3)
    # -------------------------------------------------------------------
    from datetime import UTC, datetime

    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    report_dir = output_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"performance-{ts}.md"

    def _fmt(seconds: float) -> str:
        m, s = divmod(int(seconds), 60)
        return f"{m}m {s:02d}s"

    lines = [
        "# Performance Budget Report",
        "",
        f"Generated: {datetime.now(UTC).isoformat()}",
        f"Project: `{project}`",
        "",
        "| Stage | Elapsed | Budget | Status |",
        "|---|---|---|---|",
        (
            f"| scan | {_fmt(scan_elapsed)} | {_fmt(_SCAN_BUDGET_SECONDS)} | "
            f"{'✓ PASS' if scan_elapsed <= _SCAN_BUDGET_SECONDS else '✗ FAIL'} |"
        ),
        (
            f"| enrich | {_fmt(enrich_elapsed)} "
            f"({methods_per_hour:.0f} methods/h) "
            f"| ≥ {_ENRICH_MIN_METHODS_PER_HOUR:,} methods/h | "
            f"{'✓ PASS' if methods_per_hour >= _ENRICH_MIN_METHODS_PER_HOUR or fresh_count == 0 else '✗ FAIL'} |"
        ),
        (
            f"| synthesize | {_fmt(synth_elapsed)} | {_fmt(_SYNTH_BUDGET_SECONDS)} | "
            f"{'✓ PASS' if synth_elapsed <= _SYNTH_BUDGET_SECONDS else '✗ FAIL'} |"
        ),
        "",
        f"Total cost: ${cost_tracker.total_usd():.4f} USD",
    ]
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(
        f"\nPerformance report: {report_path}\n"
        f"  scan:       {_fmt(scan_elapsed)}\n"
        f"  enrich:     {_fmt(enrich_elapsed)} ({methods_per_hour:.0f} methods/h)\n"
        f"  synthesize: {_fmt(synth_elapsed)}\n"
        f"  total cost: ${cost_tracker.total_usd():.4f} USD"
    )
