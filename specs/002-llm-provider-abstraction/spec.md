# Feature Specification: LLM Provider Abstraction

**Feature Branch**: `002-llm-provider-abstraction`
**Created**: 2026-05-08
**Status**: Draft
**Input**: User description: Refactor the existing `LLMClient` in
`src/code_analyzer/llm/client.py` into a pluggable provider architecture, so
the analyzer can be configured to use any LLM API (Anthropic direct, OpenAI
direct, an OAuth2-protected enterprise gateway, etc.) by changing a single
configuration value — with zero changes to enricher, auditor, synthesizer, or
any other caller of `LLMClient`. This is a pure refactor: the behavior of the
analyzer under the default configuration is unchanged. The architectural
payoff is that future LLM providers (the next of which is the OAuth2
enterprise gateway, deferred to Feature 003) can be added by creating a single
new module implementing a Protocol, with no modifications to existing provider
code or any caller.

## Mission

The MVP shipped with a single concrete `LLMClient` that imports the Anthropic
SDK directly. That works on the developer's personal laptop where Anthropic
direct access is available, but it doesn't work in the deployment target —
an enterprise environment where LLM access is mediated by an OAuth2-protected
gateway that exposes Anthropic, OpenAI, Gemini, and other models through a
single API. It also doesn't work for prospective users who hold an OpenAI key
but no Anthropic key.

This feature is a pure refactor. The analyzer's behavior on the default
configuration (Anthropic direct, the current operating mode) is unchanged.
What changes is how `LLMClient` is structured underneath: the Anthropic-
specific code is extracted into a concrete `AnthropicProvider` class behind a
provider-neutral `LLMProvider` Protocol, and a `build_llm_provider(config)`
factory selects the implementation based on a single configuration value.
Pipeline code (enricher, auditor, synthesizer, every CLI command) sees no
change in API or behavior; it continues to call the same `LLMClient` methods
with the same signatures and gets back the same response shapes.

The architectural payoff is what unlocks the deployment story. Once the
provider boundary exists, adding a new provider is a localized change: one
new module under `llm/providers/` implementing the Protocol, one new entry in
the factory's dispatch table, one new optional-dependency group in
`pyproject.toml`. No existing provider, no caller, no test, and no
cross-cutting concern is touched. Feature 003 (the enterprise gateway
provider) is the immediate next consumer of this abstraction; future
providers (OpenAI direct, etc.) follow the same pattern.

This feature is also explicitly the LLM-side analogue of the graph-backend
abstraction the codebase already implements. The `GraphStore` Protocol with
`Neo4jGraphStore` and `JsonGraphStore` concrete implementations selected via
`build_graph_store(config, backend)` is the precedent. Mirroring that pattern
for LLM providers gives the codebase a single, consistent integration-point
discipline across both pluggable boundaries.

## Constitutional anchoring

This feature is grounded in two principles of the project constitution
(version 1.1.0 as of 2026-05-08):

- **Principle II — Backend Abstraction Discipline (Hard Gate).** Pipeline
  code accesses the LLM only through the `LLMProvider` Protocol. No
  `isinstance` checks on the concrete provider type. No direct access to
  provider-specific attributes outside the provider's own module. The same
  discipline that holds for `GraphStore` now holds for `LLMProvider`.

- **Principle VIII — Single Integration Points (Strong Principle).** After
  this refactor, exactly one source file imports `anthropic`: the
  `AnthropicProvider` module. The static import test in
  `tests/unit/test_imports.py` is extended to enforce this gate. Future
  provider modules (Feature 003 and beyond) extend the same gate by adding
  the corresponding vendor SDK to the forbidden-imports list outside its
  designated provider module.

The Constitution Check section of the implementation plan (`/speckit.plan`)
MUST verify that the design conforms to both principles before tasks are
generated.

## Clarifications

### Session 2026-05-08

- Q: How does the test `EchoProvider` get into the factory's dispatch table
  without polluting production behavior? → A: **Test-only registration via a
  pytest fixture (Option A).** The production factory keeps a fixed, closed
  dispatch set (just `"anthropic"` for Feature 002). A pytest fixture or
  context-manager helper monkey-patches the factory's dispatch dictionary
  for the duration of a test and restores it on teardown. The production
  factory exposes no public `register_provider` API; its dispatch is edited
  only when a real provider is added under
  `src/code_analyzer/llm/providers/`.
