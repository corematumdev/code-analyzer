# Architecture & Design: Feature 002 — LLM Provider Abstraction

**Branch**: `002-llm-provider-abstraction`  
**Tasks completed**: T001–T031 (Phase 1 + Phase 2 complete, Phase 3 pending)  
**Purpose of this document**: A clear, visual, and structured explanation of what was designed and built — what problem it solves, how it works, and why it was built this way.

---

## 1. The Problem — Why This Feature Was Needed

The original code (Feature 001) had one way to call an LLM: it directly used Anthropic's SDK. Every part of the code that needed to call an LLM had to use Anthropic directly.

**The business problem:**
- The project was built on a personal laptop using Anthropic's API directly.
- At the office, a company API Gateway (Fidelity GenAI Gateway) is used — it wraps multiple LLMs (Claude, GPT, Gemini) behind a single company endpoint with OAuth2 authentication.
- Someone with an OpenAI subscription should also be able to use this tool easily.
- There was no clean way to "swap out" the LLM backend.

**The technical problem (before Feature 002):**

```
┌────────────────────────────────────────────────────┐
│                 BEFORE Feature 002                  │
│                                                     │
│  CLI commands                                       │
│   ├── enrich_cmd.py  ──┐                            │
│   ├── audit_cmd.py   ──┤──→  LLMClient             │
│   ├── synthesize_cmd.py┘      │                    │
│                               │  import anthropic  │
│                               ▼                    │
│                        ┌─────────────┐             │
│                        │ Anthropic   │             │
│                        │ API (SDK)   │             │
│                        └─────────────┘             │
│                                                     │
│  Problem: LLMClient was tightly coupled to          │
│  Anthropic. Swapping providers required rewriting   │
│  LLMClient itself — a core file.                    │
└────────────────────────────────────────────────────┘
```

---

## 2. The Solution — What Feature 002 Built

Feature 002 introduced a **plug-and-play LLM abstraction layer**. The idea: define a standard interface (Protocol) that any LLM provider must implement, then use a factory function to pick the right provider based on config.

```
┌────────────────────────────────────────────────────────────────────┐
│                    AFTER Feature 002                                │
│                                                                     │
│  CLI commands                                                       │
│   ├── enrich_cmd.py   ──┐                                           │
│   ├── audit_cmd.py    ──┤──→  LLMClient (façade, unchanged API)    │
│   ├── synthesize_cmd.py ┘      │                                   │
│                                │ delegates to                       │
│                                ▼                                   │
│                         LLMProvider ← Protocol (interface)         │
│                              ▲  ▲  ▲                               │
│                              │  │  └──── OpenAIProvider (future)   │
│                              │  └─────── GatewayProvider (future)  │
│                              └────────── AnthropicProvider ✓       │
│                                                │                    │
│                                         import anthropic            │
│                                         (only here!)               │
│                                                │                    │
│                                               ▼                    │
│                                        Anthropic API               │
│                                                                     │
│  Adding a new provider = add ONE new file under llm/providers/     │
│  No changes to LLMClient, CLI, Enricher, Auditor, Synthesizer.     │
└────────────────────────────────────────────────────────────────────┘
```

---

## 3. The Full Module Map — Every File Involved

```
src/code_analyzer/
│
├── config.py                         ← MODIFIED (Phase 2F)
│   ├── AnthropicSettings             ← NEW class (T024)
│   ├── LLMConfig                     ← MODIFIED (T025): added provider + anthropic
│   │   └── _migrate_legacy_fields()  ← NEW validator (T026): backward compat
│   └── AppConfig                     (unchanged)
│
├── logging_events.py                 ← MODIFIED (T027)
│   └── EVENT_CONFIG_LLM_LEGACY_FIELD_CONFLICT  ← NEW constant
│
├── llm/
│   ├── __init__.py                   ← MODIFIED (T007): re-exports all types
│   │
│   ├── types.py                      ← NEW file (T005)
│   │   ├── LLMCallMetadata           ← MOVED from client.py
│   │   ├── LLMError                  ← MOVED from client.py
│   │   ├── LLMConnectionError        ← MOVED from client.py
│   │   ├── LLMRateLimitError         ← MOVED from client.py
│   │   ├── LLMAuthError              ← MOVED from client.py
│   │   ├── LLMModelDeprecatedError   ← MOVED from client.py
│   │   ├── LLMSchemaValidationError  ← MOVED from client.py
│   │   └── LLMUnexpectedError        ← MOVED from client.py
│   │
│   ├── provider.py                   ← NEW file (T008)
│   │   └── LLMProvider (Protocol)    ← NEW: the pluggable interface
│   │
│   ├── factory.py                    ← NEW file (T016)
│   │   └── build_llm_provider()      ← NEW: constructs the right provider
│   │
│   ├── client.py                     ← HEAVILY REFACTORED (T014, T020)
│   │   └── LLMClient                 ← Now a thin façade over LLMProvider
│   │
│   └── providers/
│       ├── __init__.py
│       └── anthropic.py              ← NEW file (T011–T015)
│           └── AnthropicProvider     ← EXTRACTED from old client.py
│
└── cli/
    ├── enrich_cmd.py                 ← MODIFIED (T030): pricing_for path
    ├── audit_cmd.py                  ← MODIFIED (T030): pricing_for path
    ├── synthesize_cmd.py             ← MODIFIED (T030): pricing_for path
    └── run_all_cmd.py                ← MODIFIED (T030): pricing_for path
```

