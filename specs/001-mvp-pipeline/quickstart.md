# Quickstart — code-analyzer MVP

**Feature**: 001-mvp-pipeline | **Date**: 2026-04-30 | **Plan**: [plan.md](./plan.md)

This guide gets a developer from a fresh checkout to running the full pipeline against the synthetic multimodule fixture, then their own Spring Boot project. It is the operational sibling of the plan and contracts: less normative, more procedural.

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| Python | 3.11+ | Verify: `python --version` |
| `uv` | latest | Install: `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Java | 17 LTS or 21 LTS | `java -version` should report 17 or 21 |
| Maven | 3.6+ | `mvn -v` |
| Git | any recent | -- |
| jQAssistant | 2.9.1 | Install at `~/tools/jqassistant`. Already done in this workspace. Verify: `jqassistant.sh --version` (or wherever your `bin/jqassistant` is on PATH). |
| Neo4j | 5.x | Default backend. Two options: (a) Neo4j Desktop with a local DBMS (recommended for development), (b) `testcontainers-python` for CI / integration test runs (Docker required). |
| Anthropic API key | -- | `export ANTHROPIC_API_KEY=...` for any command that calls the LLM (`enrich`, `audit`, `synthesize`, `run-all`). Not needed for `scan`, `cost`, `export-graph`, `import-graph`. |

**Supported target projects.** Java 17 / 21 LTS with Spring Boot 2.7+ / 3.x. Java 8 / 11 and Spring Boot 1.x are out of MVP scope (FR-001). Running scan against an unsupported version produces a clear warning at scan start; the run continues on best-effort basis.

## One-time project setup

```bash
git clone <repo-url> code-analyzer-v3 && cd code-analyzer-v3
uv sync                               # installs dependencies
cp config.toml.example config.toml    # adjust if needed (default values are sensible)
```

If using Neo4j Desktop:

1. Open Neo4j Desktop, create a new DBMS (Neo4j 5.x), set a password, start it.
2. Set the password via env var: `export NEO4J_PASSWORD=<your-password>`.
3. Verify connection: `uv run python -c "from neo4j import GraphDatabase; GraphDatabase.driver('bolt://localhost:7687', auth=('neo4j', '$NEO4J_PASSWORD')).verify_connectivity()"`.

## Run against the synthetic fixture

The synthetic fixture (`multimodule-fixture/`) is a tiny Spring Boot multi-module project committed in this repo. Use it for first-touch validation that the analyzer is wired up correctly. Mocked-LLM tests don't consume API budget.

```bash
uv run pytest tests/integration/test_multimodule_fixture.py -v
```

This runs the full integration suite against the fixture using the `mocked_llm_*` fixtures. Expected outcome: all tests pass; `output/` populated under the test run directory.

To exercise the CLI manually against the fixture (with real LLM):

```bash
# Note: spends a small amount of API budget on the fixture
uv run code-analyzer scan multimodule-fixture/ --reset
uv run code-analyzer enrich --max-cost 1.00
uv run code-analyzer synthesize --max-cost 0.50
ls output/docs/                       # system-overview.md and modules/<encoded-coord>/architecture.md
```

## Run against your own project

```bash
export ANTHROPIC_API_KEY=...
export NEO4J_PASSWORD=...

# Project the cost first — this makes zero LLM calls
uv run code-analyzer scan /path/to/your/project --reset
uv run code-analyzer enrich --dry-run
uv run code-analyzer synthesize --dry-run

# Inspect the projected cost in output/reports/projection-*.md.
# Then run for real with a budget guardrail:
uv run code-analyzer enrich --max-cost 25.00          # adjust based on projection
uv run code-analyzer synthesize --max-cost 10.00

# Or do all three at once with --dry-run first:
uv run code-analyzer run-all /path/to/your/project --dry-run
uv run code-analyzer run-all /path/to/your/project --max-cost 50.00
```

Outputs land in `./output/`:

- `docs/system-overview.md` — top-level system narrative + diagram.
- `docs/modules/<safe-encoded-coordinate>/architecture.md` — one per non-aggregator module.
- `docs/subsystems/<id>.md` — only when the project has > 10 modules.
- `reports/scan-*.md`, `reports/enrichment-*.md`, `reports/audit-*.md`, `reports/synthesis-*.md` — per-stage reports.
- `logs/run-*.log.jsonl` — structured logs (one event per line).
- `graph.jgf.json` (when `--backend jgf`) or via Neo4j Browser (when `--backend neo4j`) — structural graph.

## Common operations

### Resume after a cost-budget abort

`enrich` exits with code 2 when `--max-cost` is hit. Partial work is preserved. To resume:

```bash
uv run code-analyzer enrich --max-cost 50.00     # re-run with higher budget
                                                  # cached methods skipped, fresh ones continue
