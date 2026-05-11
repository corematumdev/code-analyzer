# Implementation Plan: LLM Provider Abstraction

**Branch**: `002-llm-provider-abstraction` | **Date**: 2026-05-08 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `/specs/002-llm-provider-abstraction/spec.md`
**Constitution**: [`.specify/memory/constitution.md`](../../.specify/memory/constitution.md) (v1.1.0, last amended 2026-05-08 in preparation for this feature)
**Planning input**: [`plan-prompt.md`](./plan-prompt.md) — anchoring, technical-context deltas, mandated Phase 0 / Phase 1 artifact contents, phasing guidance, surfaced risks (R1–R7), and test-strategy categories.

## Summary

Refactor the existing `LLMClient` in `src/code_analyzer/llm/client.py` into a pluggable provider architecture so the analyzer can be configured to use any LLM API by changing a single configuration value, **with zero observable behavior change under the default `provider = "anthropic"` configuration**. The architectural payoff is that future providers (the next being the OAuth2 enterprise gateway, deferred to Feature 003) can be added by creating one new module under `src/code_analyzer/llm/providers/`, adding one entry to the factory's dispatch table, and adding one optional-dependency group to `pyproject.toml` — with no modifications to existing provider code, the `LLMClient` façade, or any caller.

**Technical approach.** Mirror the existing `GraphStore` boundary (`src/code_analyzer/graph/store.py` + `graph/factory.py`) for LLM. Introduce an `LLMProvider` Protocol in `src/code_analyzer/llm/provider.py` with method signatures matching today's `LLMClient`. Move all Anthropic-specific code into `src/code_analyzer/llm/providers/anthropic.py::AnthropicProvider` so that `import anthropic` appears in exactly one source file. Relocate the provider-neutral types (`LLMCallMetadata` and the seven LLM exception classes) into `src/code_analyzer/llm/types.py` with backward-compatible re-exports from `code_analyzer/llm/__init__.py` and `code_analyzer/llm/client.py`. Add `src/code_analyzer/llm/factory.py::build_llm_provider(config)` using lazy imports (mirroring `graph/factory.py` lines 52–63). Slim `LLMClient` into a thin façade that holds an `LLMProvider` instance constructed via the factory and forwards `complete_with_tool` and `complete_text`. Restructure `LLMConfig` to add `provider: str = "anthropic"` and a per-provider `[llm.<provider>]` sub-table (`AnthropicSettings` for `[llm.anthropic]`), with a Pydantic `model_validator(mode="before")` that performs a backward-compatible legacy-field migration so pre-refactor `config.toml` files continue to work unchanged (FR-015). Move `anthropic` from required dependencies to a `[anthropic]` extras group in `pyproject.toml`. Extend the existing `tests/unit/test_imports.py` AST gate to enforce that `import anthropic` is restricted to `AnthropicProvider`. Add a small `EchoProvider` test fixture (under `tests/_fixtures/`) plus a pytest fixture that monkey-patches the factory's dispatch dictionary, restoring it on teardown — this validates US2's "single-module change" extensibility property at this feature's acceptance gate rather than waiting for Feature 003.

The work is structured into ten phases (Type relocation → Protocol → Provider extraction → Factory → Façade refactor → Config schema → Extras → AST gate → Test fixture → Documentation). Each phase ends with the full test suite green; phase boundaries are not commit boundaries (multiple commits per phase are expected). The 30–90-minute sub-task decomposition is `/speckit.tasks`'s responsibility.

## Technical Context

**Inherited from 001's plan.md** (Language/Version, Storage, Testing, Target Platform, Project Type, Performance Goals, Scale/Scope) — see `specs/001-mvp-pipeline/plan.md` lines 18–44. The deltas below are the only changes for Feature 002.

**Language/Version**: Python 3.11+ with full type hints. Adds `typing.Protocol` (PEP 544) usage with `@runtime_checkable` for the `LLMProvider` boundary. No language-version bump.

**Primary Dependencies**:
- `anthropic` SDK — moves from required dependency to optional `[anthropic]` extras group (FR-009). Imported only inside `src/code_analyzer/llm/providers/anthropic.py`.
- Unchanged: `typer`, `rich`, `structlog`, `pydantic` v2, `pydantic-settings`, `neo4j`, `networkx`, `pytest`, `respx`, `httpx`.
- No new runtime dependencies.

**Storage**: Unchanged. `SourceStore` / `SpecStore` / `SummaryStore` keying and on-disk layout are not affected. Hard Gate IV preserved.

