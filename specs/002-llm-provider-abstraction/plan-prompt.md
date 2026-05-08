<!--
This file is the prompt to paste after `/speckit.plan` for Feature 002.
It is NOT a Spec Kit artifact and will be superseded by the generated
`plan.md`. Safe to delete (or keep for reference) once `/speckit.plan`
completes successfully.

Usage: type `/speckit.plan` followed by the entire content below
(starting at the `# Implementation Plan Input:` heading).
-->

# Implementation Plan Input: LLM Provider Abstraction (Feature 002)

## Context

The fully-resolved spec lives at `specs/002-llm-provider-abstraction/spec.md`
(673 lines, FR-001..FR-017, SC-001..SC-011, two clarifications resolved on
2026-05-08). The constitution is at v1.1.0 (amended 2026-05-08 specifically
in preparation for this feature). Both the spec and constitution take
precedence over this prompt; this prompt only provides the technical
context, anchoring, and risk surfacing the planner needs that isn't already
in those documents.

## Anchoring — what NOT to drift into

The plan MUST NOT:

- Implement, stub, or scaffold anything for Feature 003 (OAuth2 enterprise
  gateway), OpenAI direct, Gemini direct, or any other future provider
  beyond Anthropic. The factory MAY include a one-line comment naming where
  Feature 003 will plug in, but no gateway-specific code, config, or stub.
- Remove the `LLMClient` façade. The façade is permanent within this
  feature; its removal is a separate follow-up issue.
- Add streaming-response support, change `MethodSpec` shape, change the
  cost tracker, change audit reporting, or change structured logging
  beyond the single new event for the legacy-field warning (FR-015).
- Change `temperature` handling. `temperature` stays at `[llm]` top level,
  pinned to `0.0` per Constitution Principle V; it does NOT move into
  `[llm.anthropic]`.
- Change `MethodSpec.spec_hash`, summary hashing, or any prompt version
  string. Hard Gate IV (content addressing) MUST be preserved byte-for-byte.
- Generate `tasks.md`. That is `/speckit.tasks`'s job; `/speckit.plan`
  stops after Phase 2 planning artifacts (`plan.md`, `research.md`,
  `data-model.md`, `contracts/`, `quickstart.md`).

## Constitutional anchoring

The Constitution Check section of `plan.md` MUST address every Hard Gate
and Strong Principle, with particular depth on:

- **Principle II (Backend Abstraction Discipline, Hard Gate)** — this
  feature creates the `LLMProvider` Protocol that satisfies this
  principle for the LLM boundary, mirroring `GraphStore`. Verification
  artifact: extended `tests/unit/test_imports.py` AST gate (FR-008,
  FR-014, SC-002).
- **Principle VIII (Single Integration Points, Strong Principle)** —
  this feature is the principle's load-bearing implementation for LLM.
  After the refactor, `import anthropic` appears in exactly one source
  file (`AnthropicProvider`).
- **Principle IV (Content Addressing, Hard Gate)** — UNAFFECTED. The
  plan must include an explicit "no impact" entry: spec hashes, summary
  hashes, and prompt version strings are unchanged. Verification:
  SC-004 (zero LLM calls on re-run) plus SC-003 (byte-identical pipeline
  output) plus a re-run on an existing scan output proving cache hits.
- **Principle V (Reproducibility, Strong)** — UNAFFECTED. `temperature`
  remains pinned to `0.0` at `[llm]` top level.
- **Principle IX (Incremental Verifiable Progress, Strong)** —
  the test suite MUST be green at the start and end of every phase
  (see `Phasing guidance` below). Bundling phases into mega-tasks
  violates this principle and MUST be rejected by `/speckit.tasks`
  later. The plan's role here is to set the phase boundaries, not
  the per-task decomposition.
- **Principle X (Error Transparency, Strong)** — the new error paths
  (unknown provider name FR-012, missing extra FR-010, both-form
  conflict warning FR-015) MUST be loud, named, and actionable, not
  silently absorbed.

## Technical Context — inherit from 001, deltas for 002

The `Technical Context` section of `plan.md` (Language/Version,
Storage, Testing, Target Platform, Project Type, Performance Goals,
Constraints, Scale/Scope) MUST be carried over verbatim from
`specs/001-mvp-pipeline/plan.md`. Do not regenerate from scratch. The
following deltas apply for Feature 002:

