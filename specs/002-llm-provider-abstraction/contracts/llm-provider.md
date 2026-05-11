# Contract: `LLMProvider` Protocol + `AnthropicProvider` + `build_llm_provider`

**Modules**:
- `src/code_analyzer/llm/provider.py` (Protocol)
- `src/code_analyzer/llm/providers/anthropic.py` (`AnthropicProvider`)
- `src/code_analyzer/llm/factory.py` (`build_llm_provider`)
- `src/code_analyzer/llm/types.py` (`LLMCallMetadata` + 7 exception classes)

**Plan**: [../plan.md](../plan.md) | **Data model**: [../data-model.md](../data-model.md)

**Constitutional principles**: II (Backend Abstraction Discipline, Hard Gate), VIII (Single Integration Points, Strong), X (Error Transparency, Strong)

**Supersedes for Feature 002 onward**: [`specs/001-mvp-pipeline/contracts/llm-client.md`](../../001-mvp-pipeline/contracts/llm-client.md). The pre-refactor contract recorded there remains the authoritative description of behavior at the 001-mvp-pipeline acceptance gate; this document supersedes it for the post-refactor world. See `contracts/llm-client-facade.md` for the façade-side contract.

---

## Purpose

`LLMProvider` is the abstract integration boundary for any LLM API. Pipeline code (enricher, auditor, synthesizer, every CLI command) accesses LLMs through this Protocol — directly via `LLMProvider` for new code, or transparently via the `LLMClient` façade for pre-refactor code (the façade holds an `LLMProvider` instance internally).

The Protocol defines two methods, both unchanged in semantics from today's `LLMClient`:

- **Tool-use with structured output** (`complete_with_tool`) — used by enrichment (`submit_method_spec`) and audit (`submit_audit_result`). Forces the model to call a named tool whose `input_schema` is a Pydantic model's JSON schema; parses the tool input back into the model.
- **Free-form text completion** (`complete_text`) — used by synthesis prompts that produce Markdown.

Both return `(response, LLMCallMetadata)` where the metadata carries the canonical telemetry fields (model, prompt tokens, response tokens, latency, estimated cost, request id, prompt_version, cache_hit).

The first concrete implementation is `AnthropicProvider`, which preserves every behavioral characteristic of today's `LLMClient` byte-for-byte (FR-013, SC-001, SC-003, SC-008). `build_llm_provider(config)` is the factory that selects the implementation; it is the only module in the codebase permitted to import concrete provider classes (Constitution Principle VIII).

---

## Interface

### `LLMProvider` Protocol

```python
@runtime_checkable
class LLMProvider(Protocol):
    def complete_with_tool(
        self,
        system: str,
        user: str,
        tool_name: str,
        tool_input_schema: dict[str, Any],
        response_model: type[T],
        prompt_version: str,
    ) -> tuple[T, LLMCallMetadata]: ...

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]: ...
```

`T = TypeVar("T", bound=BaseModel)` — module-scoped generic. Method shapes are byte-identical to today's `LLMClient` public methods. See `data-model.md` §1 for the full definition with imports.

### `AnthropicProvider`

```python
class AnthropicProvider:
    def __init__(
        self,
        settings: AnthropicSettings,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None: ...

    def complete_with_tool(self, ...) -> tuple[T, LLMCallMetadata]: ...
    def complete_text(self, ...) -> tuple[str, LLMCallMetadata]: ...
```

`AnthropicSettings` carries `model`, `max_tokens`, `api_key_env`. `CostPricing` is the per-model pricing entry (USD per million tokens, input/output). `httpx_client` is the `respx`-mocking injection seam (FR-003) — semantics identical to today's `LLMClient.__init__(httpx_client=…)`.

### `build_llm_provider`

```python
def build_llm_provider(config: AppConfig) -> LLMProvider:
    """Construct the LLMProvider selected by config.llm.provider.

    Raises:
        ValueError: If config.llm.provider is not in the closed dispatch set.
        RuntimeError: If the configured provider's vendor SDK is not installed
            (the message names the missing extra and the install command).
    """
```

The dispatch is a closed set (`_VALID_PROVIDERS = frozenset({"anthropic"})`) per FR-016. Tests extend the dispatch via the `with_echo_provider` pytest fixture (see `tests/conftest.py`); production code never extends it at runtime.

---

## Semantics — `AnthropicProvider`

### Tool-use mechanics (`complete_with_tool`)

Identical to today's `LLMClient.complete_with_tool` (see `001-mvp-pipeline/contracts/llm-client.md` § "Tool-use mechanics" for the reference description). For brevity, the canonical reference is preserved there; this document records only the changes vs. that contract:

**Changes vs. 001 contract**: None functional. The implementation lives in `AnthropicProvider._call_api`, `AnthropicProvider._extract_tool_block`, `AnthropicProvider._extract_text`, and `AnthropicProvider._build_metadata` — all moved verbatim from today's `LLMClient` private methods. The constructor's `settings: AnthropicSettings` parameter replaces today's `config: LLMConfig` parameter (the relevant fields — `model`, `max_tokens`, `api_key_env` — are now under `settings` rather than directly under `config`).