---

## 4. The Core Architecture — Three Layers

The entire design is built on three clearly separated layers:

```
┌──────────────────────────────────────────────────────────────┐
│  LAYER 1: The Contract (What any provider must be able to do) │
│                                                               │
│   LLMProvider (Protocol in llm/provider.py)                  │
│   ─────────────────────────────────────────────              │
│   + complete_with_tool(system, user, tool_name,              │
│       tool_input_schema, response_model, prompt_version)      │
│       → (ParsedResponse, LLMCallMetadata)                    │
│                                                               │
│   + complete_text(system, user, prompt_version)              │
│       → (str, LLMCallMetadata)                               │
│                                                               │
│   Any class that implements these two methods satisfies this  │
│   Protocol. Python checks this at runtime with isinstance().  │
└──────────────────────────────────────────────────────────────┘
                           ▲ satisfies
┌──────────────────────────────────────────────────────────────┐
│  LAYER 2: The Implementation (How a specific API is called)   │
│                                                               │
│   AnthropicProvider (in llm/providers/anthropic.py)          │
│   ─────────────────────────────────────────────              │
│   • Constructor: takes AnthropicSettings + CostPricing        │
│   • Owns ALL Anthropic SDK interaction                        │
│   • The ONLY file in the project that does: import anthropic  │
│   • Handles: rate-limiting, retries, token counting,          │
│     error mapping, cost calculation                           │
│                                                               │
│   Future: GatewayProvider, OpenAIProvider follow same shape   │
└──────────────────────────────────────────────────────────────┘
                           ▲ creates
┌──────────────────────────────────────────────────────────────┐
│  LAYER 3: The Selector (Which implementation to use)         │
│                                                               │
│   build_llm_provider(config) in llm/factory.py               │
│   ─────────────────────────────────────────────              │
│   • Reads config.llm.provider ("anthropic" / "gateway" / …)  │
│   • Validates provider name against closed set                │
│   • Lazy-imports the SDK only when that branch is reached     │
│   • Constructs and returns the right LLMProvider instance     │
│   • Raises clear errors if provider unknown or SDK missing    │
└──────────────────────────────────────────────────────────────┘
```

---

## 5. A Request's Journey — End-to-End Call Flow

Here is what happens when the Enricher asks the LLM to analyze a method:

```
CLI: enrich_cmd.py
       │
       │  1. load_config("config.toml")
       │     → AppConfig{ llm: LLMConfig{ provider="anthropic",
       │                   anthropic: AnthropicSettings{ model=... } } }
       │
       │  2. pricing = config.cost.pricing_for(config.llm.anthropic.model)
       │
       │  3. LLMClient(config=config.llm, cost_pricing=pricing)
       ▼
LLMClient.__init__  (llm/client.py)
       │
       │  4. build_llm_provider(
       │       SimpleNamespace{ llm.provider="anthropic",
       │                        llm.anthropic=AnthropicSettings,
       │                        cost.pricing_for=lambda: pricing })
       ▼
build_llm_provider()  (llm/factory.py)
       │
       │  5. config.llm.provider == "anthropic" → enter branch
       │  6. lazy import: from ...providers.anthropic import AnthropicProvider
       │  7. return AnthropicProvider(settings=AnthropicSettings,
       │                             cost_pricing=pricing,
       │                             httpx_client=None)
       ▼
AnthropicProvider  (llm/providers/anthropic.py)
       │  ← stored as LLMClient._provider
       │
  ─────── (later, Enricher calls: client.complete_with_tool(...)) ───────
       │
LLMClient.complete_with_tool()
       │  8. delegates everything to self._provider.complete_with_tool(...)
       ▼
AnthropicProvider.complete_with_tool()
       │
       │  9. builds Anthropic messages API call
       │  10. calls anthropic SDK → HTTP request to api.anthropic.com
       │  11. parses tool-use block from response
       │  12. validates against response_model (Pydantic)
       │  13. builds LLMCallMetadata (tokens, cost, latency, request_id)
       │  14. returns (parsed_response, metadata)
       ▼
back to Enricher → logs metadata → updates CostTracker
```

