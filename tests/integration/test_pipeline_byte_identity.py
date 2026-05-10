"""Integration tests — pipeline byte-identity verification — T044, T046.

These tests require a live Anthropic API key and are gated behind the
``CODE_ANALYZER_LIVE_LLM`` environment variable.  They are always skipped
in the normal CI run (no env var set).

To run them locally::

    CODE_ANALYZER_LIVE_LLM=1 ANTHROPIC_API_KEY=sk-... \\
        pytest tests/integration/test_pipeline_byte_identity.py -v

See ``specs/002-llm-provider-abstraction/quickstart.md`` §"Running the
live-LLM tests" for full instructions.

Tests
-----
T044: test_pipeline_output_bytes_match_baseline (SC-003, US1 acceptance scenario 2)
    Full pipeline (scan → enrich → synthesize) against multimodule-fixture;
    output compared against the pre-refactor baseline captured at T002.

T046: test_legacy_config_runs_unchanged (SC-010, US1 acceptance scenario 3)
    Same pipeline but with a legacy [llm] flat-field config.toml (no provider,
    no [llm.anthropic]).  Output must be byte-identical to T044's run.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Skip gate: both tests are skipped unless CODE_ANALYZER_LIVE_LLM=1
# ---------------------------------------------------------------------------

_LIVE_LLM = bool(os.environ.get("CODE_ANALYZER_LIVE_LLM"))
_SKIP_REASON = (
    "requires CODE_ANALYZER_LIVE_LLM=1 (real Anthropic API call). "
    "See specs/002-llm-provider-abstraction/quickstart.md §Running the live-LLM tests."
)

# ---------------------------------------------------------------------------
# Fixture project location
# ---------------------------------------------------------------------------

_WORKSPACE_ROOT = Path(__file__).parent.parent.parent
FIXTURE_ROOT = _WORKSPACE_ROOT / "multimodule-fixture"
_BASELINES_DIR = _WORKSPACE_ROOT / "tests" / "integration" / "_baselines"

# ---------------------------------------------------------------------------
# Normalization helpers — strip timestamps and run-IDs before byte comparison
# ---------------------------------------------------------------------------

_TIMESTAMP_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?")
_RUN_ID_PATTERN = re.compile(r'"run_id"\s*:\s*"[^"]+"')


def _normalize(text: str) -> str:
    """Strip timestamps and run-IDs for byte-level comparison."""
    text = _TIMESTAMP_PATTERN.sub("TIMESTAMP", text)
    text = _RUN_ID_PATTERN.sub('"run_id": "RUN_ID"', text)
    return text


def _collect_output_files(output_dir: Path) -> dict[str, str]:
    """Recursively collect text files under output_dir, normalized."""
    result: dict[str, str] = {}
    for path in output_dir.rglob("*"):
        if path.is_file() and path.suffix in {".md", ".json", ".jsonl"}:
            relative = path.relative_to(output_dir)
            result[str(relative)] = _normalize(path.read_text(encoding="utf-8"))
    return result


# ---------------------------------------------------------------------------
# T044 — Full pipeline byte identity against pre-refactor baseline
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _LIVE_LLM, reason=_SKIP_REASON)
@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_pipeline_output_bytes_match_baseline(tmp_path: Path) -> None:
    """SC-003, US1 acceptance scenario 2.

    Run the full pipeline (scan → enrich → synthesize) against the committed
    multimodule-fixture and compare normalized output against the pre-refactor
    baseline captured at T002.

    This test is the definitive regression gate for Feature 002: it proves
    that the LLM provider abstraction refactor produced zero observable change
    in pipeline output.
    """
    from code_analyzer.config import (
        AppConfig,
        EnrichmentConfig,
        ScanConfig,
        SynthesisConfig,
        config_from_dict,
    )
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.json_store import JsonGraphStore
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    # --- Load config (canonical post-refactor form) -------------------------
    config = config_from_dict(
        {
            "llm": {
                "provider": "anthropic",
                "anthropic": {
                    "model": "claude-sonnet-4-5",
                    "max_tokens": 4096,
                    "api_key_env": "ANTHROPIC_API_KEY",
                },
            }
        }
    )

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    _run_full_pipeline(config, output_dir)

    # --- Compare against baseline (if baseline exists) ----------------------
    baseline_dir = _BASELINES_DIR / "pre_refactor_2026-05-08"
    if not baseline_dir.exists():
        pytest.skip(
            f"Pre-refactor baseline not found at {baseline_dir}. "
            "Capture it first by running the pipeline against the Feature 001 "
            "branch and copying output/ to tests/integration/_baselines/pre_refactor_2026-05-08/."
        )

    baseline_files = _collect_output_files(baseline_dir)
    output_files = _collect_output_files(output_dir)

    missing = set(baseline_files) - set(output_files)
    assert not missing, f"Output is missing files present in baseline: {sorted(missing)}"

    for name, baseline_content in baseline_files.items():
        assert output_files.get(name) == baseline_content, (
            f"File {name} differs from pre-refactor baseline.\n"
            "This means Feature 002 changed observable output — investigate."
        )


# ---------------------------------------------------------------------------
# T046 — Legacy config produces identical output to canonical config
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _LIVE_LLM, reason=_SKIP_REASON)
@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_legacy_config_runs_unchanged(tmp_path: Path) -> None:
    """SC-010, US1 acceptance scenario 3.

    Run the pipeline with a pre-refactor legacy config (flat [llm].model etc.)
    and assert the output is byte-identical to T044's canonical-config run.

    This proves that FR-015 (legacy migration) produces exactly the same
    behavior as the canonical post-refactor config.
    """
    from code_analyzer.config import config_from_dict

    # Legacy config: NO provider, NO [llm.anthropic] sub-table.
    # The _migrate_legacy_fields validator must hoist these into the sub-table.
    legacy_config = config_from_dict(
        {
            "llm": {
                "model": "claude-sonnet-4-5",   # legacy flat form
                "max_tokens": 4096,
                "api_key_env": "ANTHROPIC_API_KEY",
                # no 'provider', no 'anthropic' sub-table
            }
        }
    )

    canonical_config = config_from_dict(
        {
            "llm": {
                "provider": "anthropic",
                "anthropic": {
                    "model": "claude-sonnet-4-5",
                    "max_tokens": 4096,
                    "api_key_env": "ANTHROPIC_API_KEY",
                },
            }
        }
    )

    legacy_output = tmp_path / "legacy"
    canonical_output = tmp_path / "canonical"
    legacy_output.mkdir()
    canonical_output.mkdir()

    _run_full_pipeline(legacy_config, legacy_output)
    _run_full_pipeline(canonical_config, canonical_output)

    legacy_files = _collect_output_files(legacy_output)
    canonical_files = _collect_output_files(canonical_output)

    assert set(legacy_files) == set(canonical_files), (
        "Legacy and canonical configs produced different sets of output files.\n"
        f"Only in legacy: {set(legacy_files) - set(canonical_files)}\n"
        f"Only in canonical: {set(canonical_files) - set(legacy_files)}"
    )

    for name in canonical_files:
        assert legacy_files[name] == canonical_files[name], (
            f"File {name} differs between legacy and canonical config runs.\n"
            "The FR-015 migration is not producing byte-identical behavior."
        )


# ---------------------------------------------------------------------------
# Shared pipeline runner
# ---------------------------------------------------------------------------


def _run_full_pipeline(config: object, output_dir: Path) -> None:
    """Run scan → enrich → synthesize, writing all output to *output_dir*."""
    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.json_store import JsonGraphStore
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer

    pricing = config.cost.pricing_for(config.llm.anthropic.model)  # type: ignore[union-attr]

    graph_store = JsonGraphStore(output_path=output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)
    spec_store = FilesystemSpecStore(output_root=output_dir)
    summary_store = FilesystemSummaryStore(output_root=output_dir)
    cost_tracker = CostTracker()

    from code_analyzer.llm.client import LLMClient

    llm_client = LLMClient(config=config.llm, cost_pricing=pricing)  # type: ignore[union-attr]

    Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=EnrichmentConfig(),
    ).enrich()

    Synthesizer(
        graph_store=graph_store,
        spec_store=spec_store,
        summary_store=summary_store,
        llm_client=llm_client,
        cost_tracker=cost_tracker,
        config=SynthesisConfig(),
        output_root=output_dir,
    ).synthesize()
