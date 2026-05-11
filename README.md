# code-analyzer

Scan Java Spring Boot Maven repositories into a structural graph, enrich each
method with a grounded LLM-generated specification, and synthesize hierarchical
Markdown documentation.

For full setup and usage instructions see
[`specs/001-mvp-pipeline/quickstart.md`](specs/001-mvp-pipeline/quickstart.md).

## Supported target projects

| Dimension | Supported | Out of scope (MVP) |
|---|---|---|
| **Java** | 17 LTS, 21 LTS | 8, 11, 23+ |
| **Spring Boot** | 2.7.x, 3.0.x – 3.x (latest) | 1.x, 2.0–2.6 |
| **Build system** | Maven (single-module and multi-module reactor) | Gradle |
| **Project layout** | `src/main/java` scanned; `src/test/java` excluded | Kotlin source trees |

Running scan on an unsupported Java or Spring Boot version emits a clear warning;
the run continues on a best-effort basis.

## Eight CLI commands

| Command | What it does |
|---|---|
| `code-analyzer scan <path>` | Extract the structural graph (no LLM calls) |
| `code-analyzer enrich` | Generate a grounded `MethodSpec` for every non-trivial method |
| `code-analyzer audit` | Standalone audit of existing specs |
| `code-analyzer synthesize` | Produce hierarchical Markdown documentation |
| `code-analyzer run-all <path>` | Scan → enrich → synthesize in one command |
| `code-analyzer export-graph <file>` | Export graph to a portable JGF file |
| `code-analyzer import-graph <file>` | Import a JGF file into the configured backend |
| `code-analyzer cost` | Analyse token / cost from structured log files |

## Quick start

```bash
uv sync --extra anthropic          # install with Anthropic provider support
cp config.toml.example config.toml # adjust credentials / provider if needed
export ANTHROPIC_API_KEY=sk-ant-...

# Project cost before spending anything (zero LLM calls):
code-analyzer scan multimodule-fixture/ --reset
code-analyzer enrich --dry-run
code-analyzer synthesize --dry-run

# Run for real with a budget guardrail:
code-analyzer enrich --max-cost 5.00
code-analyzer synthesize --max-cost 2.00
```

## Graph backends

| Backend | Flag | Best for |
|---|---|---|
| Neo4j 5.x (default) | `--backend neo4j` | Production; queryable in Neo4j Browser |
| JGF JSON file | `--backend jgf` | CI, air-gapped, quick local exploration |

## LLM providers

The analyzer uses a pluggable provider architecture (Feature 002). Select a
provider via `config.toml`:

```toml
[llm]
provider = "anthropic"      # only supported provider today; Feature 003 adds gateway
temperature = 0.0           # pinned to 0.0 — do not change (Constitution Principle V)

[llm.anthropic]
model = "claude-sonnet-4-5"
max_tokens = 4096
api_key_env = "ANTHROPIC_API_KEY"   # name of the env var holding your key (not the key itself)
```

Install the matching provider extras:

```bash
pip install 'code-analyzer[anthropic]'      # or: uv add 'code-analyzer[anthropic]'
```

See [`config.toml.example`](config.toml.example) for the complete annotated
configuration reference and
[`specs/002-llm-provider-abstraction/quickstart.md`](specs/002-llm-provider-abstraction/quickstart.md)
for the recipe to add a new provider (Feature 003+).

**Backward compatibility**: pre-Feature-002 configurations that placed `model`,
`max_tokens`, and `api_key_env` directly under `[llm]` (flat form) continue to
work via automatic legacy-field migration (FR-015). New configurations should
use the nested `[llm.anthropic]` form shown above.

## Project design documents

| Document | Contents |
|---|---|
| [`ENVIRONMENT_SETUP_GUIDE.md`](ENVIRONMENT_SETUP_GUIDE.md) | **AI-tool-friendly** step-by-step setup guide for a fresh laptop (VS Code + GitHub Copilot + Spec Kit) |
| [`ADD_NEW_LLM_PROVIDER_GUIDE.md`](ADD_NEW_LLM_PROVIDER_GUIDE.md) | **AI-tool-friendly** deterministic recipe for adding a new LLM provider, with OAuth2 / mTLS / IAM templates |
| [`specs/001-mvp-pipeline/spec.md`](specs/001-mvp-pipeline/spec.md) | 37 functional requirements + 16 success criteria |
| [`specs/001-mvp-pipeline/plan.md`](specs/001-mvp-pipeline/plan.md) | Architecture, data model, constitution check |
| [`specs/001-mvp-pipeline/contracts/`](specs/001-mvp-pipeline/contracts/) | Per-component interface + error contracts |
| [`specs/001-mvp-pipeline/quickstart.md`](specs/001-mvp-pipeline/quickstart.md) | Full setup guide, common operations, pitfalls |
| [`specs/002-llm-provider-abstraction/spec.md`](specs/002-llm-provider-abstraction/spec.md) | LLM provider abstraction — requirements + acceptance criteria |
| [`specs/002-llm-provider-abstraction/quickstart.md`](specs/002-llm-provider-abstraction/quickstart.md) | Recipe for adding a new LLM provider (human-readable narrative) |
| [`ARCHITECTURE_002_LLM_PROVIDER_ABSTRACTION.md`](ARCHITECTURE_002_LLM_PROVIDER_ABSTRACTION.md) | Full architectural overview of Feature 002 |
| [`IMPLEMENTATION_JOURNAL_PHASE_5.md`](IMPLEMENTATION_JOURNAL_PHASE_5.md) | Implementation decisions — Phases 1–5 |
| [`IMPLEMENTATION_JOURNAL_PHASE_6.md`](IMPLEMENTATION_JOURNAL_PHASE_6.md) | Implementation decisions — Phase 6 (polish) |
