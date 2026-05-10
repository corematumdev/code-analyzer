# Tasks Explained — Feature 002, Phase 2: Foundational (Blocking Prerequisites)

**Feature**: 002 — LLM Provider Abstraction  
**Phase**: 2 — Foundational (Blocking Prerequisites)  
**Purpose**: The core refactor — six sub-phases (A–F) that transform `LLMClient`
into a pluggable provider architecture without changing any observable behavior.
After Phase 2, every existing caller of `LLMClient` continues to work, every
existing test passes, and the `LLMProvider` boundary is in place.

> **Convention**: A task section is added to this document only when that
> task's execution is complete. Pending tasks have no entry here; consult
> `specs/002-llm-provider-abstraction/tasks.md` for the full task list.

---

## T005 — Create `src/code_analyzer/llm/types.py` ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: A — Type relocation (FR-004)

---

### 1. What This Task Is and Why It Exists

Before Feature 002, `LLMCallMetadata` and the seven LLM exception classes all
lived inside `src/code_analyzer/llm/client.py` — the same file that owns the
Anthropic SDK import and all the call mechanics. This was fine when the project
had only one LLM provider, but it creates a coupling problem in the new world:

- `AnthropicProvider` (new) needs to raise `LLMRateLimitError`,
  `LLMSchemaValidationError`, etc.
- `LLMProvider` Protocol (new) needs to reference `LLMCallMetadata` in its
  method return types.
- Both of those files would need to import from `client.py` — but `client.py`
  imports `anthropic` (the SDK). That makes `AnthropicProvider` and `provider.py`
  indirectly depend on the Anthropic SDK even when a different provider is
  configured. That violates Constitution Principle VIII.

The solution: **move the neutral types into their own module** — `llm/types.py`
— that has no SDK dependency. Then both `AnthropicProvider` and the Protocol
can import from `types.py` cleanly.

T005 is the first step in Phase 2. It only **adds** a new file; it does not
modify `client.py` yet. That makes it safe: all existing imports keep working,
all 980 tests keep passing, and there is no risk of regression. It is
preparation — establishing the destination before T006 redirects `client.py`
to import from here.

---

### 2. What Was Built

**File created**: `src/code_analyzer/llm/types.py`

The file contains two sections:

#### Section 1 — `LLMCallMetadata`

A Pydantic `BaseModel` with `ConfigDict(frozen=True)` — meaning instances are
immutable once created. It carries 8 fields:

| Field | Type | Purpose |
|---|---|---|
| `model` | `str` | Which LLM model was called (e.g., `"claude-sonnet-4-5"`) |
| `tokens_prompt` | `int` | Number of prompt tokens sent |
| `tokens_response` | `int` | Number of response tokens received |
| `latency_ms` | `int` | Wall-clock time for the API call in milliseconds |
| `cost_usd` | `float` | Computed cost in USD based on the model's per-token pricing |
| `request_id` | `str \| None` | Anthropic's request ID from the response header (for support tickets) |
| `prompt_version` | `str` | Which prompt version was used (e.g., `"enrichment-v1.0"`) — key for reproducibility |
| `cache_hit` | `bool` | Whether this response was served from the spec/summary store cache |

Why frozen? `LLMCallMetadata` is a record — a read-only telemetry snapshot
of one LLM call. Making it immutable prevents accidental mutation after the
call completes. It is always returned as a tuple with the parsed response, so
the caller should only read it, never modify it.

#### Section 2 — Seven Exception Classes

| Class | When raised |
|---|---|
| `LLMError` | Base class; never raised directly |
| `LLMConnectionError` | Network failure or timeout |
| `LLMRateLimitError` | HTTP 429 — rate limit exceeded; carries `retry_after: float \| None` |
| `LLMAuthError` | HTTP 401/403 — bad API key or insufficient permissions |
| `LLMModelDeprecatedError` | HTTP 404 — configured model is unknown or deprecated |
| `LLMSchemaValidationError` | Tool-call response failed to parse twice; carries `original_error` and `retry_error` |
| `LLMUnexpectedError` | Any other unexpected exception; carries `cause: BaseException` |

