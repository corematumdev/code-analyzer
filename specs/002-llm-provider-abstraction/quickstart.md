# Quickstart: Adding a New LLM Provider

**Audience**: An engineer about to add a new LLM provider to code-analyzer — the immediate next case is **Feature 003** (the OAuth2 enterprise gateway), but the same recipe applies to any future provider (OpenAI direct, Gemini direct, Bedrock-direct, etc.).

**Prerequisites**: You've read [`spec.md`](./spec.md) and [`contracts/llm-provider.md`](./contracts/llm-provider.md). You know the abstraction is `LLMProvider` Protocol + `build_llm_provider(config)` factory, and that one source file owns one vendor SDK.

This guide walks the three-step recipe end-to-end: **(1) implement**, **(2) register**, **(3) declare optional dependencies**. After all three steps your provider is selectable via `config.llm.provider = "<your-name>"` and the analyzer's full pipeline runs against it without any modification to existing provider code or any caller.

---

## Running the live-LLM tests

Several integration tests under `tests/integration/` require a real Anthropic API call and are gated behind the `CODE_ANALYZER_LIVE_LLM` environment variable so they are **always skipped** in normal CI runs.

The tests affected are:
- `test_pipeline_byte_identity.py::test_pipeline_output_bytes_match_baseline` (T044)
- `test_pipeline_byte_identity.py::test_legacy_config_runs_unchanged` (T046)
- `test_log_event_shape_parity.py::test_post_refactor_log_event_fields_match` (T047)

To run them:

```bash
# 1. Export your API key
export ANTHROPIC_API_KEY=sk-ant-...

# 2. Set the gate flag
export CODE_ANALYZER_LIVE_LLM=1

# 3. Run the live tests
pytest tests/integration/test_pipeline_byte_identity.py -v

# 4. (Optional) Copy logs to the baseline dir for T047
cp -r output/logs/ tests/integration/_baselines/feature_002_run/logs/
pytest tests/integration/test_log_event_shape_parity.py -v
```

The `--live-llm` pytest flag (for `pytest.mark.live_llm` tests) and the `CODE_ANALYZER_LIVE_LLM` environment variable serve the same gate purpose but are distinct conventions. Use `CODE_ANALYZER_LIVE_LLM=1` for the pipeline byte-identity tests.

---

## Configuration today (canonical post-refactor form)

```toml
[llm]
provider = "anthropic"

# Constitution Principle V: temperature pinned to 0.0.
temperature = 0.0

[llm.anthropic]
model = "claude-sonnet-4-5"
max_tokens = 4096
api_key_env = "ANTHROPIC_API_KEY"
```

**Backward compatibility note**: pre-refactor configurations that put `model`, `max_tokens`, and `api_key_env` at the top level under `[llm]` continue to work via FR-015's legacy-field migration — see `contracts/config-schema.md` for the full migration table. New configurations should use the canonical sub-table form above.

---

## Step 1 — Implement the provider

Create one new file under `src/code_analyzer/llm/providers/<your-name>.py`. The class must satisfy the `LLMProvider` Protocol:

```python
# src/code_analyzer/llm/providers/myprovider.py

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar

import myvendor_sdk                # ← only your provider module imports this
from pydantic import BaseModel

from code_analyzer.llm.types import (
    LLMAuthError,
    LLMCallMetadata,
    LLMConnectionError,
    LLMRateLimitError,
    # ... whichever exceptions your error mapping needs
)

if TYPE_CHECKING:
    import httpx

    from code_analyzer.config import CostPricing  # plus any provider-specific settings model

T = TypeVar("T", bound=BaseModel)


class MyProvider:
    """LLMProvider implementation for MyVendor."""

    def __init__(
        self,
        settings: MyProviderSettings,           # see Step 2 for the settings model
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,  # OPTIONAL — only if your SDK supports it
    ) -> None:
        ...

    def complete_with_tool(
        self,
        system: str,
        user: str,
        tool_name: str,
        tool_input_schema: dict[str, Any],
        response_model: type[T],
        prompt_version: str,
    ) -> tuple[T, LLMCallMetadata]:
        ...

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]:
        ...
```

### What "satisfy the Protocol" means

