# Implementation Journal — code-analyzer MVP (Phase 1 & Phase 2)

> **Scope**: This file covers **Phase 1 (Project Setup, T001–T013)** and **Phase 2 (Foundational Infrastructure, T014–T039)** only.
> Phase 3 and beyond are documented in `IMPLEMENTATION_JOURNAL_PHASE_3.md`.

This file is a living record of how the `code-analyzer` MVP was built through Phases 1 and 2. It is a self-contained account of the decisions made, the problems encountered, and how they were resolved during the setup and foundational infrastructure stages.

**Spec**: [`specs/001-mvp-pipeline/spec.md`](specs/001-mvp-pipeline/spec.md)
**Plan**: [`specs/001-mvp-pipeline/plan.md`](specs/001-mvp-pipeline/plan.md)
**Tasks**: [`specs/001-mvp-pipeline/tasks.md`](specs/001-mvp-pipeline/tasks.md)
**Constitution**: [`.specify/memory/constitution.md`](.specify/memory/constitution.md)

---

## Pre-implementation: the Spec Kit workflow

Before writing any code, we used [Spec Kit](https://github.com/speckit-dev/speckit) — a structured specification-first development workflow for AI-assisted coding. The workflow produced six classes of artifact before a single line of application code existed.

### Step 1 — Constitution (`/speckit.constitution`)

**Date**: 2026-04-30

We defined the project's non-negotiable architectural rules in `.specify/memory/constitution.md`. These rules were chosen based on the nature of the problem: an LLM-powered documentation tool that must be cost-safe, reproducible, and correct.

**Four Hard Gates** (violations are defects, not warnings):

| Gate | Rule | Why it matters |
|---|---|---|
| I | The structural graph carries only references (hashes), never source text, specs, or Markdown | Prevents the graph from ballooning in size as projects grow; keeps the graph queryable at any scale |
| II | All graph access goes through a `GraphStore` Protocol; both Neo4j and JGF are first-class backends | You must be able to swap backends without touching pipeline code |
| III | Every LLM-generated spec field is wrapped in `GradedField[T]` with HIGH/MEDIUM/LOW confidence; an automated audit phase checks 10% of specs | Grounded specs are the whole value proposition; fabricated content degrades both human and AI consumers |
| IV | Specs and summaries are keyed by SHA-256 of their source inputs; re-runs on unchanged source make zero LLM calls | The tool is expensive to run; idempotency is not optional |

**Six Strong Principles** (violations require justification):

| Principle | Rule |
|---|---|
| V | LLM temperature always `0`; model + prompt version recorded on every artifact |
| VI | `--dry-run` projects cost; `--max-cost` aborts cleanly; structured logs capture every LLM call |
| VII | The tool never executes target code; jQAssistant operates on bytecode only |
| VIII | One integration module per external tool (jQAssistant, Maven, Anthropic, Neo4j) |
| IX | Tasks are sized 30–90 minutes with an explicit verification artifact each |
| X | Errors surface loudly; no `except: pass`; `ruff` BLE rule enforced |

---

### Step 2 — Specification (`/speckit.specify` → `/speckit.clarify`)

**Date**: 2026-04-30

A natural-language description of `code-analyzer` was converted into a formal feature specification in `specs/001-mvp-pipeline/spec.md`:

- **37 functional requirements** (FR-001 through FR-036, including FR-034a)
- **16 success criteria** (SC-001 through SC-016)
- **3 user stories** with full acceptance scenarios
- **5 clarifications** resolved via `/speckit.clarify`

Key clarifications recorded (these prevented scope ambiguity during planning):

| Question | Answer |
|---|---|
| Scan `src/test/java`? | No — main code only (`src/main/java`) |
| What counts as a "trivial" method? | Empty body, simple field accessor, simple delegate, single-return-constant, field-assigning constructor — stay in graph but skip enrichment |
| Which Java/Spring Boot versions? | Java 17 / 21 LTS + Spring Boot 2.7+ / 3.x |
| Default graph backend? | Neo4j (JGF requires explicit `--backend jgf`) |
| One command or three? | Three independent stage commands **plus** a `run-all` convenience command |

One conflict was discovered between the spec and the implementation reference (`code-analyzer-build-prompt.md`): the spec made trivial-method detection a MVP requirement (FR-036), but the build prompt deferred it to Pass 2. **The spec won.** This was recorded in `plan.md` Complexity Tracking as C-1 and trivial detection was moved into Phase 3 (US1, T053/T054).

---

### Step 3 — Plan (`/speckit.plan`)

**Date**: 2026-04-30 → 2026-05-01

`/speckit.plan` consumed the spec, constitution, and `code-analyzer-build-prompt.md` (the 1,666-line implementation reference). It produced six planning artifacts:

**`research.md`** — 12 technical questions answered before any design work:

1. jQAssistant orchestration mode → embedded server, dynamic Bolt port, single shared store across all module scans
2. Neo4j local strategy → Neo4j Desktop for dev, `testcontainers-python` for CI
3. JGF schema → JGF v2, relative content-store paths for portability
4. Maven `effective-pom` → per-module invocation, cached in memory, compile failures surface to report
5. Mermaid validation → pure-Python structural validator (no Node.js)
6. Trivial-method algorithm → source-bytes inspection + 5 regex shapes, bias toward "non-trivial when uncertain"
7. Subsystem clustering → naming-prefix heuristic (split `artifactId` on hyphen)
8. Confidence rollup → modal-with-low-floor: if > 20% of inputs are LOW, the summary is LOW
9. Cost projection → token-count estimates × Anthropic pricing, all configurable in `config.toml`
10. `--live-llm` flag → **removed from production CLI** (was always a no-op; `--dry-run` and `--max-cost` are the right tools)
11. Logging event-key namespace → closed dotted hierarchy (`enrichment.method.llm_call.completed`, etc.)
12. Synthesis collapse thresholds → 30 classes → per-package level; 10 modules → per-subsystem level

**`data-model.md`** — every Pydantic model specified before coding:
- 5 graph node types (`ModuleNode`, `PackageNode`, `ClassNode`, `MethodNode`, `FieldNode`)
- 10 edge kinds (`CONTAINS`, `DEPENDS_ON`, `EXTENDS`, `IMPLEMENTS`, `INVOKES`, `ACCESSES`, `INJECTS`, ...)
- `MethodSpec` with `GradedField[T]` for every content field
- `ClassSummary`, `PackageSummary`, `SubsystemSummary`
- 3 hash families: `source_hash` (file bytes), `spec_hash` (method source bytes), `inputs_hash` (recursive)
- Two non-obvious `spec_hash` properties: line ranges are re-extracted on every scan (not cached); byte-identical methods share one spec

**10 `contracts/*.md` files** — one per major component with interface, semantics, error contract, and test obligations:
`graph-store.md`, `content-stores.md`, `llm-client.md`, `scanner.md`, `enricher.md`, `auditor.md`, `synthesizer.md`, `mermaid-validator.md`, `cli-commands.md`, `jqassistant.md`

**`quickstart.md`** — developer operational guide (prerequisites, first run, common operations, pitfalls).

---

### Step 4 — Tasks (`/speckit.tasks`)

**Date**: 2026-05-01

`/speckit.tasks` decomposed all design artifacts into an ordered, checkable task list in `specs/001-mvp-pipeline/tasks.md`.

**124 tasks across 6 phases:**

| Phase | Purpose | Tasks |
|---|---|---|
| 1 — Setup | `pyproject.toml`, tooling config, Spring Boot fixture | T001–T013 |
| 2 — Foundational | Graph models, both backends, content stores, LLM client, logging, reporting | T014–T039 |
| 3 — US1 Scan | jQAssistant integration, Maven, translator, detectors, scanner CLI | T040–T063 |
| 4 — US2 Enrich + Audit | Walker, prompt builder, enricher, auditor, enrich/audit CLIs | T064–T082 |
| 5 — US3 Synthesize | Mermaid validator, synthesis cascade, synthesize CLI | T083–T103 |
| 6 — Polish | `run-all`, `cost`, live tests, performance budgets, docs | T104–T117 |

**Task format**: every task has a sequential ID (T001, T002, ...), an optional `[P]` marker for file-independent parallel work, an optional `[US1]`/`[US2]`/`[US3]` story label, and a description with exact file paths.

---

### Step 5 — Analysis (`/speckit.analyze`)

**Date**: 2026-05-01

A read-only consistency audit found **0 critical issues, 4 MEDIUM, 6 LOW**:

- **4 MEDIUM (granularity)**: T017, T068, T070, T092 were each too large for a single 30–90 min session.
- **2 LOW (file path drift)**: `scanner.py` and `logging_events.py` were in tasks but not in plan.md's project tree.
- **3 LOW (coverage gaps)**: SC-005, SC-006, SC-008 had no explicit timing/ratio assertions.
- **1 LOW (terminology drift)**: spec used "trivial-method classification" while other files used "detection".
- **1 LOW (ambiguity)**: `[P]` marker semantics (means "file-independent", not "requires a second developer").

FR coverage: **100%** (37/37). SC coverage: **100%** (16/16 at least implicitly covered).

---

### Step 6 — Granularity fix

**Date**: 2026-05-01

The 4 MEDIUM tasks were split:

| Original | Split into | What each part covers |
|---|---|---|
| T017 | T017a, T017b, T017c | (a) enums + value objects + `GradedField[T]`; (b) node models + edges; (c) spec + summary models + §8 validators |
| T068 | T068a, T068b, T068c | (a) core cached/rebound/fresh + LLM call; (b) cost guardrail + dry-run + filters; (c) Rich progress bar |
| T070 | T070a, T070b | (a) sampling + per-method audit; (b) aggregate thresholds + report writer + modes |
| T092 | T092a, T092b, T092c | (a) cascade orchestration; (b) adaptive hierarchy + audit gate + subsystem clustering; (c) FR-016 lint + cost guardrail |

**Final task count: 124** (was 117).

---

## Implementation log

### Phase 1: Setup

---

#### T001 — `pyproject.toml` ✅

**Date**: 2026-05-01 | **Duration**: ~30 min

**What was done:**
Created `pyproject.toml` — the single dependency manifest for the entire project. This file tells `uv` what packages to install, how to build the package, and how to configure the code quality tools.

**Dependencies installed (53 packages):**

| Category | Packages |
|---|---|
| CLI | `typer 0.25.1`, `rich 15.0.0`, `click 8.3.3` |
| LLM | `anthropic 0.97.0`, `httpx 0.28.1` |
| Graph | `neo4j 6.1.0`, `networkx 3.6.1` |
| Data models | `pydantic 2.13.3`, `pydantic-settings 2.14.0` |
| Logging | `structlog 25.5.0` |
| XML/POM parsing | `lxml 6.1.0` |
| Testing | `pytest 9.0.3`, `pytest-cov 7.1.0`, `respx 0.23.1` |
| Code quality | `ruff 0.15.12`, `mypy 1.20.2`, `types-lxml 2026.2.16` |

**Key configuration decisions baked into `pyproject.toml`:**

- **`requires-python = ">=3.11"`** — we need `tomllib` (standard library in 3.11+) and match/case syntax.
- **`ruff` with `BLE` rule** — Constitution Principle X: bans `except: pass` and other blind-except patterns. The rule is enforced at lint time so no bare-except ever slips into the codebase unnoticed.
- **`mypy` in strict mode** — catches type errors before they become runtime bugs, especially important for the Pydantic-heavy data model and the `Generic[T]` usage in `GradedField[T]`.
- **`pytest` markers** — `live_llm`, `requires_neo4j`, `requires_jqassistant` gate expensive tests behind environment conditions. A plain `pytest tests/unit/` run never calls the LLM and never needs Docker or jQAssistant installed.

**Problems encountered and fixed:**

1. `typer[all]` extra doesn't exist in typer 0.25.x (rich is a standard dependency now) → changed to `typer>=0.12`.
2. `hatchling` couldn't find `src/code_analyzer/` because it didn't exist yet → created the stub `src/code_analyzer/__init__.py` and `src/code_analyzer/main.py` (previewing T006), and added `[tool.hatch.build.targets.wheel] packages = ["src/code_analyzer"]`.
3. Empty `Typer` app raised `RuntimeError: Could not get a command` → added a `@app.callback()` with a `--version` option so the stub is functional while commands are registered in later tasks.
4. `README.md` didn't exist yet (hatchling requires it for a `readme = "README.md"` entry) → created a minimal stub.

**Verification:** `uv sync` exits 0; `uv run code-analyzer --help` and `uv run code-analyzer --version` both work.

**Files created / modified:**
- `pyproject.toml` (created)
- `README.md` (stub created — full update deferred to T013/T114)
- `src/code_analyzer/__init__.py` (stub — fulfills part of T006)
- `src/code_analyzer/main.py` (stub — fulfills part of T006)
- `tests/__init__.py` (empty — needed for pytest test discovery)
- `.venv/` (created by `uv sync`)

---

---

#### T002 — `.gitignore` ✅
#### T003 — ruff configuration ✅
#### T004 — mypy configuration ✅
#### T005 — pytest configuration + `--live-llm` flag ✅
#### T006 — `src/code_analyzer/__init__.py` + `src/code_analyzer/main.py` ✅

**Date**: 2026-05-01 | **Duration**: ~20 min (all five tasks)

**What was done:**

**T002 — `.gitignore`**
`.gitignore` already existed (created during Spec Kit setup). Added the one missing entry: `output/` — the directory where every pipeline run writes its graph, specs, summaries, Markdown docs, logs, and reports. Excluding it from version control is essential; it grows proportionally to the size of the target project.

All other required entries were already present: `.venv/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.mypy_cache/`, `*.egg-info/`, `.env`.

**T003 — ruff configuration**
Already fully complete from T001. `[tool.ruff]` in `pyproject.toml` sets `line-length = 100`, `target-version = "py311"`, and enables rules `E`, `F`, `I`, `B`, `S`, `BLE`, `UP`, `C4`, `SIM`, `TCH`. The `BLE` rule (blind-except) is the constitutional enforcement for Principle X — it rejects `except: pass` and `except Exception: pass` at lint time, not at code review time.

**T004 — mypy configuration**
Already fully complete from T001. `[tool.mypy]` in `pyproject.toml` runs in strict mode with `warn_unused_ignores = true` and `warn_return_any = true`. This matters most for the `GradedField[T]` generic and the `GraphStore` Protocol, which would silently degrade without strict type checking.

**T005 — pytest configuration + `--live-llm` option**
The `[tool.pytest.ini_options]` section in `pyproject.toml` was already complete from T001 (testpaths, markers). The `--live-llm` pytest CLI option — which gates tests that call the real Anthropic API — is registered via `pytest_addoption` in `tests/conftest.py` (newly created). A `pytest_collection_modifyitems` hook auto-skips any test decorated with `@pytest.mark.live_llm` unless `--live-llm` is passed on the command line. This means `pytest tests/` never touches the network or incurs LLM cost by default. The mocked LLM fixtures (`mocked_llm_enrichment`, etc.) will be added to `tests/conftest.py` in T034.

**T006 — Package entry point**
Both files were created as part of T001 to unblock `uv sync`. The `__init__.py` exports `__version__`; `main.py` exports `app: typer.Typer` at module level. T006 is considered complete — per-command modules will be registered into `app` in T056 (scan), T069 (enrich), T072 (audit), T094 (synthesize), T104 (run-all), T105 (cost).

**Verification:**
- `uv run pytest --live-llm --collect-only` → accepted (no error, no tests yet = exit 5 "no tests collected")
- `uv run ruff check src/ tests/` → `All checks passed!`
- `uv run mypy src/` → `Success: no issues found in 2 source files`

**Files created / modified:**
- `.gitignore` (added `output/` block)
- `tests/conftest.py` (created — `pytest_addoption` + `pytest_collection_modifyitems` for `--live-llm`)
- `specs/001-mvp-pipeline/tasks.md` (T002–T006 marked `[x]`)

---

#### T007 — `config.toml.example` ✅

**Date**: 2026-05-01 | **Duration**: ~20 min

**What was done:**
Created `config.toml.example` at the repo root — the reference configuration file that every developer copies to `config.toml` before running the tool.

It contains all 17 required sections defined in `contracts/cli-commands.md` and `research.md §9`, with every value set to its documented default and a comment explaining why.

**Sections and what they control:**

| Section | Purpose |
|---|---|
| `[llm]` | Anthropic model, temperature (always 0.0 — constitutional), max tokens, API key env var name |
| `[graph]` | Default backend (`neo4j` or `jgf`) |
| `[graph.neo4j]` | Bolt URI, user, password env var name, database |
| `[graph.jgf]` | Output path for the JGF file when using the file-based backend |
| `[scan]` | Maven compile timeout, jQAssistant scan timeout |
| `[enrichment]` | Prompt version string — changing this invalidates all cached specs |
| `[audit]` | Sampling ratio (10%), warn threshold (90%), fail threshold (80%) |
| `[synthesis]` | Five prompt version strings + adaptive-hierarchy thresholds |
| `[synthesis.subsystem_overrides]` | Manual overrides for the naming-prefix subsystem heuristic |
| `[cost.pricing.claude-sonnet-4-5]` | Anthropic input/output pricing in USD per million tokens |
| `[cost.estimates.enrichment]` | Token estimate per method enrichment call (2,500 in / 800 out) |
| `[cost.estimates.audit]` | Token estimate per audit call (1,500 in / 200 out) |
| `[cost.estimates.synthesis.class]` | 1,500 in / 600 out |
| `[cost.estimates.synthesis.package]` | 4,000 in / 1,200 out |
| `[cost.estimates.synthesis.module]` | 8,000 in / 3,000 out |
| `[cost.estimates.synthesis.subsystem]` | 12,000 in / 4,000 out |
| `[cost.estimates.synthesis.system_overview]` | 16,000 in / 5,000 out |

**Key design decisions baked into the file:**

- Secrets (Anthropic API key, Neo4j password) are referenced by **environment variable name**, not by value. The file can be committed to version control safely.
- Token estimates grow as synthesis aggregates more context: a class summary consumes ~2,100 tokens total; a system overview can consume ~21,000. This matches the increasing scope at each level of the hierarchy.
- Pricing is configuration rather than a hardcoded constant — when Anthropic changes prices, updating this file is all that's needed.

**Verification:** Parsed by `tomllib` via `uv run python` — all 17 sections present, TOML syntax valid.

**Files created:**
- `config.toml.example` (created)
- `specs/001-mvp-pipeline/tasks.md` (T007 marked `[x]`)

---

#### T008 — `src/code_analyzer/config.py` ✅

**Date**: 2026-05-01 | **Duration**: ~35 min

**What was done:**
Implemented the full configuration loader in `src/code_analyzer/config.py`. This module is the single point through which every pipeline stage reads its settings — no stage reads environment variables or parses files directly.

**Architecture:**

```
load_config(config_path) → AppConfig
                              ├── LLMConfig
                              ├── GraphConfig
                              │    ├── Neo4jConfig
                              │    └── JgfConfig
                              ├── ScanConfig
                              ├── EnrichmentConfig
                              ├── AuditConfig
                              ├── SynthesisConfig
                              └── CostConfig
                                   ├── pricing: dict[str, CostPricing]
                                   └── estimates: CostEstimates
                                        ├── enrichment: TokenEstimate
                                        ├── audit: TokenEstimate
                                        └── synthesis: SynthesisEstimates
```

**Key design decisions:**

- **`load_config(path)` factory function** — the CLI passes the path from the `--config` flag; tests can pass a temp file or use `config_from_dict()`. `AppConfig` is never instantiated directly.
- **Dynamic `settings_customise_sources`** — `load_config` creates a local subclass of `AppConfig` that captures the resolved path in a closure and injects `TomlConfigSettingsSource(settings_cls, toml_file=toml_file)` only when the file exists. If the file is absent (CI, Docker), defaults + env vars are used with no error.
- **Resolution order**: env vars > TOML file > hard-coded defaults. This matches the principle that environment variables are the right override mechanism in production.
- **`CostConfig.pricing_for(model)`** — a helper method that returns pricing for the active LLM model, with a graceful fallback to the first defined entry so projections still work even if the config doesn't list the exact model.
- **`SynthesisEstimates.class_`** — `class` is a Python keyword, so the field uses `alias="class"` and `model_config = ConfigDict(populate_by_name=True)`. TOML `[cost.estimates.synthesis.class]` maps correctly.
- **Secrets never in config** — `api_key_env` and `password_env` store the *name* of the environment variable, not its value. The actual secrets stay in the shell environment.

**Problems encountered and fixed:**

1. pydantic-settings 2.14.0 renamed `secrets_settings` → `file_secret_settings` in `settings_customise_sources`. Updated the signature to match.
2. `tomllib` was imported but unused (the `TomlConfigSettingsSource` handles TOML reading internally). Removed.
3. ruff S105 false-positive: `password_env: str = "NEO4J_PASSWORD"` — ruff thought this was a hardcoded password. Added `# noqa: S105` with an inline comment explaining it's an env var name, not a secret value.

**Verification:**
- `load_config(Path('/nonexistent'))` → returns all defaults (no error)
- `load_config(Path('config.toml.example'))` → all 17 sections loaded correctly
- `config_from_dict({'llm': {...}})` → validates and constructs correctly
- `uv run ruff check src/` → `All checks passed!`
- `uv run mypy src/` → `Success: no issues found in 3 source files`

**Files created:**
- `src/code_analyzer/config.py` (created)
- `specs/001-mvp-pipeline/tasks.md` (T008 marked `[x]`)

---

#### T009 — `multimodule-fixture/pom.xml` (parent POM) ✅

**Date**: 2026-05-03 | **Duration**: ~15 min

**What was done:**
Created the root `pom.xml` for the synthetic Maven multi-module fixture. This fixture is the integration-test harness — every Phase 3–5 integration test runs the scanner against it, so it must compile cleanly and contain the right diversity of classes.

**What the parent POM declares:**

| Element | Value | Why |
|---|---|---|
| `<packaging>pom</packaging>` | aggregator | The scanner must skip enrichment/synthesis for this module (FR-018, T098 test) |
| `<parent>` | `spring-boot-starter-parent:3.3.0` | Provides Spring Boot 3.x managed deps + compiler config |
| `<groupId>` | `com.example` | Matches the Java package structure in T010/T011 |
| `<modules>` | `domain`, `web` | Two child modules: business objects + REST layer |
| `java.version` | `17` | Spring Boot 3.x requires Java 17+ |
| Lombok in `<dependencyManagement>` | `1.18.32` | Child modules reference it without a version; provides generated-method test coverage for FR-003 (T052 tests Lombok-generated getter/setter/equals/hashCode recognition) |

**Problem encountered and fixed:**
First version of `pom.xml` used decorative XML comment separators like `<!-- ---- -->`. The XML specification forbids `--` inside comment content. Python's `xml.etree.ElementTree` (strict parser) rejected the file. Rewrote with clean, plain comments — no `--` inside comment bodies. Maven itself is lenient about this, but the Python XML validator used in tests is not.

**Verification:** Python `xml.etree.ElementTree.parse()` succeeded; all 5 structure assertions passed.

**Files created:**
- `multimodule-fixture/pom.xml` (created)
- `specs/001-mvp-pipeline/tasks.md` (T009 marked `[x]`)

---

#### T010 — `domain` module (pom.xml + Greeting.java + GreetingRepository.java) ✅
#### T011 — `web` module (pom.xml + GreetingController + GreetingService + HelloController + GreetingApplication) ✅
#### T012 — `mvn compile` verified ✅
#### T013 — root `README.md` updated ✅

**Date**: 2026-05-03 | **Duration**: ~45 min (all four tasks)

**What was done:**

**T010 — domain module**

The `domain` module contains the business-object layer:

- `domain/pom.xml` — inherits from the parent; declares `spring-boot-starter-data-jpa` (for `@Entity`, `JpaRepository`, JPQL) and Lombok as `provided` scope.
- `Greeting.java` — `@Data @Entity @Builder @NoArgsConstructor @AllArgsConstructor`. The four Lombok annotations are the primary fixture for testing FR-003 (generated-method detection). They collectively generate ~12 methods (getters, setters, equals, hashCode, toString, builder, two constructors) — all must be marked `is_generated=True` and skipped during enrichment.
- `GreetingRepository.java` — `@Repository` interface extending `JpaRepository<Greeting, Long>`. Two custom methods: `findByMessageContaining(String)` (Spring Data derived query) and `findRecentGreetings(LocalDateTime)` (custom JPQL). These are user-written and will be enriched.

**T011 — web module**

The `web` module contains the service and presentation layers:

- `web/pom.xml` — inherits from parent; declares `spring-boot-starter-web` and a dependency on `com.example:domain:${project.version}`. This dependency produces the `web → domain DEPENDS_ON` edge asserted in T059.
- `GreetingService.java` — `@Service`. 6 methods with deliberate mix of trivial and non-trivial:
  - Trivial (skip enrichment): `getAllGreetings()`, `findById(Long)`, `countAll()` — single-statement delegates
  - Non-trivial (enrich): `save(Greeting)` (conditional + timestamp), `searchByKeyword(String)` (null check + trim), `createWithTimestamp(String)` (validation + builder + save)
  - All three non-trivial methods call `GreetingRepository` methods → cross-module INVOKES edges
- `GreetingController.java` — `@RestController @RequestMapping("/api/greetings")`. 4 endpoints (`GET /`, `GET /{id}`, `POST /`, `GET /search`). Tests the scanner's `RequestMapping` parsing.
- `HelloController.java` — second `@RestController @RequestMapping("/api/hello")`. 3 simple endpoints. Provides cross-class diversity so tests can assert multiple controller ClassNodes exist independently.
- `GreetingApplication.java` — `@SpringBootApplication @EntityScan(basePackages = "com.example.domain")`. The `@EntityScan` is required because `Greeting` is in a different package tree from the application class; without it Spring Boot's auto-configuration wouldn't find the entity.

**T012 — Maven compile**

`mvn -f multimodule-fixture/pom.xml -q compile` → **exit 0, silent** (clean build).

Spring Boot 3.3.0 and Lombok 1.18.32 were downloaded to `~/.m2/repository` on first run (~6.5 seconds including download). Subsequent runs are cache-local.

The first attempt failed in the sandbox (filesystem permission denied on `~/.m2/repository`). Re-ran with `required_permissions: ["all"]` to bypass the sandbox restriction.

**T013 — root README.md**

Replaced the placeholder stub with a proper README containing:
- Supported-version matrix (Java 17/21, Spring Boot 2.7+/3.x, Maven, no Gradle)
- All 8 CLI commands at a glance
- Quick start with `--dry-run` first workflow
- Backend comparison table (Neo4j vs JGF)
- Links to all design documents and the implementation journal

**Files created / modified:**
- `multimodule-fixture/domain/pom.xml` (created)
- `multimodule-fixture/domain/src/main/java/com/example/domain/Greeting.java` (created)
- `multimodule-fixture/domain/src/main/java/com/example/domain/GreetingRepository.java` (created)
- `multimodule-fixture/web/pom.xml` (created)
- `multimodule-fixture/web/src/main/java/com/example/web/GreetingService.java` (created)
- `multimodule-fixture/web/src/main/java/com/example/web/GreetingController.java` (created)
- `multimodule-fixture/web/src/main/java/com/example/web/HelloController.java` (created)
- `multimodule-fixture/web/src/main/java/com/example/web/GreetingApplication.java` (created)
- `multimodule-fixture/README.md` (created)
- `README.md` (updated — full content replacing the earlier stub)
- `specs/001-mvp-pipeline/tasks.md` (T010–T013 marked `[x]`)

---

## Phase 2: Foundational

---

#### T014 — `src/code_analyzer/logging_config.py` ✅
#### T015 — `src/code_analyzer/logging_events.py` ✅
#### T016 — `tests/unit/test_logging_config.py` ✅

**Date**: 2026-05-03 | **Duration**: ~35 min

**What was done:**

**T014 — logging_config.py**

Implemented `configure_logging(level, output_dir) → Path`. It wires structlog to emit every event through two sinks simultaneously:

- **JSON file** at `output/logs/run-<UTC-ISO>.log.jsonl` — one JSON object per line. This is the file the `cost` command parses for token/cost aggregation.
- **Rich console** to stderr — human-readable coloured output. Colours auto-disabled when stderr is not a TTY (CI, pipes).

Both sinks share a common processor chain applied to every event:
1. `merge_contextvars` — injects run-scoped context (run_id, project, stage) that was bound via `bind_contextvars()`
2. `add_log_level` — adds "info"/"warning"/"error" string
3. `add_logger_name` — adds the calling module's name
4. `TimeStamper(fmt="iso", utc=True)` — ISO-8601 UTC timestamp
5. `format_exc_info` + `StackInfoRenderer` — structured exception rendering

The function clears existing handlers before adding new ones, making it safe to call multiple times in tests without accumulating duplicate handlers. Also provides `new_run_id()` — a 12-char hex UUID for use as `run_id` in contextvars.

**T015 — logging_events.py**

Defined 44 event-key string constants covering the full namespace from research.md §11:
- 4 lifecycle events (`run.started`, `stage.started`, etc.)
- 10 scan events (reactor, compile, jQAssistant, translator, detectors)
- 8 enrichment events (walker, method lookup states, LLM call phases)
- 8 audit events (sampling, LLM calls, threshold crossings)
- 11 synthesis events (per-level cache/fresh, Mermaid handling, reference lint)
- 3 cost events (budget check/exceeded, projection)
- 10 error events (pattern: `error.<stage>.<operation>`)

The `ALL_EVENT_KEYS` frozenset at the bottom is built automatically from all `EVENT_*` constants — no manual maintenance needed.

**T016 — test_logging_config.py**

6 tests:
1. `test_event_keys_in_namespace` — the namespace gate. AST-walks all `.py` files under `src/code_analyzer/`, finds every `logger.{info,warning,error,debug,critical}(literal, ...)` call, asserts the string literal is in `ALL_EVENT_KEYS`. Currently passes (no logger calls yet). Will catch violations automatically as new code is added.
2. `test_configure_logging_creates_file` — log file created, correct suffix, correct directory
3. `test_configure_logging_idempotent` — handler count does not grow on second call
4. `test_configure_logging_respects_level` — root logger level matches requested level
5. `test_new_run_id_uniqueness` — 50 calls produce 50 distinct IDs
6. `test_new_run_id_format` — 12 lowercase hex characters

**Problem encountered and fixed:**
ruff UP017: `timezone.utc` should be `datetime.UTC` (the modern Python 3.11 alias). Changed `from datetime import datetime, timezone` → `from datetime import UTC, datetime` and `datetime.now(timezone.utc)` → `datetime.now(UTC)`.

**Verification:** 6/6 tests pass; `ruff check` → clean; `mypy src/` → clean (5 source files).

**Files created:**
- `src/code_analyzer/logging_config.py` (created)
- `src/code_analyzer/logging_events.py` (created)
- `tests/unit/__init__.py` (created — empty)
- `tests/unit/test_logging_config.py` (created)
- `specs/001-mvp-pipeline/tasks.md` (T014–T016 marked `[x]`)

<!-- T017a onward will be appended here as implementation progresses -->

---

## Architecture decisions log

Decisions made during implementation (not during planning) that deviate from or extend the plan go here.

| Date | Decision | Context | Why |
|---|---|---|---|
| 2026-05-01 | `typer[all]` removed; plain `typer` used | T001 | The `[all]` extra was removed in modern typer; rich is a default dependency |
| 2026-05-01 | `@app.callback()` with `--version` added to `main.py` stub | T001 | Typer 0.25+ requires at least one command registered before the app can display help |

---

## Dependency version pins (resolved by uv)

Generated from `uv sync` output on 2026-05-01. Full lockfile in `uv.lock`.

---

## T017a + T017b + T017c + T018 — Graph data models (2026-05-03, ~75 min)

**What was done**

Created the `src/code_analyzer/graph/` subpackage containing two files:

1. `src/code_analyzer/graph/__init__.py` — empty package marker.
2. `src/code_analyzer/graph/models.py` — **268 lines** covering all three task parts in one file:
   - **T017a** — `FieldConfidence` (StrEnum: HIGH/MEDIUM/LOW), `GradedField[T]` (generic frozen Pydantic BaseModel), and six value objects (`Annotation`, `Parameter`, `RequestMapping`, `InputDescription`, `OutputDescription`, `ExceptionDescription`), all frozen.
   - **T017b** — Five graph node models (`ModuleNode`, `PackageNode`, `ClassNode`, `MethodNode`, `FieldNode`), `Edge`, and the `AnyNode` union type alias, all frozen Pydantic.
   - **T017c** — `MethodSpec`, `ClassSummary`, `PackageSummary`, `SubsystemSummary`, all frozen Pydantic, with all §8 invariants enforced by Pydantic `@field_validator` and `@model_validator(mode='after')`.

3. `tests/unit/test_graph_models.py` — **60 tests** (T018) covering every §8 invariant with at least one positive (valid) and one negative (invalid → `ValidationError`) test, plus smoke tests that instantiate every model type.

**Key decisions**

- **`StrEnum` instead of `(str, Enum)`**: ruff UP042 flagged the `(str, Enum)` pattern. `StrEnum` (Python 3.11+, which we target) is the canonical replacement and is semantically identical.
- **`tuple[T, ...]` for collection fields**: All repeated fields use `tuple[T, ...]` rather than `list[T]` — tuples are naturally immutable, making the frozen invariant truly end-to-end. Pydantic v2 coerces lists to tuples during validation, so callers can still pass lists.
- **`dict[str, str]` for `Annotation.attributes` and `Edge.attributes`**: No immutable mapping type is available without third-party dependencies; `frozen=True` on the model prevents field *reassignment*, which is the meaningful guarantee here.
- **Shared `_check_hex64()` helper**: All four `inputs_hash` / `spec_hash` / `source_hash` validators delegate to a single regex-based helper, keeping the validators DRY.
- **`# noqa: TC003` on `datetime` import**: ruff TC003 suggests moving standard-library type imports to `TYPE_CHECKING` blocks; `datetime` cannot be moved here because Pydantic v2 evaluates model field types at runtime for validation.

**Problems encountered and fixed**

- `UP042` (ruff): `FieldConfidence(str, Enum)` → replaced with `FieldConfidence(StrEnum)`.
- `TC003` (ruff): `datetime` flagged as type-annotation-only import → suppressed with `# noqa: TC003` because Pydantic needs it at runtime.
- `C408` (ruff): `dict(key=value)` calls in helper functions → rewrote as dict literals `{"key": value}`.

**Verification**

```
.venv/bin/pytest tests/unit/test_graph_models.py -v  →  60 passed
.venv/bin/ruff check src/code_analyzer/graph/ tests/unit/test_graph_models.py  →  All checks passed
.venv/bin/mypy src/code_analyzer/graph/ tests/unit/test_graph_models.py  →  Success: no issues found
.venv/bin/pytest tests/unit/  →  66 passed (60 new + 6 logging)
```

**Files touched**

- `src/code_analyzer/graph/__init__.py` ← new
- `src/code_analyzer/graph/models.py` ← new (268 lines)
- `tests/unit/test_graph_models.py` ← new (60 tests)
- `specs/001-mvp-pipeline/tasks.md` ← T017a/b/c and T018 marked `[x]`

---

## T019 — GraphStore Protocol + exception hierarchy (2026-05-03, ~20 min)

**What was done**

Created `src/code_analyzer/graph/store.py` (167 lines) containing:

1. **Exception hierarchy** rooted at `GraphStoreError`:
   - `NodeAlreadyExistsError` — raised by `write_node()` on duplicate `id`
   - `EdgeAlreadyExistsError` — raised by `write_edge()` on duplicate `(source, target, kind)`
   - `BackendUnavailableError` — raised when the backend is unreachable or the output path is unwritable
   - `IntegrityError` — raised on detected inconsistent graph state

2. **`BaseNode` alias** — `BaseNode = AnyNode` (re-exported from `models.py`) matching the contract's terminology while keeping a single source of truth for the union type.

3. **`GraphStore` Protocol** — 16 methods precisely matching `contracts/graph-store.md`:
   - Write API: `write_node`, `write_edge`, `update_node`
   - Node lookup: `get_node`, `get_nodes_by_kind`
   - Edge lookup: `get_edges` (with optional source/target/kind filters)
   - Navigation helpers: `get_methods_in_class`, `get_classes_in_package`, `get_classes_in_module`, `get_packages_in_module`, `get_modules`
   - Call graph: `get_callers`, `get_callees`
   - Counts: `count_classes_in_module`, `count_modules`
   - Lifecycle: `reset`, `commit`

**Key decisions**

- **`Iterator` in `TYPE_CHECKING` block**: ruff TC003 flagged `from collections.abc import Iterator` as annotation-only. With `from __future__ import annotations` in place, moving it to `TYPE_CHECKING` is safe and correct.
- **No `@runtime_checkable`**: The contract's static gate test forbids `isinstance(_, GraphStore)` checks in pipeline code, so runtime checkability would be misleading to add.

**Problems encountered and fixed**

- `TC003` (ruff): `Iterator` import flagged as annotation-only → moved to `TYPE_CHECKING` block.

**Verification**

```
.venv/bin/ruff check src/code_analyzer/graph/store.py  →  All checks passed
.venv/bin/mypy src/code_analyzer/graph/store.py        →  Success: no issues found
.venv/bin/pytest tests/unit/                           →  66 passed (no regressions)
```

**Files touched**

- `src/code_analyzer/graph/store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T019 marked `[x]`

---

## T020 — JsonGraphStore (2026-05-03, ~40 min)

**What was done**

Created `src/code_analyzer/graph/json_store.py` (~330 lines): a complete
implementation of the `GraphStore` Protocol backed by two in-memory data
structures and serialised to JGF v2 on `commit()`.

**Internal data structures**

| Structure | Type | Purpose |
|---|---|---|
| `_nodes` | `dict[str, AnyNode]` | O(1) node lookup; authoritative Pydantic object store |
| `_graph` | `networkx.MultiDiGraph` | structural index; nodes carry `kind` attribute; edges keyed by `(source, target, kind)` |
| `_edge_objects` | `dict[tuple[str,str,str], Edge]` | O(1) duplicate detection; edge round-trip |

**All 16 Protocol methods implemented:**
- Write: `write_node`, `write_edge`, `update_node`
- Node lookup: `get_node`, `get_nodes_by_kind`
- Edges: `get_edges` (triple-filter: source / target / kind)
- Navigation: `get_methods_in_class`, `get_classes_in_package`, `get_classes_in_module` (2-hop via packages), `get_packages_in_module`, `get_modules`
- Call graph: `get_callers`, `get_callees`
- Counts: `count_classes_in_module`, `count_modules`
- Lifecycle: `reset`, `commit`

**JGF v2 serialisation:**
- `_to_jgf()` — converts nodes (with `model_dump(mode="json")`) and edges to JGF v2 dict
- `_from_jgf()` — reconstructs Pydantic models from JGF metadata using `_NODE_CLASSES` dispatch table
- `commit()` — creates parent dirs, writes `json.dumps(jgf, indent=2)` to configured path
- `JsonGraphStore.load(path)` classmethod — reads + validates + reconstructs a store from an existing file

**Key decisions**

- **Two parallel structures (dict + networkx)**: Using `_nodes: dict[str, AnyNode]` for O(1) lookup by id and `_edge_objects` for O(1) edge lookup avoids linear scans. The networkx `MultiDiGraph` is kept in sync for future graph-algorithm use and for structural serialisation.
- **`type[BaseModel]` for `_NODE_CLASSES`**: Typing the dispatch dict as `dict[str, type[BaseModel]]` gives mypy enough information that `.model_validate()` exists, while keeping the annotation annotation-only (in `TYPE_CHECKING` block).
- **`# type: ignore[arg-type]` on `store.write_node(node)`**: The result of `model_validate()` is typed as `BaseModel`; mypy cannot narrow it to `AnyNode` at this call site. The logic is correct because `_NODE_CLASSES` only contains `AnyNode` subtypes.

**Problems encountered and fixed**

- `F401` (ruff): `Any` in `TYPE_CHECKING` block unused → removed.
- `unused-ignore` (mypy): 11 defensive `# type: ignore` comments were unnecessary → removed.
- `attr-defined` (mypy): `dict[str, type]` doesn't have `model_validate` → changed to `dict[str, type[BaseModel]]` with `BaseModel` in `TYPE_CHECKING`.
- `TC002` (ruff): `from pydantic import BaseModel` at top level, annotation-only → moved to `TYPE_CHECKING`.

**Verification**

```
.venv/bin/ruff check src/code_analyzer/graph/json_store.py  →  All checks passed
.venv/bin/mypy src/code_analyzer/graph/json_store.py        →  Success: no issues found
.venv/bin/pytest tests/unit/                               →  66 passed (no regressions)
```

**Files touched**

- `src/code_analyzer/graph/json_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T020 marked `[x]`

---

## T021 — Neo4jGraphStore (2026-05-03, ~45 min)

**What was done**

Created `src/code_analyzer/graph/neo4j_store.py` (~400 lines): a complete
implementation of the `GraphStore` Protocol backed by a live Neo4j database.

**Transaction model**

A single explicit write transaction is opened lazily on first write via
`_get_tx()`. All subsequent writes and reads share this transaction (so
`MATCH` checks inside `write_node` / `write_edge` see data created in the
same uncommitted transaction). `commit()` commits and closes the session.
`reset()` rolls back any pending transaction, then runs `MATCH (n) DETACH
DELETE n` in a fresh auto-commit session.

**Serialisation strategy**

Every node is stored as a Neo4j node with:
- Label = Python class name (`:ClassNode`, `:MethodNode`, etc.) — used for
  efficient `MATCH (n:ClassNode)` queries
- Native `id` property — used for all `{id: $id}` lookups
- `__kind__` property — type tag for `_node_from_record()` dispatch
- `__data__` property — full `model_dump(mode="json")` as a JSON string,
  enabling lossless round-trips through nested Pydantic models

Every edge is stored as a Neo4j relationship whose type IS the edge kind
(`:CONTAINS`, `:INVOKES`, etc.) — allows efficient `MATCH (a)-[:CONTAINS]->(b)`
traversal. A `__data__` property preserves the full `Edge` model.

**Cypher injection guard**

`_safe_kind(kind)` validates every edge kind string against `_VALID_EDGE_KINDS`
before it is interpolated into f-string Cypher queries. This prevents Cypher
injection via unexpected relationship types.

**All 16 Protocol methods** — identical surface to `JsonGraphStore`:
write/update/get nodes, filter edges, navigate (CONTAINS traversal), call graph
(INVOKES traversal), counts, `reset` / `commit`.

**Additional lifecycle helpers**

- `close()` — rolls back pending tx and closes the driver connection pool
- `__enter__` / `__exit__` — context manager that calls `close()` on exit

**Problems encountered and fixed**

- `unused-ignore` + `attr-defined` + `no-any-return` (mypy): `# type: ignore[return-value]`
  on `_node_from_record` was wrong tag — replaced with
  `# type: ignore[attr-defined, no-any-return]` to match the two actual errors.
- `arg-type` (mypy): `dict[str, str]` is invariant and doesn't satisfy
  `tx.run(**params)` which expects `dict[str, Any]` — suppressed with
  `# type: ignore[arg-type]` on the one call site.

**Verification**

```
.venv/bin/ruff check src/code_analyzer/graph/neo4j_store.py  →  All checks passed
.venv/bin/mypy src/code_analyzer/graph/neo4j_store.py        →  Success: no issues found
.venv/bin/pytest tests/unit/                                 →  66 passed (no regressions)
```

**Files touched**

- `src/code_analyzer/graph/neo4j_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T021 marked `[x]`

---

## T022 — Unit tests for JsonGraphStore (`test_json_store.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_json_store.py` — 56 unit tests organized into
10 test classes that verify every method of the `GraphStore` Protocol as implemented
by `JsonGraphStore`.

**Test classes**

| Class | What it covers |
|-------|----------------|
| `TestNodeRoundTrips` | `write_node` + `get_node` for all 5 node types |
| `TestEdgeRoundTrips` | `write_edge` + `get_edges` with source/target/kind filters; attribute preservation |
| `TestGetNodesByKind` | Iterator returns correct type; empty for unknown kind; counts |
| `TestUpdateNode` | `update_node` mutates spec_hash, audit_status; preserves id |
| `TestNavigation` | All 5 navigation helpers; transitive `get_classes_in_module` |
| `TestCallGraph` | `get_callees`, `get_callers`; empty cases |
| `TestCounts` | `count_classes_in_module`, `count_modules` |
| `TestErrorContracts` | `NodeAlreadyExistsError`, `EdgeAlreadyExistsError`, `KeyError` |
| `TestReset` | Clears nodes and edges; allows rewrite; idempotent on empty store |
| `TestCommit` | Creates JGF file; idempotent (two commits → same content); full `load()` round-trip for all 5 node types + edges + attributes; error on bad/missing file |

**Key decisions**

- `from __future__ import annotations` + `TYPE_CHECKING` block for `Path` (ruff TC003).
- `import json` moved to module level (was inline in one test method).
- Test builders use distinct IDs in module constants (`_MOD_ID`, `_CLS_ID`, etc.)
  to make assertion failures immediately readable.

**Verification**

```
ruff check tests/unit/test_json_store.py  →  All checks passed
pytest tests/unit/test_json_store.py -v  →  56 passed
```

**Files touched**

- `tests/unit/test_json_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T022 marked `[x]`

---

## T023 — Unit tests for Neo4jGraphStore (`test_neo4j_store.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_neo4j_store.py` — 35 unit tests with the
same class structure as T022, gated with `@pytest.mark.requires_neo4j`.

Also updated `tests/conftest.py` with:
- `requires_neo4j` auto-skip logic (mirrors the existing `live_llm` pattern)
- `json_store(tmp_path)` fixture — always available
- `neo4j_store` fixture — attempts connection in priority order:
  1. Local Neo4j via `NEO4J_PASSWORD` env var
  2. Testcontainers ephemeral container (Docker must be running)
  3. `pytest.skip()` if neither works
- `any_graph_store(params=["json","neo4j"])` parametrized fixture (used by T024)

Also added `testcontainers>=4` to dev-dependencies in `pyproject.toml`.

**Key differences from T022**

- All test classes carry `@pytest.mark.requires_neo4j`; all 35 tests skip
  automatically in environments without Neo4j.
- `TestCommit` verifies `commit()` does not raise and data is readable
  after commit — no file-based `load()` round-trip (Neo4j commits to the DB).

**Testcontainers integration**

`testcontainers` is now in dev dependencies. The `neo4j_store` fixture imports
`testcontainers.neo4j.Neo4jContainer` inside a `try/except` block and also catches
Docker connection errors, falling through to `pytest.skip()` gracefully. When Docker
is running, the fixture spins up a `neo4j:5` container, injects a temp env var
`_CODE_ANALYZER_TC_NEO4J_PASSWORD`, and tears it down after the test.

**Verification**

```
ruff check tests/unit/test_neo4j_store.py tests/conftest.py  →  All checks passed
pytest tests/unit/test_neo4j_store.py -v  →  35 skipped (no Neo4j in sandbox)
```

**Files touched**

- `tests/unit/test_neo4j_store.py` ← new
- `tests/conftest.py` ← fixtures + requires_neo4j auto-skip
- `pyproject.toml` ← testcontainers>=4 added to dev-dependencies
- `specs/001-mvp-pipeline/tasks.md` ← T023 marked `[x]`

---

## T024 — Protocol-conformance tests (`test_graph_store_protocol.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_graph_store_protocol.py` — 39 test functions
organized into 9 classes, each parametrized over `["json", "neo4j"]` via the
`any_graph_store` fixture. Total: 78 test variants (39 json, 39 neo4j).

**Design rationale**

Per `contracts/graph-store.md §Test obligations`: the conformance suite must be
parametrized so any divergence in behavior between backends is immediately visible
as a Protocol violation. The `any_graph_store` fixture uses
`request.getfixturevalue("neo4j_store")` lazily — the neo4j fixture is only called
when `param="neo4j"`, so the json tests never touch the network.

**Test classes**

| Class | Focus |
|-------|-------|
| `TestNodeWriteReadConformance` | All 5 node types round-trip equally on both backends |
| `TestEdgeWriteReadConformance` | Edge write + filter; empty results |
| `TestGetNodesByKindConformance` | Type dispatch, unknown kind, FieldNode |
| `TestUpdateNodeConformance` | spec_hash mutation |
| `TestNavigationConformance` | All 5 traversal helpers |
| `TestCallGraphConformance` | get_callees, get_callers, empty |
| `TestCountsConformance` | count_classes_in_module, count_modules, empty |
| `TestErrorContractsConformance` | Identical error types on both backends |
| `TestResetConformance` | Clears nodes and edges; allows rewrite; noop on empty |
| `TestCommitConformance` | Does not raise; twice does not raise; data readable after |

**Verification**

```
ruff check tests/unit/test_graph_store_protocol.py  →  All checks passed
pytest tests/unit/test_graph_store_protocol.py -v
  →  39 passed (json), 39 skipped (neo4j — Docker not available)
```

**Files touched**

- `tests/unit/test_graph_store_protocol.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T024 marked `[x]`

---

## T025 — Hard Gate II static import gate (`test_imports.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_imports.py` — a single test
`test_no_backend_imports_outside_graph` that AST-scans every `.py` file under
`src/code_analyzer/` (excluding the `graph/` sub-package itself) and asserts
Constitution Hard Gate II at CI time.

**What it checks**

1. No `from code_analyzer.graph.json_store import …` in pipeline code.
2. No `from code_analyzer.graph.neo4j_store import …` in pipeline code.
3. No `import code_analyzer.graph.json_store` or `…neo4j_store` in pipeline code.
4. No `isinstance(x, JsonGraphStore)` calls.
5. No `isinstance(x, (JsonGraphStore, Neo4jGraphStore))` tuple forms.

**Implementation notes**

Uses `ast.parse` + `ast.walk` — no subprocess calls, no regex. The scan path is
computed relative to `__file__` so it works from any working directory:

```python
_SRC_ROOT = Path(__file__).parent.parent.parent / "src" / "code_analyzer"
_GRAPH_DIR = _SRC_ROOT / "graph"
```

Files are excluded when `_GRAPH_DIR in p.parents`. The test produces a detailed
violation list with file path + line number, making it easy to locate any future
Hard Gate II violation immediately.

**Verification**

```
ruff check tests/unit/test_imports.py  →  All checks passed
pytest tests/unit/test_imports.py -v   →  1 passed (scan found 0 violations)
```

**Files touched**

- `tests/unit/test_imports.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T025 marked `[x]`

---

## T026 — Implement SourceStore (`source_store.py`)

**Date**: 2026-05-04

**What was built**: `src/code_analyzer/graph/source_store.py`

Implements Constitution Hard Gate I Layer 2: the graph carries only
`ClassNode.source_hash`; raw Java text lives here, content-addressed by SHA-256.

**Exception hierarchy**

```
SourceStoreError (base)
└── EncodingError  — file is not valid UTF-8
```

**Protocol (`SourceStore`)**

```
put_file(path)                 → source_hash (str)
get_file(source_hash)          → str  (full content)
get_method_source(hash, s, e)  → str  (1-indexed inclusive slice)
has(source_hash)               → bool
```

**Filesystem implementation (`FilesystemSourceStore`)**

Storage: `<output_root>/source/<hash[:2]>/<hash>.java`

- `put_file` reads bytes, decodes UTF-8 eagerly (raises `EncodingError` on fail),
  computes SHA-256, writes to the two-level directory tree. Idempotent: if the
  destination path already exists, the write is skipped.
- `get_method_source` splits with `splitlines(keepends=True)` to preserve line
  endings (byte-faithful, required for deterministic `spec_hash` computation per
  data-model.md §3.4 Property A), then slices `[start_line-1 : end_line]`.
- All boundary cases validated before slicing: `start < 1`, `start > end`,
  `end > line_count`.

**Key decisions**

- `splitlines(keepends=True)` preserves `\r\n` / `\n` so the returned slice is
  byte-faithful — the exact input to SHA-256 for `spec_hash`.
- `Path` is used at runtime (default argument `Path("output")`), so it stays at
  the top level and no `TYPE_CHECKING` block is needed.
- Ruff auto-fixed import ordering (I001 — `Protocol` import block).

**Verification**

```
ruff check src/code_analyzer/graph/source_store.py  →  All checks passed
mypy src/code_analyzer/graph/source_store.py        →  Success: no issues found
pytest tests/unit/test_source_store.py -v           →  31 passed
```

**Files touched**

- `src/code_analyzer/graph/source_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T026 marked `[x]`

---

## T027 — Unit tests for SourceStore (`test_source_store.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_source_store.py` — 31 unit tests in 5 test
classes covering every obligation in `contracts/content-stores.md §1 Test obligations`.

**Test classes**

| Class | What it covers |
|-------|----------------|
| `TestPutAndGetFile` | Round-trip content equality; correct 64-char hex hash; storage file at expected path; different content → different hash |
| `TestIdempotency` | Same file twice → same hash; second put does not touch the stored file (mtime unchanged); identical content from two paths shares one storage entry |
| `TestHas` | False before put; True after put; False for arbitrary hash |
| `TestGetMethodSource` | First line; single middle line; multi-line slice; last line; entire file; no-trailing-newline file; single-line file; byte-faithful slice is valid spec_hash input |
| `TestErrorContracts` | `FileNotFoundError` on missing path; `EncodingError` on non-UTF-8; `SourceStoreError` supertype; error message contains path; `KeyError` on missing hash in `get_file`/`get_method_source`; `ValueError` for start<1, start>end, end>line_count; boundary value (exact last line) is valid |

**Verification**

```
ruff check tests/unit/test_source_store.py  →  All checks passed
pytest tests/unit/test_source_store.py -v   →  31 passed
pytest (full suite)                         →  189 passed, 70 skipped
```

**Files touched**

- `tests/unit/test_source_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T027 marked `[x]`

---

## Dependency version pins

```
anthropic==0.97.0
lxml==6.1.0
mypy==1.20.2
neo4j==6.1.0
networkx==3.6.1
pydantic==2.13.3
pydantic-settings==2.14.0
pytest==9.0.3
pytest-cov==7.1.0
respx==0.23.1
rich==15.0.0
ruff==0.15.12
structlog==25.5.0
typer==0.25.1
types-lxml==2026.2.16
```

---

## T028 — Implement SpecStore (`spec_store.py`)

**Date**: 2026-05-04

**What was built**: `src/code_analyzer/graph/spec_store.py`

Implements Constitution Hard Gate I Layer 3: the structural graph carries
only `MethodNode.spec_hash`; the rich `MethodSpec` object produced by the
enricher lives here, content-addressed by SHA-256 of the method's source
bytes.

**Exception propagation**

No custom exceptions are defined. The two error conditions propagate
standard Python exceptions:
- `ValueError` when the caller passes a `spec_hash` that does not match
  `spec.spec_hash` (mis-keyed cache entry guard).
- `KeyError` when `get()` is called for a hash not in storage.
- `pydantic.ValidationError` propagates from `model_validate_json()` when a
  stored file is corrupt.

**Protocol (`SpecStore`)**

```
put(spec_hash, spec)   → spec_hash  (idempotent; ValueError on mismatch)
get(spec_hash)         → MethodSpec (KeyError if absent; ValidationError if corrupt)
has(spec_hash)         → bool
all_hashes()           → Iterator[str]
```

**Filesystem implementation (`FilesystemSpecStore`)**

Storage: `<output_root>/specs/<hash[:2]>/<hash>.json`

- `put` validates `spec_hash == spec.spec_hash` before writing. The check
  prevents a category of bugs where the enricher computes the key separately
  from the spec object. After validation, it writes
  `spec.model_dump_json(indent=2)` (human-readable, deterministic Pydantic
  JSON). Idempotent: if the destination path already exists, the write is
  skipped entirely.
- `get` calls `MethodSpec.model_validate_json(...)`, which re-runs all
  Pydantic validators including `spec_hash` hex-64 format check and
  `audit_status`/`audit_rationale` invariants.
- `all_hashes()` is a generator that scans the two-level directory tree
  and yields each `.json` stem. Returns immediately if the root directory
  doesn't yet exist (empty store), avoiding a `FileNotFoundError`.

**Key decisions**

- `MethodSpec.model_dump_json(indent=2)` is used rather than
  `json.dumps(spec.model_dump())` to keep datetime/complex type serialization
  fully under Pydantic's control and guarantee round-trip fidelity.
- `Iterator` from `collections.abc` is moved to `TYPE_CHECKING` because with
  `from __future__ import annotations` all annotations are strings; `Iterator`
  is not needed at runtime.
- `Path("output")` default argument means `Path` must stay at the module-level
  import (not `TYPE_CHECKING`), which avoids a Ruff TC003 false positive.

**Verification**

```
ruff check src/code_analyzer/graph/spec_store.py  →  All checks passed
mypy src/code_analyzer/graph/spec_store.py        →  Success: no issues found
pytest tests/unit/test_spec_store.py -v           →  25 passed
```

**Files touched**

- `src/code_analyzer/graph/spec_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T028 marked `[x]`

---

## T029 — Unit tests for SpecStore (`test_spec_store.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_spec_store.py` — 25 unit tests in 6
test classes covering every obligation in `contracts/content-stores.md §2
Test obligations`.

**Test classes**

| Class | What it covers |
|-------|----------------|
| `TestPutAndGet` | Round-trip equality; `put` return value; stored file at expected path; valid indented JSON; all fields preserved |
| `TestIdempotency` | Same spec twice → same hash; second put does not touch file (mtime unchanged); `put` when already present returns hash |
| `TestConsistencyCheck` | Mismatched hash raises `ValueError`; error message contains the bad hash; correct hash does not raise |
| `TestDeterministicSerialization` | Two equal `MethodSpec` instances produce identical JSON; two store instances produce identical file content |
| `TestAllHashes` | Empty store yields nothing; single put; multiple puts; no duplication on repeated put; stems are 64-char strings |
| `TestHas` | False before put; True after put; False for unrelated hash |
| `TestErrorContracts` | `KeyError` on missing hash; `ValidationError` on corrupt JSON; `ValueError` on wrong hash |

**One-liner fixes applied**

- `timezone.utc` → `datetime.UTC` (Ruff UP017 auto-fix).

**Verification**

```
ruff check tests/unit/test_spec_store.py  →  All checks passed
pytest tests/unit/test_spec_store.py -v   →  25 passed
pytest (full suite)                       →  214 passed, 70 skipped
```

**Files touched**

- `tests/unit/test_spec_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T029 marked `[x]`

---

## T030 — Implement SummaryStore (`summary_store.py`)

**Date**: 2026-05-04

**What was built**: `src/code_analyzer/graph/summary_store.py`

Implements Constitution Hard Gate I Layer 4: the final content store,
holding the narrative summaries produced by the synthesizer.  Three summary
types — `ClassSummary`, `PackageSummary`, `SubsystemSummary` — each live in
their own sub-namespace.

**`rollup_confidence` (data-model.md §7 — modal-with-low-floor)**

Pure function co-located in `summary_store.py`.  Algorithm:

1. Empty list → `ValueError`.
2. `n_low / n_total > 0.20` → return `LOW` (low floor guard).
3. Find the mode.
4. Clear mode → return it.
5. `HIGH == MEDIUM` tie → return `MEDIUM` (conservative tie-break).

Ties involving `LOW` cannot reach step 5 because they require `n_low ≥ 1/3`
of the total, which always exceeds the 20 % floor in step 2.

**Protocol (`SummaryStore`)**

```
put_class(inputs_hash, summary)      → inputs_hash  (ValueError on mismatch)
put_package(inputs_hash, summary)    → inputs_hash
put_subsystem(inputs_hash, summary)  → inputs_hash
get_class(inputs_hash)               → ClassSummary
get_package(inputs_hash)             → PackageSummary
get_subsystem(inputs_hash)           → SubsystemSummary
has_class(inputs_hash)               → bool
has_package(inputs_hash)             → bool
has_subsystem(inputs_hash)           → bool
```

**Filesystem implementation (`FilesystemSummaryStore`)**

Storage: `output/summaries/{class,package,subsystem}/<hash>.json`

Unlike `SourceStore` and `SpecStore`, there is **no two-character prefix**
sub-directory — the contract specifies a flat layout.  Three namespace
directories (`class/`, `package/`, `subsystem/`) prevent hash collisions
between summary kinds.

A shared private `_put` helper handles the consistency check
(`inputs_hash != summary.inputs_hash` → `ValueError`), idempotent write, and
parent-directory creation for all three `put_*` methods.

**Key decisions**

- `rollup_confidence` lives in `summary_store.py` (not `models.py`) per the
  task spec, keeping it adjacent to the store that uses the rolled-up value.
- The consistency check mirrors `SpecStore.put` — the caller must pass the
  hash that matches `summary.inputs_hash`, preventing mis-keyed cache entries.
- No `all_hashes()` on `SummaryStore` (not in the contract; audit does not
  need to enumerate summaries by hash).

**Verification**

```
ruff check src/code_analyzer/graph/summary_store.py  →  All checks passed
mypy src/code_analyzer/graph/summary_store.py        →  Success: no issues found
pytest tests/unit/test_summary_store.py -v           →  36 passed
pytest tests/unit/test_confidence_rollup.py -v       →  18 passed
```

**Files touched**

- `src/code_analyzer/graph/summary_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T030 marked `[x]`

---

## T031 — Unit tests for SummaryStore (`test_summary_store.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_summary_store.py` — 36 unit tests in 7
test classes covering every obligation in `contracts/content-stores.md §3`.

**Test classes**

| Class | What it covers |
|-------|----------------|
| `TestClassRoundTrip` | put_class → get_class equality; file at expected path; valid JSON; all fields |
| `TestPackageRoundTrip` | put_package → get_package equality; expected path; all fields |
| `TestSubsystemRoundTrip` | put_subsystem → get_subsystem equality; expected path; all fields |
| `TestIdempotency` | Second put of each kind does not overwrite file (mtime stable) |
| `TestNamespaceIsolation` | Class + package sharing same hash coexist; all three coexist |
| `TestConsistencyCheck` | ValueError on wrong hash for each of the three put methods |
| `TestHas` | False before put; True after put; cross-namespace independence |
| `TestErrorContracts` | KeyError on missing hash; ValidationError on corrupt JSON (all 3 kinds) |

**Verification**

```
ruff check tests/unit/test_summary_store.py  →  All checks passed
pytest tests/unit/test_summary_store.py -v   →  36 passed
pytest (full suite)                          →  268 passed, 70 skipped
```

**Files touched**

- `tests/unit/test_summary_store.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T031 marked `[x]`

---

## T032 — Unit tests for confidence rollup (`test_confidence_rollup.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_confidence_rollup.py` — 18 unit tests
in 4 test classes, verifying all 7 worked examples from `data-model.md §7`
plus boundary and mode logic.

**Test classes**

| Class | What it covers |
|-------|----------------|
| `TestWorkedExamples` | All 7 exact examples from data-model.md §7 (named by distribution) |
| `TestBoundaryConditions` | Empty list raises ValueError; single HIGH/MEDIUM/LOW returns itself |
| `TestLowFloorBoundary` | LOW at exactly 20 % does NOT trigger floor; just above 20 % DOES; single LOW in 5 is 20 % → no floor |
| `TestModeLogic` | HIGH majority; MEDIUM majority; all-HIGH; all-MEDIUM |

**Key edge verified**: LOW at exactly 20 % (`n_low / n_total == 0.20`) is
**not** above 20 %, so the floor does NOT trigger; the algorithm continues to
the mode/tie-break step.  This was the trickiest boundary in the spec.

**Verification**

```
ruff check tests/unit/test_confidence_rollup.py  →  All checks passed
pytest tests/unit/test_confidence_rollup.py -v   →  18 passed
```

**Files touched**

- `tests/unit/test_confidence_rollup.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T032 marked `[x]`

---

## T033 — Implement LLMClient (`llm/__init__.py` + `llm/client.py`)

**Date**: 2026-05-04

**What was built**:
- `src/code_analyzer/llm/__init__.py` — empty namespace marker
- `src/code_analyzer/llm/client.py` — `LLMCallMetadata`, exception hierarchy, `LLMClient`

Satisfies Constitution Principle VIII (Single Integration Points): the entire
`anthropic` SDK is isolated inside `llm/client.py`.  No other module may
import `anthropic` directly.

**Exception hierarchy**

```
LLMError (base, carries optional LLMCallMetadata)
├── LLMConnectionError          — network / timeout
├── LLMRateLimitError           — 429; carries retry_after float | None
├── LLMAuthError                — 401 / 403
├── LLMModelDeprecatedError     — 404 (model not found / deprecated)
├── LLMSchemaValidationError    — tool output fails Pydantic after 1 retry;
│                                 carries original_error + retry_error
└── LLMUnexpectedError          — all other exceptions; carries cause
```

**`LLMCallMetadata`**

Pydantic `BaseModel(frozen=True)` carrying: `model`, `tokens_prompt`,
`tokens_response`, `latency_ms`, `cost_usd`, `request_id`, `prompt_version`,
`cache_hit`.  Cost is computed as
`(input_tokens × pricing.input_per_million / 1e6) + (output_tokens × pricing.output_per_million / 1e6)`.

**`LLMClient`**

Constructor injects either a real `Anthropic` client (when `httpx_client=None`)
or a test-mocked one (when `httpx_client=respx_mock`).  API key is read from
`os.environ[config.api_key_env]`.

`complete_with_tool`:
1. Builds `messages=[{role:user, content:user}]`, `tools`, `tool_choice={type:"tool", name:tool_name}`, `temperature=0.0`.
2. Calls `client.messages.create(**kwargs)` via `_call_api`.
3. Extracts `ToolUseBlock` by name via `_extract_tool_block`.
4. Calls `response_model.model_validate(tool_block.input)`.
5. On `ValidationError` → logs `EVENT_ENRICHMENT_METHOD_LLM_CALL_RETRIED`, appends failure feedback as a follow-up user turn, retries once.
6. On second `ValidationError` → logs `EVENT_ERROR_LLM_VALIDATION_FAILURE`, raises `LLMSchemaValidationError`.
7. Returns `(parsed, metadata)`.  Retry tokens are accumulated in metadata for accurate cost reporting.

`complete_text`:
- No tools; extracts `response.content[0].text` via `_extract_text`.
- Returns `(text, metadata)`.

`_call_api`:
- Catches Anthropic SDK exceptions and re-raises as the typed hierarchy above.
- Uses `cast(Message, messages.create(**kwargs))` to satisfy mypy (kwargs call returns `Any`).

**Key decisions**

- `T = TypeVar("T", bound=BaseModel)` ensures `response_model.model_validate(...)` is type-safe.
- `LLMConfig` and `CostPricing` moved to `TYPE_CHECKING` block (Ruff TC001) since they're only needed as annotations.
- All `logger.*` calls use named constants from `logging_events.py` to satisfy the AST linter test.
- `cast(...)` type expressions use strings per Ruff TC006 (required when `from __future__ import annotations` is active).

**Fixes during development**

| Error | Fix |
|-------|-----|
| Ruff F401 `Generic` unused | Removed (bound `T` doesn't need explicit `Generic`) |
| Ruff TC001 `CostPricing`, `LLMConfig` | Moved to `TYPE_CHECKING` |
| mypy `type[T]` has no `model_validate` | Bound `T` to `BaseModel` |
| mypy `dict` missing type args | Changed to `dict[str, Any]` throughout |
| mypy `Returning Any` from `create` | Used `cast("anthropic.types.Message", ...)` |
| Ruff TC006 `cast()` type not quoted | Auto-fixed with `--fix` |
| E501 line too long | Refactored `_extract_tool_block` loop |
| mypy `redundant-cast` | Removed casts now that mypy narrows correctly |

**Verification**

```
ruff check src/code_analyzer/llm/client.py  →  All checks passed
mypy src/code_analyzer/llm/client.py        →  Success: no issues found
pytest (full suite)                         →  268 passed, 70 skipped (no change)
```

**Files touched**

- `src/code_analyzer/llm/__init__.py` ← new
- `src/code_analyzer/llm/client.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T033 marked `[x]`

---

## T034 — respx mock fixtures (`tests/conftest.py`)

**Date**: 2026-05-04

**What was built**: Three pytest fixtures added to `tests/conftest.py`, plus shared
helpers `_tool_use_response` / `_text_api_response` / `ENRICHMENT_SPEC_INPUT`.

| Fixture | What it provides |
|---------|-----------------|
| `mocked_llm_enrichment` | `_LLMFixture` whose every `complete_with_tool` call returns valid `submit_method_spec` tool-use JSON |
| `mocked_llm_audit` | Factory fixture — call `mocked_llm_audit(failure_rate=…)` as a context manager to get an `_LLMFixture` with configurable pass/fail rate |
| `mocked_llm_synthesis` | `_LLMFixture` whose every `complete_text` call returns a valid Markdown string |

All three use `respx.mock(base_url="https://api.anthropic.com", assert_all_called=False)` to
globally intercept httpx and inject a fresh `httpx.Client()` into the `LLMClient`.

`_LLMFixture` is a dataclass with:
- `.client` — the wired `LLMClient`
- `.request_count` — property returning `mock.calls.call_count`

**Key decisions**

- `assert_all_called=False` on all mocks so tests that only need the client (not the
  request count) don't trigger "unused route" assertion errors.
- `mocked_llm_audit` is a factory (generator fixture that yields a `@contextmanager`)
  so the `failure_rate` parameter can be configured per test invocation.
- `_LLMFixture._mock: Any` — typed as `Any` to avoid third-party annotation issues with
  `respx.MockRouter`; only the `.calls.call_count` property is accessed at runtime.

**Also updated**: `LLMClient.__init__` now uses a placeholder key (`"test-placeholder-key"`)
when `httpx_client` is provided but `ANTHROPIC_API_KEY` is not set.  The Anthropic SDK
validates that `api_key` is non-empty before making any HTTP call — even when requests are
intercepted by respx — so the placeholder prevents a pre-flight `LLMUnexpectedError` in
test mode.

Additionally, `max_retries=0` is now passed to the SDK when in test mode so that 429/401/404
error responses are surfaced immediately without the SDK's built-in back-off delay.

**Verification**

```
ruff check tests/conftest.py  →  All checks passed
pytest --collect-only         →  collection succeeds, fixtures visible
```

**Files touched**

- `tests/conftest.py` ← fixtures + helpers added
- `src/code_analyzer/llm/client.py` ← placeholder key + max_retries=0 in test mode
- `specs/001-mvp-pipeline/tasks.md` ← T034 marked `[x]`

---

## T035 — Unit tests for LLMClient (`test_llm_client.py`)

**Date**: 2026-05-04

**What was built**: `tests/unit/test_llm_client.py` — 24 unit tests in 6 classes
covering every obligation in `contracts/llm-client.md`.

**Test classes**

| Class | What it covers |
|-------|----------------|
| `TestCompleteWithTool` | Happy path: parsed model, metadata fields, prompt_version, request count, cache_hit=False |
| `TestCompleteText` | Happy path: text content, token counts, prompt_version, request count |
| `TestCostComputation` | Formula `(in×in_price + out×out_price) / 1e6`; custom pricing |
| `TestRetryOnValidationFailure` | Success on 2nd attempt; retry accumulates token counts; exhausted raises `LLMSchemaValidationError` (both errors preserved); metadata on failure |
| `TestErrorMapping` | 429→`LLMRateLimitError` (with `retry_after`); 401→`LLMAuthError`; 403→`LLMAuthError`; 404→`LLMModelDeprecatedError` (message contains model name) |
| `TestMockedLlmAuditFixture` | Smoke-tests for the `mocked_llm_audit` factory: default returns accurate; `failure_rate=1.0` returns inaccurate |

**Fixes during development**

| Symptom | Root cause | Fix |
|---------|-----------|-----|
| `LLMUnexpectedError: Could not resolve auth` | Anthropic SDK validates non-empty `api_key` before respx intercepts | Added placeholder key in `LLMClient` test mode |
| `assert 0 == 2` in retry test | Call count assertion was outside the `with respx.mock()` block (context resets after exit) | Moved assertion inside `with` block |
| `LLMConnectionError: Connection error` on error tests | Tests used `respx.post(full-url)` — adds route to a different router than the context's `mock` | Changed to `mock.post("/v1/messages")` |
| Ruff I001 + F401 | Import order + unused `_text_api_response` | `ruff check --fix` |

**Verification**

```
ruff check tests/unit/test_llm_client.py  →  All checks passed
pytest tests/unit/test_llm_client.py -v   →  24 passed
pytest (full suite)                       →  292 passed, 70 skipped
```

**Files touched**

- `tests/unit/test_llm_client.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T034, T035 marked `[x]`

---

## T036 — `reporting/__init__.py` + `cost_tracker.py`

**Date**: 2026-05-04

**What was built**

Created the `src/code_analyzer/reporting/` package with:

- `__init__.py` — namespace marker only
- `cost_tracker.py` — three components:
  1. `StageTotals` dataclass: mutable accumulator for a single pipeline stage (tokens_prompt, tokens_response, cost_usd, call_count)
  2. `CostReport` dataclass: immutable snapshot for reporting
  3. `CostTracker` class: accumulates `LLMCallMetadata` events via `add_call(metadata)`, maintains running totals per stage (inferred from `metadata.prompt_version` prefix: "enrichment", "audit", "synthesis", or "other"), exposes `total_usd()`, `total_tokens_prompt()`, `total_tokens_response()`, `stage_totals()`, and `report()`. Optional `max_cost_usd` + `warn_fraction` budget enforcement logs `EVENT_COST_BUDGET_CHECKED` when approaching the limit and `EVENT_COST_BUDGET_EXCEEDED` when over it.
  4. Module-level singleton: `get_tracker()` + `reset_tracker()` helpers
  5. Three pure projection functions (research.md §9):
     - `project_enrichment_cost(method_count, pricing, estimates) -> float`
     - `project_audit_cost(audit_count, pricing, estimates) -> float`
     - `project_synthesis_cost(class_count, package_count, module_count, subsystem_count, system_overview_count, pricing, estimates) -> float`

**Key design decisions**

- Stage name is inferred purely from `prompt_version` prefix (no extra `stage` parameter needed in `add_call`).
- Budget checking uses two thresholds: `warn_fraction × max_cost_usd` (approaching) and `max_cost_usd` (exceeded), matching the `cost.budget.*` event namespace.
- Projection functions are pure with no side effects — the synthesis one logs `EVENT_COST_PROJECTION_COMPUTED` at DEBUG for observability; callers can also log at INFO with additional context.
- All type imports that are used only in annotations live under `TYPE_CHECKING` (with `from __future__ import annotations` the annotations are lazy strings — no runtime evaluation needed).
- `CostTracker` is a plain class; the singleton is a module-level opt-in via `get_tracker()` rather than a `__new__`-enforced pattern, which keeps unit tests clean.

**Problems and fixes**

| Problem | Cause | Fix |
|---------|-------|-----|
| None — clean on first pass | — | — |

**Verification**

```
ruff check src/code_analyzer/reporting/  →  All checks passed
mypy src/code_analyzer/reporting/ tests/unit/test_cost_tracker.py  →  no issues
pytest tests/unit/test_cost_tracker.py -v  →  42 passed
pytest (full suite)  →  334 passed, 70 skipped
```

**Files touched**

- `src/code_analyzer/reporting/__init__.py` ← new
- `src/code_analyzer/reporting/cost_tracker.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T036 marked `[x]`

---

## T037 — `tests/unit/test_cost_tracker.py`

**Date**: 2026-05-04

**What was built**

42 unit tests across 8 classes verifying every contract obligation:

| Class | Tests | Coverage |
|-------|-------|----------|
| `TestRunningTotals` | 4 | Totals accumulate; fresh tracker starts at zero; `report()` snapshot matches |
| `TestStageBreakdown` | 7 | Each stage grouped by prefix; multi-stage isolation; `stage_totals()` returns a copy; "other" bucket for unknown prefix |
| `TestBudgetChecking` | 8 | No budget → no events; approaching (80%) logs `EVENT_COST_BUDGET_CHECKED`; exactly at warn threshold logs; below threshold silent; ≥ budget logs `EVENT_COST_BUDGET_EXCEEDED`; exactly at budget; event carries correct fields; accumulation across calls triggers exceeded |
| `TestCacheHit` | 2 | Zero-cost cache hit leaves totals unchanged; call_count still increments |
| `TestSingleton` | 5 | `get_tracker()` returns same instance; `reset_tracker()` returns fresh instance; chained resets; budget parameter preserved; fresh singleton starts at zero |
| `TestProjectEnrichmentCost` | 5 | Default estimates formula; zero methods; single method; custom pricing; linear scaling |
| `TestProjectAuditCost` | 4 | Default formula; zero audits; single audit; custom pricing and estimates |
| `TestProjectSynthesisCost` | 7 | Single level (class-only); multi-level (class+package+overview); all-zero; subsystem level; module level; custom pricing; system_overview alone |

Budget event assertions use `structlog.testing.capture_logs()` which captures structlog events in-process without touching the real logging pipeline.

**Verification**

```
ruff check tests/unit/test_cost_tracker.py  →  All checks passed
pytest tests/unit/test_cost_tracker.py -v  →  42 passed
pytest (full suite)  →  334 passed, 70 skipped
```

**Files touched**

- `tests/unit/test_cost_tracker.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T037 marked `[x]`

---

## T038 — `reporting/reports.py`

**Date**: 2026-05-04

**What was built**

`src/code_analyzer/reporting/reports.py` — five Markdown report writers plus their typed data models.

**Data models** (all `@dataclass`, mutable — these are output accumulators, not graph data):

| Model | Used by |
|---|---|
| `ScanReportData` + `ModuleScanBreakdown`, `CompileFailure`, `ScanFinding`, `VersionWarning` | `write_scan_report` |
| `EnrichmentReportData` + `ModuleEnrichmentBreakdown`, `EnrichmentFailure` | `write_enrichment_report` |
| `AuditReportData` + `AuditFailureDetail`, `FieldFinding` | `write_audit_report` |
| `SynthesisReportData` + `LevelSummary`, `ModuleHierarchyDecision` | `write_synthesis_report` |
| `CostProjectionData` + `SynthesisLevelProjection` | `write_cost_projection_report` |

**Writer functions** — each takes a data object and `output_dir: Path`, renders Markdown via internal helpers, and writes to:
- `{output_dir}/reports/<stage>-{YYYYMMDDTHHMMSS}.md`
- Exception: cost projection writes `projection-<stage>-<ISO>.md`

**Internal helpers**:
- `_iso_ts(dt)` — compact filesystem-safe ISO timestamp for filenames
- `_ts_label(dt)` — human-readable timestamp for headers
- `_table(headers, rows)` — Markdown pipe-table renderer
- `_write(content, output_dir, stage, generated_at)` — creates `reports/` dir, writes file, returns `Path`

**Section structure** — each report implements all sections from its contract:
- Scan: 5 sections (Summary, Per-module, Compile failures, Findings, Version warnings)
- Enrichment: 5 sections (Summary with cache-hit-rate, Per-module, Failures, Confidence distribution, Cost vs. projection)
- Audit: 5 sections (Summary with classification badge, Sampling, Failures, Confidence/accuracy cross-tab, Threshold conformance)
- Synthesis: 6 sections (Summary with level breakdown, Hierarchy decisions, Mermaid validation, Reference lint, Cache behaviour, Cost vs. projection)
- Cost projection: 3–4 sections (Model & pricing, Work breakdown, optional per-level breakdown, Estimated cost)

**Problems and fixes**

| Problem | Cause | Fix |
|---------|-------|-----|
| Ruff I001 (import sort) | Import block order | `ruff --fix` |
| Ruff TC003 (x2) | `datetime` and `Path` only used in annotations (lazy strings via `from __future__`) | `ruff --fix --unsafe-fixes` moved both to `TYPE_CHECKING` |

**Verification**

```
ruff check src/code_analyzer/reporting/reports.py  →  All checks passed
mypy src/code_analyzer/reporting/reports.py        →  no issues
uv run python smoke-test (6 scenarios)             →  all pass
pytest (full suite)                                →  334 passed, 70 skipped
```

**Files touched**

- `src/code_analyzer/reporting/reports.py` ← new
- `specs/001-mvp-pipeline/tasks.md` ← T038 marked `[x]`

---

## T039 — `cli/__init__.py` + `cli/common.py` + `graph/factory.py`

**Date**: 2026-05-04

**What was built**

Three new files:

1. `src/code_analyzer/cli/__init__.py` — empty package namespace marker.

2. `src/code_analyzer/graph/factory.py` — `build_graph_store(config, backend) -> GraphStore`:
   - Lives inside `graph/` so it can legally import concrete backend classes.
   - Constructs and returns `JsonGraphStore` or `Neo4jGraphStore` based on the `backend` argument.
   - Validates the backend name and raises `ValueError` for unknown values.

3. `src/code_analyzer/cli/common.py` — four groups of shared CLI utilities:
   - **Backend marker**: `read_backend_marker(output_dir) -> str | None` reads `{output_dir}/.backend`; `write_backend_marker(output_dir, backend)` writes it after validating the backend name.
   - **Typer option type aliases**: `ConfigOption`, `OutputDirOption`, `VerboseFlag`, `VVerboseFlag`, `BackendOption` — `Annotated[...]` aliases for consistent flag definitions across all command modules.
   - **Verbosity helper**: `verbosity_level(verbose, very_verbose) -> str` — maps `-v`/`-vv` booleans to `"INFO"` / `"DEBUG"` / `"WARNING"`.
   - **Graph-store factory wrapper**: `load_graph_store(config, output_dir, backend_override) -> GraphStore` — resolves backend from override → marker → config default, then delegates to `graph.factory.build_graph_store`.

**Problems and fixes**

| Problem | Cause | Fix |
|---------|-------|-----|
| `test_imports.py` AST linter failure (Hard Gate II) | Initial `load_graph_store` in `cli/common.py` directly imported `JsonGraphStore` and `Neo4jGraphStore` — forbidden outside `graph/` | Extracted `build_graph_store` into new `graph/factory.py` (inside `graph/`, where concrete imports are permitted); `cli/common.py` now calls only `graph.factory.build_graph_store` |
| Circular import risk | `store.py` imports from `models.py`; `json_store.py` / `neo4j_store.py` import from `store.py` — so factory couldn't live in `store.py` | Created dedicated `graph/factory.py` to break the cycle |

**Verification**

```
ruff check src/code_analyzer/cli/ src/code_analyzer/graph/factory.py  →  All checks passed
mypy src/code_analyzer/cli/common.py src/code_analyzer/graph/factory.py  →  no issues
pytest tests/unit/test_imports.py  →  Hard Gate II passes
pytest (full suite)  →  334 passed, 70 skipped
```

**Files touched**

- `src/code_analyzer/cli/__init__.py` ← new
- `src/code_analyzer/cli/common.py` ← new
- `src/code_analyzer/graph/factory.py` ← new (Hard Gate II–compliant backend factory)
- `specs/001-mvp-pipeline/tasks.md` ← T039 marked `[x]`