- Q: How should `config.toml.example` (and other documentation that
  references LLM configuration) be updated to reflect the new schema?
  → A: **Update to canonical post-refactor form (Option A).**
  `config.toml.example` is rewritten to show `provider = "anthropic"` plus
  an `[llm.anthropic]` sub-table as the primary example, with a short
  comment noting that pre-refactor top-level form continues to be accepted
  via the FR-015 legacy-field migration. `README.md` at the repository
  root is updated to use the canonical form in any LLM-configuration
  examples it contains. The legacy form is not shown as a parallel
  commented-out example.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Existing behavior preserved (Priority: P1)

A developer is running the analyzer today against a Java Spring Boot
codebase using the current configuration: an Anthropic API key in the
`ANTHROPIC_API_KEY` environment variable, the existing `config.toml`, and the
default Anthropic model. After this feature ships, the same developer pulls
the new code, runs the same pipeline against the same input project, and
observes no change in behavior. The same specs are produced. The audit phase
runs with the same pass-rate semantics. Synthesis emits the same Markdown.
The cost report shows the same fields. The structured log records the same
events with the same shapes. Re-run idempotency holds: a second run on
unchanged source makes zero LLM calls.

**Why this priority**: This is a refactor whose entire value proposition
depends on doing no harm to the operating mode that already works. If
existing behavior is not preserved exactly, the refactor has caused a
regression and the architectural payoff is irrelevant. Every other story in
this feature is conditional on this one passing first.

**Independent Test**: A tester checks out the post-refactor branch, copies
the existing project's `config.toml` unchanged, sets `ANTHROPIC_API_KEY`,
runs the full pipeline (`scan` then `enrich` then `synthesize`) against the
multimodule fixture, and compares the output bytes against a recorded
pre-refactor run on the same fixture. Modulo timestamps and run IDs, the
outputs must be byte-identical.

**Acceptance Scenarios**:

1. **Given** the existing test suite (currently 980 collected tests) and a
   post-refactor checkout, **When** `pytest` runs against the existing
   tests, **Then** every existing test passes without modification.
2. **Given** the multimodule fixture and a recorded pre-refactor run output,
   **When** the post-refactor pipeline runs end-to-end on the same fixture,
   **Then** the output bytes are identical (modulo timestamps and run IDs).
3. **Given** a pre-refactor `config.toml` whose `[llm]` section sets
   `model`, `max_tokens`, and `api_key_env` at the top level (and does NOT
   specify `provider` or an `[llm.anthropic]` sub-table), **When** any
   pipeline command is invoked against the post-refactor code, **Then**
   the analyzer behaves as if `provider = "anthropic"` was set explicitly
   AND the top-level `model` / `max_tokens` / `api_key_env` values are
   honored as the Anthropic provider's settings (legacy-field migration —
   see FR-015).
4. **Given** a successful enrichment run, **When** the same enrichment is
   re-invoked on unchanged source, **Then** zero LLM calls are made.
5. **Given** existing source code that imports `LLMClient`,
   `LLMCallMetadata`, or any of the seven LLM exception classes from
   `code_analyzer.llm`, **When** the post-refactor code is loaded, **Then**
   every existing import path resolves without modification.
6. **Given** a test that injects an `httpx.Client` into `LLMClient(...)` to
   intercept Anthropic API calls via `respx`, **When** the test runs against
   the post-refactor code, **Then** the injected client is honored
   end-to-end and the test passes unchanged.
7. **Given** the structured log of a pre-refactor and a post-refactor run,
   **When** the per-event field shapes are compared, **Then** they are
   identical.

---

### User Story 2 — Adding a new provider is a single-module change (Priority: P2)

A developer (now or in the future) wants to add support for a new LLM API.
For this feature's acceptance gate, the new "provider" is a small in-test
`EchoProvider` that returns canned responses. The developer creates one new
module under `tests/_fixtures/` (or equivalent test-fixture location)
implementing the `LLMProvider` Protocol. They register it in the factory's
provider map. They write a small test that selects the echo provider via
`config.llm.provider = "echo"` and runs an enrichment-style flow through the
existing `LLMClient` façade. The flow succeeds, returning the canned
response through the unchanged caller path. No existing provider module, no
caller, and no cross-cutting concern requires modification.