```

### Re-enrich after editing one method

The analyzer detects the change automatically. Just re-run `scan` and `enrich`:

```bash
uv run code-analyzer scan /path/to/your/project   # without --reset
uv run code-analyzer enrich
```

`scan` re-extracts line ranges from current source; the changed method's `spec_hash` differs; only that method gets a FRESH LLM call (FR-012).

### Check cost across multiple runs

```bash
uv run code-analyzer cost --all-runs --breakdown
```

### Switch backends

```bash
uv run code-analyzer export-graph my-graph.jgf
# Edit config.toml: graph.backend = "jgf"
uv run code-analyzer import-graph my-graph.jgf --reset
# Subsequent commands use JGF.
```

### Re-audit existing specs after improving the audit prompt

```bash
uv run code-analyzer audit --re-audit --ratio 0.20    # broader sample
```

### Explicitly skip the embedded audit

```bash
uv run code-analyzer enrich --no-audit                # cost-conscious mode
uv run code-analyzer audit --ratio 0.05               # later, lighter standalone audit
```

## Common pitfalls

| Symptom | Cause | Fix |
|---|---|---|
| `JqassistantBinaryNotFoundError` | jQAssistant not on PATH | `export PATH=$PATH:~/tools/jqassistant/bin` (and add to `~/.zshrc`) |
| `MavenBinaryNotFoundError` | Maven not on PATH | `brew install maven` (or your distro's package) |
| `LLMAuthError` | `ANTHROPIC_API_KEY` not set or invalid | Re-export the key. Verify with `curl -H "x-api-key: $ANTHROPIC_API_KEY" https://api.anthropic.com/...` |
| `BackendUnavailableError` (Neo4j) | DBMS not started or wrong password | Start the DBMS in Neo4j Desktop; `export NEO4J_PASSWORD=...` |
| `AuditFailureBlocksSynthesisError` | Audit pass-rate < 80% | Inspect `output/reports/audit-*.md`. Either fix the underlying issue (improve prompt? widen sample?), then re-enrich, or pass `--force` to override knowingly. |
| Synthesis output references unknown FQNs | LLM hallucinated despite grounding | Check the synthesis report's "Reference lint" section. Persistent issues across runs indicate prompt-level work needed; one-offs are OK. |
| `EncodingError` on a source file | Non-UTF-8 source file | Convert source files to UTF-8 (Java sources should be UTF-8 anyway). The verification report lists offenders. |
| Java 8 / Spring Boot 1.x project | Out of MVP scope | The scan emits a warning. Best-effort processing may produce useful output but is not validated. |

## Running the test suite

```bash
# Unit tests (fast, no external dependencies)
uv run pytest tests/unit/ -v

# Integration tests against the synthetic fixture (mocked LLM, no API budget)
uv run pytest tests/integration/test_multimodule_fixture.py -v

# Live-LLM tests against the user's project (real API budget)
export CODE_ANALYZER_TEST_PROJECT=/path/to/your/project
export ANTHROPIC_API_KEY=...
uv run pytest tests/integration/test_user_project.py -v --live-llm
```

The pytest `--live-llm` flag is distinct from any CLI flag. It gates live integration tests so a normal `pytest` run uses mocks and incurs no API cost.

## What success looks like (per build prompt §13 / spec SCs)

After a clean run-all against your project:

- `output/docs/system-overview.md` exists, opens cleanly, includes a Mermaid architecture diagram and a system narrative.
- `output/docs/modules/<...>/architecture.md` exists for each non-aggregator module, includes the standard sections (Purpose, Public surface, Inter-module dependencies, Cross-module method calls, Mermaid diagram, Confidence).
- `output/reports/scan-*.md` shows expected module / class / method counts; no surprising "Findings".
- `output/reports/enrichment-*.md` shows confidence distribution skewed toward HIGH / MEDIUM (not LOW) for most methods.
- `output/reports/audit-*.md` shows pass-rate ≥ 90% (PASSED), or 80–90% (WARNED, with explanation).
- `output/reports/synthesis-*.md` shows zero or near-zero Mermaid fallbacks and reference-lint warnings.
- A second run-all on unchanged source completes in seconds and makes zero LLM calls (Hard Gate IV).
- Modifying one method and re-running enrich produces exactly one FRESH LLM call (FR-012); re-running synthesize regenerates only the affected dependency chain (FR-020).