**Testing**: `pytest` + `respx` — unchanged. New unit-test categories described in the Test Strategy section (sourced from plan-prompt.md). Existing `respx`-based fixtures (`mocked_llm_enrichment`, `mocked_llm_audit`, `mocked_llm_synthesis` in `tests/conftest.py`) continue to work without modification because `AnthropicProvider` still calls `client.messages.create(...)` against `https://api.anthropic.com` (R5).

**Target Platform**: Unchanged.

**Project Type**: Single Python CLI project, `src/`-layout — unchanged.

**Performance Goals**: Unchanged. The refactor is behavior-preserving; no new performance budgets are introduced or required.

**Constraints (additions)**:
- Provider-specific SDKs are imported only within their corresponding provider module. The factory uses lazy imports of concrete provider modules.
- The AST gate in `tests/unit/test_imports.py` enforces this boundary at CI time. Currently scoped to the `GraphStore` boundary; Feature 002 extends it with the `anthropic` rule (FR-008).

**Scale/Scope**: Unchanged. Spec is 676 lines, 17 FRs, 11 SCs, two clarifications resolved on 2026-05-08. Pre-refactor test count: **980 collected tests** (verified via `pytest --collect-only`); the post-refactor count grows by ~25–35 additive tests across the new categories.

**Determinism / Reproducibility**: Unchanged. `temperature` stays pinned to `0.0` at `[llm]` top level (NOT under `[llm.anthropic]`); see Constitution Principle V.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design — see "Constitution Check (post-design)" at the end of this section.*

The constitution defines four Hard Gates (I–IV) and six Strong Principles (V–X). For each, the table below records the design's relationship to the principle, status, and the verification artifact.

### Hard Gate I — Layered Storage with Referential Graph

**Status: PASS (UNAFFECTED).**

**Conformance.** This refactor does not touch graph nodes, content stores, or Markdown output. No graph-node Pydantic model gains or loses a field. `SourceStore`, `SpecStore`, `SummaryStore`, and `output/docs/` are untouched. The graph continues to carry only structural data and reference hashes.

**Verification artifact.** No new artifact required; existing 001-era integration test `test_multimodule_fixture.py::test_graph_no_content_embedded` continues to pass and is the standing assertion of Hard Gate I.

### Hard Gate II — Backend Abstraction Discipline

**Status: PASS.**

**Conformance.** This refactor is the LLM-side analogue of the principle that already holds for graph backends. After the refactor, pipeline code (enricher, auditor, synthesizer, every CLI command) accesses the LLM only through the `LLMProvider` Protocol or its `LLMClient` façade. `isinstance` checks against `AnthropicProvider` (or any future concrete provider) are forbidden outside the provider's own module — verified by SC-009 (zero such occurrences in `src/code_analyzer/`). Pipeline code does not reach into provider internals.

The principle was previously expressed for LLM as "one module owns Anthropic access" (the `LLMClient` class). The amended Constitution v1.1.0 Principle VIII generalizes this to "Protocol + factory" for any pluggable integration. Feature 002 is the load-bearing implementation of that generalization on the LLM side.

**Verification artifact.** Extended `tests/unit/test_imports.py` AST gate (FR-008, FR-014, SC-002): `import anthropic` (or `from anthropic`) appears in exactly one source file under `src/code_analyzer/`. Plus a new `tests/unit/test_provider.py` runtime test asserting `isinstance(AnthropicProvider(...), LLMProvider)` and `isinstance(EchoProvider(), LLMProvider)`. The combination of static gate (file boundary) and runtime gate (Protocol conformance) is symmetric to Hard Gate II's existing graph-backend coverage.

### Hard Gate III — Grounded Specifications with Confidence

**Status: PASS (UNAFFECTED).**

**Conformance.** The enrichment prompt, the audit prompt, the `MethodSpec` shape, the `GradedField[T]` confidence machinery, and the audit threshold logic (warn 90% / fail 80%) are not touched by this refactor. The Anthropic-specific `complete_with_tool` mechanics (forced `tool_choice`, retry-on-`ValidationError`, schema-validation errors) move into `AnthropicProvider` byte-identical to today's `LLMClient` implementation; nothing about how the LLM is grounded in source evidence changes.

**Verification artifact.** No new artifact required. SC-003 (byte-identical pipeline output on `multimodule-fixture`) is the standing positive assertion that grounding behavior is preserved end-to-end.

### Hard Gate IV — Content Addressing for Cost Recovery

**Status: PASS (UNAFFECTED).**