- **Primary Dependencies.** `anthropic` SDK moves from required to
  optional `[anthropic]` extras (FR-009). All other dependencies
  (`typer`, `rich`, `structlog`, `pydantic` v2 + `pydantic-settings`,
  `neo4j`, `networkx`, `pytest`, `respx`, `httpx`) are unchanged. No
  new runtime dependencies are added; the feature uses
  `typing.Protocol` (PEP 544), already supported by Python 3.11+.
- **Project structure (Source Code section of the plan).** Adds
  `src/code_analyzer/llm/factory.py`,
  `src/code_analyzer/llm/provider.py`,
  `src/code_analyzer/llm/types.py`, and a new
  `src/code_analyzer/llm/providers/` package containing
  `anthropic.py`. `src/code_analyzer/llm/client.py` is retained as
  the thin façade. Test layout adds `tests/_fixtures/echo_provider.py`
  and the new unit-test categories described in the Test Strategy
  section.
- **Performance Goals.** Unchanged. The refactor is
  behavior-preserving; no new perf budgets.
- **Constraints.** Adds: provider-specific SDKs are imported only
  within their corresponding provider module; the factory uses lazy
  imports; the AST gate in `tests/unit/test_imports.py` enforces this
  boundary at CI time.

## Required Phase 0 (research.md) topics

The plan's research.md MUST resolve these technical questions:

1. **Pydantic v2 legacy-field migration pattern.** What's the idiomatic
   way to express FR-015's legacy-field migration (when `[llm.anthropic]`
   is absent and legacy `[llm].{model, max_tokens, api_key_env}` are
   present, accept the legacy values)? Likely a `model_validator(mode=
   "before")` on `LLMConfig`. The research should show the validator
   shape, the conflict-detection branch (sub-table key + legacy key set
   on the same field → sub-table wins, structured-log warning), and the
   error branch (non-Anthropic provider with only legacy fields → fail
   fast).

2. **Env-var legacy-migration.** `pydantic-settings` exposes nested
   config via `CODE_ANALYZER_LLM__MODEL` (current) and
   `CODE_ANALYZER_LLM__ANTHROPIC__MODEL` (post-refactor). Does the
   `model_validator(mode="before")` from topic 1 also fire on
   env-var-sourced values? If not, a parallel env-var migration is
   needed. Resolve this and document the mechanism. (Hint: it does fire
   because env vars feed into the same parsed dict; verify.)

3. **Lazy SDK imports inside the factory.** The factory's dispatch must
   not import `anthropic` at module load — only inside the function body
   when the corresponding provider is selected. Document the pattern
   (mirroring `graph/factory.py` lines 52–63) and verify it's compatible
   with the `[anthropic]` extras (i.e., `pip install '.'` without the
   extra succeeds and the analyzer fails fast at first
   `build_llm_provider` call rather than at import time).

4. **`typing.Protocol` vs `abc.ABC` for `LLMProvider`.** The spec's
   Assumptions section pins `typing.Protocol` (structural conformance)
   over ABC. Research should confirm:
   - Why structural is preferable for Feature 003 (the gateway
     provider's class hierarchy may differ from Anthropic's; structural
     decoupling avoids forced inheritance).
   - Whether the Protocol carries the `@runtime_checkable` decorator.
     The plan should answer YES because the Test-Strategy "Protocol
     conformance" tests assert `isinstance(provider, LLMProvider)` for
     both `AnthropicProvider` and `EchoProvider`, which requires
     `@runtime_checkable`. mypy / pyright treat `runtime_checkable`
     Protocols normally for static analysis; it only affects runtime
     `isinstance` behavior. The plan should note the well-known
     limitation (`@runtime_checkable` only checks method *names*, not
     their signatures), and pair the runtime check with at least one
     end-to-end call test (the EchoProvider flow) so signature drift
     cannot pass undetected.
   - The static-AST-gate (FR-008) is a separate, structural
     enforcement (no `import anthropic` outside the provider module);
     it is unrelated to Protocol conformance and uses `ast`, not
     `isinstance`.

5. **Static AST gate extension.** The current `tests/unit/test_imports.py`
   enforces the GraphStore boundary (lines 35–42). Research the
   minimal-change extension that adds `anthropic` to the forbidden list
   for files outside `src/code_analyzer/llm/providers/anthropic.py`.
   Document the file-exclusion mechanism so future provider modules
   (Feature 003 onward) can reuse the same pattern without major edits.