**Why this priority**: This story is what proves the abstraction actually
works for a second provider. Without an `EchoProvider` test (or equivalent),
the Protocol's extensibility property is unverified — its first real exercise
would be Feature 003 (the enterprise gateway), which is risky and out of
scope here. By executing the extension path under controlled conditions at
this feature's acceptance gate, the discipline is proven before deferred
features depend on it.

**Independent Test**: A reviewer can add a small `EchoProvider` to the test
suite by creating a single file plus one factory registration entry, run a
scoped pytest selection that exercises an enrichment-style flow against
`provider = "echo"`, and confirm the canned response flows back through the
unchanged caller code path.

**Acceptance Scenarios**:

1. **Given** the post-refactor codebase, **When** a developer creates a
   new file `tests/_fixtures/echo_provider.py` implementing the
   `LLMProvider` Protocol and registers it via a test-scoped pytest
   fixture (or equivalent context-manager helper) that monkey-patches the
   factory's dispatch dictionary for the test's duration, **Then** no
   production source file requires modification.
2. **Given** a test config with `[llm].provider = "echo"` and the
   `EchoProvider` patched into the factory's dispatch by the test
   fixture, **When** an enrichment-style flow runs through `LLMClient`,
   **Then** the canned echo response flows back through the façade and
   existing caller code without changes.
3. **Given** the `EchoProvider` test path is exercised, **When**
   `AnthropicProvider`, `LLMClient`, the enricher, the auditor, the
   synthesizer, and the production factory source files are inspected,
   **Then** none of them have been modified by this story.
4. **Given** the test fixture's teardown has run, **When** the factory's
   dispatch dictionary is inspected from any code path outside the
   fixture's scope, **Then** `"echo"` is not present and the dispatch
   contains only the providers registered for production use.
5. **Given** the factory dispatch logic, **When** an unknown provider name
   is configured, **Then** a clear error names the unknown value and lists
   the valid providers.

---

### User Story 3 — Selective dependency installation (Priority: P3)

A developer or a downstream user installs the analyzer with only the
provider dependencies they actually need. A user with an Anthropic key runs
`pip install '.[anthropic]'` (or the `uv` equivalent) and gets a working
install with the Anthropic SDK present. A user who plans to use only a
future provider (e.g., the enterprise gateway in Feature 003) installs
without the `[anthropic]` extra, gets a smaller dependency footprint, and
the analyzer does not require the Anthropic SDK to be present at import
time. If the user misconfigures (asks for `provider = "anthropic"` without
having installed the `[anthropic]` extra), the analyzer fails fast at
startup with a clear, actionable message naming the missing extra and the
exact install command.

**Why this priority**: This story is third-priority because the immediate
deployment scenario (Feature 003 at the enterprise) does not strictly
require selective installation — the deployment can install everything. But
the discipline of provider-scoped optional dependencies is what makes the
abstraction clean: it's the static-imports gate (Principle VIII) backed by
real dependency boundaries, and it's what enables future deployments where
not every provider's SDK is wanted in the install footprint. Deferring this
to a later feature would mean Feature 003's `pyproject.toml` changes have to
retrofit the discipline onto an already-shipped boundary, which is more work
and less clean than baking it in here.

**Independent Test**: A tester creates a fresh virtualenv, runs
`pip install '.'` (no extras), attempts to start the analyzer with
`provider = "anthropic"`, and observes a clear startup error naming the
`[anthropic]` extra. The same tester then runs `pip install '.[anthropic]'`
and the analyzer starts normally.

**Acceptance Scenarios**:

1. **Given** a fresh environment with `pip install '.[anthropic]'` (or the
   `uv` equivalent), **When** the analyzer is invoked with `provider =
   "anthropic"`, **Then** the analyzer runs successfully end-to-end on the
   multimodule fixture.
2. **Given** a fresh environment with `pip install '.'` (no extras),
   **When** the analyzer is invoked with `provider = "anthropic"`, **Then**
   the analyzer fails at startup with an error message that (a) names the
   missing dependency, (b) names the extra (`[anthropic]`), and (c) shows
   the exact install command to fix it.
3. **Given** a fresh environment with `pip install '.'` (no extras),
   **When** any analyzer code is imported (without instantiation), **Then**
   no `ImportError` is raised — the Anthropic SDK is not required at
   module-load time.
4. **Given** the static AST gate in `tests/unit/test_imports.py`, **When**
   it runs after the refactor, **Then** it confirms `import anthropic` (or
   `from anthropic import …`) appears in exactly one source file under
   `src/code_analyzer/`: the `AnthropicProvider` module.

