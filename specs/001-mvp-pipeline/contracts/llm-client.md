# Contract: `LLMClient` (Anthropic adapter)

> **Superseded for Feature 002 onward** by [`specs/002-llm-provider-abstraction/contracts/llm-provider.md`](../../002-llm-provider-abstraction/contracts/llm-provider.md) and [`contracts/llm-client-facade.md`](../../002-llm-provider-abstraction/contracts/llm-client-facade.md). The pre-refactor contract recorded below remains the authoritative description of behavior at the 001-mvp-pipeline acceptance gate; the post-refactor world (provider-neutral `LLMProvider` Protocol + `AnthropicProvider` concrete implementation + `LLMClient` thin façade) is documented in the Feature 002 contracts.

**Module**: `src/code_analyzer/llm/client.py` | **Plan**: [../plan.md](../plan.md)
**Constitutional Principle**: VIII (Single Integration Points)

## Purpose

`LLMClient` is the single integration point for the Anthropic LLM. Every LLM call in the analyzer goes through this class; no other module imports the `anthropic` SDK. This satisfies Constitution Principle VIII and gives a clean test seam (the SDK's HTTP layer is mocked via `respx` at the `LLMClient` level).

The class supports two call patterns:
- **Tool-use with structured output** (`complete_with_tool`) for enrichment (`submit_method_spec`) and audit (`submit_audit_result`). Forces the model to call a named tool whose `input_schema` is the Pydantic model's JSON Schema.
- **Free-form text completion** (`complete_text`) for synthesis prompts (which produce Markdown, not structured objects).

Both return a tuple of `(response, metadata)` where the metadata carries the canonical telemetry fields per build prompt §6.9 (model, prompt tokens, response tokens, latency, estimated cost, request id).

## Interface

```python
class LLMCallMetadata(pydantic.BaseModel):
    model: str                      # e.g., "claude-sonnet-4-5"
    tokens_prompt: int
    tokens_response: int
    latency_ms: int
    cost_usd: float                 # computed at call time from cost.pricing config
    request_id: str | None          # Anthropic's request id, when available
    prompt_version: str             # versioned prompt template id passed by the caller
    cache_hit: bool                 # always False for LLMClient calls; True only on store-cache hits

class LLMClient:
    def __init__(
        self,
        config: LLMConfig,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None:
        """Construct the client. The optional httpx_client argument lets
        tests inject a respx-mocked client. In production this is None and
        the Anthropic SDK creates its own httpx.Client."""

    def complete_with_tool(
        self,
        system: str,
        user: str,
        tool_name: str,                 # e.g., "submit_method_spec" or "submit_audit_result"
        tool_input_schema: dict,        # typically Pydantic.model_json_schema()
        response_model: type[T],
        prompt_version: str,
    ) -> tuple[T, LLMCallMetadata]:
        """Force the model to call the named tool. Parse the tool input
        as response_model. Returns (parsed_response, metadata)."""

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]:
        """Free-form text completion. Used for synthesis. Returns
        (text, metadata)."""
```

## Semantics

### Tool-use mechanics (`complete_with_tool`)

The implementation calls `client.messages.create(...)` with:
- `system` as a top-level parameter,
- a single `user` message with the user content,
- `tools=[{"name": tool_name, "input_schema": tool_input_schema}]`,
- `tool_choice={"type": "tool", "name": tool_name}` to force the model to call the tool,
- `temperature=0.0` (always),
- `max_tokens` from the config.

After the model responds, the implementation extracts the `tool_use` content block from the response, parses its `input` as `response_model.model_validate(tool_use_block.input)`, and returns the parsed object.

### Retry-on-validation-failure

If `response_model.model_validate(...)` raises `ValidationError`, the implementation retries **once** with a follow-up user turn whose content is the validation error message:

```
Your previous response could not be parsed as the required schema.
The validation error was:
{error.json()}

Please call the {tool_name} tool again with valid arguments.
```

If the retry also fails, raise `LLMSchemaValidationError` carrying both the original and retry errors. **No silent fallback** — an unrecoverable validation failure is a real bug and must surface (Constitution Principle X).

### Free-form text (`complete_text`)

Same shape but without `tools` / `tool_choice`. The response is `response.content[0].text`. Used for synthesis prompts that produce Markdown.

### Telemetry

Every call records:
- Start time (for `latency_ms`).
- Token counts (from `response.usage`).
- Cost computed as `(input_tokens × pricing.input_per_million / 1e6) + (output_tokens × pricing.output_per_million / 1e6)`.
- The Anthropic request id from response headers when available.

The metadata is logged via `structlog` under the appropriate event key (`enrichment.method.llm_call.completed`, `audit.method.llm_call.completed`, `synthesis.class.completed`, etc. — research.md §11) and emitted to the cost tracker.

### Model identifier

The configured model (default `claude-sonnet-4-5`) is read from `config.toml` `[llm.model]`. The client does NOT silently switch models if the configured one is deprecated (Constitution Principle X). On a model-deprecation error from the API, the client raises `LLMModelDeprecatedError` with the API's deprecation message, so the user can update config.toml deliberately.

### Constructor injection

The optional `httpx_client` parameter exists so tests can inject a `respx`-mocked client (`respx.mock(base_url="https://api.anthropic.com")`). In production, `httpx_client=None` lets the Anthropic SDK manage its own client.

## Error contract

| Operation | Error | When raised |
|---|---|---|
| any | `LLMConnectionError` | network failure, timeout |
| any | `LLMRateLimitError` | 429 from Anthropic; carries the suggested retry-after duration |
| any | `LLMAuthError` | 401/403 from Anthropic |
| any | `LLMModelDeprecatedError` | API returns a deprecation error for the configured model |
| `complete_with_tool` | `LLMSchemaValidationError` | response can't be parsed as `response_model` after one retry |
| any | `LLMUnexpectedError` | wraps any other unexpected exception with full context |

All errors carry `LLMCallMetadata` (when available) so the cost tracker can record the partial call.

## Test obligations

**Unit tests** (in `tests/unit/test_llm_client.py`):
- `complete_with_tool` happy path: `respx` mock returns valid `tool_use` content; client returns the parsed `MethodSpec` and accurate metadata.
- `complete_text` happy path: mock returns a text response; client returns `(text, metadata)`.
- Retry-on-validation-failure: mock returns invalid `tool_use.input` first, valid second; client succeeds and metadata records the retry.
- Retry-then-fail: mock returns invalid input twice; client raises `LLMSchemaValidationError`.
- Model deprecation: mock returns Anthropic's deprecation error code; client raises `LLMModelDeprecatedError`.
- Rate limit: mock returns 429; client raises `LLMRateLimitError`.
- Cost computation: assert `cost_usd` is computed correctly for a known token count and pricing.
- `prompt_version` is passed through to metadata.

**Mock fixtures** (in `tests/conftest.py`, per build prompt §7.4):
- `mocked_llm_enrichment` — returns a `tool_use` response invoking `submit_method_spec` with valid `MethodSpec` JSON. Generates the spec dynamically from the request so `method_fqn` matches what was requested. Tracks request count.
- `mocked_llm_audit` — returns a `tool_use` response invoking `submit_audit_result` with `accurate: true` by default. Parameter `failure_rate` lets tests inject failures.
- `mocked_llm_synthesis` — returns a text completion containing valid Markdown. Generates dynamically from the request to ensure FQN references match.

All three fixtures use `respx.mock(base_url="https://api.anthropic.com")` and pass-through any unmocked URLs. They are activated per-test by including the fixture name in the test signature.