- The two methods (`complete_with_tool` and `complete_text`) exist with **exactly the canonical signatures** documented in `contracts/llm-provider.md`. Signature drift is silent against `@runtime_checkable` (it only checks method names) — you must rely on call-level tests to verify the signatures match.
- The two methods return `(response, LLMCallMetadata)` tuples. The `LLMCallMetadata` shape is fixed (see `data-model.md` §4); your provider populates every field.
- Exceptions raised by your provider use the project's exception hierarchy from `code_analyzer.llm.types`. Map your vendor's network errors to `LLMConnectionError`, rate-limit errors to `LLMRateLimitError`, auth errors to `LLMAuthError`, etc. **Do not** raise vendor-specific exception types into pipeline code — that would re-leak the SDK boundary that Principle VIII forbids.
- `tool_choice` semantics: every provider must implement forced structured output. If your vendor has a "tool" / "function-calling" mode, use it (with `tool_choice = "force the named tool"`). If your vendor has a "JSON mode" with schema validation, use that. If your vendor has neither, you'll need a free-form prompt + post-validation loop — be aware that this is more error-prone and your `LLMSchemaValidationError` rate may be higher.
- `temperature` is read from `config.llm.temperature` (provider-neutral; not part of your settings sub-model). Your call to the vendor API passes `temperature=config.llm.temperature` (which is 0.0 per Principle V).

### Hard constraint — single file imports your SDK

`import myvendor_sdk` (or any submodule, `from myvendor_sdk.X import …`) appears in **exactly this one file** under `src/code_analyzer/`. This is enforced by the AST gate in `tests/unit/test_imports.py`. See Step 4 below for the gate-extension task.

### Optional — `httpx.Client` injection seam

If your vendor's SDK accepts an injectable `httpx.Client`, follow the Anthropic pattern: accept an optional `httpx_client: httpx.Client | None = None` parameter on `__init__` and forward it to the SDK. This enables `respx`-based test mocking of your provider's HTTP traffic.

If your vendor's SDK doesn't expose this seam, that's fine — the Protocol does not mandate the parameter. Your tests will need a different mocking approach (e.g., monkey-patching the SDK's response method).

---

## Step 2 — Register in the factory and add settings

### 2a. Add a settings model for your provider

In `src/code_analyzer/config.py`, add a new Pydantic `BaseModel` for your provider-specific settings. Mirror the `AnthropicSettings` shape:

```python
class MyProviderSettings(BaseModel):
    model: str = "default-model-id"
    max_tokens: int = 4096
    api_key_env: str = "MYPROVIDER_API_KEY"
    # ... any other provider-specific fields (endpoint URL, OAuth2 client id env, etc.)
```

Then add the sub-model to `LLMConfig`:

```python
class LLMConfig(BaseModel):
    provider: str = "anthropic"
    temperature: float = 0.0
    anthropic: AnthropicSettings = Field(default_factory=AnthropicSettings)
    myprovider: MyProviderSettings = Field(default_factory=MyProviderSettings)  # ← NEW

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_fields(cls, data: Any) -> Any:
        # ... existing legacy-field migration is unchanged.
        # The migration only knows about Anthropic; your provider has no
        # legacy form to migrate.
        ...
```

### 2b. Add a dispatch entry to the factory

In `src/code_analyzer/llm/factory.py`:

```python
_VALID_PROVIDERS = frozenset({"anthropic", "myprovider"})  # ← add "myprovider"


def build_llm_provider(config: AppConfig) -> LLMProvider:
    name = config.llm.provider
    if name not in _VALID_PROVIDERS:
        ...

    if name == "anthropic":
        # ... existing Anthropic branch (unchanged) ...

    if name == "myprovider":   # ← NEW
        try:
            from code_analyzer.llm.providers.myprovider import MyProvider
        except ImportError as exc:
            raise RuntimeError(
                "Provider 'myprovider' is configured (via [llm].provider) but "
                "the 'myvendor-sdk' Python package is not installed. Install "
                "with: pip install 'code-analyzer[myprovider]' "
                "(or: uv add 'code-analyzer[myprovider]')."
            ) from exc
        return MyProvider(
            settings=config.llm.myprovider,
            cost_pricing=config.cost.pricing_for(config.llm.myprovider.model),
        )

    raise AssertionError(f"unreachable: provider {name!r} passed validation")
```

The lazy import (`from code_analyzer.llm.providers.myprovider import MyProvider` inside the function body) is the key correctness condition — it makes the optional dependency work cleanly. See [`research.md`](./research.md) §R0.3.

---

## Step 3 — Declare the optional dependency in `pyproject.toml`