---

### Edge Cases

- **Unknown provider name** in `config.llm.provider`: the factory raises a
  `ValueError` whose message names the unknown value and lists the valid
  provider names (mirroring the existing `build_graph_store` behavior for
  unknown backends).
- **Provider's SDK not installed** at runtime: the factory raises a clear
  startup error before any pipeline work begins, naming the missing extra
  and the install command. The error is distinct from a generic
  `ImportError` so users can act on it.
- **Existing config.toml without `[llm].provider`**: defaults to
  `"anthropic"` so no existing config breaks. The default is applied at
  runtime by the Pydantic config model in code; users with a pre-refactor
  `config.toml` are not required to copy a new value from the updated
  `config.toml.example` for the analyzer to keep working. (The example
  file is updated to canonical form per FR-017 to guide *new* users; the
  legacy-field migration in FR-015 is what keeps *existing* configs
  working unchanged.)
- **Pre-refactor config.toml with `[llm].model` (and other provider-
  specific fields) at the top level, no `[llm.anthropic]` sub-table**:
  the Pydantic config model's legacy-field migration (FR-015) accepts the
  top-level fields as if they had been written under `[llm.anthropic]`.
  An existing user's `config.toml` does not need to be edited for the
  refactor to ship; their next edit (adding a non-default provider, etc.)
  is when they migrate to the new sub-table form.
- **Both `[llm].model` and `[llm.anthropic].model` set in the same
  config.toml** (a user mid-migration): the explicit
  `[llm.anthropic].model` takes precedence, and the loader emits a
  structured-log warning naming the redundant top-level field so the user
  can clean it up.
- **`config.toml` selects a non-default provider (e.g.,
  `provider = "gateway"` in Feature 003) but only top-level legacy fields
  are present**: the legacy-field migration applies ONLY to
  `[llm.anthropic]`. A non-Anthropic provider with no matching sub-table
  is a configuration error and the loader fails fast with a clear
  message.
- **Caller imports `LLMClient`, `LLMCallMetadata`, or an LLM exception
  class** from `code_analyzer.llm`: every existing import path resolves
  unchanged via re-exports from `code_analyzer.llm.__init__`. No caller
  source file needs to be edited.
- **Test injects `httpx.Client`** into `LLMClient(httpx_client=...)`: the
  façade forwards the injected client to the underlying provider; for the
  Anthropic provider, the existing `respx`-based test path continues to
  work. The Protocol does not mandate this parameter on every provider —
  alternative providers may have different test seams.
- **Module-level patching of `anthropic.Anthropic`** by a third-party tool:
  affects only the `AnthropicProvider` module since no other pipeline file
  imports `anthropic` after the refactor.
- **Future provider with no `httpx` test seam**: acceptable — the Protocol
  defines only the public contract (`complete_with_tool`, `complete_text`,
  return shapes); test injection is per-provider.
- **Caller that today reaches into `LLMClient` private attributes** (e.g.,
  `_client`, `_pricing`): such reaches are pre-existing violations of
  Principle VIII and remain so after the refactor. This feature does not
  fix them, but the static AST gate flags any new such reach if it is a
  concrete-SDK reference.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST expose a provider-neutral `LLMProvider` Protocol
  defining two methods: `complete_with_tool` (forced structured output
  matching a Pydantic model) and `complete_text` (free-form text
  completion). Both return `(response, LLMCallMetadata)`. Method signatures
  match the current `LLMClient` exactly.
- **FR-002**: System MUST provide an `AnthropicProvider` concrete
  implementation satisfying the Protocol. The `AnthropicProvider` module is
  the only source file in `src/code_analyzer/` that imports the Anthropic
  SDK (`import anthropic` or `from anthropic import …`).
- **FR-003**: `AnthropicProvider.__init__` MUST accept an optional
  `httpx_client` parameter with the same semantics as the current
  `LLMClient.__init__`, preserving the test injection seam used by
  `respx`-based tests.
- **FR-004**: System MUST relocate `LLMCallMetadata` and the LLM exception
  hierarchy (`LLMError`, `LLMConnectionError`, `LLMRateLimitError`,
  `LLMAuthError`, `LLMModelDeprecatedError`, `LLMSchemaValidationError`,
  `LLMUnexpectedError`) from `llm/client.py` to a provider-neutral module.
  All existing import paths from `code_analyzer.llm` MUST continue to
  resolve via re-exports from `code_analyzer.llm.__init__`.