**Conformance.** `spec_hash` (SHA-256 of method-source bytes), `inputs_hash` for class/package/subsystem summaries, and the recursive summary hashing chain are not touched. `prompt_version` strings (the `enrichment-v1.0`, `synthesis-class-v1.0`, etc. constants in `EnrichmentConfig` / `SynthesisConfig`) are not bumped. The `SpecStore` and `SummaryStore` keying is unchanged. Re-running `enrich` against an unchanged scan output continues to produce zero LLM calls. This is the explicit "no impact" entry the plan-prompt requires.

**Verification artifact.** SC-004 (zero LLM calls on re-run, post-refactor) plus SC-003 (byte-identical pipeline output) are the standing assertions. The integration test `test_idempotent_rerun` continues to enforce this; a smoke test added in Phase K (Final verification) re-runs `enrich` against an existing pre-refactor scan output and asserts 100% cache hits, demonstrating that no re-hashing occurred as a side effect of the refactor.

### Strong Principle V — Reproducibility

**Status: PASS (UNAFFECTED).**

**Conformance.** `temperature` stays pinned to `0.0` and remains at `[llm]` top level — it is a provider-neutral control, not an Anthropic-specific setting, and intentionally does NOT move into `[llm.anthropic]`. Every persisted `MethodSpec` continues to record `model`, `prompt_version`, and `generated_at`. The structured log continues to capture every LLM call's full parameter set. None of this changes.

**Verification artifact.** No new artifact required. The standing reproducibility test (`test_idempotent_rerun`) covers this principle.

### Strong Principle VI — Observability of Expensive Operations and Cost

**Status: PASS.**

**Conformance.** `LLMCallMetadata` shape is preserved (it relocates from `llm/client.py` to `llm/types.py` but the fields, defaults, and freezing semantics are identical). The cost tracker continues to subscribe to the same structlog events with the same field shapes. `--dry-run` and `--max-cost` continue to work because `LLMConfig` retains the `provider`-resolvable `model` field (via `[llm.anthropic].model` post-refactor or via the FR-015 legacy migration).

**One concrete-but-localised change**: the `CostConfig.pricing[model]` lookup site in the cost tracker / dry-run code reads the model name from the configured provider's sub-table. Pre-refactor, this read `config.llm.model`; post-refactor it reads `config.llm.anthropic.model` (the canonical path). Risk R3 enumerates this as the audit task; the plan inventories every read site of `config.llm.model` in `src/code_analyzer/` (via `grep -rn 'llm\\.model' src/`) and updates each one.

**Verification artifact.** Existing `test_cost_tracker.py` continues to pass. A new test asserts that `CostConfig.pricing_for(config.llm.anthropic.model)` returns the same value pre- and post-refactor for a representative `config.toml`.

### Strong Principle VII — Static Analysis Boundary

**Status: PASS (UNAFFECTED).**

**Conformance.** The analyzer continues to operate on source code at rest. No execution of target code is added. The provider abstraction is purely about how the analyzer calls the LLM API, not about how the analyzer interacts with target code.

### Strong Principle VIII — Single Integration Points

**Status: PASS (load-bearing for this feature).**

**Conformance.** This feature is the principle's load-bearing implementation on the LLM side after the v1.1.0 amendment. After the refactor:

- **jQAssistant**, **Maven**, **Neo4j** — single dedicated modules each. Unchanged.
- **Graph backends** — `GraphStore` Protocol + `build_graph_store(config, backend)` factory. Unchanged.
- **LLM providers** — `LLMProvider` Protocol + `build_llm_provider(config)` factory. The factory module is the only file that imports the concrete provider classes. Concrete provider modules (`AnthropicProvider`, future `FidelityGatewayProvider`, future `OpenAIProvider`) are the only files that import their respective vendor SDKs. The factory uses lazy imports so the SDK doesn't load until the provider is selected — this is the correctness condition that makes `pyproject.toml` extras work cleanly.

**Verification artifacts.**
- Static (file boundary): extended `tests/unit/test_imports.py` AST gate adds `anthropic` to the forbidden-imports list outside `src/code_analyzer/llm/providers/anthropic.py` (FR-008, FR-014). The exclusion mechanism is generalized so each future provider adds one line for its own SDK.
- Runtime (Protocol conformance): `tests/unit/test_provider.py` asserts both `AnthropicProvider` and `EchoProvider` satisfy `isinstance(p, LLMProvider)` via `@runtime_checkable`.
- Behavioural (extensibility proven): `tests/unit/test_echo_provider.py` exercises the full enricher → factory → injected EchoProvider → canned response → unchanged caller path, demonstrating US2's "single-module change" property under controlled conditions at this feature's acceptance gate (rather than deferring proof to Feature 003).

### Strong Principle IX — Incremental Verifiable Progress