6. **`pyproject.toml` extras pattern with `uv`.** The project uses `uv`
   as its package manager. Document the canonical `uv` invocation for
   installing extras (e.g., `uv add 'code-analyzer[anthropic]'` or `uv
   pip install '.[anthropic]'`), plus the `pip` equivalent for users
   not on `uv`. The startup error message (FR-010) must show both
   commands.

## Required Phase 1 (design) artifacts

### data-model.md

The data model is small but precise. It MUST document:

- **`LLMProvider` Protocol** — exact method signatures including
  generic-T treatment (`complete_with_tool[T: BaseModel]`), parameter
  names, parameter types, return-type tuples. Carries the
  `@runtime_checkable` decorator (per research topic 4); record the
  signature-drift caveat alongside it.
- **`AnthropicProvider`** — class shape; constructor parameters; what's
  stored as instance state; the `httpx_client` parameter (FR-003).
- **`LLMClient` (façade)** — class shape post-refactor; constructor
  signature unchanged from pre-refactor; how it forwards to the
  underlying provider.
- **`LLMCallMetadata`** — relocated location (`llm/types.py`); shape
  unchanged from pre-refactor; backward-compat re-export path from
  `code_analyzer.llm`.
- **LLM exception hierarchy** — relocated location (`llm/types.py`);
  shape unchanged; backward-compat re-exports.
- **`LLMConfig` (post-refactor)** — `provider: str = "anthropic"`,
  `temperature: float = 0.0`, `anthropic: AnthropicSettings = Field(...)`.
- **`AnthropicSettings`** — `model`, `max_tokens`, `api_key_env`.
- **`build_llm_provider` factory** — signature, dispatch dict shape
  (string keys, lazy-import function values), error contract.
- **Test fixture types** — `EchoProvider` (sketch only; the actual
  implementation lives in tests), the dispatch-monkey-patch fixture
  shape.
- **Configuration migration semantics** — pre-refactor TOML, canonical
  TOML, and the migration validator's behavior table (legacy-only,
  canonical-only, both-set, neither-set).

### contracts/

- **`contracts/llm-provider.md`** — supersedes
  `001-mvp-pipeline/contracts/llm-client.md` for the post-refactor
  world. Documents the Protocol contract, the AnthropicProvider
  implementation contract, the factory contract (including error
  contract), the legacy-field migration contract, and the test
  obligations (unit tests covering every edge case enumerated in the
  spec). Cross-reference rather than duplicate 001's `llm-client.md`;
  the new contract is the authoritative source going forward.
  **Supersession mechanism**: 001's `llm-client.md` is left in place
  (it documents the pre-refactor contract that 001's tests still
  assert against), but its top of file gains a one-line header:
  *"Superseded for Feature 002 onward by
  `specs/002-llm-provider-abstraction/contracts/llm-provider.md` and
  `contracts/llm-client-facade.md`. The pre-refactor contract
  recorded here remains the authoritative description of behavior at
  the 001-mvp-pipeline acceptance gate."* The old file is not
  deleted; deleting it would lose 001's audit trail.
- **`contracts/llm-client-facade.md`** — short companion document
  recording the façade's permanent presence, its delegation contract,
  and the explicit deferral of its removal.
- **`contracts/config-schema.md`** — documents the new `[llm]` /
  `[llm.<provider>]` schema, the env-var conventions, the legacy-field
  migration behavior, and the worked examples from the spec's
  Assumptions section.

### quickstart.md

The audience is the Feature 003 implementer (and any future engineer
adding a new provider). It MUST:

- Show the canonical post-refactor `config.toml` (sub-table form).
- Mention the legacy form is still accepted (one paragraph, with a
  pointer to FR-015).
- Walk through the 3-step recipe for adding a new provider: (a) create
  `src/code_analyzer/llm/providers/<name>.py` implementing
  `LLMProvider`; (b) add a dispatch entry to `build_llm_provider`;
  (c) add an optional-dependency group to `pyproject.toml`.
- Show the test-fixture pattern from FR-016 (monkey-patch the dispatch
  dict in a pytest fixture; restore on teardown).
- NOT include any Feature 003 specifics (no OAuth2 details, no gateway
  endpoint config). Keep it provider-agnostic.

## Phasing guidance (Principle IX)

Per Constitution Principle IX (Incremental Verifiable Progress), the
work MUST be structured so that the full test suite is green at the
start and end of every phase. The plan should articulate this
discipline in narrative form (a short paragraph plus a phase list, NOT
a per-task table — task-level granularity is `/speckit.tasks`'s
responsibility). Suggested phase boundaries that map cleanly to the FR
groupings in the spec, in order:

