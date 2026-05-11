# Phase 1 Data Model: LLM Provider Abstraction

**Feature**: 002-llm-provider-abstraction | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

This is a refactor; the public data model is mostly preservation-focused. This document records:

- Exact shape of each new or relocated entity (Protocol, Provider class, façade, types module, config models, factory, fixtures).
- Preservation guarantees for every relocated symbol (re-export paths so existing imports continue to resolve).
- Configuration migration semantics, with worked examples for every supported channel and combination.

The document deliberately focuses on shapes and contracts. Algorithmic behavior — retry logic, error mapping, tool-use mechanics — lives in `contracts/llm-provider.md`; this file captures only the structural surface.

---

## 1. `LLMProvider` Protocol — `src/code_analyzer/llm/provider.py`

**Status: NEW.**

```python
from __future__ import annotations

from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from code_analyzer.llm.types import LLMCallMetadata

T = TypeVar("T", bound=BaseModel)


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

**Decorator: `@runtime_checkable`.** Decision per research.md §R0.4. Enables `isinstance(provider, LLMProvider)` for the runtime-conformance tests in `test_provider.py`. The well-known limitation (only method *names* are checked, not signatures) is mitigated by behavioural call-tests; see `contracts/llm-provider.md` for the full test obligation.

**Generic-T treatment.** Identical to today's `LLMClient.complete_with_tool` — `T = TypeVar("T", bound=BaseModel)` lives at module scope; both `complete_with_tool`'s `response_model: type[T]` parameter and its `tuple[T, LLMCallMetadata]` return type are tied to the same `T`. Callers (enricher, auditor) pass concrete Pydantic model classes (e.g., `MethodSpec`) and receive instances of those classes back.

**No SDK-specific types.** The Protocol's surface carries only stdlib/Pydantic types and project-neutral types (`LLMCallMetadata`). No `anthropic.types.*`, no `openai.*`, no `httpx.Response`. This is what enables future providers to satisfy the boundary without forcing pipeline-side type changes.

---

## 2. `AnthropicProvider` — `src/code_analyzer/llm/providers/anthropic.py`

**Status: NEW (logic relocated from today's `LLMClient`).**

```python
from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any, TypeVar, cast

import anthropic                 # ← only file in src/code_analyzer/ permitted to import this
import structlog
from pydantic import BaseModel, ValidationError

from code_analyzer.llm.types import (
    LLMAuthError,
    LLMCallMetadata,
    LLMConnectionError,
    LLMModelDeprecatedError,
    LLMRateLimitError,
    LLMSchemaValidationError,
    LLMUnexpectedError,
)
from code_analyzer.logging_events import (
    EVENT_ENRICHMENT_METHOD_LLM_CALL_RETRIED,
    EVENT_ERROR_LLM_AUTH,
    EVENT_ERROR_LLM_MODEL_DEPRECATED,
    EVENT_ERROR_LLM_RATE_LIMIT,
    EVENT_ERROR_LLM_VALIDATION_FAILURE,
)

if TYPE_CHECKING:
    import httpx

    from code_analyzer.config import AnthropicSettings, CostPricing

T = TypeVar("T", bound=BaseModel)