Add a new entry under `[project.optional-dependencies]`:

```toml
[project.optional-dependencies]
anthropic = ["anthropic>=0.45.0"]
myprovider = ["myvendor-sdk>=1.0"]      # ← NEW
```

Now installation is selective:

```bash
# Install with only Anthropic support:
pip install 'code-analyzer[anthropic]'
uv add 'code-analyzer[anthropic]'

# Install with only MyProvider support:
pip install 'code-analyzer[myprovider]'
uv add 'code-analyzer[myprovider]'

# Install with both:
pip install 'code-analyzer[anthropic,myprovider]'
uv add 'code-analyzer[anthropic,myprovider]'

# Install with no provider SDKs (e.g., for development):
pip install '.'
# Configuring any provider will produce a startup error per FR-010 with
# the install command — see Constitution Principle X for the rationale.
```

---

## Step 4 — Extend the AST gate

In `tests/unit/test_imports.py`, append a rule for your provider's SDK to the per-rule list. The current code uses a small data structure that pairs a forbidden-imports set with an exclusion-paths set; your addition is one tuple:

```python
_RULES = [
    # Existing:
    (frozenset({"code_analyzer.graph.json_store", "code_analyzer.graph.neo4j_store"}),
     frozenset({_SRC_ROOT / "graph"}),
     "Hard Gate II: GraphStore boundary"),
    (frozenset({"anthropic"}),
     frozenset({_SRC_ROOT / "llm" / "providers" / "anthropic.py"}),
     "Strong Principle VIII: Anthropic SDK boundary"),
    # NEW:
    (frozenset({"myvendor_sdk"}),
     frozenset({_SRC_ROOT / "llm" / "providers" / "myprovider.py"}),
     "Strong Principle VIII: MyProvider SDK boundary"),
]
```

Run `pytest tests/unit/test_imports.py` to verify your new rule passes (the file you created in Step 1 imports the SDK, and no other source file does).

---

## Step 5 — Test

### 5a. Protocol conformance

Add a one-line assertion to `tests/unit/test_provider.py`:

```python
def test_myprovider_satisfies_protocol() -> None:
    from code_analyzer.llm.providers.myprovider import MyProvider
    assert isinstance(MyProvider(settings=..., cost_pricing=...), LLMProvider)
```

### 5b. Behavioural tests

Mirror the Anthropic provider's test file (`tests/unit/test_anthropic_provider.py`). At minimum cover:

- Happy-path `complete_with_tool` (mock returns valid tool input; provider returns the parsed model + correct metadata).
- Happy-path `complete_text` (mock returns a text response; provider returns text + metadata).
- Each error-mapping branch (network → `LLMConnectionError`, rate limit → `LLMRateLimitError`, auth → `LLMAuthError`, etc.).
- Cost computation: assert `metadata.cost_usd` is correct for known token counts and pricing.
- `prompt_version` round-trips through metadata.

Use whichever HTTP-mocking library is appropriate for your vendor's SDK (`respx` if your SDK uses `httpx`; otherwise the SDK's own test fixtures or `unittest.mock`).

### 5c. End-to-end smoke

Add a small integration test that runs the existing enricher → factory → MyProvider call path with a canned response, asserting the response flows back unchanged. The existing `with_echo_provider` fixture pattern (`tests/conftest.py`) is the template — replace `EchoProvider` with `MyProvider` configured for canned responses.

### 5d. Pipeline parity

Run the full pipeline against `multimodule-fixture` with `provider = "myprovider"` configured. The output should be syntactically the same as with Anthropic (the model output content will differ; the structure should not). This is the equivalent of SC-003 for your new provider.

---

## Step 6 — Documentation

### `config.toml.example`

Update `config.toml.example` at the repo root to add the new sub-table:

```toml
[llm]
provider = "anthropic"
temperature = 0.0

[llm.anthropic]
model = "claude-sonnet-4-5"
max_tokens = 4096
api_key_env = "ANTHROPIC_API_KEY"

# To use MyProvider instead, set provider = "myprovider" above and configure:
# [llm.myprovider]
# model = "default-model-id"
# max_tokens = 4096
# api_key_env = "MYPROVIDER_API_KEY"
```

### `README.md`

Add a row to the LLM-providers table documenting MyProvider's status (alpha, beta, production), its supported features, and the canonical `pip install` command.

### Per-feature quickstart (your feature's `quickstart.md`)

