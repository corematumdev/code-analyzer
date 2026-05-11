# Contract: `LLMClient` (post-refactor façade)

**Module**: `src/code_analyzer/llm/client.py`
**Plan**: [../plan.md](../plan.md) | **Provider contract**: [llm-provider.md](./llm-provider.md)

**Constitutional principles**: II (Backend Abstraction Discipline, Hard Gate), VIII (Single Integration Points, Strong)

**Permanent until removed by a separate follow-up issue.** Removal of the façade — migrating callers to depend on `LLMProvider` directly — is explicitly deferred per `spec.md` Out of Scope (lines 551–553) and is **not** part of Feature 002.

---

## Purpose

`LLMClient` is the backward-compatibility façade for code that pre-dates the `LLMProvider` Protocol. It holds an `LLMProvider` instance constructed via `build_llm_provider(config)` and forwards both methods (`complete_with_tool`, `complete_text`) to that provider with byte-identical signatures and return types.

Before the refactor: `LLMClient` was the single concrete integration point for the Anthropic API.

After the refactor: `LLMClient` is a thin shim. Its public interface is unchanged so every existing caller (enricher, auditor, synthesizer, every CLI command) continues to work without modification. The abstraction discipline now lives one level deeper, in the Protocol and factory.

The façade is permanent within Feature 002. It exists to keep the diff localized — every existing call site uses `LLMClient`, and migrating them all to construct `LLMProvider` directly via the factory is a separate cleanup that doesn't fit Feature 002's "single architectural change with zero behavior change" framing.

---

## Interface (unchanged from pre-refactor)

```python
class LLMClient:
    def __init__(
        self,
        config: LLMConfig,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None: ...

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

**Constructor parameters: identical to pre-refactor.** Three args, same names, same types, same defaults. Existing callers do not change.

---

## Delegation contract

The façade implementation is essentially three lines per method:

```python
class LLMClient:
    def __init__(
        self,
        config: LLMConfig,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None:
        # Construct an AppConfig-like view internally so build_llm_provider
        # can read it. (config: LLMConfig is the per-section sub-model; the
        # façade either receives the full AppConfig OR composes one — the
        # exact shape is finalized at task time. The constraint here is the
        # public signature, not the internal mechanism.)
        from code_analyzer.llm.factory import build_llm_provider

        # Construct the provider via the factory.
        # If the provider is "anthropic", forward httpx_client.
        # If the provider is something else, ignore httpx_client (the Protocol
        # does not mandate it).
        ...
        self._provider: LLMProvider = ...

    def complete_with_tool(self, *args, **kwargs):
        return self._provider.complete_with_tool(*args, **kwargs)

    def complete_text(self, *args, **kwargs):
        return self._provider.complete_text(*args, **kwargs)
```

The actual constructor logic is finalized at task time — the precise mechanism for "construct the provider with httpx_client when the provider is Anthropic" is small but has implementation choices (does the factory accept `httpx_client`? does the façade construct the provider directly bypassing the factory? etc.). The contract here is:

1. **Public signature is unchanged.** `(config, cost_pricing, httpx_client=None)`.
2. **`httpx_client` is forwarded to `AnthropicProvider` when applicable.** Whether forwarded via the factory or via direct construction is an implementation detail; the verifiable property is that `LLMClient(..., httpx_client=mock).complete_with_tool(...)` produces the same SDK calls as today's `LLMClient(..., httpx_client=mock)` does (SC-008).
3. **The two methods delegate to the held provider.** No additional logic, no transformation, no caching. Forwarding is one-line.

The simplest implementation that satisfies all three properties: have the factory accept an optional `httpx_client` parameter that it forwards to providers that support it. The factory ignores it for providers that don't. This keeps the façade truly thin and reuses the factory's lazy-import discipline.

---

## What the façade does NOT do

- It does not maintain its own state beyond holding the `LLMProvider` instance.
- It does not transform method arguments or return values.
- It does not implement retry, fallback, or circuit-breaking. (These live in the provider, where they belong.)
- It does not log. (The provider logs.)
- It does not catch and re-raise exceptions. (The provider raises directly; exceptions propagate through the façade unchanged.)
- It does not emit `DeprecationWarning`. The façade is permanent within Feature 002 (per `spec.md` Out of Scope line 565–568); emitting a deprecation warning before there is a removal plan would be premature and confusing.

---

## Backward-compat re-exports

The post-refactor `client.py` re-exports `LLMCallMetadata` and the seven exception classes (now living in `llm/types.py`) so that any caller using `from code_analyzer.llm.client import LLMCallMetadata` (or any of the exceptions) continues to resolve unchanged. See `data-model.md` §3 for the import diff.

---

## Test obligations

The façade's correctness is exercised by:

1. **All 24 tests in `tests/unit/test_llm_client.py` pass unchanged.** This is the primary acceptance criterion — the façade preserves every behavioral characteristic of pre-refactor `LLMClient`.
2. **`tests/integration/test_multimodule_fixture.py` runs unchanged and produces byte-identical output** (SC-003).
3. **`httpx.Client` injection seam works end-to-end** (SC-008): a test constructs `LLMClient(..., httpx_client=mock_client)` and asserts that the mocked client intercepts the underlying provider's HTTP traffic.

No new test file is created specifically for the façade — its correctness is verified through the unchanged behavior of every test that exercises it.

---

## Removal path (out of scope here, recorded for the follow-up issue)

The follow-up issue (not Feature 002) will:

1. Migrate every `LLMClient(...)` construction site in pipeline code to `build_llm_provider(config)` followed by direct calls on the returned `LLMProvider`.
2. Audit imports of `LLMClient` and replace with `LLMProvider` type hints.
3. Delete `src/code_analyzer/llm/client.py`.
4. Update `data-model.md` and this contract to mark the façade removed.

The migration is mechanical (sed-style) and the correctness verification is identical to Feature 002 (SC-001 + SC-003 + SC-007). It does NOT belong in Feature 002 because it would inflate the diff scope by ~12 call sites and increase review risk for no architectural payoff — the abstraction discipline is achieved by the Protocol and factory, regardless of whether callers go through the façade or use the Protocol directly.

The façade-removal issue MAY ship in any subsequent feature, but is most naturally bundled with a feature that already touches every caller (e.g., when a new provider is added and the diff already crosses the call sites). Until then, the façade stays.