---

## 6. The Façade Pattern — Why `LLMClient` Still Exists

This is an important design decision. We could have made all callers use `LLMProvider` directly — but that would have broken every existing call site (`enrich_cmd.py`, `audit_cmd.py`, `synthesize_cmd.py`) and required rewriting tests.

Instead, `LLMClient` was kept as a **façade**: it looks identical from the outside, but inside it just holds a `LLMProvider` and forwards calls to it.

```
BEFORE T020:                          AFTER T020:
─────────────────────                 ────────────────────────────
class LLMClient:                      class LLMClient:
  def __init__(self, config, ...):      def __init__(self, config, ...):
    self._client = anthropic.           self._provider = build_llm_provider(...)
      Anthropic(...)                    #  ↑ any provider, not just Anthropic
    self._config = config
                                      def complete_with_tool(self, ...):
  def complete_with_tool(self, ...):    return self._provider.complete_with_tool(...)
    # 200 lines of Anthropic-specific
    # SDK code directly here            def complete_text(self, ...):
                                          return self._provider.complete_text(...)
  def complete_text(self, ...):
    # more Anthropic-specific code
```

**The callers (enrich_cmd, audit_cmd, etc.) see zero change.** They still call `LLMClient(config=config.llm, cost_pricing=pricing)` exactly as before. The entire switch happens inside `LLMClient.__init__`.

---

## 7. The Protocol Pattern — How "Plug and Play" Works

Python's `Protocol` (from `typing`) is used to define the interface. Unlike Java's `interface` or Python's `ABC`, a Protocol works by **structural matching** — any class that has the right methods satisfies it, even if it doesn't explicitly inherit from it.

```python
# llm/provider.py — the contract
@runtime_checkable
class LLMProvider(Protocol):
    def complete_with_tool(self, system, user, tool_name,
                           tool_input_schema, response_model,
                           prompt_version) -> tuple[T, LLMCallMetadata]: ...

    def complete_text(self, system, user,
                      prompt_version) -> tuple[str, LLMCallMetadata]: ...
```

```
                     LLMProvider (Protocol)
                          │  │
              ┌───────────┘  └──────────────────┐
              │                                  │
   AnthropicProvider         GatewayProvider     OpenAIProvider
   (built in 002)            (planned for 003)   (planned future)
        │                           │                   │
   import anthropic          import httpx         import openai
   (Anthropic SDK)           (OAuth2 gateway)     (OpenAI SDK)
```

To add a **new provider** in the future:
1. Create `src/code_analyzer/llm/providers/gateway.py` with `class GatewayProvider`
2. Implement `complete_with_tool` and `complete_text`
3. Add `"gateway"` to `_VALID_PROVIDERS` in `factory.py`
4. Add an `if name == "gateway":` branch in `build_llm_provider`
5. Add a `GatewaySettings` model to `config.py`

**That is the complete list.** No changes to `LLMClient`, no changes to `Enricher`, no changes to CLI commands.

---

## 8. The Factory Pattern — Safe Provider Selection

```
build_llm_provider(config, httpx_client=None)
         │
         │  Read config.llm.provider
         │
    ┌────▼─────────────────────────────┐
    │  Is provider in _VALID_PROVIDERS? │
    │  {"anthropic"}                   │
    └────┬─────────────────────────────┘
         │ NO → raise ValueError(
         │        "Unknown LLM provider 'xyz'.
         │         Valid values are: anthropic")
         │
         │ YES (e.g., "anthropic")
         │
    ┌────▼─────────────────────────────────────┐
    │  Lazy import: try to import AnthropicProvider │
    └────┬─────────────────────────────────────┘
         │ ImportError → raise RuntimeError(
         │   "anthropic SDK not installed.
         │    pip install 'code-analyzer[anthropic]'")
         │
         │ SUCCESS
         ▼
    return AnthropicProvider(
        settings=config.llm.anthropic,
        cost_pricing=config.cost.pricing_for(config.llm.anthropic.model),
        httpx_client=httpx_client
    )
```