- **FR-005**: System MUST provide a `build_llm_provider(config)` factory
  function in `code_analyzer.llm.factory` that returns an `LLMProvider`
  instance selected by `config.llm.provider`. The factory MUST use lazy
  imports of concrete provider modules (imports happen inside the function
  body, not at module top), mirroring the existing `build_graph_store`
  factory.
- **FR-006**: System MUST keep `LLMClient` as a thin façade over an
  `LLMProvider` instance. The façade's public method signatures and
  constructor parameters MUST be unchanged from the pre-refactor version.
  Removal of the façade is explicitly deferred to a follow-up issue.
- **FR-007**: Configuration schema MUST add a `provider` field under the
  `[llm]` section. The field is a string. Its default value, applied in the
  Pydantic config model when the field is absent from `config.toml`, is
  `"anthropic"`. Provider-specific fields move into per-provider
  sub-tables — see FR-015.
- **FR-008**: `tests/unit/test_imports.py` MUST be extended to assert that
  `import anthropic` (in any of its forms) appears in exactly one source
  file under `src/code_analyzer/`: the `AnthropicProvider` module. Any
  additional pipeline-side import of `anthropic` MUST cause the test to
  fail.
- **FR-009**: `pyproject.toml` MUST move the Anthropic SDK from required
  dependencies into an optional dependency group named `anthropic`,
  installable via `pip install '.[anthropic]'` (or the `uv` equivalent).
  The base install MUST NOT require the Anthropic SDK to be importable.
- **FR-010**: When the configured provider is selected but its vendor SDK
  is not installed in the active Python environment, the factory MUST raise
  a clear, actionable error at startup. The error MUST name the missing
  extra and include the exact install command.
- **FR-011**: System MUST allow a developer to add a new LLM provider by
  (a) creating one new module under `src/code_analyzer/llm/providers/`
  implementing the `LLMProvider` Protocol, (b) adding one entry to the
  factory's dispatch table, and (c) adding the provider's SDK as a new
  optional-dependency group in `pyproject.toml`. No existing provider
  module, the `LLMClient` façade, or any pipeline caller MAY require
  modification to support the addition.
- **FR-012**: When `config.llm.provider` names a provider not present in
  the factory's dispatch table, the factory MUST raise a clear error
  naming the unknown value and listing the valid provider names.
- **FR-013**: The exception-raising contract of `LLMClient` MUST be
  preserved: every exception type currently raised by `LLMClient` (per the
  existing `contracts/llm-client.md`) is raised under the post-refactor
  façade with identical class identity, identical message format, and
  identical attached metadata semantics.
- **FR-014**: Provider modules MUST import their vendor SDK only inside
  the provider module itself. The Anthropic SDK MUST NOT be imported at
  module top in `llm/client.py`, `llm/factory.py`, `llm/__init__.py`, or
  any other module. Failure of this property MUST be detectable by the
  static AST gate.
- **FR-015**: Configuration schema MUST place provider-specific fields
  under per-provider sub-tables of the form `[llm.<provider>]`. For the
  Anthropic provider the sub-table is `[llm.anthropic]` and contains
  fields `model`, `max_tokens`, and `api_key_env`. Provider-neutral
  controls (such as audit thresholds, cost guardrails, prompt-version
  knobs) remain outside the sub-table. The Pydantic config model MUST
  apply a backward-compatible legacy-field migration: when
  `[llm.anthropic]` is absent and the legacy top-level
  `[llm].{model,max_tokens,api_key_env}` fields are present, those values
  are accepted as if written under `[llm.anthropic]`. When both the
  legacy top-level field and the sub-table field are present for the same
  key, the sub-table value takes precedence and the loader emits a
  structured-log warning naming the redundant top-level field. Pre-
  refactor `config.toml` files in active use MUST continue to work
  without manual edits.
- **FR-016**: The production factory's dispatch set MUST be closed: it
  contains exactly the providers shipped under
  `src/code_analyzer/llm/providers/`, and the factory MUST NOT expose a
  public `register_provider`-style API to runtime callers. Test code
  exercising the extensibility path (US2) MUST use a pytest fixture (or
  equivalent context-manager helper) that monkey-patches the factory's
  dispatch dictionary for the test's duration and restores the original
  dispatch on teardown. After the fixture's teardown, the dispatch
  dictionary MUST contain only production providers.