class AnthropicProvider:
    """Concrete LLMProvider implementation for the Anthropic API.

    The only source file in src/code_analyzer/ that imports the `anthropic`
    SDK (Constitution Principle VIII; AST gate enforces this).
    """

    def __init__(
        self,
        settings: AnthropicSettings,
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

**Constructor parameters.** Three args, all explicit:
- `settings: AnthropicSettings` — the per-provider config sub-model (carries `model`, `max_tokens`, `api_key_env`).
- `cost_pricing: CostPricing` — the model-specific pricing entry, looked up by the factory via `config.cost.pricing_for(settings.model)`.
- `httpx_client: httpx.Client | None = None` — the `respx`-injection seam (FR-003). Same semantics as today's `LLMClient.__init__`: `None` lets the SDK manage its own client; a non-None value is passed to `anthropic.Anthropic(http_client=…, max_retries=0)` exactly as today.

**Instance state.** `self._settings: AnthropicSettings`, `self._pricing: CostPricing`, `self._client: anthropic.Anthropic`. No other state. The tool-use mechanics, retry logic, error mapping, and metadata construction are private helpers on the class — moved verbatim from today's `LLMClient` private methods (`_call_api`, `_extract_tool_block`, `_extract_text`, `_build_metadata`, `_compute_cost`, `_extract_retry_after`).

**Class identity preservation.** Every exception currently raised by today's `LLMClient` is raised by the post-refactor `AnthropicProvider` with identical class identity (FR-013): `LLMConnectionError`, `LLMRateLimitError` (with `retry_after`), `LLMAuthError`, `LLMModelDeprecatedError`, `LLMSchemaValidationError` (with `original_error` + `retry_error` + `metadata`), `LLMUnexpectedError` (with `cause`). All seven now live in `code_analyzer.llm.types` (see §4) but are re-exported from `code_analyzer.llm` for backward compatibility.

---

## 3. `LLMClient` (façade) — `src/code_analyzer/llm/client.py`

**Status: REFACTORED. Public interface unchanged.**

```python
from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar, cast

from pydantic import BaseModel

# Backward-compat re-exports so existing imports continue to resolve:
from code_analyzer.llm.types import (  # noqa: F401  (intentional re-exports)
    LLMAuthError,
    LLMCallMetadata,
    LLMConnectionError,
    LLMError,
    LLMModelDeprecatedError,
    LLMRateLimitError,
    LLMSchemaValidationError,
    LLMUnexpectedError,
)

if TYPE_CHECKING:
    import httpx

    from code_analyzer.config import CostPricing, LLMConfig
    from code_analyzer.llm.provider import LLMProvider

T = TypeVar("T", bound=BaseModel)


class LLMClient:
    """Backward-compatible façade over an LLMProvider instance.

    Holds an LLMProvider constructed via build_llm_provider(config); delegates
    both methods. Public method signatures and constructor parameters are
    unchanged from the pre-refactor version — every existing caller continues
    to work without modification (FR-006, SC-001, SC-007).

    Removal of the façade is explicitly deferred to a follow-up issue (out of
    scope for Feature 002).
    """

    def __init__(
        self,
        config: LLMConfig,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None:
        # Constructs the provider via the factory; forwards httpx_client.
        ...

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

**Constructor signature: identical to pre-refactor.** Three args (`config`, `cost_pricing`, `httpx_client=None`). Takes `LLMConfig` (not `AnthropicSettings`) because the façade must work for any provider, not just Anthropic — internally it calls `build_llm_provider(config)` and the factory is responsible for unpacking the right sub-model.

**`httpx_client` forwarding.** When the façade is constructed for the Anthropic provider, the `httpx_client` parameter is passed through to `AnthropicProvider.__init__(httpx_client=httpx_client)`. For non-Anthropic providers, the parameter is currently unused (the Protocol does not mandate it); future providers may forward it to their own equivalent test seam if applicable. This satisfies FR-003 / SC-008 and preserves all existing `respx`-based tests.

**Forwarding implementation.** `complete_with_tool` and `complete_text` simply call the equivalent provider method with the same args and return the same result. No additional logic.

**Backward-compat re-exports.** `LLMCallMetadata` and the seven exception classes are re-exported from this module (via `from code_analyzer.llm.types import …`) so that callers using `from code_analyzer.llm.client import LLMCallMetadata` continue to work post-refactor (SC-007).

---

## 4. `LLMCallMetadata` and exception hierarchy — `src/code_analyzer/llm/types.py`

**Status: NEW (relocated from today's `client.py` lines 55–153). Shapes byte-identical to pre-refactor.**

```python
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError


class LLMCallMetadata(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    tokens_prompt: int
    tokens_response: int
    latency_ms: int
    cost_usd: float
    request_id: str | None
    prompt_version: str
    cache_hit: bool = False


class LLMError(Exception):
    def __init__(self, message: str, metadata: LLMCallMetadata | None = None) -> None: ...


class LLMConnectionError(LLMError): ...
class LLMRateLimitError(LLMError):
    def __init__(self, message: str, retry_after: float | None = None,
                 metadata: LLMCallMetadata | None = None) -> None: ...

class LLMAuthError(LLMError): ...
class LLMModelDeprecatedError(LLMError): ...

class LLMSchemaValidationError(LLMError):
    def __init__(self, message: str,
                 original_error: ValidationError, retry_error: ValidationError,
                 metadata: LLMCallMetadata | None = None) -> None: ...

class LLMUnexpectedError(LLMError):
    def __init__(self, message: str, cause: BaseException,
                 metadata: LLMCallMetadata | None = None) -> None: ...
```

**Preservation guarantee.** Every field name, default, and constructor signature in this module is byte-identical to the pre-refactor `client.py` definitions. The only change is the file location (`llm/types.py` vs `llm/client.py`).

**Backward-compat re-exports** — established in three places so every pre-refactor import path resolves unchanged:

| Import statement | Resolution path |
|---|---|
| `from code_analyzer.llm import LLMCallMetadata, LLMError, …` | `code_analyzer/llm/__init__.py` re-exports from `types`. |
| `from code_analyzer.llm.client import LLMCallMetadata, LLMError, …` | `client.py` imports from `types` and rebinds at module scope. |
| `from code_analyzer.llm.types import LLMCallMetadata, LLMError, …` | New canonical path; preferred for new code. |

**Why `types` rather than `provider`?** Decision per `spec.md` Assumptions (lines 572–578) and `plan.md` Complexity Tracking entry: keeps the Protocol contract (`provider.py`) cleanly separated from the concrete data types it returns. Symmetric to 001's separation of `graph/store.py` (Protocol) from `graph/models.py` (Pydantic node + edge models).

**No deprecation warnings.** Per `spec.md` Out of Scope (lines 565–568), no `DeprecationWarning` is emitted on the old import paths. The relocation is internal-only; users are not asked to update their imports.

---

## 5. `LLMConfig` (post-refactor) — `src/code_analyzer/config.py`

**Status: MODIFIED. New `provider` field, new `anthropic` sub-model, new `model_validator(mode="before")`.**

```python
from __future__ import annotations

from typing import Any

import structlog
from pydantic import BaseModel, Field, model_validator


class AnthropicSettings(BaseModel):
    """Provider-specific settings for AnthropicProvider.

    Lives under [llm.anthropic] in config.toml. Pre-refactor configs that
    place these fields at top level under [llm] are migrated by LLMConfig's
    model_validator (FR-015).
    """

    model: str = "claude-sonnet-4-5"
    max_tokens: int = 4096
    api_key_env: str = "ANTHROPIC_API_KEY"


class LLMConfig(BaseModel):
    """LLM provider selection plus provider-neutral controls.

    The `provider` field selects the implementation produced by
    build_llm_provider(config). The `temperature` field is provider-neutral
    (Constitution Principle V pins it to 0.0). Provider-specific fields live
    in [llm.<provider>] sub-tables; for Anthropic this is `anthropic`.
    """

    provider: str = "anthropic"
    # Constitution Principle V: temperature MUST be 0.0 for reproducibility.
    temperature: float = 0.0
    anthropic: AnthropicSettings = Field(default_factory=AnthropicSettings)

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_fields(cls, data: Any) -> Any:
        """Backward-compatible migration for pre-refactor config.toml shape (FR-015).

        See research.md R0.1 for the validator's full behaviour table.
        """
        ...
```

**`provider` field.** Type `str`, default `"anthropic"`, validated by the factory's closed dispatch set (FR-007, FR-016). Dual nature: a TOML key (`[llm].provider = "anthropic"`) AND an env-var key (`CODE_ANALYZER_LLM__PROVIDER=anthropic`).

**`temperature` field.** Stays at the `LLMConfig` level (NOT inside `AnthropicSettings`). Reason: it's provider-neutral — every LLM provider should be called with `temperature=0.0` for reproducibility (Principle V). Moving it under `[llm.anthropic]` would force every future provider to redeclare the same constraint in its own sub-model, and risk inconsistency. The `LLMClient` façade (and ultimately each provider's call-API code) reads `config.llm.temperature` from the parent.

**`anthropic` sub-model.** `AnthropicSettings` instance with default-factory. When `[llm.anthropic]` is absent from `config.toml`, the defaults (`claude-sonnet-4-5`, `4096`, `ANTHROPIC_API_KEY`) apply — unless the legacy migration validator detected legacy top-level fields, in which case those values are merged in.

**`model_validator(mode="before")`.** Implements FR-015's legacy-field migration per research.md R0.1. Behaviour table:

| Input shape | Validator action | Resulting state |
|---|---|---|
| Canonical-only: `[llm.anthropic].model = …` set; no top-level legacy fields | None — pass-through. | `config.llm.anthropic.model = "…"` |
| Legacy-only: top-level `[llm].model = …`, `[llm].max_tokens = …`, etc.; no `[llm.anthropic]` table | Hoist legacy keys into a synthesized `anthropic` sub-dict; pop them from top-level. | `config.llm.anthropic.{model,max_tokens,api_key_env}` populated from legacy. |
| Both-set with same key: e.g., `[llm].model = "X"` AND `[llm.anthropic].model = "Y"` | Sub-table value wins; emit a structured-log warning (`config.llm.legacy_field_conflict` event with `fields=["model"]`). | `config.llm.anthropic.model = "Y"`. |
| Both-set with different keys: e.g., `[llm].model = "X"` (top-level) AND `[llm.anthropic].max_tokens = 8192` (sub-table) | Hoist non-conflicting legacy keys; sub-table values pre-existing. No warning (no conflict). | `config.llm.anthropic.model = "X"`, `config.llm.anthropic.max_tokens = 8192`. |
| Neither-set: `[llm]` empty or absent | None — pass-through; AnthropicSettings defaults apply. | `config.llm.anthropic = AnthropicSettings()` (defaults). |
| Non-Anthropic with legacy-only: `provider = "gateway"` AND top-level `[llm].model = …` AND no `[llm.gateway]` table | Raise `ValueError` naming the missing sub-table. | `pydantic.ValidationError` at config-load time. |

**Conflict-warning event shape:**

```python
structlog.get_logger("code_analyzer.config").warning(
    "config.llm.legacy_field_conflict",
    fields=conflicts,                  # e.g., ["model", "max_tokens"]
    resolution="sub_table_value_wins",
)
```

The event name `config.llm.legacy_field_conflict` is new for Feature 002. Documenting it in `logging_events.py` is part of the Phase F (Config schema) sub-tasks.

---

## 6. `build_llm_provider` factory — `src/code_analyzer/llm/factory.py`

**Status: NEW. Mirrors `graph/factory.py` shape.**

```python
"""LLMProvider factory — single function that constructs the correct provider.

Lives inside ``llm/`` so it is permitted to import concrete provider classes
under ``llm/providers/``. Pipeline code outside ``llm/`` (CLI, scanner,
enricher, synthesizer, every other caller) MUST use this factory rather
than importing concrete providers directly — Constitution Principle VIII.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from code_analyzer.config import AppConfig
    from code_analyzer.llm.provider import LLMProvider

# Closed set of providers (FR-016). Tests use a pytest fixture to monkey-patch
# this for the duration of US2 acceptance scenarios. Production code never
# extends this set at runtime; it grows only when a real provider module is
# added under src/code_analyzer/llm/providers/.
_VALID_PROVIDERS = frozenset({"anthropic"})


def build_llm_provider(config: AppConfig) -> LLMProvider:
    """Construct the LLMProvider selected by ``config.llm.provider``.

    Args:
        config: Loaded :class:`~code_analyzer.config.AppConfig`.

    Returns:
        An :class:`~code_analyzer.llm.provider.LLMProvider` implementation.

    Raises:
        ValueError: If ``config.llm.provider`` names a provider not in the
            closed dispatch set.
        RuntimeError: If the configured provider's vendor SDK is not
            installed (FR-010); message names the missing extra and the
            install command.
    """
    name = config.llm.provider
    if name not in _VALID_PROVIDERS:
        msg = (
            f"Unknown LLM provider {name!r}. "
            f"Valid values are: {', '.join(sorted(_VALID_PROVIDERS))}"
        )
        raise ValueError(msg)

    if name == "anthropic":
        # Lazy import: anthropic is an optional [anthropic] extra (FR-009).
        try:
            from code_analyzer.llm.providers.anthropic import AnthropicProvider
        except ImportError as exc:
            raise RuntimeError(
                "Provider 'anthropic' is configured (via [llm].provider) but "
                "the 'anthropic' Python package is not installed. Install "
                "with: pip install 'code-analyzer[anthropic]' "
                "(or: uv add 'code-analyzer[anthropic]')."
            ) from exc

        return AnthropicProvider(
            settings=config.llm.anthropic,
            cost_pricing=config.cost.pricing_for(config.llm.anthropic.model),
        )

    # Feature 003 will add: if name == "gateway": ... (no code here yet).
    raise AssertionError(f"unreachable: provider {name!r} passed validation")
```

**Module-level imports: zero concrete provider classes.** The only top-level imports are stdlib (`__future__`, `typing.TYPE_CHECKING`) and project type stubs that don't materialize at runtime. The `AnthropicProvider` import is inside the `if name == "anthropic":` branch.

**`_VALID_PROVIDERS` is `frozenset`.** Mirrors `graph/factory.py` line 23 (`_VALID_BACKENDS = frozenset({"neo4j", "jgf"})`). Closed set per FR-016. Test fixtures monkey-patch this for US2's EchoProvider exercise (see §8).

**Error messages.** Both error paths (unknown name, missing SDK) are loud, named, actionable per Principle X. The `RuntimeError` for missing SDK is distinct from a generic `ImportError` so users can act on it (FR-010).

**Constructor wiring.** The factory unpacks `config.llm.anthropic` (the per-provider sub-model) and `config.cost.pricing_for(config.llm.anthropic.model)` and passes them as explicit kwargs to `AnthropicProvider.__init__`. The `httpx_client` parameter is NOT passed by the factory — only the `LLMClient` façade forwards it (because only test code injects it, and test code constructs `LLMClient`, not the factory directly).

---

## 7. `LLMClient` façade re-exports — `src/code_analyzer/llm/__init__.py`

**Status: MODIFIED. Adds explicit re-exports for backward compatibility.**

```python
"""code_analyzer.llm — LLM provider boundary.

Public API (preserved from pre-refactor):
    LLMClient            — backward-compat façade (use this from pipeline code)
    LLMCallMetadata      — telemetry record returned alongside every call
    LLMError             — base class for all LLM errors
    LLMConnectionError, LLMRateLimitError, LLMAuthError,
    LLMModelDeprecatedError, LLMSchemaValidationError, LLMUnexpectedError

Preferred new path (post-refactor; pipeline code is NOT required to migrate):
    LLMProvider          — Protocol (for type hints; pipeline code uses LLMClient)
    build_llm_provider   — factory (for advanced use; pipeline code uses LLMClient)
"""

from __future__ import annotations

from code_analyzer.llm.client import LLMClient
from code_analyzer.llm.types import (
    LLMAuthError,
    LLMCallMetadata,
    LLMConnectionError,
    LLMError,
    LLMModelDeprecatedError,
    LLMRateLimitError,
    LLMSchemaValidationError,
    LLMUnexpectedError,
)

__all__ = [
    "LLMAuthError",
    "LLMCallMetadata",
    "LLMClient",
    "LLMConnectionError",
    "LLMError",
    "LLMModelDeprecatedError",
    "LLMRateLimitError",
    "LLMSchemaValidationError",
    "LLMUnexpectedError",
]
```

The Protocol and factory are **deliberately not** re-exported from `code_analyzer.llm.__init__`. Pipeline code uses the `LLMClient` façade; the Protocol and factory live one level deeper for callers that need them (currently zero in production code; tests use them).

---

## 8. Test-fixture types

### 8.1 `EchoProvider` — `tests/_fixtures/echo_provider.py`

**Status: NEW. Test-only.**

```python
"""EchoProvider — a minimal LLMProvider for testing the extension path.

Returns canned responses without any external API call. Used by US2 acceptance
scenarios to demonstrate that adding a new provider is a single-module change.

This file lives under tests/_fixtures/ deliberately — it is NEVER importable
from production code paths and is NEVER registered in the production factory's
dispatch set (FR-016). Tests inject it via the dispatch-monkey-patch fixture.
"""

from __future__ import annotations

from typing import Any, TypeVar

from pydantic import BaseModel

from code_analyzer.llm.types import LLMCallMetadata

T = TypeVar("T", bound=BaseModel)


class EchoProvider:
    """Returns the canned response model the test passes in. No I/O."""

    def __init__(self, canned_response: BaseModel | None = None) -> None:
        self._canned = canned_response

    def complete_with_tool(
        self,
        system: str,
        user: str,
        tool_name: str,
        tool_input_schema: dict[str, Any],
        response_model: type[T],
        prompt_version: str,
    ) -> tuple[T, LLMCallMetadata]:
        # Tests inject the canned response on construction OR pass it via
        # the test's own fixture. The provider returns it as-is plus stub
        # metadata that's deterministic.
        ...

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]: ...
```

**Protocol conformance.** `EchoProvider` defines exactly the two methods the Protocol requires, with matching signatures. `isinstance(EchoProvider(), LLMProvider)` returns `True` per `@runtime_checkable` (research.md R0.4). This is the test that proves the abstraction generalizes beyond the Anthropic-shaped first implementation (US2).

**No SDK imports.** This is the deliberate point — `EchoProvider` exists to exercise the Protocol without any vendor SDK. The AST gate doesn't need to exclude this file because `tests/_fixtures/` is outside `src/code_analyzer/`.

### 8.2 Dispatch-monkey-patch pytest fixture — `tests/conftest.py`

**Status: NEW (additive; existing conftest.py fixtures unchanged).**

```python
import pytest

from code_analyzer.llm import factory as _llm_factory


@pytest.fixture
def with_echo_provider(monkeypatch):
    """Register EchoProvider in the LLM factory for the test's duration.

    Adds 'echo' to the closed dispatch set, then restores the original on
    teardown. After teardown, factory's dispatch is identical to production
    (FR-016).
    """
    from tests._fixtures.echo_provider import EchoProvider

    original = _llm_factory._VALID_PROVIDERS
    monkeypatch.setattr(_llm_factory, "_VALID_PROVIDERS", original | frozenset({"echo"}))

    # Patch the dispatch function to handle the "echo" branch. The simplest
    # approach: patch build_llm_provider itself to delegate to a wrapper that
    # handles "echo" before falling through to the original. Implementation
    # detail finalized at task time.
    ...

    yield  # teardown: monkeypatch automatically restores _VALID_PROVIDERS.

    # Defensive assertion: dispatch dictionary is back to production shape.
    assert _llm_factory._VALID_PROVIDERS == original
```

**Teardown discipline.** `monkeypatch` automatically reverts attribute changes after each test. The defensive post-yield assertion is a paranoia check (FR-016 acceptance scenario 4: "After the fixture's teardown, the dispatch dictionary is inspected from any code path outside the fixture's scope, **Then** `\"echo\"` is not present").

**Implementation note.** The monkey-patch approach must extend both `_VALID_PROVIDERS` (so the unknown-provider error doesn't fire) AND the dispatch logic (so `name == "echo"` constructs an `EchoProvider`). The cleanest mechanism is to also patch `build_llm_provider` with a wrapper that handles `"echo"` and delegates to the original for everything else. The exact wrapper shape is finalized in Phase I task work; what matters here is the contract: **after teardown, `build_llm_provider("echo")` raises `ValueError("Unknown LLM provider 'echo'…")` again**.

---

## 9. Configuration migration semantics — worked examples

### 9.1 Pre-refactor canonical (legacy)

```toml
[llm]
model = "claude-sonnet-4-5-20250929"
max_tokens = 4096
api_key_env = "ANTHROPIC_API_KEY"
temperature = 0.0
```

**Post-refactor processing.** `model_validator(mode="before")` detects legacy keys (`model`, `max_tokens`, `api_key_env`) at top level and the absence of `[llm.anthropic]`. It hoists the three keys into a synthesized `anthropic` dict. `temperature` stays at top level (provider-neutral; not migrated).

**Resulting in-memory state:**

```python
config.llm.provider = "anthropic"  # default applied (no `provider` field in input)
config.llm.temperature = 0.0
config.llm.anthropic.model = "claude-sonnet-4-5-20250929"
config.llm.anthropic.max_tokens = 4096
config.llm.anthropic.api_key_env = "ANTHROPIC_API_KEY"
```

No structured-log warning. No error. End-to-end behavior is identical to pre-refactor (SC-010).

### 9.2 Post-refactor canonical (preferred for new configs)

```toml
[llm]
provider = "anthropic"
temperature = 0.0

[llm.anthropic]
model = "claude-sonnet-4-5-20250929"
max_tokens = 4096
api_key_env = "ANTHROPIC_API_KEY"
```

**Post-refactor processing.** `model_validator(mode="before")` sees the `[llm.anthropic]` sub-dict already populated and zero legacy top-level keys. Pass-through; no migration action. Resulting state identical to §9.1.

### 9.3 Both-form conflict (mid-migration user)

```toml
[llm]
provider = "anthropic"
model = "claude-sonnet-4-5-20250929"          # legacy top-level
temperature = 0.0

[llm.anthropic]
model = "claude-opus-4-5-20251201"            # canonical sub-table — different value
max_tokens = 4096
```

**Post-refactor processing.** Validator detects the `model` key in both places. Sub-table wins; legacy top-level value is discarded. Structured-log warning emitted naming the redundant field.

**Log entry:**

```json
{"event": "config.llm.legacy_field_conflict",
 "fields": ["model"],
 "resolution": "sub_table_value_wins",
 "level": "warning",
 "logger": "code_analyzer.config"}
```

**Resulting in-memory state:** `config.llm.anthropic.model = "claude-opus-4-5-20251201"`. The user can resolve the warning by removing the top-level `model = …` line from their `config.toml`.

### 9.4 Future Feature 003 schema (gateway provider — illustrative only)

```toml
[llm]
provider = "gateway"
temperature = 0.0

[llm.gateway]
model = "claude-sonnet-4-5"
endpoint = "https://genai.fidelity.com/api/v1"
oauth2_client_id_env = "GATEWAY_CLIENT_ID"
oauth2_client_secret_env = "GATEWAY_CLIENT_SECRET"
```

**Note.** Feature 003 is out of scope for this feature; this example is included only to demonstrate that the schema generalizes. No `[llm.gateway]` validation logic ships in 002.

### 9.5 Env-var equivalents

| TOML | Env var |
|---|---|
| `[llm].provider = "anthropic"` | `CODE_ANALYZER_LLM__PROVIDER=anthropic` |
| `[llm].temperature = 0.0` | `CODE_ANALYZER_LLM__TEMPERATURE=0.0` |
| `[llm.anthropic].model = "claude-sonnet-4-5"` (canonical) | `CODE_ANALYZER_LLM__ANTHROPIC__MODEL=claude-sonnet-4-5` |
| `[llm.anthropic].max_tokens = 4096` (canonical) | `CODE_ANALYZER_LLM__ANTHROPIC__MAX_TOKENS=4096` |
| `[llm.anthropic].api_key_env = "ANTHROPIC_API_KEY"` (canonical) | `CODE_ANALYZER_LLM__ANTHROPIC__API_KEY_ENV=ANTHROPIC_API_KEY` |
| `[llm].model = "claude-sonnet-4-5"` (legacy) | `CODE_ANALYZER_LLM__MODEL=claude-sonnet-4-5` |
| `[llm].max_tokens = 4096` (legacy) | `CODE_ANALYZER_LLM__MAX_TOKENS=4096` |
| `[llm].api_key_env = "ANTHROPIC_API_KEY"` (legacy) | `CODE_ANALYZER_LLM__API_KEY_ENV=ANTHROPIC_API_KEY` |

The legacy env-var forms (last three rows) are accepted by the same `model_validator(mode="before")` and migrated to the canonical sub-table — research.md R0.2 establishes that `pydantic-settings` feeds env-var values into the same input dict the validator sees, so the migration is shared between the two channels.

**Worked example for an env-var-only legacy user (CI runner with `CODE_ANALYZER_LLM__MODEL=…` set, no `config.toml`).** The validator sees `data == {"model": "…"}` (with `provider`, `temperature` filled by defaults) and migrates the legacy key into a synthesized `anthropic` sub-dict. Same outcome as §9.1.

---

## 10. Entity relationship summary

```
                      [config.toml + env vars]
                                |
                                v
                   pydantic-settings: TomlConfigSettingsSource
                                |
                                v
                  LLMConfig.model_validator(mode="before")
                                |
                            (FR-015 migration)
                                |
                                v
                   AppConfig.llm: LLMConfig
                              |       \
                              v        v
                       provider: str    anthropic: AnthropicSettings
                              |
                              v
                  build_llm_provider(config)         <— factory: only file
                              |                        importing concrete
                              v                        provider classes
                  AnthropicProvider(settings=config.llm.anthropic, ...)
                              |                  ^
                              v                  |
                     LLMProvider Protocol      LLMClient.__init__
                              ^                  |
                              |                  v
                     EchoProvider           pipeline code (enricher,
                     (test fixtures)        auditor, synthesizer)
```

**Reading the diagram top-to-bottom.** Configuration sources feed into `LLMConfig` validation, which produces a normalized `AppConfig.llm`. The factory consumes this and constructs the appropriate `LLMProvider` implementation. Pipeline code accesses the provider through the `LLMClient` façade (which itself was constructed via the factory). Tests can construct an `EchoProvider` directly and patch it into the factory's dispatch via the pytest fixture — but the boundary remains: only `factory.py` imports concrete provider classes; only the AnthropicProvider module imports the Anthropic SDK.

**Constitution Hard Gate II + Strong Principle VIII** are operationalized by this structure: pipeline code's only access path is through `LLMClient` or `LLMProvider`; vendor SDKs are confined to provider modules; the factory is the single dispatch point.