### Retry-on-validation-failure

Identical to today's behavior. If `response_model.model_validate(...)` raises `ValidationError`, the implementation retries once with a follow-up user turn whose content is the validation error message:

```text
Your previous response could not be parsed as the required schema.
The validation error was:
{error.json()}

Please call the {tool_name} tool again with valid arguments.
```

If the retry also fails, raise `LLMSchemaValidationError` carrying both the original and retry errors. **No silent fallback** (Constitution Principle X).

### Free-form text (`complete_text`)

Identical to today: same `client.messages.create(...)` shape without `tools` / `tool_choice`; response is `response.content[0].text`.

### Telemetry (`LLMCallMetadata`)

Field shape preserved byte-identical:

| Field | Type | Source |
|---|---|---|
| `model` | `str` | `response.model` |
| `tokens_prompt` | `int` | `response.usage.input_tokens` (+ retry tokens accumulated for cost reporting) |
| `tokens_response` | `int` | `response.usage.output_tokens` (+ retry tokens) |
| `latency_ms` | `int` | wall clock from start of call to response receipt |
| `cost_usd` | `float` | `(prompt × pricing.input_per_million + response × pricing.output_per_million) / 1e6` |
| `request_id` | `str \| None` | `response.id` (Anthropic request id) |
| `prompt_version` | `str` | passed in by caller |
| `cache_hit` | `bool` | always `False` for provider calls; `True` only on store-cache hits |

### Model identifier

The configured model (`config.llm.anthropic.model`, defaulting to `"claude-sonnet-4-5"`) is read on each call via `self._settings.model`. The provider does NOT silently switch models; on the API's deprecation error code, it raises `LLMModelDeprecatedError` carrying the API's deprecation message (Principle X).

### Constructor injection

The optional `httpx_client` parameter exists so tests inject a `respx`-mocked client. In production, `httpx_client=None` lets the Anthropic SDK manage its own client. The implementation passes the injected client through to `anthropic.Anthropic(http_client=httpx_client, max_retries=0)`. **All existing `respx`-based tests continue to work without modification** because the mock target URL (`https://api.anthropic.com`) and the call shape (`client.messages.create(...)`) are unchanged (R5).

---

## Semantics — `build_llm_provider`

### Dispatch

```python
_VALID_PROVIDERS = frozenset({"anthropic"})

def build_llm_provider(config: AppConfig) -> LLMProvider:
    name = config.llm.provider
    if name not in _VALID_PROVIDERS:
        raise ValueError(f"Unknown LLM provider {name!r}. ...")
    if name == "anthropic":
        try:
            from code_analyzer.llm.providers.anthropic import AnthropicProvider
        except ImportError as exc:
            raise RuntimeError("Provider 'anthropic' is configured ... [install command] ...") from exc
        return AnthropicProvider(
            settings=config.llm.anthropic,
            cost_pricing=config.cost.pricing_for(config.llm.anthropic.model),
        )
    # Feature 003 will add: if name == "gateway": ... (no code here yet)
```

### Closed dispatch (FR-016)

The production `_VALID_PROVIDERS` set contains exactly the providers shipped under `src/code_analyzer/llm/providers/`. The factory does **not** expose a public `register_provider`-style API — extending the dispatch at runtime is reserved for tests via monkeypatch (see `tests/conftest.py::with_echo_provider`). After every test that uses the fixture, teardown restores `_VALID_PROVIDERS` to production shape; the factory's behavior in production deployments is unchanged.

### Lazy imports (R0.3, FR-014)

