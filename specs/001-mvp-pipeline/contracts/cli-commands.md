# Contract: CLI commands

**Module**: `src/code_analyzer/cli/` and `src/code_analyzer/main.py` | **Plan**: [../plan.md](../plan.md)
**FRs**: FR-021 (Progress feedback), FR-024 (Cost projection), FR-025 (Cost guardrail), FR-030 (Configuration), FR-032 (Run status disambiguation), FR-034 (CLI-only), FR-034a (Stage independence + run-all)

## Purpose

The CLI is the analyzer's only user surface (FR-034). Eight commands cover the full pipeline plus utility operations. Each command is a thin Typer entry point that loads configuration, instantiates the appropriate stage class, and delegates. Common flags (`--config`, `--output-dir`, `--backend`, `-v`/`-vv`, `--max-cost`, `--dry-run`) are factored into `cli/common.py`.

## Commands

### 1. `code-analyzer scan <project-path>`

Run the scan stage.

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `<project-path>` | path | required | Path to the Maven project root (must contain a `pom.xml`). |
| `--backend` | enum | `neo4j` | `neo4j` or `jgf`. Recorded to `output/.backend`; subsequent stages read this to ensure consistency. |
| `--reset` | flag | False | Clear the `GraphStore` (and `output/.backend`) before scanning. |
| `--module <substring>` | str | None | Restrict scan to modules whose coordinate matches the substring. |
| `--output-dir <path>` | path | `./output` | Where to write all output. |
| `--config <path>` | path | `./config.toml` | Configuration file. |
| `-v` / `-vv` | flag | -- | Verbose / very verbose logging. |

**Side effects.** Writes graph to `GraphStore`, source files to `SourceStore`, verification report to `output/reports/scan-<ISO>.md`. Does not make LLM calls (FR-006).

**Exit codes.** `0` on success (scan completed); `1` on hard failure (Maven structure invalid, jQAssistant binary not found, etc.); `2` on partial failure (some modules failed to compile or scan, but the run produced a graph). FR-032 disambiguates these in the run-summary output.

### 2. `code-analyzer enrich`

Run the enrichment stage. Requires a populated `GraphStore` and `SourceStore` from a prior `scan`.

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `--audit-ratio <float>` | float | 0.10 | Fraction of fresh specs to audit (FR-009). `0.0` disables the embedded audit. |
| `--audit-warn-threshold` | float | 0.90 | (FR-010) |
| `--audit-fail-threshold` | float | 0.80 | (FR-010) |
| `--no-audit` | flag | False | Skip the embedded audit phase entirely. |
| `--max-cost <usd>` | float | None | Abort cleanly when running cost would exceed this (FR-025). |
| `--dry-run` | flag | False | Compute cost projection without LLM calls (FR-024). |
| `--module <substring>` | str | None | Restrict enrichment to modules matching the substring. |
| `--force` | flag | False | Regenerate all specs (ignore cache). |
| `--output-dir`, `--config`, `-v`/`-vv` | -- | -- | Common. |

**Side effects.** Writes `MethodSpec`s to `SpecStore`, updates `MethodNode.spec_hash` and `audit_status`, writes enrichment + audit reports.

**Exit codes.** `0` on success; `1` on hard failure (Anthropic auth, persistent network, malformed graph); `2` on cost-budget abort with partial work preserved; `3` on audit-failed (FR-010).

### 3. `code-analyzer audit`

Standalone audit command. Audits across the entire `SpecStore` rather than just freshly-generated specs.

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `--ratio <float>` | float | 0.10 | Sample ratio over the entire `SpecStore`. |
| `--warn-threshold` | float | 0.90 | (FR-010) |
| `--fail-threshold` | float | 0.80 | (FR-010) |
| `--re-audit` | flag | False | Include already-audited specs in the sample pool. |
| `--module <substring>` | str | None | Restrict audit to specs from methods in matching modules. |
| `--max-cost`, `--dry-run`, `--output-dir`, `--config`, `-v`/`-vv` | -- | -- | Common. |

**Exit codes.** `0` on PASSED, `2` on WARNED, `3` on FAILED (matches `enrich`).

### 4. `code-analyzer synthesize`

Run the synthesis stage.

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `--max-cost <usd>` | float | None | (FR-025) |
| `--dry-run` | flag | False | (FR-024) |
| `--module <substring>` | str | None | Restrict synthesis to matching modules (system overview always regenerates). |
| `--force` | flag | False | Two effects: (a) regenerate all summaries (ignore cache); (b) override audit-failure block (FR-010). |
| `--output-dir`, `--config`, `-v`/`-vv` | -- | -- | Common. |

**Side effects.** Writes `ClassSummary` / `PackageSummary` / `SubsystemSummary` to `SummaryStore`; writes Markdown to `output/docs/...`.

**Exit codes.** `0` on success; `1` on hard failure; `2` on cost-budget abort; `4` on audit-failure block (without `--force`).

### 5. `code-analyzer run-all <project-path>`

End-to-end pipeline (FR-034a / SC-014).

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `<project-path>` | path | required | Same as `scan`. |
| `--max-cost <usd>` | float | None | Total cost ceiling across all stages. |
| `--dry-run` | flag | False | Project total cost across all stages. |
| `--audit-ratio` etc. | -- | -- | Same as `enrich`. |
| All `scan` / `enrich` / `synthesize` flags | -- | -- | Forwarded to the respective stages. |