- **FR-017**: `config.toml.example` at the repository root MUST be
  updated to the canonical post-refactor form (`provider = "anthropic"`
  plus an `[llm.anthropic]` sub-table containing `model`, `max_tokens`,
  and `api_key_env`). The example MUST include a short comment noting
  that pre-refactor top-level form (`[llm].model = …`) continues to be
  accepted via the FR-015 legacy-field migration. The legacy form MUST
  NOT appear as a parallel commented-out alternative in the example file.
  Project documentation that references LLM configuration —
  specifically `README.md` at the repository root — MUST be updated to
  show the canonical form in its examples. Per-feature quickstart
  documents (e.g., `specs/001-mvp-pipeline/quickstart.md`) are not in
  scope for this requirement; Feature 002 may produce its own quickstart
  during `/speckit.plan` that demonstrates the canonical form.

### Key Entities

- **`LLMProvider` Protocol** — the abstract integration boundary. Defines
  `complete_with_tool` and `complete_text`. The single point through which
  pipeline code (enricher, auditor, synthesizer) accesses any LLM.
- **`AnthropicProvider`** — the first concrete implementation. The only
  source file permitted to import the `anthropic` SDK. Owns the existing
  Anthropic-specific behavior: tool-use mechanism, retry semantics, error
  mapping, telemetry construction.
- **`LLMClient` (façade)** — the backward-compatibility shim. Holds an
  `LLMProvider` instance constructed via the factory. Delegates both
  methods. Public interface unchanged. Permanent until a separate
  follow-up issue removes it.
- **`LLMCallMetadata`** — provider-neutral telemetry record (model,
  prompt-token count, response-token count, latency, status, estimated
  cost, request id, prompt version, cache-hit flag). Relocated to a
  provider-neutral location; backward-compatibly re-exported from
  `code_analyzer.llm`.
- **LLM exception hierarchy** — provider-neutral. Comprises `LLMError`
  (base), `LLMConnectionError`, `LLMRateLimitError`, `LLMAuthError`,
  `LLMModelDeprecatedError`, `LLMSchemaValidationError`,
  `LLMUnexpectedError`. Relocated alongside `LLMCallMetadata`.
- **`build_llm_provider(config)` factory** — the single dispatch point
  that selects a concrete provider. The only module that imports concrete
  provider classes. Imports happen lazily inside the function body.
- **`[llm].provider` config field** — the swap mechanism. Type: string.
  Default: `"anthropic"`. Keys into the factory's dispatch table.
- **`[llm.<provider>]` per-provider config sub-tables** — provider-
  specific fields (model name, token caps, env-var name for credentials,
  endpoint URLs, OAuth2 client identifiers, etc.) live in a sub-table
  named after the provider. For Anthropic this is `[llm.anthropic]`
  containing `model`, `max_tokens`, `api_key_env`. Pre-refactor configs
  whose `[llm]` top-level holds these fields are accepted via the
  Pydantic legacy-field migration (FR-015) and continue to work
  unchanged.
- **`pyproject.toml` `[anthropic]` extras group** — optional dependency
  group containing the Anthropic SDK. Future providers add their own
  groups (`[gateway]`, `[openai]`, etc.) using the same pattern.
- **`tests/unit/test_imports.py` AST gate** — the CI-time enforcement
  mechanism. Currently enforces the `GraphStore` boundary; extended in
  this feature to also enforce the single-anthropic-import rule.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of the pre-refactor test suite passes against the
  post-refactor codebase without any modification to existing test files
  for behavioral reasons. New tests added by this feature are additive.
- **SC-002**: A static AST scan of `src/code_analyzer/` confirms `import
  anthropic` (or `from anthropic import …`) appears in exactly one source
  file: the `AnthropicProvider` module.
- **SC-003**: An end-to-end pipeline run (`scan` → `enrich` →
  `synthesize`) on the multimodule fixture, with the same input and the
  default `provider = "anthropic"` configuration, produces output bytes
  identical to a recorded pre-refactor run on the same input, modulo
  timestamps, run IDs, and any other metadata that is intentionally
  non-deterministic.
- **SC-004**: A second invocation of `enrich` on unchanged source against
  the post-refactor codebase produces zero LLM calls, demonstrating that
  the content-addressing idempotency property (Constitution Principle IV)
  is preserved.