The module-level imports of `factory.py` MUST NOT include any concrete provider class. The `AnthropicProvider` import lives inside the `if name == "anthropic":` branch. Verification: AST inspection of `factory.py` (extending `tests/unit/test_imports.py` to also assert that `factory.py`'s top-level imports do not match `code_analyzer.llm.providers.*` or `anthropic`).

### Error contract

| Condition | Exception | Message obligation |
|---|---|---|
| `config.llm.provider` not in dispatch set | `ValueError` | Names the unknown value; lists valid providers. Mirrors `build_graph_store`. |
| Provider's SDK not importable in active env | `RuntimeError` (chained from `ImportError`) | Names the provider, the missing package, the `[anthropic]` extra, and BOTH the `pip install '.[anthropic]'` and `uv add 'code-analyzer[anthropic]'` commands. |

Both errors are loud, named, and actionable per Constitution Principle X.

---

## Error contract — call methods (preserved from 001 contract)

| Operation | Exception | When raised |
|---|---|---|
| any | `LLMConnectionError` | network failure, timeout |
| any | `LLMRateLimitError` | 429 from Anthropic; carries `retry_after` |
| any | `LLMAuthError` | 401 / 403 from Anthropic |
| any | `LLMModelDeprecatedError` | API returns a deprecation error for the configured model |
| `complete_with_tool` | `LLMSchemaValidationError` | response can't be parsed as `response_model` after one retry |
| any | `LLMUnexpectedError` | wraps any other unexpected exception with full context |

All exceptions carry `LLMCallMetadata` (when available) so the cost tracker can record partial calls. **Class identities preserved** (FR-013): every exception type currently raised by `LLMClient` is raised under the post-refactor façade with identical class identity, message format, and attached metadata semantics. Existing `tests/unit/test_llm_client.py` runs unchanged.

---

## Test obligations

### Unit tests for the Protocol — Test category "Protocol conformance"

- `LLMProvider` is importable: `from code_analyzer.llm.provider import LLMProvider` succeeds.
- `AnthropicProvider` satisfies the Protocol at runtime: `isinstance(AnthropicProvider(...), LLMProvider)` returns `True`.
- `EchoProvider` (test fixture) satisfies the Protocol at runtime: `isinstance(EchoProvider(), LLMProvider)` returns `True`. **This is the test that proves the abstraction generalizes beyond Anthropic.**
- The `@runtime_checkable` decorator is present on the Protocol declaration (introspectable via `LLMProvider.__protocol__` attributes).

### Unit tests for `AnthropicProvider` — Test categories "Protocol conformance" + "httpx.Client seam preservation" + "Exception-contract preservation"

- All happy-path and error-path tests from `tests/unit/test_llm_client.py` continue to pass unchanged after the refactor (existing 24 tests; SC-001).
- New test asserting injected `httpx.Client` is forwarded end-to-end through the façade → provider chain (`test_anthropic_provider_respects_injected_client`).
- New test asserting `respx` mocking continues to intercept calls at the same URL (`https://api.anthropic.com`).

### Unit tests for `build_llm_provider` — Test category "Factory dispatch"

- Happy path: `provider = "anthropic"` returns an `AnthropicProvider` instance.
- Unknown-provider error: `provider = "nonsense"` raises `ValueError` with a message naming `"nonsense"` and listing valid providers.
- Missing-extra error: simulated via `monkeypatch.setattr` to make `code_analyzer.llm.providers.anthropic` raise `ImportError` on import; assert `RuntimeError` with the prescribed message.
- Closed dispatch: assert `_VALID_PROVIDERS == frozenset({"anthropic"})` exactly (FR-016).
- Lazy import semantics: assert that `import code_analyzer.llm.factory` does NOT trigger `import anthropic` (verified by checking `sys.modules` before/after the import).

### Unit tests for the EchoProvider extension path — Test category "EchoProvider end-to-end"

The `with_echo_provider` fixture is exercised by tests covering US2's five acceptance scenarios:

1. Adding `tests/_fixtures/echo_provider.py` plus the fixture registration causes no production-source modification (asserted by checking the diff scope).
2. With the fixture active, `provider = "echo"` selects `EchoProvider` via the factory.
3. An enrichment-style flow runs through `LLMClient` → factory → `EchoProvider` → canned response → unchanged caller path. The canned response is returned to the caller bytes-identical to what the test passed in.
4. After the fixture's teardown, the dispatch dictionary contains only production providers — `_VALID_PROVIDERS == frozenset({"anthropic"})` and `build_llm_provider({"echo"})` raises `ValueError`.
5. Unknown-provider error fires correctly when `provider` is set to a value not in the (test-time) dispatch set.

---

## Behavioral preservation guarantees (refactor-specific)

The following properties are inviolate; any task that breaks them is wrong:

| Guarantee | Verification |
|---|---|
| Every existing call site of `LLMClient`, `LLMCallMetadata`, the seven exceptions resolves with its existing import path. | SC-007; existing tests pass without import changes. |
| `complete_with_tool` and `complete_text` produce byte-identical `LLMCallMetadata` for byte-identical inputs (modulo timestamps). | SC-003; integration test on `multimodule-fixture` compares output bytes pre- vs. post-refactor. |
| `respx`-based tests continue to mock at the same boundary (`base_url="https://api.anthropic.com"`). | SC-008; `mocked_llm_enrichment`, `mocked_llm_audit`, `mocked_llm_synthesis` fixtures unchanged. |
| Exception class identity preserved across the relocation. | FR-013; `assert isinstance(raised, LLMConnectionError)` still works against the post-refactor `client.py` re-exports. |
| Re-running `enrich` against an unchanged scan output produces zero LLM calls. | SC-004; idempotency test on `multimodule-fixture`. |
| Hard Gate IV (content addressing) preserved: spec hashes, summary hashes, prompt versions unchanged. | R6; smoke test re-runs enrich on a pre-refactor scan and asserts 100% cache hits. |

---

## Out of scope for this contract

- Streaming responses (deferred per `spec.md` Out-of-Scope).
- A second concrete production provider (Feature 003).
- Removing the `LLMClient` façade (deferred to a follow-up issue).
- New telemetry fields on `LLMCallMetadata` (none added).
- New exception classes (none added; the seven existing classes preserved verbatim).