**Key property: Lazy imports.** When `factory.py` is imported, the Anthropic SDK is NOT loaded. The SDK is only imported when `build_llm_provider` is actually called and the `"anthropic"` branch executes. This means:
- The project can be installed without the `anthropic` package (using a different provider)
- The SDK is only loaded when needed
- Tests that don't hit the LLM don't pay the import cost

---

## 9. The Config Schema — Before and After

The configuration file changed structure. Old configs still work automatically (see Section 10).

```
BEFORE (Feature 001):                 AFTER (Feature 002):
─────────────────────────────         ─────────────────────────────────────
[llm]                                 [llm]
model = "claude-sonnet-4-5"           provider = "anthropic"   ← NEW
max_tokens = 4096                     temperature = 0.0        ← kept here
api_key_env = "ANTHROPIC_API_KEY"
temperature = 0.0                     [llm.anthropic]          ← NEW section
                                      model = "claude-sonnet-4-5"
                                      max_tokens = 4096
                                      api_key_env = "ANTHROPIC_API_KEY"
```

**Why the change?** The new structure separates:
- `[llm]` = provider-neutral settings (which provider to use, temperature)
- `[llm.anthropic]` = Anthropic-specific settings
- `[llm.gateway]` = (future) Gateway-specific settings (endpoint, OAuth2 keys)

Each provider has its own sub-table with only the settings relevant to it.

```
Pydantic model structure:

AppConfig
 └── llm: LLMConfig
      ├── provider: str = "anthropic"
      ├── temperature: float = 0.0
      └── anthropic: AnthropicSettings
           ├── model: str = "claude-sonnet-4-5"
           ├── max_tokens: int = 4096
           └── api_key_env: str = "ANTHROPIC_API_KEY"

Future:
      └── gateway: GatewaySettings          ← Feature 003
           ├── model: str
           ├── endpoint: str
           ├── oauth2_client_id_env: str
           └── oauth2_client_secret_env: str
```

---

## 10. Backward Compatibility — Old Configs Still Work

**FR-015 requirement**: Pre-refactor `config.toml` files MUST continue to work without any manual edits.

This is solved by `LLMConfig._migrate_legacy_fields` — a `@model_validator(mode="before")` that runs before Pydantic processes the config fields.

```
Old config.toml:              Validator runs:
─────────────────             ────────────────────────────────────────
[llm]                         Input dict:
model = "claude-foo"          { "model": "claude-foo",
max_tokens = 8192               "max_tokens": 8192,
api_key_env = "MY_KEY"          "api_key_env": "MY_KEY" }
                                        │
                              Migration table check:
                              ┌─────────────────────────────────────┐
                              │ L3: legacy keys present,             │
                              │     [llm.anthropic] absent           │
                              │     → hoist into sub-table           │
                              └─────────────────────────────────────┘
                                        │
                              Output dict:
                              { "anthropic": {
                                  "model": "claude-foo",
                                  "max_tokens": 8192,
                                  "api_key_env": "MY_KEY" } }
                                        │
                              Pydantic validates normally
                              ▼
                         LLMConfig(
                           provider="anthropic",
                           temperature=0.0,
                           anthropic=AnthropicSettings(
                             model="claude-foo",
                             max_tokens=8192,
                             api_key_env="MY_KEY"))
```

The **full migration table** (all 7 cases):

| Case | Input | Action | Warning? |
|---|---|---|---|
| L1 | No legacy keys, no sub-table | Pass-through, use defaults | No |
| L2 | No legacy keys, has sub-table | Pass-through, use sub-table | No |
| L3 | Legacy keys only | Hoist into `[llm.anthropic]` | No |
| L4 | Legacy key conflicts with sub-table key | Sub-table wins, legacy discarded | **Yes** |
| L5 | Legacy key + sub-table with different keys | Merge both | No |
| L6 | Legacy keys + non-Anthropic provider, no sub-table | **Raise ValueError** | N/A |
| L7 | Legacy keys + non-Anthropic provider + anthropic sub-table | Hoist into anthropic | No |

---

## 11. The AST Import Gate — Enforcement via Tests

