# Tasks Explained — Feature 002 · Phase 3 (Config Schema)

**Feature**: 002-llm-provider-abstraction  
**Plan phase**: F — Config schema (FR-007, FR-015)  
**Tasks covered**: T024 – T031

Only completed tasks are documented here. Tasks are added as they are completed.

---

## T024 — Add `AnthropicSettings` to `config.py` ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: F — Config schema (FR-007, FR-015)

---

### 1. What This Task Does and Why

T024 is the first step of Phase F: add `AnthropicSettings` as a new Pydantic `BaseModel` to `src/code_analyzer/config.py`, positioned immediately before `LLMConfig`.

This is the **provider-specific settings class** for `AnthropicProvider`. Before T024 the fields `model`, `max_tokens`, and `api_key_env` lived directly on `LLMConfig` (the flat, pre-refactor shape). Phase F's goal is to move them one level down into `[llm.anthropic]` in TOML and into `config.llm.anthropic` at runtime — but this is done incrementally:

| Task | Change |
|---|---|
| **T024** | Introduce `AnthropicSettings` class (additive only) |
| T025 | Add `provider` + `anthropic` fields to `LLMConfig` |
| T026 | Add legacy-field migration validator |
| T027 | Add event constant to `logging_events.py` |
| T028 | Update `AnthropicProvider` TYPE_CHECKING import |
| T029 | Update factory to read `config.llm.anthropic` |
| T030 | Update read-sites throughout the codebase |
| T031 | Final verification |

T024 is purely additive — no existing code is modified. It cannot break anything.

---

### 2. What Was Added

**In `src/code_analyzer/config.py`**, immediately before `LLMConfig` (line 33):

```python
class AnthropicSettings(BaseModel):
    """Provider-specific settings for AnthropicProvider.

    Lives under ``[llm.anthropic]`` in config.toml.  Pre-refactor configs that
    place these fields at the top level under ``[llm]`` are migrated by
    ``LLMConfig``'s ``model_validator`` (FR-015, T026).
    """

    model: str = "claude-sonnet-4-5"
    max_tokens: int = 4096
    # Name of the env var that holds the Anthropic API key (not the key itself).
    api_key_env: str = "ANTHROPIC_API_KEY"
```

`LLMConfig` is **unchanged** in T024. It still has `model`, `temperature`, `max_tokens`, `api_key_env` at the top level. T025 will add `provider` and `anthropic` to it.

---

### 3. Design Notes

#### Why these three fields, not `temperature`?

`temperature` is **provider-neutral** (Constitution Principle V). Every provider must be called with `temperature=0.0` for reproducibility. It stays on `LLMConfig`, not `AnthropicSettings` — moving it into a provider sub-model would force every future provider to redeclare the same constraint and risk drift.

`model`, `max_tokens`, and `api_key_env` are Anthropic-specific:
- `model` is an Anthropic model name (`claude-sonnet-4-5`)
- `max_tokens` is an Anthropic API parameter
- `api_key_env` names the env var holding the Anthropic API key

A future `FidelityGatewayProvider` would have entirely different fields (gateway URL, gateway key env, etc.) in its own `GatewaySettings` sub-model.

#### Placement

`AnthropicSettings` is placed immediately before `LLMConfig` in `config.py`, so `LLMConfig` can reference it once T025 adds the `anthropic` field. This matches the existing pattern for other sub-model pairs (`JgfConfig` before `GraphConfig`, `JqassistantConfig` before `ScanConfig`).

---

### 4. Verification Results

```
# Fields and defaults
AnthropicSettings()
    → model='claude-sonnet-4-5', max_tokens=4096, api_key_env='ANTHROPIC_API_KEY'  ✅

# LLMConfig unchanged
LLMConfig()
    → model='claude-sonnet-4-5', temperature=0.0, max_tokens=4096, api_key_env='ANTHROPIC_API_KEY'  ✅

# Importable from config module
from code_analyzer.config import AnthropicSettings  ✅

pytest --tb=no  →  903 passed, 107 skipped, 0 failed  ✅ (purely additive)
```

---

_Document last updated: 2026-05-10_  
_Feature 002 · Phase 3 · Only completed tasks are documented here_