**Behavior.** Runs `scan` → `enrich` → `synthesize` in sequence. Each stage's output is the next's input. On any stage's hard failure (exit 1 or 4), the pipeline aborts. On stage exit 2 (partial / cost abort), the pipeline aborts cleanly with summary. On stage exit 3 (audit failed), synthesize is skipped (not run with `--force` automatically).

**Exit codes.** Forwarded from the failing stage; `0` if all three succeeded.

### 6. `code-analyzer export-graph <output-file>`

Export the graph to a JGF file regardless of the active backend.

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `<output-file>` | path | required | Destination path. |
| `--config`, `--output-dir`, `-v`/`-vv` | -- | -- | Common. |

**Behavior.** Reads from the configured backend, writes a JGF v2 file. Useful for sharing or for switching backends mid-project.

### 7. `code-analyzer import-graph <input-file>`

Import a JGF file into the configured backend.

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `<input-file>` | path | required | Source JGF file. |
| `--reset` | flag | False | Clear the backend before import. |
| Common flags | -- | -- | -- |

**Behavior.** Reads the JGF file, validates it conforms to JGF v2 + analyzer typed-node schema, writes to the active backend. The companion of `export-graph`.

### 8. `code-analyzer cost`

Token / cost analytics.

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `--from-log <path>` | path | None | Read a specific structured log file. |
| `--all-runs` | flag | False | Aggregate across all log files in `output/logs/`. |
| `--breakdown` | flag | False | Per-stage breakdown (scan / enrich / audit / synthesize). |
| `--output <path>` | path | stdout | Where to write the report. |
| `--config`, `--output-dir`, `-v`/`-vv` | -- | -- | Common. |

**Behavior.** Parses structured log files (per the namespace in research.md §11), computes totals, emits a Markdown report.

**No LLM calls.** Pure analytics.

## Common flags

| Flag | Behavior |
|---|---|
| `--config <path>` | Load TOML config (FR-030). Default: `./config.toml`. Env var overrides per `pydantic-settings`: e.g., `CODE_ANALYZER_LLM__MODEL=claude-sonnet-4-5`. |
| `--output-dir <path>` | Root for all output. Default: `./output/`. |
| `--backend <neo4j\|jgf>` | (scan only — recorded to `output/.backend`; other commands read it.) |
| `-v` / `-vv` | Increase log verbosity (INFO → DEBUG → TRACE). |

## Configuration (FR-030)

`config.toml.example` ships with documented defaults. Loaded by `config.py` via `pydantic-settings` (TOML source + env-var overrides).

```toml
[llm]
model = "claude-sonnet-4-5"
temperature = 0.0
max_tokens = 4096
api_key_env = "ANTHROPIC_API_KEY"

[graph]
backend = "neo4j"

[graph.neo4j]
uri = "bolt://localhost:7687"
user = "neo4j"
password_env = "NEO4J_PASSWORD"
database = "neo4j"

[graph.jgf]
output_path = "output/graph.jgf.json"

[scan]
maven_timeout_seconds = 60
jqassistant_timeout_seconds = 300

[enrichment]
prompt_version = "enrichment-v1.0"

[audit]
ratio = 0.10
warn_threshold = 0.90
fail_threshold = 0.80

[synthesis]
prompt_version_class = "synthesis-class-v1.0"
prompt_version_module = "synthesis-module-v1.0"
prompt_version_overview = "synthesis-overview-v1.0"
package_threshold = 30
subsystem_threshold = 10

[synthesis.subsystem_overrides]
# "com.example:billing-tax:1.0" = "billing"

[cost.pricing.claude-sonnet-4-5]
input_per_million = 3.00
output_per_million = 15.00

[cost.estimates.enrichment]
input_tokens = 2500
output_tokens = 800

[cost.estimates.audit]
input_tokens = 1500
output_tokens = 200

[cost.estimates.synthesis.class]
input_tokens = 1500
output_tokens = 600

# (additional [cost.estimates.synthesis.<level>] blocks per research.md §9)
```

## `--live-llm` removed

The `--live-llm` CLI flag (build prompt §6.2 / §6.3) is removed from the production CLI per research.md §10. The pytest-only `--live-llm` flag is preserved (defined in `tests/conftest.py` via `pytest_addoption`; gates live integration tests).

## Run-status disambiguation (FR-032)

Each stage's run summary clearly distinguishes:
- **Success.** Exit 0. All planned work completed.
- **Cost-budget abort.** Exit 2. Partial work preserved. Run summary shows what was completed and what was deferred.
- **Audit-failed (enrich) or audit-blocked (synthesize).** Exit 3 or 4. Run summary points to the audit report.
- **Hard failure.** Exit 1. Run summary shows the error and remediation hint.

## Error contract

Errors raised by a stage propagate to the CLI layer, which:
1. Logs the error via `structlog`.
2. Prints a clean, user-facing message to stderr (no stack traces unless `-vv`).
3. Exits with the appropriate code.

`-vv` enables stack traces for debugging.

## Test obligations

**Unit tests** (in `tests/unit/test_cli_*.py`, one file per command):
- Each command's flag parsing.
- Each command's exit codes for representative success / failure paths.
- Config loading and env-var override behavior.
- Backend marker (`output/.backend`) read / write consistency between `scan` and subsequent commands.
- The `--module` substring matching.

**Integration tests**:
- `tests/integration/test_run_all.py::test_run_all_multimodule_fixture` (build prompt §13 success criterion 7): full end-to-end with mocks, asserts all stages produced their expected output.
- `tests/integration/test_run_all.py::test_run_all_user_project_live_llm` (gated): full end-to-end with real LLM against the user's project. This is the SC-014 verification.
