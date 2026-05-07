"""``code-analyzer cost`` command — T105.

Parses structured log files (``output/logs/run-*.log.jsonl``) produced during
enrichment, audit, and synthesis, then aggregates token and USD cost totals
and emits a Markdown report.

  code-analyzer cost [options]

No LLM calls are made.  Pure analytics.

Exit codes
----------
0  Report produced successfully (stdout or file).
1  No log files found, or all selected files are unreadable.

See ``contracts/cli-commands.md §8`` for the full flag specification.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from code_analyzer.cli.common import ConfigOption, OutputDirOption, VerboseFlag, VVerboseFlag
from code_analyzer.logging_events import (
    EVENT_AUDIT_METHOD_LLM_CALL_COMPLETED,
    EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED,
    EVENT_SYNTHESIS_CLASS_COMPLETED,
    EVENT_SYNTHESIS_MODULE_COMPLETED,
    EVENT_SYNTHESIS_PACKAGE_COMPLETED,
    EVENT_SYNTHESIS_SUBSYSTEM_COMPLETED,
    EVENT_SYNTHESIS_SYSTEM_OVERVIEW_COMPLETED,
)

# ---------------------------------------------------------------------------
# The closed set of log events that carry LLM cost data.
# Each event is mapped to its canonical stage label for the breakdown table.
# ---------------------------------------------------------------------------
_LLM_COST_EVENTS: dict[str, str] = {
    EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED: "enrich",
    EVENT_AUDIT_METHOD_LLM_CALL_COMPLETED: "audit",
    EVENT_SYNTHESIS_CLASS_COMPLETED: "synthesize",
    EVENT_SYNTHESIS_PACKAGE_COMPLETED: "synthesize",
    EVENT_SYNTHESIS_MODULE_COMPLETED: "synthesize",
    EVENT_SYNTHESIS_SUBSYSTEM_COMPLETED: "synthesize",
    EVENT_SYNTHESIS_SYSTEM_OVERVIEW_COMPLETED: "synthesize",
}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class _StageTotals:
    calls: int = 0
    tokens_prompt: int = 0
    tokens_response: int = 0
    cost_usd: float = 0.0


@dataclass
class _RunRecord:
    run_id: str
    log_file: Path
    first_ts: str = ""
    last_ts: str = ""
    by_stage: dict[str, _StageTotals] = field(default_factory=dict)

    def add(
        self, stage: str, tokens_prompt: int, tokens_response: int, cost_usd: float, ts: str
    ) -> None:
        if stage not in self.by_stage:
            self.by_stage[stage] = _StageTotals()
        st = self.by_stage[stage]
        st.calls += 1
        st.tokens_prompt += tokens_prompt
        st.tokens_response += tokens_response
        st.cost_usd += cost_usd
        if not self.first_ts or ts < self.first_ts:
            self.first_ts = ts
        if ts > self.last_ts:
            self.last_ts = ts

    @property
    def total_calls(self) -> int:
        return sum(s.calls for s in self.by_stage.values())

    @property
    def total_tokens_prompt(self) -> int:
        return sum(s.tokens_prompt for s in self.by_stage.values())

    @property
    def total_tokens_response(self) -> int:
        return sum(s.tokens_response for s in self.by_stage.values())

    @property
    def total_cost_usd(self) -> float:
        return sum(s.cost_usd for s in self.by_stage.values())


# ---------------------------------------------------------------------------
# CLI command
# ---------------------------------------------------------------------------


def cost(
    from_log: Annotated[
        Path | None,
        typer.Option(
            "--from-log",
            help=(
                "Read a specific log file (``output/logs/run-*.log.jsonl``). "
                "Mutually exclusive with --all-runs."
            ),
            metavar="PATH",
            exists=False,
        ),
    ] = None,
    all_runs: Annotated[
        bool,
        typer.Option(
            "--all-runs",
            help="Aggregate across all ``output/logs/run-*.log.jsonl`` files.",
            is_flag=True,
        ),
    ] = False,
    breakdown: Annotated[
        bool,
        typer.Option(
            "--breakdown",
            help="Include per-stage breakdown (enrich / audit / synthesize).",
            is_flag=True,
        ),
    ] = False,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            help="Write the report to this file instead of stdout.",
            metavar="PATH",
        ),
    ] = None,
    output_dir: OutputDirOption = Path("output"),
    config_path: ConfigOption = Path("config.toml"),  # noqa: ARG001
    verbose: VerboseFlag = False,  # noqa: ARG001
    very_verbose: VVerboseFlag = False,  # noqa: ARG001
) -> None:
    """Aggregate token / cost totals from structured run logs."""

    # --- Resolve log files ---
    log_files = _resolve_log_files(from_log=from_log, all_runs=all_runs, output_dir=output_dir)
    if not log_files:
        typer.echo(
            "No log files found. Run at least one pipeline stage first, "
            "or supply --from-log <path>.",
            err=True,
        )
        raise typer.Exit(code=1)

    # --- Parse ---
    runs: list[_RunRecord] = []
    for lf in log_files:
        parsed = _parse_log_file(lf)
        runs.extend(parsed)

    if not runs:
        typer.echo(
            f"Parsed {len(log_files)} log file(s) but found no LLM cost events. "
            "The logs may be from dry-run or scan-only runs (no LLM calls).",
            err=True,
        )
        # Still emit an empty report rather than hard-failing.
        runs = []

    # --- Build report ---
    md = _build_report(
        runs=runs,
        log_files=log_files,
        breakdown=breakdown,
        all_runs=all_runs,
    )

    # --- Write ---
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(md, encoding="utf-8")
        typer.echo(f"Cost report written to: {output}")
    else:
        sys.stdout.write(md)


# ---------------------------------------------------------------------------
# Log parsing
# ---------------------------------------------------------------------------


def _resolve_log_files(
    *,
    from_log: Path | None,
    all_runs: bool,
    output_dir: Path,
) -> list[Path]:
    """Return the list of JSONL log files to parse."""
    if from_log is not None:
        if not from_log.exists():
            typer.echo(f"Log file not found: {from_log}", err=True)
            raise typer.Exit(code=1)
        return [from_log]

    log_dir = output_dir / "logs"
    if not log_dir.exists():
        return []

    files = sorted(log_dir.glob("run-*.log.jsonl"))
    if not files:
        return []

    if all_runs:
        return files

    # Default: most recent single file.
    return [files[-1]]


def _parse_log_file(log_file: Path) -> list[_RunRecord]:
    """Parse one JSONL file; return one _RunRecord per distinct run_id found."""
    records: dict[str, _RunRecord] = {}

    try:
        lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue

        event = obj.get("event", "")
        if event not in _LLM_COST_EVENTS:
            continue

        stage = _LLM_COST_EVENTS[event]
        run_id = obj.get("run_id") or obj.get("stage") or "unknown"
        ts = obj.get("timestamp", "")

        tokens_prompt = int(obj.get("tokens_prompt", 0) or 0)
        tokens_response = int(obj.get("tokens_response", 0) or 0)
        cost_usd = float(obj.get("cost_usd", 0.0) or 0.0)

        if run_id not in records:
            records[run_id] = _RunRecord(run_id=run_id, log_file=log_file)
        records[run_id].add(stage, tokens_prompt, tokens_response, cost_usd, ts)

    return list(records.values())


# ---------------------------------------------------------------------------
# Report builder
# ---------------------------------------------------------------------------

_ALL_STAGES = ("enrich", "audit", "synthesize")


def _build_report(
    *,
    runs: list[_RunRecord],
    log_files: list[Path],
    breakdown: bool,
    all_runs: bool,
) -> str:
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines: list[str] = []

    lines.append("# Code-Analyzer Cost Report")
    lines.append("")
    lines.append(f"Generated: {now}")
    lines.append(f"Log files analysed: {len(log_files)}")
    scope = "all runs" if all_runs else "most recent run"
    lines.append(f"Scope: {scope}")
    lines.append("")

    if not runs:
        lines.append("*No LLM cost events found in the selected log files.*")
        lines.append("")
        lines.append("> This is normal for dry-run or scan-only executions.")
        return "\n".join(lines) + "\n"

    # --- Grand total ---
    grand_calls = sum(r.total_calls for r in runs)
    grand_prompt = sum(r.total_tokens_prompt for r in runs)
    grand_response = sum(r.total_tokens_response for r in runs)
    grand_cost = sum(r.total_cost_usd for r in runs)

    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| LLM calls | {grand_calls:,} |")
    lines.append(f"| Prompt tokens | {grand_prompt:,} |")
    lines.append(f"| Response tokens | {grand_response:,} |")
    lines.append(f"| **Total cost (USD)** | **${grand_cost:.6f}** |")
    lines.append("")

    # --- Per-run breakdown ---
    if all_runs and len(runs) > 1:
        lines.append("## Per-Run Breakdown")
        lines.append("")
        lines.append(
            "| Run ID | File | From | Calls | Prompt tokens | Response tokens | Cost (USD) |"
        )
        lines.append("|---|---|---|---|---|---|---|")
        for r in sorted(runs, key=lambda x: x.first_ts):
            lines.append(
                f"| `{r.run_id}` | `{r.log_file.name}` | {r.first_ts[:19]} "
                f"| {r.total_calls:,} | {r.total_tokens_prompt:,} "
                f"| {r.total_tokens_response:,} | ${r.total_cost_usd:.6f} |"
            )
        lines.append("")

    # --- Stage breakdown ---
    if breakdown:
        lines.append("## Per-Stage Breakdown")
        lines.append("")
        lines.append("| Stage | Calls | Prompt tokens | Response tokens | Cost (USD) |")
        lines.append("|---|---|---|---|---|")

        stage_totals: dict[str, _StageTotals] = {}
        for r in runs:
            for stage, st in r.by_stage.items():
                if stage not in stage_totals:
                    stage_totals[stage] = _StageTotals()
                agg = stage_totals[stage]
                agg.calls += st.calls
                agg.tokens_prompt += st.tokens_prompt
                agg.tokens_response += st.tokens_response
                agg.cost_usd += st.cost_usd

        for stage in _ALL_STAGES:
            if stage not in stage_totals:
                continue
            st = stage_totals[stage]
            lines.append(
                f"| {stage} | {st.calls:,} | {st.tokens_prompt:,} "
                f"| {st.tokens_response:,} | ${st.cost_usd:.6f} |"
            )

        # Any unexpected stages not in the canonical list
        for stage, st in sorted(stage_totals.items()):
            if stage in _ALL_STAGES:
                continue
            lines.append(
                f"| {stage} | {st.calls:,} | {st.tokens_prompt:,} "
                f"| {st.tokens_response:,} | ${st.cost_usd:.6f} |"
            )

        lines.append("")

    return "\n".join(lines) + "\n"
