"""Unit tests for the ``code-analyzer cost`` command (T106).

Obligations:
  - Parser extracts correct totals from a fixture JSONL log file.
  - Unknown / irrelevant event keys are silently ignored.
  - Per-stage breakdown groups enrichment / audit / synthesis events correctly.
  - Multi-run aggregation (--all-runs) sums across all log files.
  - --from-log reads a specific file regardless of output/logs/ contents.
  - --output writes the Markdown report to a file; stdout is empty.
  - Missing log directory or empty log directory exits with code 1.
  - "No events" path produces an informative Markdown note, exit 0.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from code_analyzer.cli.cost_cmd import _LLM_COST_EVENTS, _build_report, _parse_log_file
from code_analyzer.logging_events import (
    EVENT_AUDIT_METHOD_LLM_CALL_COMPLETED,
    EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED,
    EVENT_SYNTHESIS_CLASS_COMPLETED,
    EVENT_SYNTHESIS_MODULE_COMPLETED,
    EVENT_SYNTHESIS_SYSTEM_OVERVIEW_COMPLETED,
)
from code_analyzer.main import app

_runner = CliRunner()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _jsonl_line(
    event: str,
    *,
    run_id: str = "run-abc",
    stage: str = "enrich",
    tokens_prompt: int = 100,
    tokens_response: int = 50,
    cost_usd: float = 0.001,
    model: str = "claude-sonnet-4-5",
    timestamp: str = "2026-05-04T20:00:00Z",
    **extra: object,
) -> str:
    obj: dict[str, object] = {
        "event": event,
        "run_id": run_id,
        "stage": stage,
        "tokens_prompt": tokens_prompt,
        "tokens_response": tokens_response,
        "cost_usd": cost_usd,
        "model": model,
        "timestamp": timestamp,
    }
    obj.update(extra)
    return json.dumps(obj)


def _write_log(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# _parse_log_file — unit tests for the pure parser
# ---------------------------------------------------------------------------


class TestParseLogFile:
    def test_extracts_single_enrich_event(self, tmp_path: Path) -> None:
        log = tmp_path / "run-001.log.jsonl"
        _write_log(log, [
            _jsonl_line(
                EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED,
                run_id="r1",
                tokens_prompt=200,
                tokens_response=80,
                cost_usd=0.002,
            )
        ])
        records = _parse_log_file(log)
        assert len(records) == 1
        r = records[0]
        assert r.run_id == "r1"
        assert r.total_calls == 1
        assert r.total_tokens_prompt == 200
        assert r.total_tokens_response == 80
        assert r.total_cost_usd == pytest.approx(0.002)

    def test_ignores_non_cost_events(self, tmp_path: Path) -> None:
        log = tmp_path / "run-001.log.jsonl"
        _write_log(log, [
            _jsonl_line("scan.reactor.discovered", cost_usd=0.0),
            _jsonl_line("enrichment.run.started", cost_usd=0.0),
            _jsonl_line(EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED, cost_usd=0.001),
        ])
        records = _parse_log_file(log)
        assert len(records) == 1
        assert records[0].total_calls == 1

    def test_ignores_malformed_json_lines(self, tmp_path: Path) -> None:
        log = tmp_path / "run-001.log.jsonl"
        _write_log(log, [
            "{ not valid json {{",
            _jsonl_line(EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED, cost_usd=0.001),
            "",
        ])
        records = _parse_log_file(log)
        assert len(records) == 1
        assert records[0].total_calls == 1

    def test_groups_multiple_events_by_run_id(self, tmp_path: Path) -> None:
        log = tmp_path / "run-001.log.jsonl"
        _write_log(log, [
            _jsonl_line(EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED, run_id="r1", cost_usd=0.001),
            _jsonl_line(EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED, run_id="r1", cost_usd=0.002),
            _jsonl_line(EVENT_SYNTHESIS_CLASS_COMPLETED, run_id="r2", cost_usd=0.003),
        ])
        records = _parse_log_file(log)
        assert len(records) == 2
        by_id = {r.run_id: r for r in records}
        assert by_id["r1"].total_calls == 2
        assert by_id["r1"].total_cost_usd == pytest.approx(0.003)
        assert by_id["r2"].total_calls == 1
        assert by_id["r2"].total_cost_usd == pytest.approx(0.003)

    def test_stage_breakdown_in_record(self, tmp_path: Path) -> None:
        log = tmp_path / "run-001.log.jsonl"
        _write_log(log, [
            _jsonl_line(EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED, run_id="r1", cost_usd=0.001),
            _jsonl_line(EVENT_AUDIT_METHOD_LLM_CALL_COMPLETED, run_id="r1", cost_usd=0.0005),
            _jsonl_line(EVENT_SYNTHESIS_CLASS_COMPLETED, run_id="r1", cost_usd=0.002),
            _jsonl_line(EVENT_SYNTHESIS_MODULE_COMPLETED, run_id="r1", cost_usd=0.003),
        ])
        records = _parse_log_file(log)
        assert len(records) == 1
        r = records[0]
        assert r.total_calls == 4
        assert "enrich" in r.by_stage
        assert "audit" in r.by_stage
        assert "synthesize" in r.by_stage
        assert r.by_stage["enrich"].calls == 1
        assert r.by_stage["audit"].calls == 1
        assert r.by_stage["synthesize"].calls == 2
        assert r.by_stage["synthesize"].cost_usd == pytest.approx(0.005)

    def test_returns_empty_for_empty_file(self, tmp_path: Path) -> None:
        log = tmp_path / "run-001.log.jsonl"
        log.write_text("", encoding="utf-8")
        assert _parse_log_file(log) == []

    def test_returns_empty_for_missing_file(self, tmp_path: Path) -> None:
        log = tmp_path / "does-not-exist.log.jsonl"
        assert _parse_log_file(log) == []

    def test_all_seven_cost_events_are_recognised(self, tmp_path: Path) -> None:
        """Every event in _LLM_COST_EVENTS must be parsed and counted."""
        log = tmp_path / "run-001.log.jsonl"
        lines = [
            _jsonl_line(event, run_id="r1", cost_usd=0.001)
            for event in _LLM_COST_EVENTS
        ]
        _write_log(log, lines)
        records = _parse_log_file(log)
        assert len(records) == 1
        assert records[0].total_calls == len(_LLM_COST_EVENTS)


# ---------------------------------------------------------------------------
# _build_report — unit tests for the report builder
# ---------------------------------------------------------------------------


class TestBuildReport:
    def _single_run(self, tmp_path: Path) -> object:
        from code_analyzer.cli.cost_cmd import _RunRecord
        r = _RunRecord(run_id="run-abc", log_file=tmp_path / "run-001.log.jsonl")
        r.add("enrich", 200, 80, 0.002, "2026-05-04T20:00:00Z")
        r.add("audit", 100, 40, 0.001, "2026-05-04T20:01:00Z")
        r.add("synthesize", 300, 120, 0.003, "2026-05-04T20:02:00Z")
        return r

    def test_summary_section_present(self, tmp_path: Path) -> None:
        r = self._single_run(tmp_path)
        md = _build_report(runs=[r], log_files=[tmp_path / "f.jsonl"], breakdown=False, all_runs=False)
        assert "## Summary" in md
        assert "Total cost (USD)" in md
        assert "$0.006" in md  # 0.002 + 0.001 + 0.003

    def test_breakdown_table_included_when_requested(self, tmp_path: Path) -> None:
        r = self._single_run(tmp_path)
        md = _build_report(runs=[r], log_files=[tmp_path / "f.jsonl"], breakdown=True, all_runs=False)
        assert "## Per-Stage Breakdown" in md
        assert "| enrich |" in md
        assert "| audit |" in md
        assert "| synthesize |" in md

    def test_breakdown_table_absent_by_default(self, tmp_path: Path) -> None:
        r = self._single_run(tmp_path)
        md = _build_report(runs=[r], log_files=[tmp_path / "f.jsonl"], breakdown=False, all_runs=False)
        assert "Per-Stage Breakdown" not in md

    def test_per_run_table_for_all_runs_multi(self, tmp_path: Path) -> None:
        from code_analyzer.cli.cost_cmd import _RunRecord
        r1 = _RunRecord(run_id="r1", log_file=tmp_path / "a.jsonl")
        r1.add("enrich", 100, 40, 0.001, "2026-05-04T20:00:00Z")
        r2 = _RunRecord(run_id="r2", log_file=tmp_path / "b.jsonl")
        r2.add("synthesize", 200, 80, 0.002, "2026-05-04T21:00:00Z")
        md = _build_report(runs=[r1, r2], log_files=[tmp_path / "a.jsonl", tmp_path / "b.jsonl"],
                           breakdown=False, all_runs=True)
        assert "## Per-Run Breakdown" in md
        assert "r1" in md
        assert "r2" in md

    def test_no_per_run_table_for_single_run(self, tmp_path: Path) -> None:
        r = self._single_run(tmp_path)
        md = _build_report(runs=[r], log_files=[tmp_path / "f.jsonl"], breakdown=False, all_runs=True)
        assert "Per-Run Breakdown" not in md

    def test_empty_runs_shows_note(self, tmp_path: Path) -> None:
        md = _build_report(runs=[], log_files=[tmp_path / "f.jsonl"], breakdown=False, all_runs=False)
        assert "No LLM cost events found" in md


# ---------------------------------------------------------------------------
# CLI integration via CliRunner
# ---------------------------------------------------------------------------


class TestCostCLI:
    def _setup_log_dir(self, tmp_path: Path, *, n_enrich: int = 3, n_synth: int = 2) -> Path:
        """Write a single fixture log file and return the output_dir."""
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        lines = []
        for i in range(n_enrich):
            lines.append(
                _jsonl_line(
                    EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED,
                    run_id="r1",
                    tokens_prompt=100,
                    tokens_response=50,
                    cost_usd=0.001,
                    timestamp=f"2026-05-04T20:0{i}:00Z",
                )
            )
        for i in range(n_synth):
            lines.append(
                _jsonl_line(
                    EVENT_SYNTHESIS_CLASS_COMPLETED,
                    run_id="r1",
                    tokens_prompt=200,
                    tokens_response=100,
                    cost_usd=0.002,
                    timestamp=f"2026-05-04T20:1{i}:00Z",
                )
            )
        _write_log(log_dir / "run-20260504T200000Z.log.jsonl", lines)
        return tmp_path

    def test_default_run_prints_summary(self, tmp_path: Path) -> None:
        output_dir = self._setup_log_dir(tmp_path, n_enrich=3, n_synth=2)
        result = _runner.invoke(app, ["cost", "--output-dir", str(output_dir)])
        assert result.exit_code == 0
        assert "## Summary" in result.output
        assert "LLM calls" in result.output
        # 3 enrich × $0.001 + 2 synth × $0.002 = $0.007
        assert "0.007" in result.output

    def test_breakdown_flag_adds_stage_table(self, tmp_path: Path) -> None:
        output_dir = self._setup_log_dir(tmp_path, n_enrich=2, n_synth=1)
        result = _runner.invoke(app, ["cost", "--output-dir", str(output_dir), "--breakdown"])
        assert result.exit_code == 0
        assert "Per-Stage Breakdown" in result.output
        assert "enrich" in result.output
        assert "synthesize" in result.output

    def test_from_log_reads_specific_file(self, tmp_path: Path) -> None:
        specific_log = tmp_path / "specific.log.jsonl"
        _write_log(specific_log, [
            _jsonl_line(
                EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED,
                run_id="r-specific",
                cost_usd=0.0042,
            )
        ])
        result = _runner.invoke(app, ["cost", "--from-log", str(specific_log)])
        assert result.exit_code == 0
        assert "0.004200" in result.output

    def test_all_runs_aggregates_multiple_files(self, tmp_path: Path) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        for i, run_id in enumerate(["r1", "r2", "r3"]):
            _write_log(
                log_dir / f"run-2026050{i}T000000Z.log.jsonl",
                [
                    _jsonl_line(
                        EVENT_SYNTHESIS_SYSTEM_OVERVIEW_COMPLETED,
                        run_id=run_id,
                        cost_usd=0.001,
                        timestamp=f"2026-05-0{i+1}T20:00:00Z",
                    )
                ],
            )
        result = _runner.invoke(app, ["cost", "--output-dir", str(tmp_path), "--all-runs"])
        assert result.exit_code == 0
        # 3 runs × $0.001 = $0.003
        assert "0.003" in result.output
        assert "3" in result.output  # log files count

    def test_output_flag_writes_file(self, tmp_path: Path) -> None:
        output_dir = self._setup_log_dir(tmp_path)
        out_file = tmp_path / "out" / "report.md"
        result = _runner.invoke(
            app,
            ["cost", "--output-dir", str(output_dir), "--output", str(out_file)],
        )
        assert result.exit_code == 0
        assert out_file.exists()
        content = out_file.read_text()
        assert "## Summary" in content
        # stdout should not contain the report itself, just the confirmation line
        assert "Cost report written to" in result.output

    def test_no_log_dir_exits_1(self, tmp_path: Path) -> None:
        empty_dir = tmp_path / "empty_output"
        empty_dir.mkdir()
        result = _runner.invoke(app, ["cost", "--output-dir", str(empty_dir)])
        assert result.exit_code == 1

    def test_empty_log_file_exits_0_with_note(self, tmp_path: Path) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        (log_dir / "run-20260504T000000Z.log.jsonl").write_text("", encoding="utf-8")
        result = _runner.invoke(app, ["cost", "--output-dir", str(tmp_path)])
        # Exit 0 — "no events" is a valid (informative) output, not an error
        assert result.exit_code == 0
        assert "No LLM cost events found" in result.output

    def test_per_stage_totals_match_expected_values(self, tmp_path: Path) -> None:
        """Assert exact token / cost totals for a precisely controlled fixture."""
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        lines = [
            # 2 enrich calls: 150 prompt each, 60 response each, $0.0015 each
            _jsonl_line(EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED, run_id="r1",
                        tokens_prompt=150, tokens_response=60, cost_usd=0.0015),
            _jsonl_line(EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED, run_id="r1",
                        tokens_prompt=150, tokens_response=60, cost_usd=0.0015),
            # 1 audit call: 120 prompt, 40 response, $0.0008
            _jsonl_line(EVENT_AUDIT_METHOD_LLM_CALL_COMPLETED, run_id="r1",
                        tokens_prompt=120, tokens_response=40, cost_usd=0.0008),
            # 1 synthesis call: 400 prompt, 150 response, $0.004
            _jsonl_line(EVENT_SYNTHESIS_CLASS_COMPLETED, run_id="r1",
                        tokens_prompt=400, tokens_response=150, cost_usd=0.004),
        ]
        _write_log(log_dir / "run-20260504T000000Z.log.jsonl", lines)

        result = _runner.invoke(
            app,
            ["cost", "--output-dir", str(tmp_path), "--breakdown"],
        )
        assert result.exit_code == 0

        # Grand total: 0.0015*2 + 0.0008 + 0.004 = 0.0078
        assert "0.007800" in result.output

        # Stage totals
        output = result.output
        # enrich: 2 calls
        enrich_line = next(line for line in output.splitlines() if "| enrich |" in line)
        assert "2" in enrich_line
        assert "0.003000" in enrich_line

        # audit: 1 call
        audit_line = next(line for line in output.splitlines() if "| audit |" in line)
        assert "1" in audit_line
        assert "0.000800" in audit_line

        # synthesize: 1 call
        synth_line = next(line for line in output.splitlines() if "| synthesize |" in line)
        assert "1" in synth_line
        assert "0.004000" in synth_line