- **SC-005**: Adding a new test provider (e.g., `EchoProvider`) to the
  codebase requires modifications to no more than three locations: the
  new provider module, one entry in the factory's dispatch table, and the
  test config that selects it. No existing provider module, the
  `LLMClient` façade, or any pipeline caller is touched.
- **SC-006**: Installing the project with no extras (`pip install '.'`)
  and configuring `provider = "anthropic"` produces a startup error whose
  message (a) names the missing dependency, (b) names the `[anthropic]`
  extra, and (c) shows the exact install command. A human user reading the
  error can fix the misconfiguration without consulting documentation.
- **SC-007**: All existing call sites of `LLMClient`, `LLMCallMetadata`,
  and the seven LLM exception classes resolve correctly with their
  existing import paths. No pipeline code, no test code, and no contract
  document requires an import-path change.
- **SC-008**: The `httpx_client` injection seam used by the existing
  `respx`-based test pattern continues to function: every test that
  currently constructs `LLMClient(..., httpx_client=mocked_client)` runs
  unchanged and intercepts the underlying provider's HTTP traffic via the
  injected client.
- **SC-009**: A reviewer can verify Constitution Principle II conformance
  in this feature by inspecting `src/code_analyzer/` for `isinstance(...,
  AnthropicProvider)` or any other `isinstance` check against a concrete
  provider type — there are zero such occurrences outside the provider
  modules themselves.
- **SC-010**: An existing pre-refactor `config.toml` whose `[llm]`
  section places `model`, `max_tokens`, and `api_key_env` at the top
  level (with no `provider` field and no `[llm.anthropic]` sub-table)
  loads and runs end-to-end against the post-refactor codebase without
  any manual edit to the file. The same configuration written in the
  post-refactor canonical form (`provider = "anthropic"` plus an
  `[llm.anthropic]` sub-table) produces identical pipeline behavior. A
  configuration that places the same field in both forms (legacy top-
  level and `[llm.anthropic]`) honors the sub-table value and emits a
  structured-log warning naming the redundant top-level field.
- **SC-011**: After this feature ships, `config.toml.example` and
  `README.md` show the canonical post-refactor configuration form
  (`provider = "anthropic"` plus an `[llm.anthropic]` sub-table) as the
  primary example. The pre-refactor top-level form is referenced only
  in a short comment or note documenting backward compatibility, never
  as a parallel example. A new user reading these files first
  encounters the canonical form.

## Out of Scope

The following are explicitly deferred and MUST NOT be undertaken in this
feature:

- **Feature 003 — OAuth2 enterprise gateway provider.** A separate feature
  in its own spec. The factory MAY include a comment noting where the
  gateway will plug in, but no gateway code, configuration, or stub is
  introduced here.
- **Future providers beyond Anthropic.** OpenAI direct, Gemini direct,
  Azure-direct, Bedrock-direct, and any other vendor implementation are
  speculative work. Only the abstraction and the Anthropic implementation
  are produced here.
- **Removing the `LLMClient` façade.** Migrating callers to depend on
  `LLMProvider` directly is a follow-up cleanup. The façade is permanent
  until that separate issue is done.
- **Streaming responses.** The current `LLMClient` does not support
  streaming. The Protocol does not add streaming support.
- **Changes to `MethodSpec` or any other Pydantic model consumed by
  callers.** All existing model shapes are preserved. Relocation of
  `LLMCallMetadata` is not a shape change.
- **Changes to the cost tracker, audit reporting, structured logging, or
  any cross-cutting concern beyond the LLM boundary.** These remain
  unchanged.
- **Changes to test infrastructure beyond what the new provider module
  requires.** The existing `respx`-based mocking pattern extends naturally;
  no new mocking framework is introduced.
- **Deprecation warnings on the `LLMClient` façade.** The façade does not
  emit `DeprecationWarning`. Removing the façade is deferred, and emitting
  a deprecation warning before there is a removal plan would be
  premature.

## Assumptions

- **Location of relocated types.** `LLMCallMetadata` and the LLM exception
  hierarchy will live in `src/code_analyzer/llm/types.py` (a new module
  separate from the Protocol). This keeps the abstract contract
  (`provider.py`) cleanly separated from the data types it returns. An
  alternative is to colocate them in `provider.py`; the difference is
  stylistic and resolved at planning time without affecting the public
  contract.