1. **Type relocation** — extract `LLMCallMetadata` and the LLM
   exception hierarchy from `llm/client.py` to `llm/types.py` with
   re-exports for backward compatibility. (FR-004)
2. **Protocol** — define `LLMProvider` in `llm/provider.py`. (FR-001)
3. **Provider extraction** — create
   `llm/providers/anthropic.py::AnthropicProvider` from existing
   `LLMClient` logic. (FR-002, FR-003)
4. **Factory** — `llm/factory.py::build_llm_provider` with lazy
   imports and Principle X error contracts. (FR-005, FR-010, FR-012)
5. **Façade refactor** — slim `LLMClient` into a delegating façade
   that preserves exception-contract identity per FR-013. (FR-006,
   FR-013)
6. **Config schema** — add `provider` field, `[llm.<provider>]`
   sub-tables, and the legacy-field migration validator. (FR-007,
   FR-015)
7. **Extras** — move `anthropic` to `[project.optional-dependencies]`.
   (FR-009)
8. **AST gate** — extend `tests/unit/test_imports.py`. (FR-008,
   FR-014)
9. **Test fixture** — `EchoProvider` + dispatch monkey-patch fixture.
   (FR-016)
10. **Documentation** — `config.toml.example`, `README.md`,
    `quickstart.md`. (FR-017; FR-011 is the conceptual recipe this
    documentation should describe.)

Phase boundaries are not commit boundaries — multiple commits per
phase are expected. The 30–90-minute sub-task decomposition belongs
in `tasks.md`, produced by `/speckit.tasks` after this command
finishes.

## Risks the plan MUST surface and address

- **R1 — `httpx.Client` injection seam fragility.** The current
  `LLMClient.__init__(httpx_client=...)` is forwarded directly to
  `anthropic.Anthropic(http_client=...)`. After the refactor, the
  façade must forward through the underlying `AnthropicProvider`. A
  dedicated unit test (`test_anthropic_provider_respects_injected_
  client`) MUST verify the seam works end-to-end.
- **R2 — Env-var legacy migration.** `CODE_ANALYZER_LLM__MODEL=…`
  currently maps to `LLMConfig.model`. Post-refactor, the canonical
  env var is `CODE_ANALYZER_LLM__ANTHROPIC__MODEL`. Backward
  compatibility is REQUIRED (FR-015 plus SC-010). Research topic 2
  must resolve whether the `model_validator(mode="before")` covers
  env-var-sourced values; if not, a parallel mechanism is needed.
- **R3 — `CostConfig.pricing[model]` lookup path.** `CostConfig.pricing`
  is keyed by model name. Pre-refactor, the model name is read from
  `config.llm.model`. Post-refactor it's read from
  `config.llm.anthropic.model`. Audit every read site of
  `config.llm.model` in the codebase and update to the new path.
  (Code search: `grep -rn 'llm.model' src/`.)
- **R4 — Factory lazy-import semantics.** The factory's dispatch dict
  must not import concrete provider modules at module load. The
  dispatch values are functions that perform the import inside their
  body. Confirmation: `python -c "from code_analyzer.llm.factory
  import build_llm_provider"` runs without `import anthropic` firing.
- **R5 — `respx`-mocked test compatibility.** The existing
  `mocked_llm_enrichment`, `mocked_llm_audit`, `mocked_llm_synthesis`
  fixtures use `respx.mock(base_url="https://api.anthropic.com")`.
  After the refactor, the AnthropicProvider still calls
  `client.messages.create(...)` against the same URL, so the fixtures
  continue to work. The plan must verify this property explicitly
  (no fixture changes; existing fixture-based tests pass unchanged).
- **R6 — Hard Gate IV preservation.** Spec hashes, summary hashes, and
  prompt version strings are unchanged. Verification: SC-003
  (byte-identical pipeline output) plus SC-004 (zero LLM calls on
  unchanged source) plus a smoke test that re-running enrich on a
  pre-refactor scan output produces 100% cache hits.