A key architectural rule: **only `AnthropicProvider` may import the Anthropic SDK.** This is enforced not by documentation but by an automated AST (code structure) check in the test suite.

```
tests/unit/test_imports.py  (AST gate)
         │
         │  Scans every .py file under src/ using Python's ast module
         │
         ▼
  For each file:
    ├── Does it contain "import anthropic" or "from anthropic import ..."?
    └── If YES: is this file src/code_analyzer/llm/providers/anthropic.py?
          │
          ├── YES → OK ✓
          └── NO  → TEST FAILS ✗
                    "Illegal SDK import found in <file>"
```

This means if any developer accidentally writes `import anthropic` in `client.py`, `factory.py`, or anywhere else outside the provider module, the CI test suite fails immediately. The rule is machine-enforced, not just documented.

---

## 12. The Test Injection Seam — `httpx_client` Parameter

Testing LLM code without making real API calls is essential. The `httpx_client` parameter is the injection seam that makes this possible throughout the entire call chain.

```
Test setup:
─────────────────────────────────────────────────────────
  with respx.mock(base_url="https://api.anthropic.com"):
    respx_mock.post("/v1/messages").mock(
        return_value=httpx.Response(200, json=CANNED_RESPONSE))

    # httpx_client flows all the way down to AnthropicProvider
    client = LLMClient(config, pricing, httpx_client=httpx_client)
    result, meta = client.complete_with_tool(...)

  # respx intercepts the HTTP call — no real network request made

Chain: LLMClient → build_llm_provider → AnthropicProvider
                   (httpx_client forwarded at each step)
─────────────────────────────────────────────────────────
```

The `httpx.Client` is passed from:
1. `LLMClient.__init__(httpx_client=...)` 
2. → `build_llm_provider(config, httpx_client=...)`
3. → `AnthropicProvider(httpx_client=...)`
4. → Anthropic SDK constructor (SDK uses this client for all HTTP calls)

---

## 13. Task-by-Task Summary — What Was Built in Each Phase

### Phase 1 — Foundation Setup (T001–T004)

| Task | What it did |
|---|---|
| T001 | Created the `specs/002-llm-provider-abstraction/` folder, verified `config.toml.example` baseline |
| T002 | Captured the pre-refactor test baseline (903 passing tests) to verify no regression after refactor |
| T003 | Ran `pytest` baseline to record the starting test count |
| T004 | Executed the R3 read-site audit — identified all 4+4+5 places in the code reading `config.llm.{model,max_tokens,api_key_env}` and recorded them in `_r3_audit.md` |

---

### Phase 2A — Type Relocation (T005–T007)

**Goal**: Move `LLMCallMetadata` and the 7 exception classes out of `client.py` into a neutral `types.py`.  
**Why**: The new `LLMProvider` Protocol needs to reference `LLMCallMetadata` but should not depend on `client.py` (which would create a circular import).

| Task | What it did |
|---|---|
| T005 | Created `llm/types.py` with `LLMCallMetadata` + 7 exception classes (moved from client.py) |
| T006 | Replaced the definitions in `client.py` with re-export imports from `types.py` |
| T007 | Updated `llm/__init__.py` to re-export everything — all three import paths still work |

---

### Phase 2B — The Protocol (T008–T010)

**Goal**: Define the `LLMProvider` Protocol — the formal contract any provider must satisfy.

| Task | What it did |
|---|---|
| T008 | Created `llm/provider.py` with the `LLMProvider` Protocol (two methods) |
| T009 | Added `tests/unit/test_provider.py` — verifies Protocol has correct signatures, `@runtime_checkable` works |
| T010 | Added import-boundary test to `test_imports.py` — enforces no SDK imports outside provider module |

---

### Phase 2C — Extract `AnthropicProvider` (T011–T015)

**Goal**: Pull all Anthropic-specific code out of `client.py` into its own file.

| Task | What it did |
|---|---|
| T011 | Created `llm/providers/anthropic.py` with `AnthropicProvider` skeleton (stubs only) |
| T012 | Moved `_call_api`, `_extract_tool_block`, `_extract_text` helpers from `client.py` |
| T013 | Moved `complete_with_tool` and `complete_text` method bodies |
| T014 | Moved `__init__` body — `AnthropicProvider` now fully owns SDK construction and the `httpx_client` seam |
| T015 | Verified `AnthropicProvider` satisfies `isinstance(provider, LLMProvider)` — confirms Protocol conformance |

