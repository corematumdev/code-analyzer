# Tasks: LLM Provider Abstraction

**Input**: Design documents from `/specs/002-llm-provider-abstraction/`
**Prerequisites**: [plan.md](./plan.md) (required), [spec.md](./spec.md) (required for user stories), [research.md](./research.md), [data-model.md](./data-model.md), [contracts/](./contracts/), [quickstart.md](./quickstart.md)

**Tests**: Tests are integral to this feature. Every behavior-preservation requirement (US1) and every architectural-property requirement (US2, US3) is verified by a test. The test categories are enumerated in [plan.md § Test categories](./plan.md#test-categories) (1-7) and in [contracts/llm-provider.md § Test obligations](./contracts/llm-provider.md#test-obligations).

**Organization**: Tasks are grouped by user story to enable independent verification.

- **US1** — Existing behavior preserved (Priority P1, MVP).
- **US2** — Adding a new provider is a single-module change (Priority P2).
- **US3** — Selective dependency installation (Priority P3).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks).
- **[Story]**: Maps task to spec.md user story (`[US1]`, `[US2]`, `[US3]`). Setup / Foundational / Polish phases carry no story label.
- File paths are absolute from repo root.

## Path Conventions

Single Python project with `src/`-layout (inherited from 001-mvp-pipeline):

- Sources: `src/code_analyzer/`
- Tests: `tests/unit/`, `tests/integration/`, `tests/_fixtures/` (new for 002)
- Repo-root docs: `config.toml.example`, `README.md`, `pyproject.toml`

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Branch confirmation, baseline capture for byte-identity verification (SC-003), and inventory of legacy-config read sites (R3 audit) so the foundational refactor proceeds with concrete targets.

- [X] T001 Confirm working tree is on branch `002-llm-provider-abstraction` and the branch is clean. Run `git status` and `git branch --show-current`. If dirty, stash or commit before proceeding.
- [X] T002 Capture pre-refactor pipeline baseline for SC-003 byte-identity verification. From a clean checkout of the pre-refactor commit (last commit on `main` before this branch), run the full pipeline (`scan` → `enrich` → `synthesize`) against `multimodule-fixture/` with the existing `config.toml` (any provider env vars set as today). Save output to `tests/integration/_baselines/pre_refactor_2026-05-08/` (gitignored): copy `output/docs/`, `output/specs/`, `output/summaries/` into that directory. Record git SHA and timestamp in `tests/integration/_baselines/pre_refactor_2026-05-08/MANIFEST.txt`.
- [X] T003 Capture pre-refactor test-suite baseline. Run `pytest --collect-only -q` and record the count in `tests/integration/_baselines/pre_refactor_2026-05-08/test_count.txt` (current expected: **980 collected tests** per spec.md US1 acceptance scenario 1). Also capture `pytest -q` exit code as a sanity check.
- [X] T004 Inventory R3 legacy-config read sites: run `rg -n 'config\.llm\.(model|max_tokens|api_key_env)' src/` and record every match in a worksheet at `specs/002-llm-provider-abstraction/_r3_audit.md` (gitignored or committed; either works). Mirror the format described in `contracts/config-schema.md § Read-site audit (Risk R3)`. Each row identifies file:line, the read expression, and the post-refactor canonical replacement (`config.llm.anthropic.<field>`). Used as the concrete checklist for T030.

**Checkpoint**: branch clean, baselines captured, every legacy read site identified.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The core refactor — six of the ten plan phases (Type relocation → Protocol → Provider extraction → Factory → Façade refactor → Config schema). After Phase 2, every existing caller of `LLMClient` continues to work, every existing test in `tests/unit/test_llm_client.py` runs unchanged, and the new `LLMProvider` boundary is in place. This phase is **blocking** for US1, US2, US3.

**⚠️ CRITICAL**: No user-story verification work begins until this phase is complete and the full pre-existing test suite passes (the 980-test baseline).

### Plan phase A — Type relocation (FR-004)

