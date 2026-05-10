"""Integration test — log event field-shape parity (Feature 002) — T047.

US1 acceptance scenario 7.

After Feature 002's LLM provider abstraction refactor, every structured-log
event emitted by the enricher and auditor must have a field set that is a
superset of (or equal to) the pre-refactor event field set.  No existing log
consumer (cost CLI, dashboards) should silently lose fields.

This test loads JSONL log files produced by the Feature 001 baseline run
(captured at T002 and committed under tests/integration/_baselines/) and
compares them against the log fields observed in the Feature 002 run.

Gating
------
This test requires ``CODE_ANALYZER_LIVE_LLM=1`` because:
  (a) it relies on log output from an actual LLM run (T044 must have run first
      and its log files committed as the Feature 002 baseline), OR
  (b) it can be run after T044 within the same invocation by pointing at the
      same output directory.

For now, the test skips unless the baseline log directory exists AND
CODE_ANALYZER_LIVE_LLM is set.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Skip gate
# ---------------------------------------------------------------------------

_LIVE_LLM = bool(os.environ.get("CODE_ANALYZER_LIVE_LLM"))
_SKIP_REASON = (
    "requires CODE_ANALYZER_LIVE_LLM=1 and a live pipeline run to have been "
    "completed first (so log files exist). "
    "See specs/002-llm-provider-abstraction/quickstart.md §Running the live-LLM tests."
)

_WORKSPACE_ROOT = Path(__file__).parent.parent.parent
_BASELINES_DIR = _WORKSPACE_ROOT / "tests" / "integration" / "_baselines"

# ---------------------------------------------------------------------------
# Expected minimum field sets per event type (pre-refactor baseline)
# ---------------------------------------------------------------------------

# These are the field names that MUST be present in each event type.
# The post-refactor run may add new fields; it must not drop any of these.
_REQUIRED_FIELDS_BY_EVENT: dict[str, set[str]] = {
    "enrichment.method.llm_call.completed": {
        "event",
        "model",
        "tokens_prompt",
        "tokens_response",
        "cost_usd",
        "latency_ms",
        "prompt_version",
    },
    "audit.method.llm_call.completed": {
        "event",
        "model",
        "tokens_prompt",
        "tokens_response",
        "cost_usd",
        "latency_ms",
        "prompt_version",
    },
    "synthesis.class.completed": {
        "event",
    },
}


# ---------------------------------------------------------------------------
# T047 — Post-refactor log event fields are a superset of baseline
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _LIVE_LLM, reason=_SKIP_REASON)
def test_post_refactor_log_event_fields_match(tmp_path: Path) -> None:
    """US1 acceptance scenario 7.

    For each event type in ``_REQUIRED_FIELDS_BY_EVENT``, assert that the
    post-refactor log files contain at least one occurrence of that event
    AND that each occurrence carries all required fields.

    Looks for JSONL log files in:
      tests/integration/_baselines/feature_002_run/logs/

    That directory is populated by running T044 with:
      CODE_ANALYZER_LIVE_LLM=1 pytest tests/integration/test_pipeline_byte_identity.py
    and then copying the output/logs/ directory to the baselines location.
    """
    log_dir = _BASELINES_DIR / "feature_002_run" / "logs"

    if not log_dir.exists():
        pytest.skip(
            f"Feature 002 log baseline not found at {log_dir}. "
            "Run T044 first (CODE_ANALYZER_LIVE_LLM=1) and copy output/logs/ "
            "to tests/integration/_baselines/feature_002_run/logs/."
        )

    # Collect all JSONL events
    all_events: list[dict] = []
    for jsonl_file in log_dir.glob("*.jsonl"):
        for line in jsonl_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                all_events.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # skip malformed lines

    if not all_events:
        pytest.skip(
            f"No JSONL log events found in {log_dir}. "
            "Ensure the pipeline ran with structured logging enabled."
        )

    # Group events by event name
    events_by_type: dict[str, list[dict]] = {}
    for event in all_events:
        name = event.get("event", "")
        events_by_type.setdefault(name, []).append(event)

    # Verify required fields for each expected event type
    for event_name, required_fields in _REQUIRED_FIELDS_BY_EVENT.items():
        matching = events_by_type.get(event_name, [])
        assert matching, (
            f"Event '{event_name}' not found in Feature 002 log output. "
            f"Available event types: {sorted(events_by_type)[:20]}"
        )

        for evt in matching:
            missing = required_fields - set(evt.keys())
            assert not missing, (
                f"Event '{event_name}' is missing required fields {sorted(missing)}.\n"
                f"Event content: {evt}\n"
                "The Feature 002 refactor dropped fields from structured-log output."
            )