- **R7 — `LLMConfig` field-name vs sub-table naming clarity.** The
  Pydantic model has both a `provider` string field and an `anthropic`
  sub-model field, plus the legacy top-level fields accepted by
  FR-015's migration. No actual name collision exists (`provider`,
  `temperature`, `anthropic` are all distinct identifiers), but the
  shape is non-trivial. `data-model.md` MUST include a worked-example
  table showing every supported env-var path and what it maps to:
  - `CODE_ANALYZER_LLM__PROVIDER` → `LLMConfig.provider`
  - `CODE_ANALYZER_LLM__TEMPERATURE` → `LLMConfig.temperature`
  - `CODE_ANALYZER_LLM__ANTHROPIC__MODEL` → `AnthropicSettings.model`
    (canonical post-refactor path)
  - `CODE_ANALYZER_LLM__ANTHROPIC__MAX_TOKENS` →
    `AnthropicSettings.max_tokens`
  - `CODE_ANALYZER_LLM__ANTHROPIC__API_KEY_ENV` →
    `AnthropicSettings.api_key_env`
  - `CODE_ANALYZER_LLM__MODEL` → `AnthropicSettings.model` via
    FR-015 legacy migration (and so on for the other two legacy
    fields).
  Each row's "canonical" / "legacy" status is labeled. Future
  contributors can read the table once and see the whole story.

## Test strategy

The plan should articulate test categories, not specific filenames
(filenames are `/speckit.tasks`'s level of detail). At minimum one new
unit-test category MUST exist for each of:

- **Protocol conformance** — `LLMProvider` importable;
  `AnthropicProvider` and `EchoProvider` BOTH satisfy
  `isinstance(p, LLMProvider)` (the runtime-checkable Protocol check
  per research topic 4). The Protocol's structural decoupling is
  what US2's "single-module change" property ultimately rests on, so
  verifying it via a second concrete type (EchoProvider) at this
  feature's acceptance gate — rather than waiting for Feature 003 —
  is required. (FR-001, FR-002)
- **Factory dispatch** — happy-path provider construction;
  unknown-provider error (FR-012); missing-extra error (FR-010);
  closed-dispatch verification (FR-016); lazy-import semantics (R4).
- **Config migration table** — five rows: legacy-only,
  canonical-only, both-set (sub-table wins + structured-log warning),
  neither-set (default), non-Anthropic with legacy-only (clear
  error). Each row tested via both TOML and env-var sources.
  (FR-015, R2)
- **EchoProvider end-to-end** — US2's five acceptance scenarios
  including teardown-restoration. End-to-end here means: an
  enrichment-style flow runs through `LLMClient` → factory → injected
  EchoProvider → canned response → unchanged caller path. (FR-016)
- **Exception-contract preservation** — every exception currently
  raised by `LLMClient` (per `001-mvp-pipeline/contracts/llm-client.md`)
  is raised under the post-refactor façade with identical class
  identity, message format, and attached metadata. (FR-013)
- **AST-gate extension** — `import anthropic` appears in exactly
  one source file under `src/code_analyzer/`. (FR-008, FR-014,
  SC-002)
- **`httpx.Client` seam preservation** — façade → provider
  forwarding works end-to-end so existing `respx`-based tests
  continue to mock at the same boundary. (FR-003, R1, R5)

**Existing tests are not modified for behavioral reasons.** The only
existing test file that gets an additive change is
`tests/unit/test_imports.py` (one new test function for the
`anthropic` boundary). The existing integration test
`tests/integration/test_multimodule_fixture.py` runs unchanged and
serves as the byte-equality acceptance test for SC-003 (R6).

## Project structure (post-refactor)

The `src/` paths below are prescriptive — they are the locations the
plan and tasks must use. The test file names under `tests/unit/` are
illustrative groupings of the test categories from the Test Strategy
section above; `/speckit.tasks` decides exact filenames.

```text
src/code_analyzer/llm/
├── __init__.py              # re-exports for backward compat
├── client.py                # LLMClient façade (slimmed down)
├── factory.py               # build_llm_provider(config)
├── provider.py              # LLMProvider Protocol
├── types.py                 # LLMCallMetadata + 7 exception classes
└── providers/
    ├── __init__.py          # empty marker
    └── anthropic.py         # AnthropicProvider (only file importing 'anthropic')

tests/
├── _fixtures/
│   ├── __init__.py
│   └── echo_provider.py     # EchoProvider test implementation
├── conftest.py              # adds the dispatch-monkey-patch fixture
└── unit/
    ├── test_imports.py      # EXTENDED (adds the anthropic boundary)
    └── <new test modules covering the six categories from Test Strategy>
```