Document any provider-specific deployment concerns: credential rotation, OAuth2 token refresh cadence, regional endpoints, latency expectations, cost characteristics. Don't duplicate this guide; cross-reference it.

---

## Test-time provider (the EchoProvider pattern)

For tests that need a deterministic LLM stand-in (US2 acceptance — see `contracts/llm-provider.md`), the project provides `tests/_fixtures/echo_provider.py` and a pytest fixture `with_echo_provider`. This is the test-only mechanism for exercising the Protocol with a non-Anthropic implementation without shipping a real second provider.

**The mechanism**: a pytest fixture monkey-patches the factory's dispatch dictionary for the test's duration, registering `"echo"` as a valid provider name and binding it to `EchoProvider`. On teardown, the dispatch is restored to production (FR-016 acceptance scenario 4).

**When to use it**: when you want to test a generic `LLMProvider` consumer (the enricher, auditor, synthesizer, façade) without running a real LLM call and without depending on `respx` mocks of the Anthropic SDK. The EchoProvider returns canned responses with deterministic metadata, so tests can assert exact output.

**When NOT to use it**: when you want to test `AnthropicProvider`'s API mapping (use `respx` mocks of `https://api.anthropic.com` — the existing `mocked_llm_*` fixtures in `tests/conftest.py`).

The EchoProvider is **never importable** from production code paths and is **never registered** in the production factory's dispatch set (FR-016). It exists purely as a test fixture and lives outside `src/code_analyzer/` for exactly this reason.

---

## Common gotchas

### "My provider's SDK has different exception types — how do I map them?"

Catch the SDK's exception types in your provider's `_call_api` private helper and re-raise as the project's `LLM*Error` subclasses with the same metadata. Mirror `AnthropicProvider._call_api` (which catches `anthropic.APIConnectionError`, `anthropic.RateLimitError`, etc., and re-raises `LLMConnectionError`, `LLMRateLimitError`, etc.). Pipeline code never sees the SDK's exception types.

### "Can I add new fields to `LLMCallMetadata` for my provider?"

No — that's a behaviour-changing modification to the contract and would affect every consumer. If your provider has metadata that doesn't fit the existing fields, raise it as a follow-up issue and discuss the schema evolution. For Feature 003 specifically, OAuth2 token refresh metrics belong in a separate structured-log event, not in `LLMCallMetadata`.

### "Can I have my provider depend on a service that requires startup-time initialization (e.g., OAuth2 token cache)?"

Yes — the constructor is the right place. Initialize state in `__init__`. The factory constructs the provider once per `LLMClient` lifetime (today: once per CLI command invocation, since each CLI command constructs its own `LLMClient`). For long-running scenarios where the provider should outlive a single command invocation, that's a future architectural concern not in scope here.

### "What about retry / backoff?"

Implement provider-specific retry inside your provider. The Protocol doesn't dictate retry semantics; it only requires that the methods either return successfully or raise from the documented exception hierarchy. Today's `AnthropicProvider` retries once on `ValidationError` for `complete_with_tool` (preserving 001 semantics); your provider follows whatever retry discipline your vendor SDK suggests.

### "Can I add a `register_provider` API for plugin discovery?"

No — FR-016 explicitly forbids exposing a public `register_provider`-style API. The dispatch set is closed by design. Test-time extension via monkey-patching is the only mechanism. This is a deliberate constraint to keep the factory's behavior auditable in production deployments.

---

## Reference: the Feature 002 acceptance pattern

Feature 002's acceptance gate exercised this entire recipe at controlled scale using `EchoProvider` instead of a real provider — the test fixture proves the abstraction works end-to-end without committing to any real second integration. When you're confident your new provider builds and passes tests, run the equivalent acceptance gate at integration scale:

1. SC-001 — full test suite passes (with your new provider's tests added).
2. SC-002 — extended AST gate confirms your SDK is imported in exactly one file.
3. SC-003 — full pipeline runs end-to-end against `multimodule-fixture`.
4. SC-004 — re-running enrich produces zero LLM calls (idempotency).
5. SC-005 — adding your provider modified ≤3 production locations (your provider module, factory dispatch, pyproject.toml extras).
6. SC-006 — installing without your provider's extra produces the prescribed startup error.
7. SC-007 — every existing import of `LLMClient`, `LLMCallMetadata`, exception classes still resolves.

If all seven pass, your provider is shipped.