- [X] T005 Create `src/code_analyzer/llm/types.py` containing `LLMCallMetadata` (Pydantic frozen model with the 8 fields from `client.py` lines 55–71) and the seven exception classes (`LLMError`, `LLMConnectionError`, `LLMRateLimitError`, `LLMAuthError`, `LLMModelDeprecatedError`, `LLMSchemaValidationError`, `LLMUnexpectedError`) byte-for-byte from `client.py` lines 79–153. See [data-model.md §4](./data-model.md#4-llmcallmetadata-and-exception-hierarchy--srccode_analyzerllmtypespy).
- [X] T006 Edit `src/code_analyzer/llm/client.py` to import `LLMCallMetadata` and the seven exceptions from `code_analyzer.llm.types` and re-export them at module scope (so `from code_analyzer.llm.client import LLMCallMetadata` still resolves). Delete the original definitions from `client.py`. Verify `python -c "from code_analyzer.llm.client import LLMCallMetadata, LLMError, LLMConnectionError, LLMRateLimitError, LLMAuthError, LLMModelDeprecatedError, LLMSchemaValidationError, LLMUnexpectedError"` succeeds.
- [X] T007 Edit `src/code_analyzer/llm/__init__.py` to add explicit re-exports per [data-model.md §7](./data-model.md#7-llmclient-faade-re-exports--srccode_analyzerllminitpy): `LLMClient`, `LLMCallMetadata`, and all seven exceptions. Set `__all__` to the same list.
- [X] T008 Run `pytest tests/unit/test_llm_client.py -q` and confirm all 24 pre-existing tests pass without modification (no test source-file edits allowed; this verifies the relocation preserved import paths). Then run `pytest -q` and confirm zero new failures vs. the T003 baseline.

**Checkpoint A**: types relocated; all imports resolve through both old and new paths; no behavior change.

### Plan phase B — `LLMProvider` Protocol (FR-001)

- [X] T009 Create `src/code_analyzer/llm/provider.py` defining `LLMProvider` as a `@runtime_checkable` `typing.Protocol` with `complete_with_tool` and `complete_text` methods. Signatures match today's `LLMClient` exactly (see [data-model.md §1](./data-model.md#1-llmprovider-protocol--srccode_analyzerllmproviderpy)). Module-scoped `T = TypeVar("T", bound=BaseModel)`. The Protocol imports `LLMCallMetadata` from `code_analyzer.llm.types` only; no SDK imports.
- [X] T010 Add a small unit test `tests/unit/test_provider.py` asserting `from code_analyzer.llm.provider import LLMProvider` succeeds and that `LLMProvider.__protocol_attrs__` (or runtime-checkable equivalent) reports both `complete_with_tool` and `complete_text`. (Full conformance tests for `AnthropicProvider` and `EchoProvider` come later in T026 and T046.)

**Checkpoint B**: Protocol defined and importable; no production caller uses it yet.

### Plan phase C — `AnthropicProvider` extraction (FR-002, FR-003)

- [X] T011 Create `src/code_analyzer/llm/providers/__init__.py` (empty marker) and `src/code_analyzer/llm/providers/anthropic.py` with the `AnthropicProvider` class skeleton: imports (`anthropic`, `structlog`, `pydantic`, exception classes from `code_analyzer.llm.types`), constructor signature `(settings: AnthropicSettings, cost_pricing: CostPricing, httpx_client: httpx.Client | None = None)`, and method stubs that raise `NotImplementedError`. See [data-model.md §2](./data-model.md#2-anthropicprovider--srccode_analyzerllmprovidersanthropicpy). Note: `AnthropicSettings` does not exist yet — use a forward-reference under `TYPE_CHECKING` for now (it is created in T029).
- [X] T012 Move the entire body of `LLMClient._call_api`, `_extract_tool_block`, `_extract_text` from `client.py` into `AnthropicProvider` as private methods. Update self-references (`self._config.model` → `self._settings.model`, `self._config.max_tokens` → `self._settings.max_tokens`). All `anthropic.*` exception mapping moves verbatim. See `client.py` lines 401–494 for the source.
- [X] T013 Move `LLMClient.complete_with_tool` and `LLMClient.complete_text` body into `AnthropicProvider` as public methods. Move helper free functions `_compute_cost`, `_extract_retry_after`, `_build_metadata`, and the `_RETRY_PROMPT_TEMPLATE` constant from `client.py` into `anthropic.py` (or, if cleaner, into a private `_helpers` module imported only by `anthropic.py`).
- [X] T014 Move `LLMClient.__init__` body into `AnthropicProvider.__init__` — including the SDK-construction logic (`anthropic.Anthropic(api_key=…, http_client=httpx_client, max_retries=0)` when `httpx_client` is non-None; otherwise SDK defaults). Update parameter name `config` → `settings`. Preserve the `test-placeholder-key` fallback for the injected-client path (`client.py` lines 235–246).
- [X] T015 At this point `client.py` no longer has any `anthropic.*` references. As part of T012–T014, each `LLMClient` method (`__init__`, `complete_with_tool`, `complete_text`) was rewritten to construct an `AnthropicProvider` directly (i.e., `self._provider = AnthropicProvider(settings=…, cost_pricing=…, httpx_client=…)`) and forward the call. So `LLMClient` is functionally a façade as of T014, but it constructs the provider via a direct import (`from code_analyzer.llm.providers.anthropic import AnthropicProvider`) rather than via the factory; T020 will switch that direct construction to factory-based construction. Verify the SDK boundary: `rg -n '\\banthropic\\b' src/code_analyzer/llm/client.py` should return zero hits (excluding comments/docstrings). Run `pytest tests/unit/test_llm_client.py -q` — all 24 tests still pass because the call paths through `AnthropicProvider` are byte-equivalent to the pre-refactor `LLMClient` paths.

**Checkpoint C**: AnthropicProvider exists and contains all the Anthropic-specific logic; LLMClient still owns the call paths but does not import the SDK directly. (Temporary inconsistency: the AST gate is not yet extended, so this state would still pass it.)

### Plan phase D — Factory (FR-005, FR-010, FR-012)

- [X] T016 Create `src/code_analyzer/llm/factory.py` with `_VALID_PROVIDERS = frozenset({"anthropic"})` and the `build_llm_provider(config: AppConfig) -> LLMProvider` function. Lazy import of `AnthropicProvider` inside the `if name == "anthropic":` branch. Both error paths (unknown name → `ValueError`; missing SDK → `RuntimeError` with prescribed install-command message). See [data-model.md §6](./data-model.md#6-build_llm_provider-factory--srccode_analyzerllmfactorypy) and [research.md §R0.3](./research.md#r03--lazy-sdk-imports-inside-the-factory).
- [X] T017 Add unit test `tests/unit/test_factory.py::test_unknown_provider_raises_valueerror` — pass a config with `provider="nonsense"`; assert `ValueError` whose message contains `"nonsense"` and lists `anthropic`.
- [X] T018 Add `tests/unit/test_factory.py::test_missing_extra_raises_runtimeerror` — use `monkeypatch` to make `code_analyzer.llm.providers.anthropic` raise `ImportError` on import (via `sys.modules` or `monkeypatch.setattr`); call factory with `provider="anthropic"`; assert `RuntimeError` whose message contains `"anthropic"`, `"[anthropic]"`, and both `pip install '.[anthropic]'` and `uv add '.[anthropic]'` substrings.
- [X] T019 Add `tests/unit/test_factory.py::test_factory_module_does_not_import_anthropic_at_top` — assert that `import code_analyzer.llm.factory` does NOT cause `anthropic` to appear in `sys.modules` (snapshot before/after via `importlib.reload` and a fresh `sys.modules` check). Verifies R0.3 lazy-import semantics. Note: this test only works if no other test has already imported the AnthropicProvider; use `subprocess.run([sys.executable, "-c", "..."])` for isolation.

**Checkpoint D**: factory works for the happy path and both error paths; lazy imports verified.

### Plan phase E — Façade refactor (FR-006, FR-013)

- [X] T020 Slim `src/code_analyzer/llm/client.py::LLMClient` to a thin façade per [contracts/llm-client-facade.md](./contracts/llm-client-facade.md). Constructor: `(config: LLMConfig, cost_pricing: CostPricing, httpx_client: httpx.Client | None = None)` — public signature unchanged. Internally: construct an `AppConfig`-like view (or call `build_llm_provider` with the right argument shape — finalize at task time) and store the resulting `LLMProvider` in `self._provider`. `complete_with_tool` and `complete_text` are one-line forward calls. Remove all private helpers (they live in `AnthropicProvider` now).
- [X] T021 Wire `httpx_client` forwarding: when the resolved provider is Anthropic and `httpx_client` is not None, the façade must pass it through to `AnthropicProvider.__init__(httpx_client=…)`. Per the [contracts/llm-client-facade.md § Delegation contract](./contracts/llm-client-facade.md#delegation-contract), the cleanest implementation is to have the factory accept an optional `httpx_client` parameter that it forwards to providers that support it. Update `build_llm_provider` accordingly: add `httpx_client: httpx.Client | None = None` parameter; forward to `AnthropicProvider`; ignore for non-Anthropic providers (none yet).
- [X] T022 Run `pytest tests/unit/test_llm_client.py -q` and confirm all 24 pre-existing tests pass unchanged. This verifies FR-013 (exception class identity preserved) and FR-006 (public interface unchanged). Then run `pytest -q` — confirm zero new failures vs. T003 baseline.
- [X] T023 Add `tests/unit/test_facade.py` with the Plan phase E test category: `test_facade_constructor_signature_unchanged` (introspect via `inspect.signature(LLMClient.__init__)`); `test_facade_holds_llmprovider` (assert `isinstance(client._provider, LLMProvider)` after construction); `test_facade_forwards_complete_with_tool` (mock the provider, call façade, assert provider's method was invoked with the same args); same for `complete_text`.

**Checkpoint E**: LLMClient is a façade; all 980 pre-existing tests pass; AnthropicProvider holds all SDK-specific logic.

### Plan phase F — Config schema (FR-007, FR-015)

- [X] T024 Add `AnthropicSettings(BaseModel)` to `src/code_analyzer/config.py` with fields `model: str = "claude-sonnet-4-5"`, `max_tokens: int = 4096`, `api_key_env: str = "ANTHROPIC_API_KEY"`. See [data-model.md §5](./data-model.md#5-llmconfig-post-refactor--srccode_analyzerconfigpy). Place it near the existing `LLMConfig` class.
- [X] T025 Modify `LLMConfig` in `src/code_analyzer/config.py`: add `provider: str = "anthropic"` field; add `anthropic: AnthropicSettings = Field(default_factory=AnthropicSettings)`. **Keep `temperature: float = 0.0` at top level** (Constitution Principle V — provider-neutral; explicitly NOT moved into `[llm.anthropic]`). **Remove** the now-relocated fields `model`, `max_tokens`, `api_key_env` from `LLMConfig` (they're handled by the validator + `AnthropicSettings`).
- [X] T026 Implement `LLMConfig._migrate_legacy_fields` as a `@model_validator(mode="before")` per [research.md §R0.1](./research.md#r01--pydantic-v2-legacy-field-migration-pattern-fr-015). Cover all six rows L1–L6 of the migration table in [contracts/config-schema.md § Migration behavior table](./contracts/config-schema.md#migration-behavior-table). Emit the structlog event `config.llm.legacy_field_conflict` with `fields=[...]`, `resolution="sub_table_value_wins"` on row L4. Raise `ValueError` with prescribed message on row L6.
- [X] T027 Declare the new event constant `EVENT_CONFIG_LLM_LEGACY_FIELD_CONFLICT = "config.llm.legacy_field_conflict"` in `src/code_analyzer/logging_events.py` (location is the existing event-constants module). Use this constant in T026's logger.warning call rather than the raw string.
- [X] T028 Update `code_analyzer.llm.providers.anthropic.AnthropicProvider`'s `TYPE_CHECKING` block to import `AnthropicSettings` from `code_analyzer.config`. Constructor parameter `settings: AnthropicSettings` is now a real type. Remove any forward-reference scaffolding from T011.
- [X] T029 Update `build_llm_provider` in `factory.py` to read from the new schema: `settings=config.llm.anthropic`, `cost_pricing=config.cost.pricing_for(config.llm.anthropic.model)`. The previous shape (`settings=config.llm`) used during T016 is replaced.
- [X] T030 Execute the R3 read-site audit from T004: for every site in `_r3_audit.md` that today reads `config.llm.{model,max_tokens,api_key_env}`, change it to `config.llm.anthropic.{model,max_tokens,api_key_env}`. Concrete known sites (verify by re-running the `rg` from T004 — the list may have shifted): cost-tracker / dry-run code in `src/code_analyzer/reporting/cost_tracker.py`; CLI commands that surface the model identity in startup banners or dry-run output (likely under `src/code_analyzer/cli/`). Each site is its own micro-task; commit after each for small reviewable diffs.
- [X] T031 Run `pytest -q` and confirm zero new failures vs. T003 baseline. The 980 tests pass against the new schema because the legacy-field migration accepts the pre-refactor config shape they implicitly depend on.

**Checkpoint F (Foundational complete)**: full refactor in place; all 980 pre-existing tests pass; LLMClient is a façade; AnthropicProvider owns the SDK; factory dispatches with lazy imports; config schema migrated with legacy-field migration. Ready to verify each user story.

---

## Phase 3: User Story 1 — Existing behavior preserved (Priority: P1) 🎯 MVP

**Goal**: Prove that the post-refactor codebase is byte-identical in observable behavior to the pre-refactor codebase under the default `provider = "anthropic"` configuration. This is the load-bearing acceptance gate — without US1, the refactor has caused a regression and the architectural payoff is irrelevant.

**Independent Test**: A tester checks out the post-refactor branch, copies the existing project's `config.toml` unchanged, sets `ANTHROPIC_API_KEY`, runs `scan` → `enrich` → `synthesize` against `multimodule-fixture/`, and compares the output bytes against the T002 baseline. Modulo timestamps and run IDs, outputs are byte-identical.

### Tests for User Story 1

> **NOTE**: These tests verify behavior preservation (US1's seven acceptance scenarios). Several are smoke-tests that confirm no regression rather than new behavior — they are still required as positive verification.

- [X] T032 [P] [US1] Add `tests/unit/test_provider.py::test_anthropic_provider_satisfies_protocol`: construct `AnthropicProvider(settings=AnthropicSettings(), cost_pricing=CostPricing(), httpx_client=None)` with valid env-var-name (no actual API key needed since no call is made), assert `isinstance(provider, LLMProvider)`. Verifies Hard Gate II runtime conformance.
- [X] T033 [P] [US1] Add `tests/unit/test_facade.py::test_existing_imports_resolve` (US1 acceptance scenario 5, SC-007): for each of `LLMClient`, `LLMCallMetadata`, `LLMError`, `LLMConnectionError`, `LLMRateLimitError`, `LLMAuthError`, `LLMModelDeprecatedError`, `LLMSchemaValidationError`, `LLMUnexpectedError`, assert that all three import paths resolve to the same class object: `from code_analyzer.llm import X`, `from code_analyzer.llm.client import X`, `from code_analyzer.llm.types import X` (where applicable — `LLMClient` itself is not in `types`).
- [X] T034 [P] [US1] Add `tests/unit/test_facade.py::test_httpx_client_seam_preserved` (US1 acceptance scenario 6, FR-003, SC-008): construct `LLMClient(config, cost_pricing, httpx_client=mock)`; use `respx.mock(base_url="https://api.anthropic.com")` to register a canned tool-use response; call `complete_with_tool(...)`; assert the mock intercepted the call (i.e., `respx_mock.routes["…"].called` is True) and the parsed response flowed back through the façade unchanged.
- [X] T035 [P] [US1] Add `tests/unit/test_config_llm.py::test_legacy_only_toml` (FR-015 row L3, SC-010): build an in-memory TOML dict with top-level `[llm].model = "claude-foo"`, `[llm].max_tokens = 8192`, `[llm].api_key_env = "MY_KEY"`, no `[llm.anthropic]` table; pass to `config_from_dict({"llm": …})`; assert resulting `config.llm.anthropic.model == "claude-foo"`, etc., AND no `config.llm.legacy_field_conflict` event was logged (capture via `structlog.testing.capture_logs()`).
- [X] T036 [P] [US1] Add `tests/unit/test_config_llm.py::test_legacy_only_envvar` (FR-015 row L3 via env var): same setup using `monkeypatch.setenv("CODE_ANALYZER_LLM__MODEL", "claude-foo")`, etc.; load via `load_config(None)` with no TOML file; assert same outcome as T035.
- [X] T037 [P] [US1] Add `tests/unit/test_config_llm.py::test_canonical_only_toml` (FR-015 row L2): pass `{"llm": {"provider": "anthropic", "anthropic": {"model": "X", "max_tokens": 8192, "api_key_env": "K"}}}`; assert sub-table values applied; no warning.
- [X] T038 [P] [US1] Add `tests/unit/test_config_llm.py::test_canonical_only_envvar` (FR-015 row L2 via env var): use `CODE_ANALYZER_LLM__ANTHROPIC__MODEL` etc.; assert same outcome.
- [X] T039 [P] [US1] Add `tests/unit/test_config_llm.py::test_both_set_conflict_toml` (FR-015 row L4, SC-010): set both `[llm].model = "X"` AND `[llm.anthropic].model = "Y"`; assert `config.llm.anthropic.model == "Y"` AND a `config.llm.legacy_field_conflict` event was logged with `fields=["model"]`, `resolution="sub_table_value_wins"`.
- [X] T040 [P] [US1] Add `tests/unit/test_config_llm.py::test_both_set_conflict_envvar` (FR-015 row L4 via env var): same property via env vars.
- [X] T041 [P] [US1] Add `tests/unit/test_config_llm.py::test_both_set_no_conflict_toml` (FR-015 row L5): legacy `[llm].model = "X"` AND canonical `[llm.anthropic].max_tokens = 8192` (different keys); assert both applied; no warning.
- [X] T042 [P] [US1] Add `tests/unit/test_config_llm.py::test_neither_set_toml` and `test_neither_set_envvar` (FR-015 row L1): empty `[llm]` (or absent); assert defaults from `AnthropicSettings` apply (`model == "claude-sonnet-4-5"`, etc.); no warning.
- [X] T043 [P] [US1] Add `tests/unit/test_config_llm.py::test_non_anthropic_legacy_only_raises_toml` and `test_non_anthropic_legacy_only_raises_envvar` (FR-015 row L6): set `provider = "gateway"` AND legacy `[llm].model = "X"`, no `[llm.gateway]` table; assert `pydantic.ValidationError` whose root cause names "gateway", lists the legacy fields, and tells the user to configure `[llm.gateway]`.
- [X] T044 [P] [US1] Add `tests/integration/test_pipeline_byte_identity.py::test_pipeline_output_bytes_match_baseline` (SC-003, US1 acceptance scenario 2): load `config.toml` from the multimodule fixture; run full pipeline (`scan` then `enrich` then `synthesize`); recursively diff `output/docs/`, `output/specs/`, `output/summaries/` against `tests/integration/_baselines/pre_refactor_2026-05-08/`. Allow timestamps and run IDs to differ (use `re.sub` with prescribed patterns from 001's existing baseline-comparison helpers if any; otherwise normalize via simple regex `\\d{4}-\\d{2}-\\d{2}T...`). Assert byte-identity post-normalization. **Skip mechanism**: decorate the test with `@pytest.mark.skipif(not os.environ.get("CODE_ANALYZER_LIVE_LLM"), reason="requires CODE_ANALYZER_LIVE_LLM=1 (real Anthropic API call)")`. Document the env var in `tests/conftest.py`'s module docstring AND in `specs/002-llm-provider-abstraction/quickstart.md` under a "Running the live-LLM tests" subsection. The same skipif convention applies to T046, T068, T069.
- [X] T045 [P] [US1] Add `tests/integration/test_idempotent_rerun_002.py::test_rerun_makes_zero_llm_calls` (SC-004, US1 acceptance scenario 4): assuming an already-completed enrichment exists in `output/specs/`, re-run `enrich` with `respx`-mocked Anthropic API; assert zero requests reached the mock (i.e., `respx_mock.calls.call_count == 0`). This is the post-refactor mirror of 001's `test_idempotent_rerun`.
- [X] T046 [P] [US1] Add `tests/integration/test_pipeline_byte_identity.py::test_legacy_config_runs_unchanged` (US1 acceptance scenario 3, SC-010): same as T044 but using a `config.toml` whose `[llm]` section has only legacy top-level fields (no `provider`, no `[llm.anthropic]`). Assert byte-identical output to T044's run. Apply the same `@pytest.mark.skipif(not os.environ.get("CODE_ANALYZER_LIVE_LLM"), reason="...")` decorator established in T044.
- [X] T047 [P] [US1] Add `tests/integration/test_log_event_shape_parity.py::test_post_refactor_log_event_fields_match` (US1 acceptance scenario 7): load `output/logs/run-*.log.jsonl` from the T044 run; for each event type (`enrichment.method.llm_call.completed`, `audit.method.llm_call.completed`, `synthesis.class.completed`, etc.), assert the per-event field set is a superset of (or equal to) the pre-refactor baseline event. Pre-refactor baseline structure captured during T002.
- [X] T048 [US1] Run `pytest -q` and confirm: (a) all 980 pre-existing tests pass; (b) the 16 new US1 tests added in T032–T047 pass; (c) total count is now 980 + 16 = 996 passing.

**Checkpoint US1**: Existing behavior is provably preserved. The MVP is functional — the rest of the feature is additive and could in principle ship later if necessary.

---

## Phase 4: User Story 2 — Adding a new provider is a single-module change (Priority: P2)

**Goal**: Prove the abstraction generalizes by exercising the full Protocol → factory → caller path against a non-Anthropic implementation. This eliminates the risk that the "extension is single-module" property is unverified until Feature 003 — it is verified now, under controlled conditions, with `EchoProvider` as the test stand-in.

**Independent Test**: A reviewer adds `EchoProvider` plus the `with_echo_provider` pytest fixture, runs `pytest tests/unit/test_echo_provider.py -q`, and confirms (a) the canned response flows back through `LLMClient` → factory → `EchoProvider`, (b) no production source file was modified, (c) after teardown the dispatch is back to production shape.

### Tests for User Story 2

- [X] T049 [P] [US2] Create `tests/_fixtures/__init__.py` (empty marker) and `tests/_fixtures/echo_provider.py` with `EchoProvider` per [data-model.md §8.1](./data-model.md#81-echoprovider--tests_fixturesecho_providerpy). Constructor takes optional `canned_response: BaseModel | None = None`. `complete_with_tool` returns `(self._canned, LLMCallMetadata(...))` with deterministic stub metadata (model="echo-1", tokens=0, latency_ms=0, cost_usd=0.0, request_id="echo-test", prompt_version=passed-through, cache_hit=False). `complete_text` returns `("echo: " + user, metadata)` or similar deterministic string. No SDK imports anywhere in the file.
- [X] T050 [P] [US2] Add `tests/unit/test_provider.py::test_echo_provider_satisfies_protocol`: `assert isinstance(EchoProvider(), LLMProvider)`. **This is the test that proves the abstraction generalizes beyond Anthropic** (per [contracts/llm-provider.md § Test obligations](./contracts/llm-provider.md#test-obligations)).
- [X] T051 [US2] Add the `with_echo_provider` pytest fixture to `tests/conftest.py` per [data-model.md §8.2](./data-model.md#82-dispatch-monkey-patch-pytest-fixture--testsconftestpy). Fixture: extends `_VALID_PROVIDERS` with `"echo"`; patches `build_llm_provider` with a wrapper that handles `name == "echo"` by constructing `EchoProvider(canned_response=…)` (the canned response is parameterized via fixture argument or a sub-fixture); on teardown, monkeypatch auto-restores. Defensive post-yield assertion: `_VALID_PROVIDERS == frozenset({"anthropic"})`.
- [X] T052 [P] [US2] Add `tests/unit/test_echo_provider.py::test_provider_registered_during_fixture` (US2 acceptance scenario 2): use the `with_echo_provider` fixture; build a config with `provider = "echo"`; call `build_llm_provider(config)`; assert it returns an `EchoProvider` instance.
- [X] T053 [P] [US2] Add `tests/unit/test_echo_provider.py::test_facade_routes_through_echoprovider` (US2 acceptance scenario 2 + 3): with the fixture active and a canned `MethodSpec` (or dummy Pydantic model) injected into `EchoProvider`, construct `LLMClient(config_with_echo_provider, cost_pricing)`; call `client.complete_with_tool(system="...", user="...", tool_name="submit_method_spec", tool_input_schema={}, response_model=DummyModel, prompt_version="test-v1")`; assert the returned tuple's first element equals the canned response and second is `LLMCallMetadata` with `model="echo-1"`.
- [X] T054 [US2] **Manual PR-review item** (US2 acceptance scenario 1, SC-005): the property "no production source file is modified by the EchoProvider work" is verified by social contract, not an automated test. The verification is a PR-checklist item performed by a reviewer: inspect the EchoProvider commits (T049, T050, T051, plus their associated test commits T052–T056) and confirm the `git diff --name-only` for those commits lists ONLY paths under `tests/_fixtures/`, `tests/unit/test_echo_provider.py`, `tests/unit/test_provider.py` (T050 only), and `tests/conftest.py` (the fixture addition only). No path under `src/code_analyzer/llm/providers/anthropic.py`, `src/code_analyzer/llm/client.py`, `src/code_analyzer/llm/factory.py`, `src/code_analyzer/llm/provider.py`, `src/code_analyzer/llm/types.py`, or any pipeline module (`enrichment/`, `synthesis/`, etc.) may appear. Add this checklist item to the feature's PR description before requesting review. Rationale: an automated `git diff` test is fragile (depends on what "main" is; fails when commits are squashed or rebased) and the property is mostly social — "don't sneak production code into the EchoProvider commits." A clean PR-checklist item is more reliable than a flaky test. (No new test file is created for T054; the `[P]` marker is dropped.)
- [X] T055 [P] [US2] Add `tests/unit/test_echo_provider.py::test_dispatch_restored_after_fixture_teardown` (US2 acceptance scenario 4, FR-016): write a function that uses the fixture in one phase and inspects the dispatch in another (use `pytest.mark.usefixtures` for the first half, then a follow-up test runs without the fixture). Assert: in the post-fixture phase, `_VALID_PROVIDERS == frozenset({"anthropic"})` AND `build_llm_provider` with `provider="echo"` raises `ValueError`. (This is what FR-016 asserts: dispatch is closed in production code paths.)
- [X] T056 [P] [US2] Add `tests/unit/test_echo_provider.py::test_unknown_provider_error_message` (US2 acceptance scenario 5): without the fixture, build a config with `provider="nonsense"`; assert `ValueError` whose message contains `"nonsense"` and lists `"anthropic"` (the only production provider). Distinct from T017 in that it asserts the message format is helpful enough for a user to act on.
- [X] T057 [US2] Run `pytest tests/unit/test_echo_provider.py tests/unit/test_provider.py -q` and confirm all US2 tests pass. Then run full `pytest -q` and confirm zero regressions.

**Checkpoint US2**: The "single-module change" extension property is verified under controlled conditions. Future provider additions (Feature 003, etc.) start from a proven foundation.

---

## Phase 5: User Story 3 — Selective dependency installation (Priority: P3)

**Goal**: Make `anthropic` optional via `pyproject.toml` extras; ensure the analyzer runs cleanly without it (when no Anthropic provider is selected); fail fast with a clear, actionable error when it IS selected but missing. Extend the AST gate to enforce the single-import boundary.

**Independent Test**: A tester creates a fresh virtualenv, runs `pip install '.'` (no extras), starts the analyzer with `provider = "anthropic"`, observes the prescribed startup error naming `[anthropic]`. Then `pip install '.[anthropic]'` and the analyzer runs.

### Tests and implementation for User Story 3

- [X] T058 [US3] Edit `pyproject.toml`: remove `anthropic` from `[project.dependencies]`; add `[project.optional-dependencies]` table with `anthropic = ["anthropic>=0.45.0"]` (use the same version pin as before, or a current one — verify by checking the existing `pyproject.toml`). Document in a comment that future providers add their own extras (e.g., `gateway = [...]`).
- [X] T059 [US3] Run `uv sync --extra anthropic` (or `pip install -e '.[anthropic]'`) and confirm the analyzer continues to run end-to-end. Also run `uv sync` (no extras) in a separate temporary venv and confirm `python -c "import code_analyzer"` succeeds (no `ImportError` at module-load time).
- [X] T060 [US3] Refactor `tests/unit/test_imports.py` per [research.md §R0.5](./research.md#r05--static-ast-gate-extension-fr-008): introduce a generalized `_RULES` data structure pairing forbidden-imports sets with exclusion-paths sets. Migrate the existing `GraphStore` rule into the structure. Add a single test function `test_no_forbidden_imports` that iterates over `_RULES`. Confirm the refactor preserves the existing graph-boundary check — `pytest tests/unit/test_imports.py` still passes.
- [X] T061 [US3] Add the `anthropic` rule to `_RULES` in `tests/unit/test_imports.py`: `(frozenset({"anthropic"}), frozenset({_SRC_ROOT / "llm" / "providers" / "anthropic.py"}), "Strong Principle VIII: Anthropic SDK boundary")`. Make the AST scan match `anthropic` AND `anthropic.X` (prefix match) on `ImportFrom.module` and `Import.alias.name`. Run the test — it should pass after T015 confirmed `client.py` no longer imports `anthropic`.
- [X] T062 [US3] Add `tests/unit/test_factory.py::test_missing_extra_error_message_format` (FR-010, SC-006): in a subprocess (so we can simulate the SDK absence cleanly), invoke `python -c "from code_analyzer.config import config_from_dict; from code_analyzer.llm.factory import build_llm_provider; build_llm_provider(config_from_dict({'llm': {'provider': 'anthropic'}}))"` with `sys.path` manipulated to hide the `anthropic` package. Assert the subprocess exits with a non-zero code AND stderr contains all three prescribed substrings: the missing package name (`anthropic`), the extra (`[anthropic]`), and BOTH install-command forms (`pip install` and `uv add`). Pragmatic alternative if subprocess SDK-hiding is fragile: monkeypatch `sys.modules["code_analyzer.llm.providers.anthropic"]` to raise `ImportError` (similar to T018 but asserting exact message format).
- [X] T063 [US3] Add `tests/unit/test_imports.py::test_no_anthropic_at_top_of_factory` — beyond the generic `_RULES` check, add a targeted assertion that `src/code_analyzer/llm/factory.py`'s top-level imports do NOT contain any `code_analyzer.llm.providers.*` symbol (verified via AST). This nails down R0.3 lazy-import correctness independent of T019's runtime check.
- [X] T064 [US3] Run `pytest tests/unit/test_imports.py tests/unit/test_factory.py -q` — confirm SC-002 (single-import boundary) and FR-010 (missing-extra error) both pass.

**Checkpoint US3**: Selective installation works; AST gate enforces the boundary at CI time.

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: User-facing documentation updates (FR-017, SC-011), final integration verification, and the post-design Constitution Check rerun. Nothing in this phase blocks any user story; everything is required for acceptance.

- [X] T065 [P] Rewrite `config.toml.example` at repo root to the canonical post-refactor form per [contracts/config-schema.md § Canonical example](./contracts/config-schema.md#canonical-example--configtomlexample-post-refactor). Include a short comment near the `[llm]` section noting that pre-refactor top-level form is still accepted via FR-015 legacy migration. Do NOT show the legacy form as a parallel commented-out alternative (FR-017).
- [X] T066 [P] Update `README.md` at repo root: every LLM-config example shows the canonical post-refactor form. If README does not currently reference LLM config, add a short section linking to `config.toml.example` and the Feature 002 `quickstart.md`. (FR-017, SC-011)
- [X] T067 [P] Verify Feature 002's `specs/002-llm-provider-abstraction/quickstart.md` already uses canonical form (it does — generated during /speckit.plan). No edit needed; record verification in the PR description.
- [X] T068 Run the complete pre-refactor → post-refactor verification end-to-end: clean checkout, `uv sync --extra anthropic`, set `ANTHROPIC_API_KEY` AND `CODE_ANALYZER_LIVE_LLM=1`, run `code-analyzer scan multimodule-fixture/`, `code-analyzer enrich`, `code-analyzer synthesize`. Compare `output/` against `tests/integration/_baselines/pre_refactor_2026-05-08/` recursively (excluding timestamped fields per T044). Confirm SC-003 byte identity passes against a real LLM run. (Manual smoke run, not a pytest test — but uses the same `CODE_ANALYZER_LIVE_LLM` env var convention as T044/T046 for consistency in operator workflow.)
- [X] T069 Re-run idempotency: invoke `code-analyzer enrich` a second time without changing anything (`CODE_ANALYZER_LIVE_LLM=1` no longer required for this run because re-runs make zero LLM calls). Confirm the cost report reports zero LLM calls and the run completes in seconds. SC-004.
- [X] T070 Run the full test suite one final time: `pytest -q` AND `ruff check .` AND `mypy src/`. Confirm: (a) the new total test count equals the T003 baseline (980) plus the count of newly added test functions across Phases 3–5 — record the actual delta from `pytest --collect-only -q` rather than asserting a pre-computed total (the count of test functions per task varies depending on parameterization choices made at T035–T043 implementation time); (b) zero ruff violations; (c) zero new mypy errors vs. T003 baseline.
- [X] T071 [P] Re-evaluate Constitution Check post-implementation per [plan.md § Constitution Check (post-design)](./plan.md#constitution-check-post-design). Walk through each Hard Gate (I, II, III, IV) and Strong Principle (V, VI, VII, VIII, IX, X) against the actual delivered code. Record the result in the PR description (or in `plan.md` as an addendum). Expected: PASS, no new violations.
- [X] T072 Run `quickstart.md` validation: walk through Steps 1–6 of `specs/002-llm-provider-abstraction/quickstart.md` (the recipe for adding a new provider) using `EchoProvider` as the dry-run example. Confirm every step works as documented and produces the prescribed verification output. Update quickstart.md inline if any step's instructions are imprecise.
- [X] T073 Final review checklist: every FR-001..FR-017 in `spec.md` is satisfied by at least one implementation task plus at least one verification task; every SC-001..SC-011 maps to a passing test or operational check. Record the FR/SC → task mapping in the PR description.

**Checkpoint Polish**: All deliverables shipped; documentation is canonical; test suite green; constitution conformance re-verified.

---

## Phase 7: Post-Completion Operational Improvements

**Purpose**: Operational improvements identified during the first real end-to-end run after Feature 002 was declared complete. These tasks were not part of the original spec but are recorded here for traceability because they touch the same LLM provider boundary introduced by Feature 002.

- [X] T074 [P] Add verbose console progress logging to all three pipeline commands (`scan`, `enrich`, `synthesize`) so the user sees immediate output the moment each command starts, and per-step progress throughout. Changes: `scan_cmd.py` (startup banner), `scanner.py` (per-step `print` for reactor discovery, compile, jQAssistant per-module, graph write), `enrich_cmd.py` (startup banner), `enricher.py` (change Rich progress bar `transient=True` → `transient=False` so the bar stays visible after completion), `synthesize_cmd.py` (startup banner), `synthesizer.py` (per-phase and per-class/module `print` for all three synthesis phases).

- [X] T075 [P] Add HTTP 500 transient-error retry handling for Anthropic API calls. During a live run, Anthropic's API returned HTTP 500 `InternalServerError` at method 27/31, causing the entire enrichment run to abort. Root cause: `_call_api` in `AnthropicProvider` mapped all `anthropic.APIStatusError` exceptions (including 500) to `LLMUnexpectedError`, which the enricher's retry loop does not catch. Fix: add an `anthropic.InternalServerError` handler **before** the general `APIStatusError` catch that raises `LLMConnectionError` instead — which the enricher's existing exponential-backoff retry loop (×3, 1 s / 2 s / 4 s) already handles. Add `EVENT_ERROR_LLM_SERVER_ERROR` to `logging_events.py` so the warning is emitted with structured context.

**Checkpoint Phase 7**: Progress logging visible on all commands from first line of output; HTTP 500 from Anthropic retried automatically up to 3 times before aborting.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup, T001–T004)**: No dependencies — start immediately.
- **Phase 2 (Foundational, T005–T031)**: Depends on Setup. **BLOCKS all user stories.** Within Phase 2, the six plan-phases (A–F) are strictly sequential because each builds on the previous: A (types) → B (Protocol) → C (Provider) → D (Factory) → E (Façade) → F (Config schema).
- **Phase 3 (US1, T032–T048)**: Depends on Phase 2 complete. Tests are largely independent of each other and can run in parallel — but T044 (byte-identity integration) and T046 (legacy-config integration) require an LLM and run in sequence.
- **Phase 4 (US2, T049–T057)**: Depends on Phase 2 complete. Independent of Phase 3 (can run in parallel with it once Phase 2 is done).
- **Phase 5 (US3, T058–T064)**: Depends on Phase 2 complete (specifically the AnthropicProvider-extraction in C and the AST-gate refactor target). T060 (refactor existing test_imports.py) blocks T061 (add new rule). Otherwise, Phase 5 is independent of Phases 3 and 4.
- **Phase 6 (Polish, T065–T073)**: Depends on US1 + US2 + US3 all complete. T065 / T066 / T067 (documentation) can run in parallel. T068–T073 are largely sequential because they verify the integrated whole.
- **Phase 7 (Post-Completion, T074–T075)**: No hard dependency on any specific prior phase — these are independent operational improvements. Both tasks are `[P]` (different files, no mutual dependencies).

### Within Phase 2 (the blocking refactor)

Strict ordering because each plan-phase depends on the previous:

```
T005–T008 (A: types)  →  T009–T010 (B: Protocol)  →  T011–T015 (C: Provider)
                              ↓
T016–T019 (D: Factory)  →  T020–T023 (E: Façade)  →  T024–T031 (F: Config)
```

Within plan-phase F, T024 → T025 → T026 → T027 are sequential (each depends on the previous schema piece); T028 and T029 must follow T024–T026; T030 (R3 audit) can begin in parallel with T028–T029 once T025 lands; T031 is the verification gate.

### Within each user-story phase

US1, US2, US3 task sets are mostly parallelizable internally — most are `[P]` tagged because they're new test files in distinct paths. The integration tests T044, T045, T046 are sequential because they all touch `output/` and an LLM.

### Parallel Opportunities

- All `[P]`-tagged tasks in US1 (T032–T047) can run in parallel given Phase 2 is complete and developer capacity exists.
- All `[P]`-tagged tasks in US2 (T049, T050, T052, T053, T055, T056) can run in parallel. (T054 is a manual PR-checklist item — see F2 remediation; not parallelizable.)
- Documentation tasks T065 / T066 / T067 in Phase 6 can run in parallel.
- US2 and US3 phases can run in parallel with each other once Phase 2 is done.

---

## Parallel Example: User Story 1

```bash
# Once Phase 2 is complete, launch all US1 unit tests in parallel
# (each task creates a different test file/function — no conflicts):
Task: T032 — AnthropicProvider Protocol conformance test
Task: T033 — Existing-imports-resolve test
Task: T034 — httpx.Client seam preservation test
Task: T035 — Legacy-only TOML config-migration test
Task: T036 — Legacy-only env-var config-migration test
Task: T037 — Canonical-only TOML test
Task: T038 — Canonical-only env-var test
Task: T039 — Both-set conflict TOML test
Task: T040 — Both-set conflict env-var test
Task: T041 — Both-set no-conflict TOML test
Task: T042 — Neither-set test (TOML + env var)
Task: T043 — Non-anthropic legacy-only error test
Task: T047 — Log event shape parity test

# Run integration tests sequentially (T044 → T045 → T046) due to shared output/.
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. **Phase 1 — Setup (T001–T004)**: branch + baselines.
2. **Phase 2 — Foundational (T005–T031)**: the entire refactor. This is the substantial work. End state: 980 pre-existing tests pass.
3. **Phase 3 — US1 (T032–T048)**: behavioral preservation verified.
4. **STOP and VALIDATE**: run T044 / T046 byte-identity checks against a real LLM run. If green, the MVP is shippable.

The MVP value: every existing user keeps working with no behavior change AND the abstraction discipline (Protocol + factory + lazy SDK imports + façade) is in place. Future providers can plug in cleanly.

### Incremental Delivery After MVP

5. **Phase 4 — US2 (T049–T057)**: prove extension property under controlled conditions. Cheap (~8 tasks, all unit tests).
6. **Phase 5 — US3 (T058–T064)**: optional dependencies. Cheap (~7 tasks).
7. **Phase 6 — Polish (T065–T073)**: documentation + final integration verification.
8. **Phase 7 — Post-Completion Improvements (T074–T075)**: operational improvements identified during first real end-to-end run (progress logging + HTTP 500 retry).

Each phase ends with the full test suite green per Constitution Principle IX. Commits happen at task granularity (one or a few tasks per commit) so the diff stays reviewable.

### Parallel Team Strategy (if multiple developers available)

After Phase 2 lands:

- Developer A: US1 (most critical; the byte-identity integration tests).
- Developer B: US2 (can start in parallel; small scope).
- Developer C: US3 (can start in parallel; small scope but touches `pyproject.toml` so coordinate with anyone running `uv sync`).
- All three converge on Phase 6 once their stories pass.

---

## Notes

- `[P]` = different files, no incomplete-task dependencies.
- `[Story]` label maps to spec.md user stories for traceability.
- Each user story is independently completable and testable.
- Verify the test passes (negative: that it FAILS before the implementation lands when applicable, e.g., T010 should fail before T009; T053 should fail before T051).
- Commit after each task or logical group (e.g., commit T005–T008 together as "Phase 2A: relocate LLM types").
- Stop at any checkpoint to validate the user story's value independently.
- Avoid: combining tasks from different user stories in a single commit; modifying production source files for US2's "registration" step (the entire point is that no production change is needed beyond the factory's existing dispatch logic, which already exists from Phase 2D).

### FR / SC → Task coverage matrix

| Requirement | Tasks |
|---|---|
| FR-001 (Protocol) | T009, T010, T032, T050 |
| FR-002 (AnthropicProvider; sole `anthropic` importer) | T011–T015, T060–T061 |
| FR-003 (`httpx_client` injection seam) | T011, T014, T021, T034 |
| FR-004 (types relocation + re-exports) | T005–T008, T033 |
| FR-005 (factory with lazy imports) | T016, T019, T063 |
| FR-006 (LLMClient façade) | T020–T023 |
| FR-007 (`provider` field) | T024, T025 |
| FR-008 (extended AST gate) | T060, T061, T064 |
| FR-009 (`[anthropic]` extras) | T058, T059 |
| FR-010 (missing-extra error) | T016, T018, T062 |
| FR-011 (single-module-change extension) | T049–T057 (entire US2 phase) |
| FR-012 (unknown-provider error) | T016, T017, T056 |
| FR-013 (exception class identity) | T020, T022 |
| FR-014 (single-file SDK boundary) | T015, T060, T061, T063 |
| FR-015 (legacy field migration) | T026, T027, T035–T043, T046 |
| FR-016 (closed dispatch + test fixture) | T016, T051, T055 |
| FR-017 (canonical example + README) | T065, T066 |
| SC-001 (980-test suite pass) | T008, T015, T022, T031, T048, T070 |
| SC-002 (single anthropic import) | T061 |
| SC-003 (byte-identical pipeline) | T044, T068 |
| SC-004 (zero LLM calls on re-run) | T045, T069 |
| SC-005 (≤3 locations to add provider) | T054 |
| SC-006 (missing-extra error message) | T062 |
| SC-007 (existing imports resolve) | T033 |
| SC-008 (httpx_client seam) | T034 |
| SC-009 (no isinstance vs concrete provider) | T070 (mypy + ruff scan; manual code review) |
| SC-010 (legacy config compatibility) | T035, T036, T039, T040, T046 |
| SC-011 (canonical docs) | T065, T066, T067 |

Every FR maps to ≥1 implementation task plus ≥1 verification task. Every SC maps to ≥1 verifying task. Constitution Principle IX (verification per task) is satisfied.

### Test category → Task coverage matrix

The plan defines seven test categories under [plan.md § Test categories](./plan.md). The matrix below maps each category to the tasks that implement it, providing a complementary view to the FR/SC matrix above.

| Test category (per plan.md) | Tasks |
|---|---|
| 1. Protocol conformance | T009, T010, T032, T050 |
| 2. Factory dispatch | T016, T017, T018, T019, T056, T063 |
| 3. Config migration table (5 rows × 2 channels = 12 cases) | T035, T036, T037, T038, T039, T040, T041, T042, T043 |
| 4. EchoProvider end-to-end | T049, T051, T052, T053, T054 (manual), T055, T056, T057 |
| 5. Exception-contract preservation | T020, T022 (existing 24 `test_llm_client.py` tests run unchanged) |
| 6. AST-gate extension | T060, T061, T063, T064 |
| 7. `httpx.Client` seam preservation | T021, T034 |

Each category contributes at least one verifiable test (or, in T054's case, an explicit manual PR-checklist item). Combined with the FR/SC matrix, every Phase 1 design promise has both an implementation task and at least one verification task.