These exception classes form a typed hierarchy rooted at `LLMError`. Callers
(the enricher, auditor, and synthesizer) catch the specific subclasses they
know how to handle and let others propagate. `LLMRateLimitError`,
`LLMSchemaValidationError`, and `LLMUnexpectedError` carry extra context
beyond the message string.

---

### 3. Design Decisions

#### Decision 1: Relocate, don't rewrite — byte-for-byte fidelity

The task description is explicit: "byte-for-byte from `client.py` lines
55–153." Every field name, type annotation, docstring, default value, and
constructor signature is preserved exactly as-is.

Why this matters: The 24 existing `test_llm_client.py` tests check exception
shapes (`retry_after`, `original_error`, `retry_error`, `cause`, `metadata`).
Any accidental shape change would cause a subtle failure that might not be
caught until the tests run. Byte-fidelity is the safest approach for a
no-behavior-change relocation.

The one deliberate change: the `LLMModelDeprecatedError` docstring said
"Update `[llm.model]`" — the pre-refactor config path. The canonical post-
refactor path is `[llm.anthropic.model]`. The docstring was corrected here
while creating the canonical definition. This is the D1 update from the R3
audit worksheet (T004).

#### Decision 2: No new imports beyond what the classes actually need

`types.py` imports only:
```python
from __future__ import annotations
from pydantic import BaseModel, ConfigDict, ValidationError
```

No `from typing import Any`, no `structlog`, no `anthropic`. The data-model.md
sketch shows `from typing import Any` but the actual exception and model
definitions don't use `Any` at all — it is used in the private helper methods
in `client.py`, which remain in `client.py` for now. Keeping imports minimal
means `types.py` can be imported in any context (including future
non-Anthropic providers) without side effects.

#### Decision 3: T005 adds types.py but does NOT yet touch client.py

The relocation is a two-step operation:
1. **T005** — create `types.py` with the canonical definitions
2. **T006** — edit `client.py` to import from `types.py` and re-export

This two-step approach means the types exist in both places simultaneously
between T005 and T006. That is intentional — it is safe (no conflict, no
breakage) and it makes each commit small and independently reviewable.

If T005 and T006 were combined into one commit, a reviewer would see both
"new file added" and "existing file modified" changes mixed together, making
it harder to verify correctness.

---

### 4. What Was Created / Modified

| Path | Action | Description |
|---|---|---|
| `src/code_analyzer/llm/types.py` | **Created** | Canonical home for `LLMCallMetadata` + 7 exception classes |
| `specs/002-llm-provider-abstraction/tasks.md` | Modified | T005 marked `[X]` |

---

### 5. Verification

```bash
# Import smoke test — all 8 symbols importable from the new path
python -c "from code_analyzer.llm.types import (
    LLMCallMetadata, LLMError, LLMConnectionError, LLMRateLimitError,
    LLMAuthError, LLMModelDeprecatedError, LLMSchemaValidationError,
    LLMUnexpectedError)"
# → (no output = success)

# Shape checks
# LLMCallMetadata is frozen (immutable)
# LLMRateLimitError carries retry_after

# Full test suite
pytest --tb=no
# → 873 passed, 107 skipped, 0 failed ✅ (identical to T003 baseline)

# Focused: 24 pre-existing LLM client tests
pytest tests/unit/test_llm_client.py -q
# → 24 passed ✅
```

---

### 6. Phase 2A Checkpoint

**Checkpoint A** (from tasks.md): *"Types relocated; all imports resolve through
both old and new paths; no behavior change."*

After T005, the new path resolves (`from code_analyzer.llm.types import …`). ✅  
The old path (`from code_analyzer.llm.client import …`) still resolves
because `client.py` still has the original definitions. ✅  
No behavior change — T005 is purely additive. ✅

**Checkpoint A is partially satisfied.** It is fully satisfied after T006 (edit
`client.py` to import from `types` and remove the original definitions) and T007
(`__init__.py` re-exports), which together complete the two-step relocation and
verify that both import paths resolve to the *same objects*.

---

_Document last updated: 2026-05-10_  
_Feature 002 · Phase 2 · Only completed tasks are documented here_