**Status: PASS (operational obligation).**

**Conformance.** The work is structured into ten phases (described in plan-prompt.md and reflected in research.md / contracts). Each phase ends with the full test suite green. Phase boundaries are not commit boundaries — multiple commits per phase are expected. The 30–90-minute sub-task decomposition is `/speckit.tasks`'s responsibility (per the SKILL workflow); this plan's role is to set the phase boundaries that prevent task-level drift.

Bundling phases into mega-tasks at `/speckit.tasks` time would violate this principle. The plan's phasing guidance is the structural anchor that future task generation must respect.

**Verification artifact.** Recorded for `/speckit.tasks` to enforce. The phased ordering aligns with the FR groupings in `spec.md` (FR-004 → FR-001 → FR-002/003 → FR-005/010/012 → FR-006/013 → FR-007/015 → FR-009 → FR-008/014 → FR-016 → FR-017).

### Strong Principle X — Error Transparency

**Status: PASS.**

**Conformance.** Three new error paths are introduced; each is loud, named, actionable, and structurally indistinguishable from a user-side fix:

1. **Unknown provider name** (FR-012). `build_llm_provider` raises `ValueError` with a message naming the unknown value and listing the valid provider names. Mirrors `build_graph_store`'s existing behavior.
2. **Missing extra at startup** (FR-010). When `provider = "anthropic"` is configured but `anthropic` is not importable in the active environment, the factory raises a clear startup error at the first `build_llm_provider` call. The error message names the missing dependency, the `[anthropic]` extra, and the exact `pip install '.[anthropic]'` (and `uv` equivalent) commands. This is distinct from a generic `ImportError` so users can act on it.
3. **Both-form config conflict** (FR-015). When the same key is set both at top level (`[llm].model = …`) and in the sub-table (`[llm.anthropic].model = …`), the sub-table value wins **and** a structured-log warning is emitted naming the redundant top-level field. Silent precedence would violate this principle; explicit warning is the only correct behavior.

The pre-existing `LLMClient` exception hierarchy (`LLMError`, `LLMConnectionError`, `LLMRateLimitError`, `LLMAuthError`, `LLMModelDeprecatedError`, `LLMSchemaValidationError`, `LLMUnexpectedError`) is preserved with byte-identical class identities (FR-013) — relocation to `llm/types.py` is an import-path move, not a shape change. All re-exports preserve existing import paths.

**Verification artifacts.** New unit tests in `test_factory.py` (unknown provider, missing extra) and `test_config_llm.py` (both-form conflict warning). Existing tests of the LLM exception hierarchy continue to pass against the post-refactor code without modification (SC-007).

### Constitution Check (post-design)

*Re-evaluated after Phase 1 design — see "Phase 1: Design & Contracts" outputs (`data-model.md`, `contracts/`, `quickstart.md`).*

**Result: PASS, no new violations introduced by Phase 1 design.** The data model and contract documents specify shapes that conform to every principle above. No `Complexity Tracking` entry is required — the design is a clean refactor with explicit "UNAFFECTED" lineage on Hard Gates I, III, IV and Principles V, VII.

## Project Structure

### Documentation (this feature)

```text
specs/002-llm-provider-abstraction/
├── spec.md                       # already complete (676 lines, FR-001..FR-017, SC-001..SC-011, 2 clarifications)
├── plan-prompt.md                # planning input (this command's $ARGUMENTS); reference, not Spec Kit artifact
├── plan.md                       # this file
├── research.md                   # Phase 0 — 6 topics resolved as Decision/Rationale/Alternatives
├── data-model.md                 # Phase 1 — Protocol shape, Provider class, façade, types relocation, config schema, fixtures
├── contracts/                    # Phase 1 — 3 new contract documents (supersedes 001's llm-client.md)
│   ├── llm-provider.md           # Protocol contract + AnthropicProvider implementation contract + factory contract
│   ├── llm-client-facade.md      # Façade's permanent presence + delegation contract
│   └── config-schema.md          # New [llm] / [llm.<provider>] schema + legacy migration semantics
├── quickstart.md                 # Phase 1 — Feature 003-implementer-targeted recipe for adding a new provider
├── checklists/
│   └── requirements.md           # already complete (from /speckit.specify)
└── tasks.md                      # Phase 2 — produced later by /speckit.tasks (NOT created by /speckit.plan)
```

### Source Code (repository root)

The full pre-refactor `src/code_analyzer/` tree from 001's plan.md is preserved verbatim. The diff for Feature 002 is localized to `src/code_analyzer/llm/` and `tests/`:

```text
src/code_analyzer/llm/
├── __init__.py              # re-exports for backward compat (LLMClient, LLMCallMetadata, all 7 exception classes)
├── client.py                # LLMClient façade (slimmed: holds an LLMProvider, delegates the two methods)
├── factory.py               # NEW — build_llm_provider(config) with lazy imports
├── provider.py              # NEW — LLMProvider Protocol (@runtime_checkable)
├── types.py                 # NEW — LLMCallMetadata + 7 exception classes (relocated from client.py)
└── providers/
    ├── __init__.py          # NEW — empty marker package
    └── anthropic.py         # NEW — AnthropicProvider (only file importing 'anthropic')

tests/
├── _fixtures/
│   ├── __init__.py          # NEW
│   └── echo_provider.py     # NEW — EchoProvider test implementation (US2 acceptance)
├── conftest.py              # EXTENDED — adds the dispatch-monkey-patch pytest fixture
└── unit/
    ├── test_imports.py      # EXTENDED — adds the anthropic boundary rule
    └── <new test modules>   # NEW — test categories per "Test Strategy" below; exact filenames are /speckit.tasks's level

# Documentation files at repo root:
config.toml.example          # UPDATED — canonical post-refactor form (FR-017)
README.md                    # UPDATED — LLM-config sections show canonical form (FR-017)
pyproject.toml               # UPDATED — anthropic moves to [project.optional-dependencies] anthropic (FR-009)

# Spec Kit artifacts under specs/001-mvp-pipeline/contracts/:
specs/001-mvp-pipeline/contracts/llm-client.md   # ANNOTATED — gains a "Superseded for Feature 002 onward by …" header at top
```

**Test categories** (filenames decided by `/speckit.tasks`; categories from plan-prompt.md):

1. Protocol conformance — `LLMProvider` importable; `AnthropicProvider` and `EchoProvider` both satisfy `isinstance(p, LLMProvider)`.
2. Factory dispatch — happy-path; unknown-provider error (FR-012); missing-extra error (FR-010); closed-dispatch verification (FR-016); lazy-import semantics (R4).
3. Config migration table — five rows × two source channels (TOML, env var): legacy-only, canonical-only, both-set (sub-table wins + structured-log warning), neither-set (default), non-Anthropic-with-legacy-only (clear error).
4. EchoProvider end-to-end — US2's five acceptance scenarios including teardown-restoration; full enricher → façade → factory → injected EchoProvider → canned response → unchanged caller path.
5. Exception-contract preservation — every `LLMClient`-raised exception preserves class identity, message format, attached metadata semantics (FR-013); existing `test_llm_client.py` runs unchanged against the post-refactor code.
6. AST-gate extension — `import anthropic` appears in exactly one source file under `src/code_analyzer/` (FR-008, FR-014, SC-002).
7. `httpx.Client` seam preservation — façade → provider forwarding works end-to-end so existing `respx`-based tests continue to mock at the same boundary (FR-003, R1, R5).

**Structure Decision**: Single project (Option 1 in the plan template), inherited from 001. The diff above is purely additive at the `src/code_analyzer/llm/` package level plus localized edits to `pyproject.toml`, `config.toml.example`, `README.md`, and `tests/conftest.py` / `tests/unit/test_imports.py`. No package-level reorganization elsewhere in the codebase.

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

**No entries required.** The Constitution Check above records every Hard Gate and Strong Principle as PASS, with explicit "UNAFFECTED" lineage where the refactor doesn't touch the principle's surface area. The design is a clean refactor that introduces no new principle violations and requires no justified deviations.

The following two design choices, recorded for traceability, are **not** complexity exceptions — they are deliberate non-deviations that reviewers might otherwise question:

| Design choice | Rationale |
|---|---|
| `LLMClient` façade is retained (rather than removed in this feature) | Removing the façade would force every existing caller (~12 call sites across enricher, auditor, synthesizer, CLI commands) to switch to `LLMProvider` directly. The spec's Out-of-Scope list (line 551–553) explicitly defers this cleanup to a separate follow-up issue. Doing it here would inflate the diff and increase risk; the façade is permanent within this feature. |
| `LLMCallMetadata` and exception hierarchy relocate to `llm/types.py` rather than co-locating in `llm/provider.py` | Keeps the abstract contract (`provider.py`) cleanly separated from the data types it returns. The `Assumptions` section of `spec.md` (lines 572–578) flags this as stylistic, resolved at planning time without affecting the public contract. The choice is symmetric to how 001 placed `GraphStore` Protocol (`graph/store.py`) separately from the graph-node Pydantic models (`graph/models.py`). |