- **`EchoProvider` location and registration.** The test echo provider
  lives under `tests/_fixtures/echo_provider.py`. Registration is via a
  pytest fixture (or equivalent context-manager helper) that monkey-
  patches the factory's dispatch dictionary for the test's duration and
  restores the original dispatch on teardown — see FR-016. The production
  factory exposes no public `register_provider` API; its dispatch is a
  closed set edited only when adding a real provider under
  `src/code_analyzer/llm/providers/`. The `EchoProvider` is never
  importable as a runtime provider in production deployments.
- **Error-message format for missing extra.** The "provider not installed"
  error follows the convention: *"Provider 'anthropic' is configured (via
  `[llm].provider`) but the `anthropic` Python package is not installed.
  Install it with `pip install 'code-analyzer[anthropic]'` (or `uv add
  'code-analyzer[anthropic]'`)."* The exact wording is finalized at plan
  time; the contract is that the message names the provider, the missing
  package, the extra, and the install command.
- **Façade test injection.** The `LLMClient` façade accepts the same
  constructor parameters it does today, including `httpx_client`. The
  façade forwards `httpx_client` to the underlying provider it
  constructs. Tests that inject a mocked `httpx.Client` continue to work
  unchanged.
- **Factory dispatch table.** The factory's provider-name → constructor
  mapping is a small in-code dictionary keyed by the `provider` string.
  Mirrors the `_VALID_BACKENDS` pattern in `build_graph_store`.
- **Protocol method shape.** `complete_with_tool` and `complete_text`
  return `tuple[T, LLMCallMetadata]` with the same generic-T treatment as
  today's `LLMClient` methods. The Protocol uses `typing.Protocol` (not
  ABC) to allow structural conformance.
- **Backward compatibility window.** No transition period or feature flag
  is needed. The refactor is internal: callers see the same `LLMClient`
  with the same interface. The relocation of types is a strict
  backward-compatible move achieved through re-exports.
- **Configuration schema before/after.** The pre-refactor schema, which
  remains valid after the refactor via the FR-015 legacy-field
  migration, looks like:

  ```toml
  [llm]
  model = "claude-sonnet-4-5-20250929"
  max_tokens = 4096
  api_key_env = "ANTHROPIC_API_KEY"
  ```

  The post-refactor canonical schema (preferred form for new and
  migrated configs) looks like:

  ```toml
  [llm]
  provider = "anthropic"

  [llm.anthropic]
  model = "claude-sonnet-4-5-20250929"
  max_tokens = 4096
  api_key_env = "ANTHROPIC_API_KEY"
  ```

  A future Feature 003 (or any other provider) adds its own sub-table
  alongside, e.g.:

  ```toml
  [llm]
  provider = "gateway"

  [llm.gateway]
  model = "<gateway-routed identifier>"
  endpoint = "https://genai.fidelity.com/..."
  oauth2_client_id_env = "GATEWAY_CLIENT_ID"
  oauth2_client_secret_env = "GATEWAY_CLIENT_SECRET"
  ```

  Choosing per-provider sub-tables (rather than keeping `model` at the
  top level) mirrors the existing graph-backend configuration pattern
  (`[graph.neo4j]`, `[graph.jgf]`) and keeps each provider's required
  fields cleanly scoped. Backward compatibility is achieved at the
  Pydantic-model layer, not by accepting both forms at runtime
  indefinitely.

## Notes for `/speckit.clarify` and `/speckit.plan`

This specification is internal-architectural in nature. The standard
"no implementation details" rule from the spec template is relaxed here
because the Protocol names, file paths, configuration field names, and
factory contracts ARE the load-bearing user-facing contract for the
maintaining team and downstream AI agents that will plan and implement
this feature. Pure user-value framing without these specifics would lose
the contract that prevents scope creep and architectural drift.

The `/speckit.clarify` workflow ran on 2026-05-08 (see Clarifications
section). The `EchoProvider` registration path was decided in favor of
the test-only fixture approach (Option A). The decision is encoded in
US2's acceptance scenarios, FR-016, and the EchoProvider assumption.

When `/speckit.plan` runs, the Constitution Check section MUST verify
conformance with Principle II (Backend Abstraction Discipline) and
Principle VIII (Single Integration Points), and SHOULD also re-confirm
that Hard Gate IV (Content Addressing) is unaffected — `MethodSpec`
hashing, `SpecStore` keys, and `SummaryStore` keys do not change as a
result of this refactor.