---

### Phase 2D — The Factory (T016–T019)

**Goal**: Build `build_llm_provider()` — the function that picks the right provider from config.

| Task | What it did |
|---|---|
| T016 | Created `llm/factory.py` with `build_llm_provider()` and lazy Anthropic SDK import |
| T017 | Tests for unknown provider name → `ValueError` with correct message |
| T018 | Tests for missing SDK → `RuntimeError` with install instructions |
| T019 | Tests that importing `factory.py` does NOT load the Anthropic SDK (lazy import verified) |

---

### Phase 2E — The Façade (T020–T023)

**Goal**: Rewrite `LLMClient` to delegate to a provider, while keeping its public API exactly the same.

| Task | What it did |
|---|---|
| T020 | Rewrote `LLMClient.__init__` to call `build_llm_provider()` via a `SimpleNamespace` bridge; removed direct `AnthropicProvider` import |
| T021 | Forwarded `httpx_client` through the factory — existing `respx`-based tests still work |
| T022 | Verified all 24 existing `LLMClient` tests still pass |
| T023 | Added `tests/unit/test_facade.py` — 11 tests verifying delegation, constructor signature preservation, exception propagation |

---

### Phase 2F — Config Schema Refactor (T024–T031)

**Goal**: Restructure the config so provider-specific settings live in nested sub-tables (`[llm.anthropic]`), while keeping backward compatibility with old flat configs.

| Task | What it did |
|---|---|
| T024 | Added `AnthropicSettings` Pydantic model to `config.py` |
| T025 | Restructured `LLMConfig`: removed flat fields, added `provider` + `anthropic: AnthropicSettings` |
| T026 | Added `_migrate_legacy_fields` validator to `LLMConfig` — handles all 7 migration rows |
| T027 | Declared `EVENT_CONFIG_LLM_LEGACY_FIELD_CONFLICT` event constant in `logging_events.py` |
| T028 | Cleaned up stale forward-reference comment in `AnthropicProvider` (comment said T029, was actually done in T024) |
| T029 | Verified `factory.py` already reads the new schema (`config.llm.anthropic`) — no edit needed |
| T030 | Updated all 4 CLI commands: `config.llm.model` → `config.llm.anthropic.model` |
| T031 | Ran full test suite — **903 passed, 107 skipped, 0 failed** ✅ — Checkpoint F complete |

---

## 14. Current State — What Still Needs to Be Done

Tasks T032–T073 (Phases 3–5) are the **verification and test phases** — they prove that the abstraction works correctly and enables new providers.

```
Phase 3 (T032–T048)  →  User Story 1: Prove existing behavior is preserved
  • Protocol conformance tests
  • Import-path tests
  • Config migration tests (all 12 combos: 6 rows × 2 channels)
  • Full pipeline byte-identity test (live LLM, gated behind env var)

Phase 4 (T049–T063)  →  User Story 2: Prove adding a new provider is a single-module change
  • EchoProvider: a test-only provider that returns canned responses
  • Proves the abstraction generalizes without touching production code

Phase 5 (T064–T073)  →  User Story 3: Config docs + config.toml.example update
  • Update config.toml.example to canonical form
  • Update README.md with new config examples
  • Write quickstart.md for Feature 002 (including "how to add a provider")
```

---

## 15. Design Principles Applied

Every design decision in Feature 002 was guided by the project's constitution:

| Principle | How it was applied |
|---|---|
| **VIII — Single Integration Points** | Factory is the only place that imports concrete providers. `LLMClient` is the only entry point for pipeline code. No scattered `import anthropic` calls. |
| **X — Error Transparency** | `ValueError` with exact provider name and valid-provider list. `RuntimeError` with exact `pip install` command. `ValueError` in config migration with exact field names and fix instruction. |
| **V — Reproducibility** | `temperature = 0.0` stays at the `LLMConfig` top level — NOT inside `AnthropicSettings`. It is provider-neutral and must be the same for every provider. |
| **IX — Incremental Progress** | Each phase (2A through 2F) was a self-contained deliverable. After each sub-phase, `pytest` passed with zero new failures. |
| **III — Content Addressing** | `LLMCallMetadata` is frozen (`ConfigDict(frozen=True)`) — immutable telemetry, no mutation after creation. |

---

_Document created: 2026-05-10_  
_Feature 002 · Tasks T001–T031 complete · Phase 3 (User Story 1 tests) pending_
