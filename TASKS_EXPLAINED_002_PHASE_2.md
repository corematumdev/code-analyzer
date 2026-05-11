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

---

## T006 — Redirect `client.py` Imports to `types.py` and Remove Original Definitions ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: A — Type relocation (FR-004)

---

### 1. What This Task Is and Why It Exists

T005 created the canonical home (`llm/types.py`) for `LLMCallMetadata` and
the seven exception classes. But at that point, the classes existed in **two
places**: the original definitions still lived in `client.py` AND the new
canonical definitions lived in `types.py`. Two copies of the same class
is dangerous:

- Code that imports from `client.py` gets a different Python class object
  than code that imports from `types.py`
- `isinstance(err, LLMError_from_types)` would return `False` for an error
  raised by `client.py` (which used its own copy of `LLMError`)
- Exception handling would silently fail in subtle ways

T006 closes this gap. It edits `client.py` to:
1. **Import** the classes from `types.py` (so there's only one definition)
2. **Re-export** them at module scope (so every existing import path still works)
3. **Delete** the original class definitions from `client.py`

After T006, `from code_analyzer.llm.client import LLMCallMetadata` and
`from code_analyzer.llm.types import LLMCallMetadata` both resolve to the
**exact same Python object** — verified by `assert LLMCallMetadata_from_client is LLMCallMetadata_from_types`.

---

### 2. What Was Changed

**File modified**: `src/code_analyzer/llm/client.py`

Three specific changes:

#### Change 1 — Remove `ConfigDict` from the pydantic import

**Before**:
```python
from pydantic import BaseModel, ConfigDict, ValidationError
```

**After**:
```python
from pydantic import BaseModel, ValidationError
```

`ConfigDict` was only used by `LLMCallMetadata` (to set `frozen=True`).
Since `LLMCallMetadata` moves to `types.py`, `client.py` no longer needs it.
`BaseModel` stays (used by `T = TypeVar("T", bound=BaseModel)`). `ValidationError`
stays (caught in the `complete_with_tool` retry logic at lines 296 and 339).

#### Change 2 — Replace class definitions with re-export import

The entire block from `# LLMCallMetadata` through the last exception class
(`LLMUnexpectedError`) — 104 lines — is replaced by 10 lines:

```python
# Backward-compat re-exports so existing imports continue to resolve.
# Canonical definitions now live in code_analyzer.llm.types (FR-004).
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
```

The `# noqa: F401` suppresses the "imported but unused" ruff warning that
would otherwise fire because the import looks unused to static analysis
(ruff can't know these are intentional re-exports). In practice, most of the
names ARE used in `client.py`'s own method bodies — they just now come from
`types.py` via this import rather than from local definitions.

#### Change 3 — Everything else unchanged

All private helper functions (`_compute_cost`, `_extract_retry_after`,
`_build_metadata`, `_RETRY_PROMPT_TEMPLATE`) and the `LLMClient` class body
are untouched. They continue to use `LLMCallMetadata`, `LLMSchemaValidationError`,
etc. — which now resolve through the re-export import rather than local
definitions.

---

### 3. What Was Not Changed

- `LLMClient` constructor signature — unchanged (FR-006)
- `complete_with_tool` and `complete_text` method signatures — unchanged
- All private helpers (`_call_api`, `_extract_tool_block`, `_extract_text`,
  `_build_metadata`, `_compute_cost`, `_extract_retry_after`) — unchanged
- The `anthropic` SDK import — still at the top of `client.py` (this is
  appropriate; `AnthropicProvider` extraction happens in T011–T014)
- Module docstring — unchanged

---

### 4. Design Decisions

#### Decision 1: Re-export via import rather than `__all__`

Re-exporting through the import statement (with `# noqa: F401`) is the
standard pattern for backward-compatible relocations in Python. An alternative
is to define `__all__` listing the re-exported names. Both work, but the
import-statement approach is more explicit — a reader immediately sees which
names are being re-exported and where they come from. The `data-model.md`
specifies this approach explicitly.

#### Decision 2: Two-step relocation (T005 then T006) rather than one commit

Having T005 (add `types.py`) and T006 (redirect `client.py`) as separate
commits means each commit is independently reviewable and independently
revertable. If T006 introduced a subtle breakage, reverting just T006
restores the safety net of having both definitions, and then T005 can be
re-examined without collateral damage.

#### Decision 3: Place re-export block after `T = TypeVar(...)`, not at top

The re-export import is placed after `T = TypeVar("T", bound=BaseModel)` to
keep all the standard imports (stdlib, third-party, local) grouped at the
top per PEP 8. The types re-export is a project-local import and sits in the
local imports section. Ruff reports no E402 violation here.

---

### 5. Verification Results

```
python -c "from code_analyzer.llm.client import (LLMCallMetadata, LLMError,
    LLMConnectionError, LLMRateLimitError, LLMAuthError, LLMModelDeprecatedError,
    LLMSchemaValidationError, LLMUnexpectedError)"
→ All re-exports from code_analyzer.llm.client: OK

assert LLMCallMetadata_client is LLMCallMetadata_types  # identity check
→ Object identity preserved: OK

pytest tests/unit/test_llm_client.py -v
→ 24 passed ✅

pytest --tb=no
→ 873 passed, 107 skipped, 0 failed ✅ (identical to T003 baseline)
```

---

### 6. Phase 2A Checkpoint — Now Fully Satisfied

**Checkpoint A** (from tasks.md): *"Types relocated; all imports resolve through
both old and new paths; no behavior change."*

After T005 + T006:

| Condition | Status |
|---|---|
| New path `from code_analyzer.llm.types import …` resolves | ✅ (since T005) |
| Old path `from code_analyzer.llm.client import …` resolves | ✅ (re-exports added) |
| Both paths resolve to the **same** Python class objects | ✅ (identity assertion passes) |
| 24 pre-existing `test_llm_client.py` tests pass | ✅ |
| Full 980-test suite passes with 0 failures | ✅ |
| No behavior change | ✅ (all logic unchanged; only import plumbing moved) |

**Checkpoint A: FULLY SATISFIED.**  
Next: T007 — add explicit re-exports to `llm/__init__.py`.

---

---

## T007 — Add Explicit Re-exports to `llm/__init__.py` ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: A — Type relocation (FR-004)

---

### 1. What This Task Is and Why It Exists

Before T007, `src/code_analyzer/llm/__init__.py` was a 2-line stub:

```python
# LLM integration sub-package.
# All Anthropic SDK usage is isolated to code_analyzer.llm.client.
```

No names were exported from the package root. That meant any code importing
`from code_analyzer.llm import LLMCallMetadata` would receive an `ImportError`.

T007 adds the **third and final import path** for the types — the package-level
path. After T005 + T006 + T007, all three paths are live:

| Import path | Resolves since |
|---|---|
| `from code_analyzer.llm.types import LLMCallMetadata` | T005 |
| `from code_analyzer.llm.client import LLMCallMetadata` | T006 |
| `from code_analyzer.llm import LLMCallMetadata` | **T007** |

All three paths return the **same Python class object** — verified by identity
assertion (`is`), not just equality.

The `__all__` list additionally enables tools like `help()`, IDEs, and
`from code_analyzer.llm import *` to discover exactly which names are public.

---

### 2. What Was Changed

**File modified**: `src/code_analyzer/llm/__init__.py`  
**Before**: 2-line comment stub (no imports, no `__all__`)  
**After**: Full module with docstring, imports, and `__all__`

Complete new content:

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

---

### 3. Design Decisions

#### Decision 1: Import types directly from `types.py`, not via `client.py`

The `__init__.py` imports the seven exception classes and `LLMCallMetadata`
directly from `code_analyzer.llm.types`, not from `code_analyzer.llm.client`.
This avoids a transitive dependency: if `__init__` imported from `client`,
it would force `anthropic` to be imported (since `client.py` does `import
anthropic`). Importing from `types.py` is SDK-free and faster.

`LLMClient` itself is imported from `client.py` because that's where the class
is defined — there's no way to avoid that import for the façade.

#### Decision 2: `LLMProvider` and `build_llm_provider` deliberately excluded

The docstring mentions `LLMProvider` and `build_llm_provider` as "preferred new
paths" but they are NOT in `__all__` and NOT imported. The data-model §7 is
explicit: "The Protocol and factory are deliberately not re-exported from
`code_analyzer.llm.__init__`. Pipeline code uses the `LLMClient` façade; the
Protocol and factory live one level deeper for callers that need them."

This preserves the semantic that the `code_analyzer.llm` package public surface
is the same as it was before the refactor. New code that wants the Protocol
imports from `code_analyzer.llm.provider` (added in T009).

#### Decision 3: `__all__` is alphabetically sorted except `LLMClient` position

`LLMClient` appears third (after `LLMCallMetadata`), breaking strict alphabetical
order where `LLMClient` would come before `LLMCallMetadata`. The ordering matches
the data-model §7 exactly to avoid any diff noise in future reviews.

---

### 4. Verification Results

```
# All three import paths resolve to the SAME class objects
from code_analyzer.llm.types import LLMCallMetadata as M_types
from code_analyzer.llm.client import LLMCallMetadata as M_client
from code_analyzer.llm import LLMCallMetadata as M_pkg
assert M_types is M_client is M_pkg   → OK

# __all__ contains exactly the 9 expected names
assert set(pkg.__all__) == {
    'LLMAuthError','LLMCallMetadata','LLMClient','LLMConnectionError',
    'LLMError','LLMModelDeprecatedError','LLMRateLimitError',
    'LLMSchemaValidationError','LLMUnexpectedError',
}  → OK

pytest --tb=no
→ 873 passed, 107 skipped, 0 failed ✅ (identical to T003 baseline)
```

---

### 5. Phase 2A Checkpoint — Fully Complete

**Checkpoint A**: *"Types relocated; all imports resolve through both old and
new paths; no behavior change."*

| Condition | Status |
|---|---|
| Canonical path `from code_analyzer.llm.types import …` | ✅ (T005) |
| Old path `from code_analyzer.llm.client import …` | ✅ (T006) |
| Package path `from code_analyzer.llm import …` | ✅ (T007) |
| All three paths → same Python objects | ✅ |
| `__all__` declares 9 public names | ✅ |
| 873 tests pass, 0 fail | ✅ |

**T005 + T006 + T007 together complete Phase 2A.**  
Next: T008 — explicit 24-test + full-suite re-verification pass (the
checkpoint's formal confirmation step).

---

---

## T008 — Phase 2A Formal Verification Gate ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: A — Type relocation (FR-004) — checkpoint gate

---

### 1. What This Task Is and Why It Exists

T008 is a **verification-only task** — no source files were modified. Its
purpose is to serve as the formal gate for Checkpoint A. The tasks.md contract
states:

> *"No test source-file edits allowed; this verifies the relocation preserved
> import paths."*

The discipline of a dedicated verification task (rather than running tests
inline as part of T005–T007) provides:

1. A clear "did we break anything?" moment before moving on to the next
   sub-phase (B: `LLMProvider` Protocol)
2. A commit that records the checkpoint was formally passed — not just that
   the code was written
3. A future `git bisect` anchor: if a regression is ever found, this commit
   is the known-good state after Phase 2A

---

### 2. What Was Run (No Source Changes)

#### Step 1 — 24 pre-existing LLM client tests

```
uv run pytest tests/unit/test_llm_client.py -q
```

Result:
```
........................                                                 [100%]
24 passed in 0.91s
```

All 24 tests pass without any modification to the test file. This confirms
that `test_llm_client.py`'s import statements — which use
`from code_analyzer.llm.client import LLMCallMetadata, LLMError, …` — continue
to work after T006 replaced the class definitions with re-exports.

#### Step 2 — Full 980-test suite

```
uv run pytest --tb=no
```

Result:
```
873 passed, 107 skipped, 483 warnings in 4.42s
```

**Exactly matches the T003 baseline** (873 passed, 107 skipped, 0 failed).
The 107 skipped tests are all infrastructure-gated (Neo4j not running locally),
unchanged from the baseline.

---

### 3. Checkpoint A — Formally PASSED ✅

| Condition | Task | Status |
|---|---|---|
| `LLMCallMetadata` + 7 exceptions defined in `llm/types.py` | T005 | ✅ |
| `client.py` re-exports from `types.py`; original definitions deleted | T006 | ✅ |
| `llm/__init__.py` re-exports all 9 public names; `__all__` set | T007 | ✅ |
| All three import paths resolve to same Python objects | T006/T007 | ✅ |
| 24 pre-existing `test_llm_client.py` tests pass unmodified | **T008** | ✅ |
| Full 980-test suite: 873 passed, 107 skipped, **0 failed** | **T008** | ✅ |
| No test source files edited during Phase 2A | T005–T008 | ✅ |

**SC-001 partial satisfaction**: SC-001 requires "980-test suite passes" at
multiple checkpoints. T008 is the first formal SC-001 check. Result: PASS.

---

### 4. What's Next

Phase 2B begins with T009: create `src/code_analyzer/llm/provider.py` defining
the `LLMProvider` `@runtime_checkable` Protocol. This is the first
*additive* step — no existing code is modified.

---

---

## T009 — Create `llm/provider.py` with `LLMProvider` Protocol ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: B — `LLMProvider` Protocol (FR-001)

---

### 1. What This Task Is and Why It Exists

T009 is the first step of Phase 2B and the architectural heart of Feature 002.
It creates the **pluggable-provider boundary** as a Python `Protocol`.

Before this task, the pipeline was hardwired to `LLMClient`, which in turn
hardwired to the Anthropic SDK. To make the system pluggable (Fidelity GenAI
Gateway, OpenAI, or any future LLM), callers need a contract they can code to
that isn't tied to Anthropic's types. That contract is `LLMProvider`.

Key architectural properties the Protocol enforces:

1. **No SDK types in the surface.** Both methods (`complete_with_tool` and
   `complete_text`) carry only stdlib types (`str`, `dict`, `tuple`), Pydantic
   types (`BaseModel`, `TypeVar`), and the project-neutral `LLMCallMetadata`.
   No `anthropic.types.*`, no `openai.*`, no `httpx.*`.

2. **Structural subtyping (duck typing).** Any class that defines the two
   required methods satisfies the contract automatically — it doesn't have to
   inherit from `LLMProvider`. `LLMClient` already satisfies it (verified in
   T010). Future providers (`AnthropicProvider`, a hypothetical
   `FidelityProvider`) satisfy it by implementing the same two methods.

3. **`@runtime_checkable`.** Enables `isinstance(obj, LLMProvider)` in
   conformance tests. This is used by T010 and later by `EchoProvider` tests
   (T046) to verify that a class satisfies the contract without calling it.

---

### 1a. Architecture Diagram

#### Before T009 — hardwired to Anthropic

```
┌──────────────────────────────────────────────────────────────────┐
│  Pipeline code (enricher / auditor / synthesizer)                │
│                                                                  │
│         LLMClient(config=config.llm)  ◄── only option           │
│               │                                                  │
│               │  import anthropic  ◄── hardwired                 │
│               ▼                                                  │
│         Anthropic API                                            │
└──────────────────────────────────────────────────────────────────┘
```

#### After T009 — Protocol boundary in place

```
┌──────────────────────────────────────────────────────────────────┐
│  Pipeline code (enricher / auditor / synthesizer)                │
│                                                                  │
│        LLMClient (façade)  ──────────────────────────────────┐  │
│               │                                              │  │
│               │ satisfies                                    │  │
│               ▼                                              │  │
│  ┌────────────────────────┐                                  │  │
│  │   «Protocol»           │  ← defined in provider.py       │  │
│  │   LLMProvider          │    (no SDK imports)              │  │
│  │                        │                                  │  │
│  │  + complete_with_tool  │                                  │  │
│  │  + complete_text       │                                  │  │
│  └────────────┬───────────┘                                  │  │
│               │                                              │  │
│    ┌──────────┼──────────────────────────┐                   │  │
│    │          │          │               │                   │  │
│    ▼          ▼          ▼               ▼                   │  │
│  Anthropic  Fidelity   OpenAI        EchoProvider            │  │
│  Provider   Provider   Provider      (test only)             │  │
│  (T011-14)  (future)   (future)      (T046)                  │  │
│    │                                                         │  │
│    │  import anthropic ← only here                          │  │
│    ▼                                                         │  │
│  Anthropic API                                               │  │
└──────────────────────────────────────────────────────────────┘
```

#### What the diagram shows

| Layer | File | Role |
|---|---|---|
| **Pipeline code** | `enricher.py`, `auditor.py`, `synthesizer.py` | Calls `LLMClient` — unchanged from MVP |
| **Façade** | `llm/client.py` | Wraps a provider; pipeline code never talks directly to a provider |
| **Protocol** | `llm/provider.py` ← *this task* | The pluggable contract; no SDK types |
| **Concrete providers** | `llm/providers/anthropic.py` (T011–T014); future files for Fidelity/OpenAI | One per LLM backend; only place that imports its vendor SDK |
| **Test double** | `tests/_fixtures/echo_provider.py` (T046) | Satisfies Protocol with no I/O; used in unit tests |

**The key insight**: the Protocol is the boundary line. Anything above it (pipeline code, façade) is SDK-agnostic. Anything below it (concrete providers) is SDK-specific but invisible to the rest of the system.

---

### 2. What Was Created

**New file**: `src/code_analyzer/llm/provider.py`

Complete module (63 lines including docstring):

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

The module also has a 12-line docstring explaining the boundary purpose and the
`@runtime_checkable` limitation (names-only, not signatures).

---

### 3. What Was Not Changed

This is a pure addition. Every existing file is untouched:
- `client.py` — not modified
- `types.py` — not modified
- `__init__.py` — not modified (Protocol deliberately not re-exported there;
  see T007 design decision 2)

---

### 4. Design Decisions

#### Decision 1: Protocol, not ABC

`typing.Protocol` uses **structural subtyping** — a class satisfies the
Protocol just by having the right methods, with no inheritance required.
`abc.ABC` would require every provider to explicitly `class FooProvider(LLMProvider)`,
which forces a vendor-code dependency when a third party wants to wrap their
own class. Protocol avoids this entirely.

#### Decision 2: `T = TypeVar("T", bound=BaseModel)` at module scope

The TypeVar must be at module scope (not inside the method) so the same `T`
ties the `response_model: type[T]` parameter to the `-> tuple[T, ...]` return
type. If defined inside the method, each use would be a fresh TypeVar and the
generic constraint would be lost. This matches `LLMClient.complete_with_tool`
exactly.

#### Decision 3: `@runtime_checkable` despite its limitations

`@runtime_checkable` only checks method *names*, not signatures. A class with
`def complete_with_tool(self): pass` (wrong signature) would still pass
`isinstance`. This is a well-known limitation of Protocol. It is acceptable
here because:
- The production factory (`build_llm_provider`) constructs providers via a
  closed dispatch set — it never receives arbitrary objects
- The conformance test suite (T026, T046) calls the methods and verifies the
  return types, which catches signature errors that `isinstance` misses
- The alternative (making it non-runtime-checkable) would prevent tests from
  using `isinstance` at all, losing even the name-level check

#### Decision 4: Module docstring mentions `LLMClient` as the pipeline façade

The docstring notes that pipeline code should continue using `LLMClient`, not
switch to `LLMProvider` directly. This preserves backward compatibility
(FR-006) and prevents premature spreading of the new abstraction before the
façade is wired up in Phase 2E.

---

### 5. Verification Results

```
from code_analyzer.llm.provider import LLMProvider
LLMProvider.__protocol_attrs__  →  {'complete_text', 'complete_with_tool'}

isinstance(MinimalConformingObj, LLMProvider)   → True  ✅
isinstance(NonConformingObj, LLMProvider)       → False ✅

pytest --tb=no  →  873 passed, 107 skipped, 0 failed ✅ (baseline unchanged)
```

---

### 6. Phase 2B Status

| Task | Description | Status |
|---|---|---|
| T009 | Create `LLMProvider` Protocol | ✅ |
| T010 | Unit test: `__protocol_attrs__` + `isinstance` | pending |

**Checkpoint B** ("Protocol defined and importable; no production caller uses
it yet") will be formally satisfied after T010 adds the explicit test file.

---

---

## T010 — Unit Tests for `LLMProvider` Protocol ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: B — `LLMProvider` Protocol (FR-001)

---

### 1. What This Task Is and Why It Exists

T010 is the formal test gate for Phase 2B. It creates `tests/unit/test_provider.py`
with 10 focused tests covering the obligations listed in
`contracts/llm-provider.md` under "Unit tests for the Protocol":

- The Protocol is importable
- `__protocol_attrs__` reports exactly the two required methods
- `@runtime_checkable` works correctly (True for conforming, False for non-conforming)
- No vendor SDK ends up in the Protocol module's own namespace

This is a "small unit test" by design — full conformance tests for `AnthropicProvider`
(T026) and `EchoProvider` (T046) come later and will verify actual call
behaviour. T010 only verifies the Protocol's structural contract.

---

### 2. What Was Created

**New file**: `tests/unit/test_provider.py` — 10 tests across 3 test classes.

#### Test class 1 — `TestLLMProviderStructure`

| Test | What it asserts |
|---|---|
| `test_importable` | `from code_analyzer.llm.provider import LLMProvider` succeeds |
| `test_protocol_attrs_contains_both_methods` | `"complete_with_tool"` and `"complete_text"` both in `__protocol_attrs__` |
| `test_protocol_attrs_exact_set` | `__protocol_attrs__` == exactly `{"complete_with_tool", "complete_text"}` — no silent extras |
| `test_no_sdk_names_in_provider_module_namespace` | `"anthropic"` and `"openai"` not in `vars(provider_module)` |

#### Test class 2 — `TestLLMProviderRuntimeCheckable`

| Test | What it asserts |
|---|---|
| `test_conforming_class_passes_isinstance` | A class with both methods → `isinstance(obj, LLMProvider)` is `True` |
| `test_class_missing_one_method_fails_isinstance` | A class with only `complete_with_tool` → `isinstance` is `False` |
| `test_empty_class_fails_isinstance` | A class with no methods → `isinstance` is `False` |
| `test_plain_object_fails_isinstance` | `isinstance(object(), LLMProvider)` is `False` |

#### Test class 3 — `TestLLMProviderSurface`

| Test | What it asserts |
|---|---|
| `test_llmcallmetadata_importable_from_types` | `LLMCallMetadata` is the same object whether imported from `types` or the test file |
| `test_provider_module_does_not_import_client` | `LLMClient` is not in `provider.py`'s namespace (provider.py has no `client.py` dependency) |

---

### 3. A Note on the SDK-isolation Test

The initial draft used `assert "anthropic" not in sys.modules`. This **failed**
in a full pytest run because `test_llm_client.py` (which imports `LLMClient`
which imports `anthropic`) runs earlier in the session, leaving `"anthropic"`
already in `sys.modules`.

The correct check is `assert "anthropic" not in vars(mod)` — it inspects
`provider.py`'s **own module namespace**. If `provider.py` had `import anthropic`
or `from anthropic import …` at the top, the name `"anthropic"` would appear
in `vars(mod)`. Since `provider.py` has no such import, the assertion passes
regardless of what other tests have previously imported.

This same technique (checking `vars(module)` rather than `sys.modules`) will
be used in T061 for the full AST-gate extension test.

---

### 4. Verification Results

```
pytest tests/unit/test_provider.py -v
→ 10 passed in 0.01s  ✅

pytest --tb=no
→ 883 passed (+10 vs T008), 107 skipped, 0 failed  ✅
```

---

### 5. Phase 2B Checkpoint — Formally PASSED ✅

**Checkpoint B**: *"Protocol defined and importable; no production caller uses it yet."*

| Condition | Task | Status |
|---|---|---|
| `LLMProvider` Protocol created in `llm/provider.py` | T009 | ✅ |
| `__protocol_attrs__` reports `{complete_with_tool, complete_text}` | **T010** | ✅ |
| `@runtime_checkable` confirmed working | **T010** | ✅ |
| No SDK names in provider.py's namespace | **T010** | ✅ |
| 10 new provider tests pass | **T010** | ✅ |
| Full suite: 883 passed, 0 failed | **T010** | ✅ |

**Phase 2B is complete.** Phase 2C begins with T011: create
`src/code_analyzer/llm/providers/` package and `AnthropicProvider` class.

---

---

## T011 — Create `llm/providers/` Package and `AnthropicProvider` Skeleton ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: C — `AnthropicProvider` extraction (FR-002, FR-003)

---

### 1. What This Task Is and Why It Exists

T011 is the first step of Phase 2C. It creates the **container** for all
concrete LLM provider implementations:

- `src/code_analyzer/llm/providers/__init__.py` — empty package marker
- `src/code_analyzer/llm/providers/anthropic.py` — `AnthropicProvider` skeleton

The skeleton has:
- All final imports wired (including `import anthropic` — the only permitted
  location in `src/code_analyzer/`)
- The correct constructor signature
- The three public/private method signatures that match `LLMClient` exactly
- Method bodies that raise `NotImplementedError` — the actual bodies move in
  T012–T014

Creating the skeleton first (separate from moving the bodies) means each
subsequent task (T012, T013, T014) has a clear, single-purpose change: "move
this block from `client.py` into this method stub."

---

### 2. Architecture Position

```
src/code_analyzer/llm/
├── __init__.py          ← T007: re-exports LLMClient + types
├── client.py            ← still owns live call paths (until T015)
├── provider.py          ← T009: LLMProvider Protocol
├── types.py             ← T005: LLMCallMetadata + 7 exceptions
└── providers/           ← T011: NEW package
    ├── __init__.py      ← empty marker
    └── anthropic.py     ← T011: AnthropicProvider skeleton
                            T012: _call_api, _extract_tool_block, _extract_text
                            T013: complete_with_tool, complete_text + free helpers
                            T014: __init__ body + SDK construction
```

---

### 3. What Was Created

#### `src/code_analyzer/llm/providers/__init__.py`

A 2-line comment marker:

```python
# Concrete LLMProvider implementations.
# Each sub-module imports only the SDK it wraps; no cross-provider imports.
```

#### `src/code_analyzer/llm/providers/anthropic.py`

163-line skeleton with full imports and 6 method stubs:

**Imports (from data-model §2 — exactly as prescribed):**

```python
from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any, TypeVar, cast

import anthropic                 # ← only permitted SDK import in src/code_analyzer/
import structlog
from pydantic import BaseModel, ValidationError

from code_analyzer.llm.types import (
    LLMAuthError, LLMCallMetadata, LLMConnectionError,
    LLMModelDeprecatedError, LLMRateLimitError,
    LLMSchemaValidationError, LLMUnexpectedError,
)
from code_analyzer.logging_events import (
    EVENT_ENRICHMENT_METHOD_LLM_CALL_RETRIED,
    EVENT_ERROR_LLM_AUTH, EVENT_ERROR_LLM_MODEL_DEPRECATED,
    EVENT_ERROR_LLM_RATE_LIMIT, EVENT_ERROR_LLM_VALIDATION_FAILURE,
)

if TYPE_CHECKING:
    import httpx
    from code_analyzer.config import AnthropicSettings, CostPricing  # T029
```

**`AnthropicSettings` forward-reference:** `AnthropicSettings` doesn't exist
in `config.py` yet (added in T029). Using `TYPE_CHECKING` guard and
`from __future__ import annotations` (PEP 563) means the annotation is never
evaluated at runtime — it's treated as a string. No `ImportError` today; the
actual class will be in place before T014 (which needs it at runtime).

**Constructor and 5 method stubs** — all `raise NotImplementedError("… (T0xx)")`:
- `__init__` — wired in T014
- `complete_with_tool` — wired in T013
- `complete_text` — wired in T013
- `_call_api` — wired in T012
- `_extract_tool_block` — wired in T012
- `_extract_text` — wired in T012

All stubs have `# pragma: no cover` so coverage doesn't penalise them.

---

### 4. Design Decisions

#### Decision 1: Skeleton-first, then move bodies in T012–T014

Separating "scaffold the class" from "move the logic" makes each subsequent
task minimal and independently reviewable. It also means T011's diff is 100%
additive — no existing file is touched, so there's zero regression risk at
this step.

#### Decision 2: `AnthropicSettings` under `TYPE_CHECKING` only

The task note is explicit: `AnthropicSettings` doesn't exist until T029. By
placing it under `TYPE_CHECKING`, we get full type-checker support today (mypy
resolves it) without a runtime `ImportError`. The `from __future__ import
annotations` pragma (PEP 563) defers evaluation of all annotations, so the
`settings: AnthropicSettings` parameter annotation never triggers a lookup at
runtime until T029 lands.

#### Decision 3: `import anthropic` at module top-level, not lazy

`providers/anthropic.py` is allowed to import the Anthropic SDK at the top
level — that's its entire purpose. The **factory** (`factory.py`, T016) will
use a lazy `from code_analyzer.llm.providers.anthropic import AnthropicProvider`
inside the dispatch branch, so `factory.py` importing doesn't eagerly pull in
the SDK. But once the factory decides "yes, use Anthropic", loading the module
is the right thing to do.

---

### 5. Verification Results

```
# All 6 methods present
AnthropicProvider.__init__                OK
AnthropicProvider.complete_with_tool      OK
AnthropicProvider.complete_text           OK
AnthropicProvider._call_api               OK
AnthropicProvider._extract_tool_block     OK
AnthropicProvider._extract_text           OK

# Stubs raise NotImplementedError as expected
All 6 stubs: NotImplementedError confirmed

# anthropic IS in this module's namespace (correctly, it is the sole SDK importer)
anthropic in providers/anthropic.py vars: OK

pytest --tb=no  →  883 passed, 107 skipped, 0 failed ✅ (baseline unchanged)
```

---

### 6. Phase 2C Status

| Task | Description | Status |
|---|---|---|
| T011 | Create `providers/` package + `AnthropicProvider` skeleton | ✅ |
| T012 | Move `_call_api`, `_extract_tool_block`, `_extract_text` | pending |
| T013 | Move `complete_with_tool`, `complete_text` + free helpers | pending |
| T014 | Move `__init__` body; wire SDK construction + `httpx_client` seam | pending |
| T015 | Verify `client.py` has zero `anthropic.*` hits; 24 tests pass | pending |

**Checkpoint C** ("AnthropicProvider exists and contains all the Anthropic-specific
logic; LLMClient still owns the call paths but does not import the SDK
directly") will be reached after T015.

---

---

## T012 — Move `_call_api`, `_extract_tool_block`, `_extract_text` into `AnthropicProvider` ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: C — `AnthropicProvider` extraction (FR-002)

---

### 1. What This Task Is and Why It Exists

T012 fills in the first three private method stubs in `AnthropicProvider`,
moving the actual implementation logic from `client.py`:

| Method | What it does |
|---|---|
| `_call_api` | Calls `client.messages.create(...)` and maps every Anthropic SDK exception to our typed hierarchy |
| `_extract_tool_block` | Finds the `tool_use` block in a response's content list |
| `_extract_text` | Extracts the text string from a text-block response |

This is a copy-and-move operation — `client.py`'s private methods are left
intact for now (they still power the 24 `test_llm_client.py` tests). The
`client.py` cleanup happens in T014 when `LLMClient.__init__` is rewritten to
create an `AnthropicProvider` and delegate.

`_extract_retry_after` was also moved in this task (as a module-level free
function in `providers/anthropic.py`) because `_call_api` calls it directly.
The tasks.md plan places it in T013 with the other free helpers, but it is
a hard dependency of `_call_api` so it was pulled forward here.

---

### 2. What Changed

**File modified**: `src/code_analyzer/llm/providers/anthropic.py`

#### Added: `_extract_retry_after` module-level function

```python
def _extract_retry_after(exc: anthropic.RateLimitError) -> float | None:
    """Extract Retry-After seconds from the response headers when available."""
    try:
        header = exc.response.headers.get("retry-after")
        return float(header) if header is not None else None
    except Exception:  # noqa: BLE001
        return None
```

Placed just before the class definition so `_call_api` can call it as a
module-level function. Identical to the original in `client.py`.

#### Filled in: `_call_api` (replacing `NotImplementedError` stub)

The body is verbatim from `LLMClient._call_api` with **two substitutions**:

| Old (`client.py`) | New (`providers/anthropic.py`) |
|---|---|
| `self._config.model` | `self._settings.model` |
| `self._config.max_tokens` | `self._settings.max_tokens` |

These are the only changes. All exception mapping (`LLMConnectionError`,
`LLMRateLimitError`, `LLMAuthError`, `LLMModelDeprecatedError`,
`LLMUnexpectedError`) is moved verbatim. The call `_extract_retry_after(exc)`
remains a module-level call (not `self._…`) because it's a pure function with
no instance state.

#### Filled in: `_extract_tool_block` — verbatim from `client.py`

#### Filled in: `_extract_text` — verbatim from `client.py`

**File not changed**: `src/code_analyzer/llm/client.py`

`client.py` keeps its private methods intact. `LLMClient.complete_with_tool`
and `LLMClient.complete_text` still call `self._call_api` and friends directly
— those methods are on `LLMClient` and continue to work unchanged. This is the
temporary dual-existence state; it ends in T014.

---

### 3. Design Decision: Why Move `_extract_retry_after` Now

`_extract_retry_after` takes an `anthropic.RateLimitError` and has no `self`
or instance state. It is called on line 3 of `_call_api`'s rate-limit handler.
If we left it in `client.py` and had `_call_api` import it from there, we'd
create a circular dependency (`providers.anthropic` → `client`). The correct
home is `providers/anthropic.py` itself, right before the class. T013 will
note this function was already moved.

---

### 4. Verification Results

```
_extract_retry_after importable as module-level function: OK
_call_api: real body, self._settings refs, SDK exception mapping: OK
_extract_tool_block: real body: OK
_extract_text: real body: OK
__init__, complete_with_tool, complete_text still raise NotImplementedError: OK

pytest --tb=no  →  883 passed, 107 skipped, 0 failed ✅ (baseline unchanged)
```

---

### 5. Phase 2C Status

| Task | Description | Status |
|---|---|---|
| T011 | Create `providers/` package + skeleton | ✅ |
| T012 | Move `_call_api`, `_extract_tool_block`, `_extract_text` + `_extract_retry_after` | ✅ |
| T013 | Move `complete_with_tool`, `complete_text` + remaining free helpers | pending |
| T014 | Move `__init__` body; wire SDK construction; rewrite `LLMClient` to delegate | pending |
| T015 | Verify zero `anthropic` refs in `client.py`; 24 tests pass | pending |

---

---

## T013 — Move `complete_with_tool`, `complete_text` + Remaining Free Helpers into `AnthropicProvider` ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: C — `AnthropicProvider` extraction (FR-002)

---

### 1. What This Task Is and Why It Exists

T013 completes the "logic migration" phase for `AnthropicProvider`. After T012
the three private helpers had real bodies. T013 fills in the two public methods
and adds the remaining free helpers they depend on.

Items moved from `client.py` to `providers/anthropic.py`:

| Item | Type | Notes |
|---|---|---|
| `_RETRY_PROMPT_TEMPLATE` | module-level constant | Verbatim |
| `_compute_cost` | module-level free function | Verbatim |
| `_build_metadata` | module-level free function | Verbatim (calls `_compute_cost`) |
| `complete_with_tool` body | public method | Verbatim (calls `_RETRY_PROMPT_TEMPLATE`, `_build_metadata`, `self._pricing`) |
| `complete_text` body | public method | Verbatim (calls `_build_metadata`, `self._pricing`) |

`_extract_retry_after` (also a free helper) was already moved in T012. T013
notes this and skips it.

`client.py` is still untouched — the big cut-over happens in T014.

---

### 2. What Changed

**File modified**: `src/code_analyzer/llm/providers/anthropic.py`

#### Added to module-level helpers section

```python
_RETRY_PROMPT_TEMPLATE = (
    "Your previous response could not be parsed as the required schema.\n"
    "The validation error was:\n"
    "{error_json}\n\n"
    "Please call the {tool_name} tool again with valid arguments."
)

def _compute_cost(
    tokens_prompt: int, tokens_response: int, pricing: CostPricing
) -> float:
    return (tokens_prompt * pricing.input_per_million / 1_000_000) + (
        tokens_response * pricing.output_per_million / 1_000_000
    )

def _build_metadata(
    response: anthropic.types.Message,
    start_ms: float,
    pricing: CostPricing,
    prompt_version: str,
    tokens_prompt_extra: int = 0,
    tokens_response_extra: int = 0,
) -> LLMCallMetadata:
    tokens_prompt = response.usage.input_tokens + tokens_prompt_extra
    tokens_response = response.usage.output_tokens + tokens_response_extra
    return LLMCallMetadata(
        model=response.model,
        tokens_prompt=tokens_prompt,
        tokens_response=tokens_response,
        latency_ms=int(time.monotonic() * 1000 - start_ms),
        cost_usd=_compute_cost(tokens_prompt, tokens_response, pricing),
        request_id=response.id,
        prompt_version=prompt_version,
    )
```

All three are verbatim from `client.py`. `_build_metadata` calls `_compute_cost`
and `time.monotonic()` — both are now available in the same module.

#### Filled in: `complete_with_tool` (replacing stub)

Verbatim body from `LLMClient.complete_with_tool`. **Zero attribute
substitutions needed**: the method calls `self._pricing` (same attribute name
in both `LLMClient` and `AnthropicProvider`), module-level `_RETRY_PROMPT_TEMPLATE`
and `_build_metadata` (both now in `providers/anthropic.py`), and
`self._call_api`/`self._extract_tool_block` (both already in `AnthropicProvider`
from T012). No source-level changes from the original.

#### Filled in: `complete_text` (replacing stub)

Verbatim body from `LLMClient.complete_text`. Same reasoning — no substitutions.

---

### 3. Module-Level Helper Ordering

The helpers section in `anthropic.py` is now ordered:

```
_RETRY_PROMPT_TEMPLATE   ← T013 (constant used by complete_with_tool)
_compute_cost            ← T013 (called by _build_metadata)
_extract_retry_after     ← T012 (called by _call_api)
_build_metadata          ← T013 (calls _compute_cost; used by both public methods)
```

`_build_metadata` must come after `_compute_cost` (which it calls). The
`_extract_retry_after` helper sits between them in the file order, which is
fine since Python resolves module-level names at call time, not definition time.

---

### 4. State of `AnthropicProvider` After T013

| Method | Status |
|---|---|
| `__init__` | Still `NotImplementedError` stub — wired in T014 |
| `complete_with_tool` | ✅ Real body (moved from `client.py`) |
| `complete_text` | ✅ Real body (moved from `client.py`) |
| `_call_api` | ✅ Real body (moved in T012) |
| `_extract_tool_block` | ✅ Real body (moved in T012) |
| `_extract_text` | ✅ Real body (moved in T012) |

`AnthropicProvider` now has all the logic it needs to function — it just can't
be instantiated yet because `__init__` raises. T014 fixes that.

---

### 5. Verification Results

```
_compute_cost, _build_metadata, _RETRY_PROMPT_TEMPLATE: OK
complete_with_tool: real body with retry logic: OK
complete_text: real body: OK
__init__ still raises NotImplementedError (T014): OK
_compute_cost(1M + 1M tokens @ 3+15 USD/M) = 18.0 USD: OK

pytest --tb=no  →  883 passed, 107 skipped, 0 failed ✅ (baseline unchanged)
```

---

### 6. Phase 2C Status

| Task | Description | Status |
|---|---|---|
| T011 | Create `providers/` package + skeleton | ✅ |
| T012 | Move `_call_api`, `_extract_tool_block`, `_extract_text` + `_extract_retry_after` | ✅ |
| T013 | Move `complete_with_tool`, `complete_text` + `_compute_cost`, `_build_metadata`, `_RETRY_PROMPT_TEMPLATE` | ✅ |
| T014 | Move `__init__` body; rewrite `LLMClient` to delegate to `AnthropicProvider` | pending |
| T015 | Verify zero `anthropic` refs in `client.py`; 24 tests pass | pending |

---

---

## T014 — Wire `AnthropicProvider.__init__`; Rewrite `LLMClient` as Pure Delegation Façade ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: C — `AnthropicProvider` extraction (FR-002, FR-003)

---

### 1. What This Task Is and Why It Exists

T014 is the **cut-over** task — the moment the live call path through
`LLMClient` switches from running directly in `client.py` to running through
`AnthropicProvider`. Before T014, `client.py` still had all the logic. After
T014, `client.py` is a 110-line file with no Anthropic SDK dependency.

Two things happen:

1. **`AnthropicProvider.__init__` gets its real body** — the constructor that
   creates the `anthropic.Anthropic` SDK client is no longer a stub.

2. **`LLMClient` is rewritten** as a pure delegation façade:
   - `__init__` creates an `AnthropicProvider` and stores it as `self._provider`
   - `complete_with_tool` and `complete_text` delegate to `self._provider`
   - All private methods, free helpers, logging imports, SDK imports are removed

---

### 1a. Design Diagram — `AnthropicProvider` (as built in Phase 2C)

#### Class structure

```
┌─────────────────────────────────────────────────────────────────────┐
│  src/code_analyzer/llm/providers/anthropic.py                       │
│                                                                     │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │  «module-level»                                              │   │
│  │                                                              │   │
│  │  _RETRY_PROMPT_TEMPLATE  (constant)                          │   │
│  │  _compute_cost(tokens_prompt, tokens_response, pricing)      │   │
│  │  _extract_retry_after(exc: RateLimitError) → float|None      │   │
│  │  _build_metadata(response, start_ms, pricing, ...)           │   │
│  │       └─ calls _compute_cost                                 │   │
│  └──────────────────────────────────────────────────────────────┘   │
│                                                                     │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │  class AnthropicProvider                                     │   │
│  │                                                              │   │
│  │  ── Constructor ──────────────────────────────────────────   │   │
│  │  __init__(settings, cost_pricing, httpx_client=None)         │   │
│  │    self._settings   ← AnthropicSettings (model, max_tokens,  │   │
│  │                        api_key_env)                          │   │
│  │    self._pricing    ← CostPricing (input/output $/M tokens)  │   │
│  │    self._client     ← anthropic.Anthropic(...)               │   │
│  │          ╔══════════════════════════════════════╗            │   │
│  │          ║  test path (httpx_client != None):   ║            │   │
│  │          ║  Anthropic(api_key=test-placeholder, ║            │   │
│  │          ║            http_client=httpx_client, ║            │   │
│  │          ║            max_retries=0)            ║            │   │
│  │          ║  prod path (httpx_client is None):   ║            │   │
│  │          ║  Anthropic(api_key=env_var_value)    ║            │   │
│  │          ╚══════════════════════════════════════╝            │   │
│  │                                                              │   │
│  │  ── Public API (LLMProvider Protocol surface) ────────────   │   │
│  │  complete_with_tool(system, user, tool_name,                 │   │
│  │                     tool_input_schema, response_model,       │   │
│  │                     prompt_version)                          │   │
│  │    → tuple[T, LLMCallMetadata]                               │   │
│  │         ├─ calls _call_api(...)        ← builds SDK request  │   │
│  │         ├─ calls _extract_tool_block() ← finds tool_use block│   │
│  │         ├─ validates response_model (Pydantic)               │   │
│  │         ├─ on ValidationError: retry once via _call_api      │   │
│  │         │    └─ uses _RETRY_PROMPT_TEMPLATE for feedback msg │   │
│  │         └─ calls _build_metadata()    ← builds telemetry     │   │
│  │                                                              │   │
│  │  complete_text(system, user, prompt_version)                 │   │
│  │    → tuple[str, LLMCallMetadata]                             │   │
│  │         ├─ calls _call_api(...)        ← no tools/tool_choice│   │
│  │         ├─ calls _extract_text()       ← content[0].text     │   │
│  │         └─ calls _build_metadata()                           │   │
│  │                                                              │   │
│  │  ── Private helpers ───────────────────────────────────────  │   │
│  │  _call_api(system, messages, tools?, tool_choice?)           │   │
│  │    → anthropic.types.Message                                 │   │
│  │         └─ maps SDK exceptions → LLM* hierarchy:             │   │
│  │              APIConnectionError  → LLMConnectionError        │   │
│  │              APITimeoutError     → LLMConnectionError        │   │
│  │              RateLimitError      → LLMRateLimitError         │   │
│  │                └─ calls _extract_retry_after(exc)            │   │
│  │              AuthenticationError → LLMAuthError              │   │
│  │              PermissionDeniedError→ LLMAuthError             │   │
│  │              NotFoundError       → LLMModelDeprecatedError   │   │
│  │              APIStatusError      → LLMUnexpectedError        │   │
│  │              Exception           → LLMUnexpectedError        │   │
│  │                                                              │   │
│  │  _extract_tool_block(response, tool_name)                    │   │
│  │    → anthropic.types.ToolUseBlock  (or LLMUnexpectedError)   │   │
│  │                                                              │   │
│  │  _extract_text(response)                                     │   │
│  │    → str  (or LLMUnexpectedError if not a text block)        │   │
│  └──────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘
```

#### Complete call flow — `complete_with_tool` (happy path)

```
Pipeline code (enricher/auditor)
        │
        │  llm_client.complete_with_tool(system, user, tool_name,
        │                                tool_input_schema, MethodSpec,
        │                                "enrichment-v1.0")
        ▼
┌─────────────────────────────────────┐
│  LLMClient (llm/client.py)          │   ← façade; no SDK import
│  self._provider.complete_with_tool(…) │
└──────────────┬──────────────────────┘
               │
               ▼
┌─────────────────────────────────────────────────┐
│  AnthropicProvider.complete_with_tool           │
│                                                 │
│  1. start_ms = time.monotonic() * 1000          │
│  2. _call_api(system, messages=[user_msg],      │
│               tools=[schema], tool_choice=force)│
│      │                                          │
│      ▼                                          │
│  ┌───────────────────────────────────────────┐  │
│  │ anthropic.Anthropic.messages.create(      │  │
│  │   model=settings.model,                  │  │
│  │   max_tokens=settings.max_tokens,         │  │
│  │   temperature=0.0,                        │  │
│  │   system=..., messages=...,               │  │
│  │   tools=..., tool_choice=...             │  │
│  │ )  ←── respx intercepts in tests         │  │
│  └──────────────┬────────────────────────────┘  │
│                 │ anthropic.types.Message        │
│  3. _extract_tool_block(response, tool_name)     │
│      → ToolUseBlock (input: dict)               │
│  4. response_model.model_validate(tool_input)   │
│      → MethodSpec instance                      │
│      [on ValidationError: retry once]           │
│  5. _build_metadata(response, start_ms,         │
│                     self._pricing, prompt_ver)  │
│      → LLMCallMetadata(model, tokens_prompt,    │
│                        tokens_response,         │
│                        latency_ms, cost_usd,    │
│                        request_id, ...)         │
│  6. return (MethodSpec, LLMCallMetadata)        │
└─────────────────────────────────────────────────┘
               │
               ▼
        (MethodSpec, LLMCallMetadata) returned to enricher
```

#### Key design properties

| Property | How it's achieved |
|---|---|
| **SDK isolation** | `import anthropic` appears only here; AST gate (T061) enforces it |
| **Retry-on-validation** | `complete_with_tool` retries once with `_RETRY_PROMPT_TEMPLATE` feedback turn |
| **Cost telemetry** | `_build_metadata` accumulates retry tokens so cost_usd covers the full interaction |
| **Test seam** | `httpx_client` forwarded to `anthropic.Anthropic(http_client=…, max_retries=0)` |
| **Exception identity** | All 7 exception classes imported from `types.py`; identical class objects to pre-refactor |
| **Reproducibility** | `temperature=0.0` hardcoded in `_call_api` (Constitution Principle V) |

---

### 2. What Changed

#### `src/code_analyzer/llm/providers/anthropic.py` — `__init__` wired

The `NotImplementedError` stub replaced with the real body (verbatim from
the pre-refactor `LLMClient.__init__`, with `config` → `settings`):

```python
def __init__(
    self,
    settings: AnthropicSettings,
    cost_pricing: CostPricing,
    httpx_client: httpx.Client | None = None,
) -> None:
    self._settings = settings
    self._pricing = cost_pricing
    api_key = os.environ.get(settings.api_key_env, "")
    if httpx_client is not None:
        _test_key = api_key or "test-placeholder-key"
        self._client = anthropic.Anthropic(
            api_key=_test_key, http_client=httpx_client, max_retries=0
        )
    else:
        self._client = anthropic.Anthropic(api_key=api_key)
```

The `test-placeholder-key` fallback (line 4 of the `if` branch) is preserved
exactly — this is what makes `respx`-based tests work when `ANTHROPIC_API_KEY`
is not set in the test environment.

#### `src/code_analyzer/llm/client.py` — rewritten as pure façade

The file shrank from 403 lines to 110 lines. What was removed vs. kept:

| Element | Before T014 | After T014 |
|---|---|---|
| `import anthropic` | ✅ present | ❌ removed |
| `import os`, `import time` | ✅ present | ❌ removed |
| `import structlog` / `logger` | ✅ present | ❌ removed |
| `from pydantic import ValidationError` | ✅ present | ❌ removed |
| Logging events imports | ✅ present | ❌ removed |
| `_RETRY_PROMPT_TEMPLATE` constant | ✅ present | ❌ removed |
| `_compute_cost`, `_extract_retry_after`, `_build_metadata` | ✅ present | ❌ removed |
| `LLMClient._call_api` | ✅ present | ❌ removed |
| `LLMClient._extract_tool_block` | ✅ present | ❌ removed |
| `LLMClient._extract_text` | ✅ present | ❌ removed |
| Backward-compat type re-exports | ✅ present | ✅ kept |
| `LLMClient.__init__` | constructs SDK client directly | creates `AnthropicProvider` |
| `LLMClient.complete_with_tool` | 96-line body | 8-line delegation |
| `LLMClient.complete_text` | 8-line body | 5-line delegation |

**New `LLMClient.__init__`:**

```python
def __init__(
    self,
    config: LLMConfig,
    cost_pricing: CostPricing,
    httpx_client: httpx.Client | None = None,
) -> None:
    # T014: construct provider directly; T020 will switch to factory.
    self._provider: LLMProvider = AnthropicProvider(
        settings=config,
        cost_pricing=cost_pricing,
        httpx_client=httpx_client,
    )
```

**New `complete_with_tool`:**

```python
def complete_with_tool(self, system, user, tool_name,
                       tool_input_schema, response_model, prompt_version):
    return self._provider.complete_with_tool(
        system=system, user=user, tool_name=tool_name,
        tool_input_schema=tool_input_schema,
        response_model=response_model, prompt_version=prompt_version,
    )
```

---

### 3. The `settings=config` Compatibility Bridge

`AnthropicProvider.__init__` is annotated `settings: AnthropicSettings`.
`AnthropicSettings` doesn't exist until T029. `LLMClient.__init__` passes
a `LLMConfig` object.

This works at runtime because:
1. `from __future__ import annotations` in both files makes all annotations
   strings — they're **never evaluated** at runtime (PEP 563)
2. The `AnthropicProvider.__init__` body accesses `settings.model`,
   `settings.max_tokens`, and `settings.api_key_env` — all three are present
   on `LLMConfig` with the same names and semantics
3. No `isinstance` check is performed anywhere

This is a deliberate temporary state. T029 will add `AnthropicSettings` to
`config.py` and T031 will verify the full config migration path.

---

### 4. The `httpx_client` Forwarding Chain

One of the critical behaviors to preserve is the `respx`-injection seam
(FR-003, SC-008). The chain is now:

```
test code
  → LLMClient(config, pricing, httpx_client=mock_client)
      → AnthropicProvider(settings=config, cost_pricing=pricing,
                          httpx_client=mock_client)
          → anthropic.Anthropic(http_client=mock_client, max_retries=0)
              → respx intercepts requests at https://api.anthropic.com
```

The `httpx_client` is forwarded through two constructor calls with no
modification. All 24 pre-existing `test_llm_client.py` tests use `respx`
and continued to pass, confirming the chain is intact.

---

### 5. Verification Results

```
pytest tests/unit/test_llm_client.py -v
→ 24 passed in 0.94s  ✅
   (first run where calls traverse client.py → AnthropicProvider → anthropic SDK)

pytest --tb=no
→ 883 passed, 107 skipped, 0 failed  ✅ (baseline unchanged)

# Zero anthropic references remaining in client.py (verified in T015)
```

---

### 6. Phase 2C Status

| Task | Description | Status |
|---|---|---|
| T011 | Create `providers/` package + skeleton | ✅ |
| T012 | Move `_call_api`, `_extract_tool_block`, `_extract_text` + `_extract_retry_after` | ✅ |
| T013 | Move `complete_with_tool`, `complete_text` + free helpers | ✅ |
| T014 | Wire `AnthropicProvider.__init__`; rewrite `LLMClient` as façade | ✅ |
| T015 | Verify zero `anthropic` refs in `client.py`; 24 tests pass | pending |

---

---

## T015 — Phase 2C Verification Gate: SDK Boundary + 24 Tests ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: C — `AnthropicProvider` extraction — checkpoint gate

---

### 1. What This Task Is

T015 is a **verification-only task** — no source files modified. It formally
confirms Checkpoint C by running two prescribed checks.

---

### 2. What Was Verified

#### Check 1 — Zero Anthropic SDK references in `client.py`

```
grep -n '^import anthropic\|^from anthropic' src/code_analyzer/llm/client.py
→ NONE — SDK not imported directly ✅
```

A broad `grep '\banthropic\b'` finds two occurrences, both non-violations:

| Line | Content | Verdict |
|---|---|---|
| 12 | Docstring mention: `(``from code_analyzer.llm.providers.anthropic import AnthropicProvider``)` | Excluded (docstring) |
| 35 | `from code_analyzer.llm.providers.anthropic import AnthropicProvider` | Non-violation — this imports from **our own module** (`code_analyzer.llm.providers.anthropic`), not the Anthropic SDK (`anthropic`) |

The critical gate: `import anthropic` and `from anthropic import …` appear **zero times**. Constitution Principle VIII is satisfied for `client.py`.

#### Check 2 — 24 pre-existing LLM client tests pass

```
pytest tests/unit/test_llm_client.py -q
→ 24 passed ✅
```

These tests exercise `complete_with_tool` (happy path, retry, schema error,
rate limit, auth, cost) and `complete_text` through the full
`LLMClient → AnthropicProvider → anthropic SDK (respx-mocked)` chain.
Every path is byte-equivalent to the pre-refactor direct path.

#### Full suite

```
pytest --tb=no
→ 883 passed, 107 skipped, 0 failed ✅
```

---

### 3. Checkpoint C — Formally PASSED ✅

**Checkpoint C**: *"AnthropicProvider exists and contains all the
Anthropic-specific logic; LLMClient still owns the call paths but does not
import the SDK directly."*

| Condition | Task | Status |
|---|---|---|
| `AnthropicProvider` class created in `providers/anthropic.py` | T011 | ✅ |
| `_call_api`, `_extract_tool_block`, `_extract_text` in `AnthropicProvider` | T012 | ✅ |
| `complete_with_tool`, `complete_text` + all free helpers in `AnthropicProvider` | T013 | ✅ |
| `AnthropicProvider.__init__` wired; `LLMClient` rewritten as façade | T014 | ✅ |
| Zero `import anthropic` in `client.py` | **T015** | ✅ |
| 24 tests pass through `LLMClient → AnthropicProvider` chain | **T015** | ✅ |
| 883 tests pass, 0 fail | **T015** | ✅ |

**SC-001 partial**: T015 is the second formal SC-001 check (first was T008). PASS.

**Phase 2C is complete.** Phase 2D begins with T016: create the factory
(`llm/factory.py`) with `build_llm_provider`.

---

---

## T016 — Create `llm/factory.py` with `build_llm_provider` ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: D — Factory (FR-005, FR-010, FR-012)

---

### 1. What This Task Is and Why It Exists

T016 creates the **single dispatch point** for LLM provider construction
(Constitution Principle VIII, FR-005). After Phase 2D, all production code
that needs an `LLMProvider` will go through `build_llm_provider(config)` —
which is the only module allowed to import concrete provider classes.

This mirrors the existing `graph/factory.py` shape exactly:
- `_VALID_BACKENDS = frozenset(…)` → `_VALID_PROVIDERS = frozenset({"anthropic"})`
- `build_graph_store(config, backend)` → `build_llm_provider(config)`
- Lazy imports inside each dispatch branch
- Loud, named error messages on both failure paths

T016 is purely additive — one new file, no existing files modified.

---

### 2. What Was Created

**New file**: `src/code_analyzer/llm/factory.py` (75 lines)

```python
from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from code_analyzer.config import AppConfig
    from code_analyzer.llm.provider import LLMProvider

_VALID_PROVIDERS = frozenset({"anthropic"})


def build_llm_provider(config: AppConfig) -> LLMProvider:
    name = config.llm.provider
    if name not in _VALID_PROVIDERS:
        msg = (
            f"Unknown LLM provider {name!r}. "
            f"Valid values are: {', '.join(sorted(_VALID_PROVIDERS))}"
        )
        raise ValueError(msg)

    if name == "anthropic":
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

    raise AssertionError(f"unreachable: provider {name!r} passed validation")
```

**Zero module-level imports of concrete classes.** The only top-level imports
are `__future__` and `TYPE_CHECKING`-guarded type stubs. The `AnthropicProvider`
import lives inside the `if name == "anthropic":` branch (FR-009, R0.3).

---

### 3. Diagrams

#### Diagram A — Factory call-flow (all three paths)

```mermaid
flowchart TD
    CALLER["Pipeline / LLMClient\nbuild_llm_provider(config)"]
    CHECK{"config.llm.provider\nin _VALID_PROVIDERS?"}
    VE["❌ raise ValueError\n'Unknown LLM provider X.\nValid values are: anthropic'"]
    BRANCH_A{"name == 'anthropic'?"}
    LAZY_IMPORT["Lazy import:\nfrom ...providers.anthropic\nimport AnthropicProvider"]
    IMPORT_OK{"ImportError?"}
    RE["❌ raise RuntimeError\n'anthropic SDK not installed.\npip install / uv add'"]
    CONSTRUCT["AnthropicProvider(\n  settings=config.llm.anthropic,\n  cost_pricing=config.cost.pricing_for(...)\n)"]
    RETURN["✅ return LLMProvider"]
    UNREACHABLE["AssertionError\nunreachable guard"]

    CALLER --> CHECK
    CHECK -- "NO" --> VE
    CHECK -- "YES" --> BRANCH_A
    BRANCH_A -- "yes" --> LAZY_IMPORT
    BRANCH_A -- "no (future providers)" --> UNREACHABLE
    LAZY_IMPORT --> IMPORT_OK
    IMPORT_OK -- "yes" --> RE
    IMPORT_OK -- "no" --> CONSTRUCT
    CONSTRUCT --> RETURN

    style VE fill:#fdd,stroke:#c00
    style RE fill:#fdd,stroke:#c00
    style UNREACHABLE fill:#fdd,stroke:#c00
    style RETURN fill:#dfd,stroke:#090
    style LAZY_IMPORT fill:#ffd,stroke:#990
```

#### Diagram B — Import boundary: what loads when

```mermaid
flowchart LR
    subgraph AT_IMPORT_TIME["At import time\n(import code_analyzer.llm.factory)"]
        direction TB
        F1["factory.py module-level:\n__future__, TYPE_CHECKING\n_VALID_PROVIDERS = frozenset(…)"]
        F2["TYPE_CHECKING only\n(never at runtime):\n  AppConfig\n  LLMProvider"]
        F1 -.->|"guarded by\nTYPE_CHECKING"| F2
    end

    subgraph AT_CALL_TIME["At call time\n(build_llm_provider(config) invoked)"]
        direction TB
        C1["from ...providers.anthropic\nimport AnthropicProvider"]
        C2["import anthropic\n(vendor SDK)"]
        C3["AnthropicProvider.__init__()"]
        C1 --> C2 --> C3
    end

    AT_IMPORT_TIME -->|"first call with\nprovider='anthropic'"| AT_CALL_TIME

    style AT_IMPORT_TIME fill:#e8f4f8,stroke:#369
    style AT_CALL_TIME fill:#f8f4e8,stroke:#963
    style C2 fill:#ffd,stroke:#990
```

#### Diagram C — Where factory.py fits in the full module graph

```mermaid
flowchart TD
    CLI["CLI / Pipeline code\n(enricher, synthesizer, etc.)"]
    CLIENT["llm/client.py\nLLMClient façade"]
    FACTORY["llm/factory.py\nbuild_llm_provider()\n━━━━━━━━━━━━━━━━━\n_VALID_PROVIDERS\n= frozenset({'anthropic'})"]
    PROTOCOL["llm/provider.py\nLLMProvider Protocol"]
    ANTHROPIC["llm/providers/anthropic.py\nAnthropicProvider\n(only file allowed\nto import anthropic SDK)"]
    SDK["anthropic SDK\n(optional extra)"]
    CONFIG["config.py\nAppConfig / LLMConfig\n(llm.provider field — Phase F)"]

    CLI -->|"constructs via"| CLIENT
    CLIENT -->|"delegates to"| PROTOCOL
    CLIENT -->|"creates via\nbuild_llm_provider(config)"| FACTORY
    FACTORY -.->|"lazy import\nat call time"| ANTHROPIC
    ANTHROPIC -->|"implements"| PROTOCOL
    ANTHROPIC -->|"import anthropic"| SDK
    FACTORY -->|"reads config.llm.provider"| CONFIG

    style FACTORY fill:#e8f0fe,stroke:#36c,stroke-width:2px
    style ANTHROPIC fill:#fff8e1,stroke:#f90
    style SDK fill:#fce8e8,stroke:#c33
    style PROTOCOL fill:#e8fee8,stroke:#090
```

**Key takeaway from the diagrams:**
- Diagram A shows that `factory.py` is a pure dispatcher — it has exactly three outcomes: `ValueError`, `RuntimeError`, or a valid `LLMProvider` instance.
- Diagram B shows the import-time vs. call-time split. At import time, `factory.py` loads nothing vendor-specific; the SDK only enters `sys.modules` when a call is actually made.
- Diagram C shows `factory.py`'s place in the overall layered architecture: it sits between `LLMClient` (the façade, facing the pipeline) and `AnthropicProvider` (the concrete implementation facing the SDK). The `LLMProvider` Protocol sits above both as the structural contract.

---

### 4. Design Decisions

#### The lazy-import technique (R0.3)

```
import code_analyzer.llm.factory   ← does NOT import anthropic
  ↓ only when build_llm_provider(config) is called with provider="anthropic"
    from code_analyzer.llm.providers.anthropic import AnthropicProvider
      ↓
      import anthropic  ← SDK loaded only now
```

This means installing the package WITHOUT the `[anthropic]` extra still works
for every non-Anthropic code path. The `RuntimeError` (chained from
`ImportError`) provides a clear, actionable install message.

#### Why no `httpx_client` parameter in the factory

The factory constructs `AnthropicProvider(settings=..., cost_pricing=...)` without
`httpx_client`. Only the `LLMClient` façade forwards `httpx_client` — because
only test code injects it, and test code constructs `LLMClient`, not the factory
directly. The factory is for production construction.

#### The `config.llm.provider` / `config.llm.anthropic` fields

These fields (`provider`, `anthropic`) don't exist on `LLMConfig` yet — they
are added in Phase F (T024, T029). The factory is written to its final shape
now so T017–T019 tests can be written against it using mock configs. T020 wires
the production call, by which time Phase F will have landed.

#### The `AssertionError` unreachable guard

After the `if name not in _VALID_PROVIDERS` check, we know `name` is in the
closed set. After `if name == "anthropic": return ...`, any remaining code is
logically unreachable while the set is `{"anthropic"}`. The guard documents
this intent and surfaces bugs immediately if the set ever grows without adding
a corresponding branch.

---

### 5. Note on the T019 Lazy-Import Check

The lazy-import property of `factory.py` itself is confirmed by checking
`vars(factory_module)` — no `anthropic` key present.

However, the full test `pytest --tb=no` run shows `anthropic` IS in
`sys.modules`. This is expected: `code_analyzer.llm.__init__` → `client.py`
→ `providers/anthropic.py` → `import anthropic` (top-level in that file,
correctly so). This is the T014 temporary state where `client.py` still imports
`AnthropicProvider` directly at module level. T020 resolves this: `client.py`
will call `build_llm_provider(config)` instead, breaking the eager chain.

T019's test uses `subprocess.run(...)` for isolation — it spawns a fresh Python
process that only loads `factory.py` and checks `sys.modules`. This is the
correct approach and is unaffected by the current `client.py` state.

---

### 6. Verification Results

```
# factory.py namespace check (isolation via importlib.util.spec_from_file_location)
anthropic NOT in factory.py namespace (lazy import confirmed): OK
_VALID_PROVIDERS = frozenset({"anthropic"}): OK
build_llm_provider callable: OK
ValueError for unknown provider "nonsense" (message contains "nonsense", "anthropic"): OK

pytest --tb=no  →  883 passed, 107 skipped, 0 failed ✅ (pure addition)
```

---

### 7. Phase 2D Status

| Task | Description | Status |
|---|---|---|
| T016 | Create `factory.py` with `build_llm_provider` | ✅ |
| T017 | Test: unknown provider → `ValueError` | ✅ |
| T018 | Test: missing SDK extra → `RuntimeError` | ✅ |
| T019 | Test: `import factory` does not eager-load SDK | ✅ |

---

---

## T017, T018, T019 — Factory unit tests (Phase D) ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: All `[X]`  
**Plan phase**: D — Factory tests (FR-005, FR-009, FR-010)

---

### 1. What These Tasks Are and Why They Exist

These three tasks write **all** the unit tests for `factory.py` (created in T016). Together they form Checkpoint D's verification gate: the factory must handle all three execution paths — unknown name, missing SDK, and the happy-path structural properties.

| Task | Path tested |
|---|---|
| T017 | `config.llm.provider` not in `_VALID_PROVIDERS` → `ValueError` |
| T018 | `config.llm.provider = "anthropic"` but SDK not installed → `RuntimeError` |
| T019 | `import factory.py` must NOT eagerly load the `anthropic` SDK |

All nine tests live in the single new file `tests/unit/test_factory.py`.

---

### 2. What Was Created

**New file**: `tests/unit/test_factory.py` (152 lines, 9 tests across 3 classes)

```
TestUnknownProvider          (T017 — 4 tests)
TestMissingSDKExtra          (T018 — 2 tests)
TestLazyImport               (T019 — 3 tests)
```

---

### 3. T017 — `TestUnknownProvider` (4 tests)

**Core test** (`test_unknown_provider_raises_valueerror`):

```python
def _config(provider: str) -> object:
    return SimpleNamespace(llm=SimpleNamespace(provider=provider), cost=None)

def test_unknown_provider_raises_valueerror(self) -> None:
    cfg = _config("nonsense")
    with pytest.raises(ValueError) as exc_info:
        build_llm_provider(cfg)
    msg = str(exc_info.value)
    assert "nonsense" in msg
    assert "anthropic" in msg
```

`SimpleNamespace` provides the minimal mock config duck-type: only `config.llm.provider` is accessed by the validation guard. The `cost` attribute is set to `None` because it is never reached (validation fails first).

**Additional coverage**:
- `test_error_message_lists_sorted_valid_providers` — iterates `sorted(_VALID_PROVIDERS)` and checks each appears in the error message. Future-proofs: if a new provider is added to the set without updating the error path, this test will catch it.
- `test_empty_string_provider_raises_valueerror` — empty string is not a valid provider.
- `test_wrong_case_raises_valueerror` — `"Anthropic"` ≠ `"anthropic"` (case-sensitive).

---

### 4. T018 — `TestMissingSDKExtra` (2 tests)

The challenge: in the normal test session `anthropic` is already in `sys.modules` (loaded by `client.py`). A simple `from ... import AnthropicProvider` would succeed from the cache.

**The `sys.modules` sentinel technique**:

```python
def test_missing_extra_raises_runtimeerror(self, monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "code_analyzer.llm.providers.anthropic",
        None,          # ← Python raises ImportError on next `from ... import`
    )
    cfg = _config("anthropic")
    with pytest.raises(RuntimeError) as exc_info:
        build_llm_provider(cfg)

    msg = str(exc_info.value)
    assert "anthropic" in msg
    assert "[anthropic]" in msg
    assert "pip install" in msg
    assert "uv add" in msg
```

Setting a `sys.modules` key to `None` is the standard Python way to block an import: any subsequent `from key import ...` raises `ImportError: import of key halted; None in sys.modules`. `monkeypatch.setitem` ensures the original value is restored after the test.

**Why four assertions on the message** (Principle X: error transparency):
- `"anthropic"` — names the provider that failed
- `"[anthropic]"` — names the `pyproject.toml` extras key to install
- `"pip install"` — gives the `pip` install command
- `"uv add"` — gives the `uv` install command (project's package manager)

**Second test** (`test_runtimeerror_is_chained_from_importerror`): checks `exc_info.value.__cause__` is not None and is an `ImportError`. This confirms the factory uses `raise RuntimeError(...) from exc` (not a bare `raise RuntimeError(...)` which would lose the original traceback).

---

### 5. T019 — `TestLazyImport` (3 tests)

**The isolation problem**: In the running test session, `sys.modules` already contains `anthropic` (loaded by `client.py`). We cannot meaningfully test "does importing `factory.py` cause `anthropic` to load?" in-process.

**The solution — subprocess isolation**:

```python
def test_factory_module_does_not_import_anthropic_at_top(self):
    src_dir = Path(__file__).parent.parent.parent / "src"
    factory_path = src_dir / "code_analyzer" / "llm" / "factory.py"

    isolation_code = textwrap.dedent(f"""\
        import importlib.util, sys
        spec = importlib.util.spec_from_file_location(
            "factory_isolated",
            {str(factory_path)!r},
            submodule_search_locations=[],
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        sdk_keys = [k for k in sys.modules if k == "anthropic" or k.startswith("anthropic.")]
        if sdk_keys:
            raise SystemExit(1)
        print("OK: anthropic not in sys.modules after loading factory.py")
    """)

    result = subprocess.run([sys.executable, "-c", isolation_code], ...)
    assert result.returncode == 0
    assert "OK:" in result.stdout
```

Why `spec_from_file_location` instead of `import code_analyzer.llm.factory`?

`import code_analyzer.llm.factory` in a subprocess would trigger `code_analyzer.llm.__init__`, which imports `LLMClient`, which imports `AnthropicProvider`, which has `import anthropic` at the top. `spec_from_file_location` loads ONLY `factory.py`'s bytecode — no package `__init__` runs. This isolates the factory module's own namespace from the package initialization chain. (The package chain is a T014 temporary state; T020 will remove `AnthropicProvider` from `client.py`'s top-level imports.)

**Other two tests in `TestLazyImport`**:
- `test_valid_providers_is_frozenset` — `_VALID_PROVIDERS` must be a `frozenset` (immutable; production code cannot mutate it at runtime).
- `test_valid_providers_contains_anthropic` — confirms the initial closed set.

---

### 6. Verification Results

```
pytest tests/unit/test_factory.py -v
    TestUnknownProvider::test_unknown_provider_raises_valueerror         PASSED
    TestUnknownProvider::test_error_message_lists_sorted_valid_providers PASSED
    TestUnknownProvider::test_empty_string_provider_raises_valueerror    PASSED
    TestUnknownProvider::test_wrong_case_raises_valueerror               PASSED
    TestMissingSDKExtra::test_missing_extra_raises_runtimeerror          PASSED
    TestMissingSDKExtra::test_runtimeerror_is_chained_from_importerror   PASSED
    TestLazyImport::test_factory_module_does_not_import_anthropic_at_top PASSED
    TestLazyImport::test_valid_providers_is_frozenset                    PASSED
    TestLazyImport::test_valid_providers_contains_anthropic              PASSED
    9 passed in 0.05s

pytest --tb=no  →  892 passed, 107 skipped, 0 failed ✅  (+9 from baseline 883)
```

**Checkpoint D: PASSED** — factory works for all three paths; lazy imports verified.

---

---

## T020 — Slim `LLMClient` to factory-based façade ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: E — Façade refactor (FR-006, FR-013)

---

### 1. What This Task Does and Why

T020 completes the architectural loop opened in T011–T014:

- **Before T020**: `client.py` imports `AnthropicProvider` at the top level → every time `code_analyzer.llm` is loaded, the `anthropic` SDK is eagerly pulled into `sys.modules`.
- **After T020**: `client.py` imports nothing vendor-specific. The SDK is loaded lazily inside the factory, only when `build_llm_provider` is actually called with `provider="anthropic"`.

The public interface of `LLMClient` is **completely unchanged** (FR-006, SC-001) — same constructor signature, same method signatures, same exceptions, same metadata. Every existing caller continues to work without any modification.

---

### 2. Files Modified

| File | Change |
|---|---|
| `src/code_analyzer/llm/factory.py` | Added `httpx_client` parameter; forwards to `AnthropicProvider` |
| `src/code_analyzer/llm/client.py` | Removed top-level `AnthropicProvider` import; `__init__` now uses factory via `SimpleNamespace` adapter |

**Note on T021**: The spec separates "switch to factory" (T020) and "add `httpx_client` to factory" (T021). In practice T020 cannot break the 24 existing `respx`-based tests, which all inject `httpx_client`. The two changes are atomically coupled, so the `httpx_client` factory parameter (T021's scope) is included here. T021 will be a verification-only step.

---

### 3. Diagrams

#### Before T020 — Eager SDK load chain

```mermaid
flowchart LR
    PKG["code_analyzer.llm\n__init__.py"]
    CLIENT["client.py\nmodule level"]
    ANTH["providers/anthropic.py\nmodule level"]
    SDK["import anthropic\n❌ eager on package load"]

    PKG -->|"from .client import LLMClient"| CLIENT
    CLIENT -->|"from .providers.anthropic\nimport AnthropicProvider"| ANTH
    ANTH -->|"import anthropic"| SDK

    style SDK fill:#fdd,stroke:#c00
```

#### After T020 — Lazy SDK load chain

```mermaid
flowchart LR
    PKG["code_analyzer.llm\n__init__.py"]
    CLIENT["client.py\nmodule level\n(no SDK import)"]
    FACTORY["factory.py\nbuild_llm_provider()"]
    ANTH["providers/anthropic.py"]
    SDK["import anthropic\n✅ lazy on first call"]

    PKG -->|"from .client import LLMClient"| CLIENT
    CLIENT -->|"build_llm_provider()\ninside __init__ body"| FACTORY
    FACTORY -->|"lazy: from ...anthropic\nimport AnthropicProvider"| ANTH
    ANTH -->|"import anthropic\n(only when called)"| SDK

    style SDK fill:#dfd,stroke:#090
    style FACTORY fill:#e8f0fe,stroke:#36c
```

#### The `SimpleNamespace` bridge (LLMConfig → factory)

```mermaid
flowchart TD
    LLMCLIENT["LLMClient.__init__\n(config: LLMConfig,\n cost_pricing: CostPricing,\n httpx_client: ... | None)"]
    BRIDGE["SimpleNamespace bridge\n━━━━━━━━━━━━━━━━━━━━━━━\nllm.provider = getattr(config, 'provider', 'anthropic')\nllm.anthropic = config  ← LLMConfig duck-types AnthropicSettings\ncost.pricing_for = lambda _model: cost_pricing"]
    FACTORY["build_llm_provider(view, httpx_client)"]
    ANTHROPIC["AnthropicProvider(\n  settings=view.llm.anthropic,\n  cost_pricing=view.cost.pricing_for(model),\n  httpx_client=httpx_client\n)"]

    LLMCLIENT --> BRIDGE
    BRIDGE --> FACTORY
    FACTORY --> ANTHROPIC

    style BRIDGE fill:#fff8e1,stroke:#f90
    style FACTORY fill:#e8f0fe,stroke:#36c
```

**Why `SimpleNamespace`?** The factory was designed to consume a full `AppConfig` (Phase F, T024–T029 will add the `provider` field and `AnthropicSettings` sub-model). `LLMClient` only receives the `LLMConfig` sub-section. The `SimpleNamespace` builds the minimal shape the factory needs without requiring a real `AppConfig` — a clean duck-typing bridge that will be retired in Phase F.

**Why `getattr(config, "provider", "anthropic")`?** After T025 adds `provider: str = "anthropic"` to `LLMConfig`, the bridge will read it dynamically. Until then, it defaults to `"anthropic"` so the factory dispatches correctly. This is a two-line change in T025.

**Why `lambda _model: cost_pricing`?** The factory calls `config.cost.pricing_for(model)` to do a model-name lookup. `LLMClient` already has the `CostPricing` object pre-computed by its caller. The lambda returns it directly, bypassing the lookup (which would need the full `CostConfig` registry). This is correct because the `cost_pricing` passed in already corresponds to the active model.

---

### 4. SDK Boundary — Before/After

```
Before T020:  grep "import anthropic" src/code_analyzer/llm/client.py
→  from code_analyzer.llm.providers.anthropic import AnthropicProvider  # indirect

After T020:   grep "import anthropic" src/code_analyzer/llm/client.py
→  (no matches — only comment text and string literals)
```

Only `src/code_analyzer/llm/providers/anthropic.py` now contains `import anthropic`. The entire `llm/` package tree can be imported without touching the SDK until a real call is made.

---

### 5. Verification Results

```
pytest tests/unit/test_llm_client.py -v
    24 passed in 1.19s  ✅  (all pre-refactor tests pass unchanged — FR-013, SC-001)

pytest tests/unit/test_factory.py
    9 passed  ✅  (factory tests unchanged — httpx_client param is backward-compat)

pytest --tb=no
    892 passed, 107 skipped, 0 failed  ✅  (no regressions; same baseline as T019)
```

---

### 6. Phase 2E Status

| Task | Description | Status |
|---|---|---|
| T020 | Slim `LLMClient` to factory façade; add `httpx_client` to factory | ✅ |
| T021 | Wire `httpx_client` forwarding (factory param) | ✅ (done in T020) |
| T022 | Verify 24 `test_llm_client.py` tests pass | ✅ |
| T023 | Add `tests/unit/test_facade.py` | ✅ |

---

---

## T021, T022, T023 — Façade tests and verification (Phase E) ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: All `[X]`  
**Plan phase**: E — Façade refactor tests

---

### T021 — `httpx_client` forwarding confirmed ✅

Done in T020. The `build_llm_provider` function now has signature:

```python
def build_llm_provider(
    config: AppConfig,
    httpx_client: httpx.Client | None = None,
) -> LLMProvider:
```

And the `anthropic` dispatch branch passes it through:

```python
return AnthropicProvider(
    settings=config.llm.anthropic,
    cost_pricing=config.cost.pricing_for(config.llm.anthropic.model),
    httpx_client=httpx_client,
)
```

All 24 `respx`-based injection tests in `test_llm_client.py` pass, confirming the `httpx_client` chain is intact end-to-end: `LLMClient(httpx_client=mock)` → `build_llm_provider(..., httpx_client=mock)` → `AnthropicProvider(httpx_client=mock)` → `anthropic.Anthropic(http_client=mock)`.

---

### T022 — Formal verification ✅

```
pytest tests/unit/test_llm_client.py -q
    24 passed  ✅  (FR-013 exception identity, FR-006 public interface)

pytest --tb=no
    892 passed, 107 skipped, 0 failed  ✅
```

---

### T023 — `tests/unit/test_facade.py` (11 tests, 4 classes) ✅

**New file**: `tests/unit/test_facade.py`

Tests verify the three behavioral invariants of the façade:

#### `TestConstructorSignature` (3 tests)
Uses `inspect.signature(LLMClient.__init__)` to verify the parameter list:
- Names are exactly `['self', 'config', 'cost_pricing', 'httpx_client']`
- `httpx_client` defaults to `None`
- `config` and `cost_pricing` are required (no default)

This test will catch any rename refactors immediately, even if types change.

#### `TestFacadeHoldsLLMProvider` (2 tests)
Constructs a real `LLMClient` and checks:
- `hasattr(client, '_provider')` — attribute must exist
- `isinstance(client._provider, LLMProvider)` — must satisfy the `@runtime_checkable` Protocol

The actual type (`AnthropicProvider`) is an implementation detail; callers must only depend on the Protocol.

#### `TestCompleteWithToolDelegation` (3 tests)
Constructs `LLMClient`, replaces `client._provider` with a `MagicMock`, then:
- Calls `client.complete_with_tool(...)` with known keyword args
- Asserts `mock_provider.complete_with_tool.assert_called_once_with(same kwargs)` — no argument transformation allowed
- Asserts the return value is the mock's return value, unchanged
- Asserts exceptions propagate through the façade unmodified

#### `TestCompleteTextDelegation` (3 tests)
Same pattern for `complete_text`.

**Fix during authoring**: Initial `_metadata()` helper used field names `input_tokens`/`output_tokens`/`retry_count` from an older version of `LLMCallMetadata`. The actual fields are `tokens_prompt`, `tokens_response`, `request_id` (with `latency_ms: int`). Fixed before final commit.

---

### Phase 2E — Checkpoint E: PASSED ✅

| Requirement | Verification | Result |
|---|---|---|
| `LLMClient` public interface unchanged (FR-006) | `inspect.signature` + 24 pre-existing tests | ✅ |
| `LLMClient` holds `LLMProvider` (FR-005) | `isinstance(_provider, LLMProvider)` | ✅ |
| Delegation is pure — no arg transformation (FR-006) | mock assert_called_once_with | ✅ |
| Exceptions propagate unchanged (FR-013) | mock side_effect + pytest.raises | ✅ |
| `httpx_client` forwarded end-to-end (SC-008) | 24 `respx`-based tests pass | ✅ |
| No regressions | 903 passed, 107 skipped, 0 failed | ✅ |

---

---

## T024 — Add `AnthropicSettings` to `config.py` ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: F — Config schema (FR-007, FR-015)

---

### 1. What This Task Does and Why

T024 is the first step of Plan phase F: add `AnthropicSettings` as a new Pydantic `BaseModel` to `src/code_analyzer/config.py`, positioned immediately before `LLMConfig`.

This is the **provider-specific settings class** for `AnthropicProvider`. Before T024 the fields `model`, `max_tokens`, and `api_key_env` lived directly on `LLMConfig` (the flat, pre-refactor shape). Phase F's goal is to move them one level down into `[llm.anthropic]` in TOML and into `config.llm.anthropic` at runtime — done incrementally:

| Task | Change |
|---|---|
| **T024** | Introduce `AnthropicSettings` class (additive only) |
| T025 | Add `provider` + `anthropic` fields to `LLMConfig` |
| T026 | Add legacy-field migration validator |
| T027 | Add event constant to `logging_events.py` |
| T028 | Update `AnthropicProvider` TYPE_CHECKING import |
| T029 | Update factory to read `config.llm.anthropic` |
| T030 | Update all `config.llm.{model,max_tokens,api_key_env}` read-sites |
| T031 | Final verification |

T024 is purely additive — no existing code is modified.

---

### 2. What Was Added

**In `src/code_analyzer/config.py`**, immediately before `LLMConfig`:

```python
class AnthropicSettings(BaseModel):
    """Provider-specific settings for AnthropicProvider.

    Lives under [llm.anthropic] in config.toml.  Pre-refactor configs that
    place these fields at the top level under [llm] are migrated by
    LLMConfig's model_validator (FR-015, T026).
    """

    model: str = "claude-sonnet-4-5"
    max_tokens: int = 4096
    api_key_env: str = "ANTHROPIC_API_KEY"
```

`LLMConfig` is **unchanged** in T024. T025 will add `provider` and `anthropic` to it.

---

### 3. Design Notes

#### Why these three fields, not `temperature`?

`temperature` is **provider-neutral** (Principle V). Every provider must use `temperature=0.0` for reproducibility — it stays on `LLMConfig`. Moving it into `AnthropicSettings` would force every future provider to redeclare the same constraint and risk drift.

`model`, `max_tokens`, and `api_key_env` are Anthropic-specific. A future `FidelityGatewayProvider` would have entirely different fields in its own `GatewaySettings` sub-model.

#### Placement

`AnthropicSettings` is placed immediately before `LLMConfig` so `LLMConfig` can reference it once T025 adds the `anthropic` field. This matches the existing pattern (`JgfConfig` before `GraphConfig`, `JqassistantConfig` before `ScanConfig`).

---

### 4. Verification Results

```
AnthropicSettings()  →  model='claude-sonnet-4-5', max_tokens=4096,
                         api_key_env='ANTHROPIC_API_KEY'  ✅
LLMConfig() unchanged  ✅
from code_analyzer.config import AnthropicSettings  ✅
pytest --tb=no  →  903 passed, 107 skipped, 0 failed  ✅ (purely additive)
```

---

---

## T025 — Restructure `LLMConfig` (add `provider` + `anthropic`, remove flat fields) ✅

**Completed**: 2026-05-10  
**Status in tasks.md**: `[X]`  
**Plan phase**: F — Config schema (FR-007, FR-015)

---

### 1. What This Task Does and Why

T025 performs the structural change to `LLMConfig` that T024 prepared for. The three provider-specific flat fields (`model`, `max_tokens`, `api_key_env`) are removed from `LLMConfig` and replaced by two new fields: `provider` (selects the implementation) and `anthropic` (the `AnthropicSettings` sub-model holding those fields).

A companion update to `LLMClient`'s bridge in `client.py` is included because without it the 24 existing `test_llm_client.py` tests would immediately fail: `AnthropicProvider.__init__` accesses `settings.model` and `settings.api_key_env`, which no longer exist on the flat `LLMConfig`.

---

### 2. Files Modified

#### `src/code_analyzer/config.py` — `LLMConfig`

**Before (T024 state)**:
```python
class LLMConfig(BaseModel):
    model: str = "claude-sonnet-4-5"
    temperature: float = 0.0
    max_tokens: int = 4096
    api_key_env: str = "ANTHROPIC_API_KEY"
```

**After (T025 state)**:
```python
class LLMConfig(BaseModel):
    provider: str = "anthropic"
    temperature: float = 0.0            # stays here — provider-neutral (Principle V)
    anthropic: AnthropicSettings = Field(default_factory=AnthropicSettings)
```

`temperature` stays at the `LLMConfig` level, NOT inside `AnthropicSettings`. Every provider must be called with `temperature=0.0` for reproducibility.

#### `src/code_analyzer/llm/client.py` — bridge update

The `SimpleNamespace` adapter was passing `anthropic=config` (the whole `LLMConfig`). After T025 the flat fields no longer exist on `LLMConfig`, so `AnthropicProvider` would fail accessing `settings.model`. Updated to `anthropic=config.anthropic`:

```python
# Before T025 bridge:
anthropic=config,           # LLMConfig duck-typed as AnthropicSettings

# After T025 bridge:
anthropic=config.anthropic, # real AnthropicSettings sub-model
```

Also removed the `getattr(config, "provider", "anthropic")` fallback — `config.provider` is always present now:

```python
# Before:
provider=getattr(config, "provider", "anthropic"),

# After:
provider=config.provider,
```

---

### 3. Why Tests Still Pass Despite Removing Flat Fields

Existing tests construct `LLMConfig(model="claude-sonnet-4-5", api_key_env="ANTHROPIC_API_KEY")`. After T025 removes those fields from `LLMConfig`, Pydantic v2's default behavior (`extra='ignore'`) **silently drops** the unknown keyword arguments. The result is `LLMConfig(provider="anthropic", temperature=0.0, anthropic=AnthropicSettings())` — and since the test's `model="claude-sonnet-4-5"` happens to match the `AnthropicSettings` default, all assertions still hold.

This is the "lucky coincidence" that lets the test suite pass right now. **T026's migration validator** formalizes this — it will explicitly hoist any legacy top-level values into `config.anthropic` so the behavior is correct and intentional, not coincidental.

---

### 4. New Config Shape

```
[llm]
provider = "anthropic"         # new — selects factory dispatch
temperature = 0.0              # stays here (Principle V)

[llm.anthropic]
model = "claude-sonnet-4-5"    # moved from [llm] to [llm.anthropic]
max_tokens = 4096              # moved
api_key_env = "ANTHROPIC_API_KEY"  # moved
```

Pre-refactor `config.toml` files that still have `model = ...` at `[llm]` will have those values silently dropped until T026's validator is in place.

---

### 5. Verification Results

```
LLMConfig()  →  provider='anthropic', temperature=0.0,
                anthropic=AnthropicSettings(model='claude-sonnet-4-5',
                max_tokens=4096, api_key_env='ANTHROPIC_API_KEY')  ✅

Flat fields removed: not hasattr(c, 'model'), 'max_tokens', 'api_key_env'  ✅

pytest tests/unit/test_llm_client.py  →  24 passed  ✅
pytest tests/unit/test_factory.py      →   9 passed  ✅
pytest tests/unit/test_facade.py       →  11 passed  ✅
pytest --tb=no  →  903 passed, 107 skipped, 0 failed  ✅
```

---

---

## T027 — Declare `EVENT_CONFIG_LLM_LEGACY_FIELD_CONFLICT` in `logging_events.py`

**Plan phase**: 2F (Config schema refactor) | **Status**: ✅ Complete

### 1. Why This Task Exists

`logging_events.py` is the single closed namespace of structured-log event keys for the whole project. Every `logger.warning(...)` first argument **must** be a constant from this file — the AST gate in `test_logging_config.py` enforces this automatically by scanning source files.

T026 (the migration validator, implemented immediately after) needs to emit a `warning`-level structured-log event when row L4 of the migration table fires (a legacy top-level field conflicts with the same key already present in `[llm.anthropic]`). Without registering the event name here first, T026's call site would use a bare string — a policy violation.

### 2. What Changed

**`src/code_analyzer/logging_events.py`** — one new constant in a new "Config layer" section:

```python
# ---------------------------------------------------------------------------
# Config layer
# ---------------------------------------------------------------------------

EVENT_CONFIG_LLM_LEGACY_FIELD_CONFLICT = "config.llm.legacy_field_conflict"
```

The section was inserted directly before the existing "Cost tracking" section to keep the file ordered by subsystem. The `ALL_EVENT_KEYS` frozenset at the bottom of the file is computed dynamically from `globals()` — no manual update was needed; the new constant is automatically included.

### 3. Event Specification

| Attribute | Value |
|---|---|
| **Name** | `config.llm.legacy_field_conflict` |
| **Level** | `warning` |
| **Logger** | `code_analyzer.config` (via `structlog.get_logger(__name__)`) |
| **Field: `fields`** | `list[str]` — names of conflicting keys, e.g. `["model"]` |
| **Field: `resolution`** | `str` — always `"sub_table_value_wins"` (single resolution mode) |

This event fires when a user's config file (or env var) sets the same LLM field both at the legacy top level (`[llm].model`) and in the canonical sub-table (`[llm.anthropic].model`). The sub-table value wins silently and the warning tells the user exactly which field is redundant.

---

## T026 — Implement `LLMConfig._migrate_legacy_fields` validator (FR-015)

**Plan phase**: 2F (Config schema refactor) | **Status**: ✅ Complete

### 1. Why This Task Exists

T025 removed the flat fields `model`, `max_tokens`, `api_key_env` from `LLMConfig` and nested them under `AnthropicSettings`. This is the right long-term shape, but it breaks backward compatibility: any `config.toml` that was written before the refactor still uses the legacy flat form. **FR-015** mandates that pre-refactor configs continue to work without manual edits.

T026 adds the runtime bridge: a `@model_validator(mode="before")` that rewrites the raw input dict (before Pydantic validates fields) so that legacy flat keys are hoisted into the `[llm.anthropic]` sub-table. After the validator runs, every downstream code path sees the canonical nested shape, regardless of how the config arrived.

### 2. Architecture — Where the Validator Lives

```
config loading pipeline
─────────────────────────────────────────────────────────────────────────────
  pydantic-settings merges all sources (TOML, env vars, defaults)
    │
    ▼
  LLMConfig.__init__ receives raw dict
    │
    ├─ @model_validator(mode="before")  ← T026 adds this hook
    │    _migrate_legacy_fields(data: dict) → dict
    │    Rewrites data to canonical shape before field validation
    │
    ▼
  Field validators run  (provider, temperature, anthropic: AnthropicSettings)
    │
    ▼
  Fully validated LLMConfig instance with .anthropic.model, .anthropic.max_tokens, …
```

The `mode="before"` hook is the right phase:
- It sees the raw input (can detect both legacy and canonical keys simultaneously).
- `AnthropicSettings` defaults have not yet been applied, so distinguishing "user wrote nothing" from "user wrote only legacy keys" is unambiguous.
- After the validator returns, every consumer reads `config.llm.anthropic.<field>` — there is no dual-path logic anywhere else.

### 3. The Migration Table (all 7 rows)

The validator implements all rows from `contracts/config-schema.md`:

| Row | Top-level legacy keys | `[llm.anthropic]` present? | `provider` | Action | Warning? |
|---|---|---|---|---|---|
| **L1** | absent | absent | `"anthropic"` | Pass-through | No |
| **L2** | absent | present | `"anthropic"` | Pass-through | No |
| **L3** | present | absent | `"anthropic"` | Hoist legacy into synthesized sub-dict | No |
| **L4** | present (e.g. `model`) | present, same key | `"anthropic"` | Sub-table wins; emit `config.llm.legacy_field_conflict` | **Yes** |
| **L5** | present (e.g. `model`) | present, different key | `"anthropic"` | Merge non-conflicting legacy keys into sub-table | No |
| **L6** | present | absent | non-Anthropic (e.g. `"gateway"`) | Raise `ValueError` | N/A |
| **L7** | present | present | non-Anthropic | Hoist legacy into anthropic sub-table (harmless) | No |

**Why L6 raises:** Legacy flat keys only carry meaning for Anthropic. If the configured provider is `"gateway"` and there is no `[llm.gateway]` sub-table, the user has a misconfiguration. Failing fast per Constitution Principle X (Error Transparency) with a clear, actionable message is the correct response.

**Why L7 does not raise:** The non-Anthropic provider's sub-table (`[llm.gateway]`) is already present. Hoisting the Anthropic legacy keys into `[llm.anthropic]` is harmless (unused by the active provider) and avoids penalizing users who are mid-migration from Anthropic to another provider.

### 4. Implementation Detail — `_migrate_legacy_fields`

**`src/code_analyzer/config.py`** — additions:

New imports added at the module level:
```python
import structlog
from pydantic import BaseModel, ConfigDict, Field, model_validator   # model_validator added
from code_analyzer.logging_events import EVENT_CONFIG_LLM_LEGACY_FIELD_CONFLICT
```

The validator added to `LLMConfig`:
```python
@model_validator(mode="before")
@classmethod
def _migrate_legacy_fields(cls, data: Any) -> Any:
    if not isinstance(data, dict):
        return data

    legacy_keys = {"model", "max_tokens", "api_key_env"}
    legacy_present = {k: data[k] for k in legacy_keys if k in data}
    if not legacy_present:
        return data  # L1 / L2: nothing to do

    sub = data.get("anthropic")
    provider = data.get("provider", "anthropic")

    if provider != "anthropic" and not isinstance(sub, dict):
        # L6: non-Anthropic provider + no Anthropic sub-table
        raise ValueError(
            f"Provider {provider!r} is configured, but legacy top-level "
            f"fields {sorted(legacy_present)} are present at [llm].* — "
            f"these only migrate to [llm.anthropic]. Configure {provider!r} "
            f"under [llm.{provider}] instead."
        )

    # L3 / L4 / L5 / L7: merge legacy keys into the Anthropic sub-table
    merged_sub: dict[str, Any] = dict(sub) if isinstance(sub, dict) else {}
    conflicts: list[str] = []
    for k, v in legacy_present.items():
        if k in merged_sub:
            conflicts.append(k)      # sub-table value wins; don't overwrite
        else:
            merged_sub[k] = v

    if conflicts:
        structlog.get_logger(__name__).warning(
            EVENT_CONFIG_LLM_LEGACY_FIELD_CONFLICT,
            fields=conflicts,
            resolution="sub_table_value_wins",
        )

    out = dict(data)
    out["anthropic"] = merged_sub
    for k in legacy_present:
        out.pop(k, None)
    return out
```

**Key design decisions:**

- **`@classmethod` + `mode="before"`**: Pydantic v2 requires `@classmethod` on `mode="before"` validators. The decorator pair is `@model_validator(mode="before")` then `@classmethod`.
- **`not isinstance(data, dict)` guard**: Pydantic can pass non-dict inputs (e.g., an already-constructed `LLMConfig` instance in copy scenarios). The guard passes them through unchanged.
- **Sub-table wins on conflict**: The canonical sub-table value is authoritative. The legacy value is silently discarded and the user is warned. This is the single resolution mode — no ambiguity, no interactive prompts.
- **`structlog.get_logger(__name__)`**: At module load time `__name__` is `"code_analyzer.config"`. Using `__name__` rather than the literal string keeps the logger name in sync if the module is ever moved.

### 5. Impact on `SimpleNamespace` Bridge in `LLMClient`

`LLMClient.__init__` uses a `SimpleNamespace` adapter to present the pre-refactor `LLMConfig` to the factory. After T025, that adapter already uses `config.provider` and `config.anthropic`. T026 adds no changes to `LLMClient` — the migration validator runs before the `LLMConfig` object is created, so by the time `LLMClient` receives a `config` argument, the config is already in the canonical nested shape.

### 6. Verification Results

All 7 migration rows were verified manually before running the full suite:

```
L1 (neither set — defaults)      → OK ✅
L2 (canonical sub-table only)    → OK ✅
L3 (legacy only — hoist)         → OK ✅
L4 (conflict — sub-table wins)   → OK ✅  (structlog warning emitted with correct fields)
L5 (non-conflicting merge)       → OK ✅
L6 (non-anthropic, no sub-table) → OK ✅  (pydantic.ValidationError with 'gateway' in message)
L7 (non-anthropic + sub-table)   → OK ✅

pytest --tb=no  →  903 passed, 107 skipped, 0 failed  ✅
```

---

## T028 — Remove stale forward-reference comment from `AnthropicProvider`

**Plan phase**: 2F (Config schema refactor) | **Status**: ✅ Complete

### 1. Why This Task Exists

When `AnthropicProvider` was implemented in T011 (Phase 2C), `AnthropicSettings` did not yet exist in `config.py`. To allow the constructor annotation `settings: AnthropicSettings` to compile without an `ImportError`, the import was placed under `if TYPE_CHECKING:` with a comment explaining it was a forward reference to be resolved later ("AnthropicSettings is added to config.py in T029").

T024 actually added `AnthropicSettings` to `config.py` (not T029 as originally planned; the task numbering shifted during planning). The `TYPE_CHECKING` import itself was already correct — it was already importing `AnthropicSettings` from `code_analyzer.config`. Only the scaffolding comment was stale.

### 2. What Changed

**`src/code_analyzer/llm/providers/anthropic.py`** — stale comment removed:

Before (lines 46–53):
```python
if TYPE_CHECKING:
    import httpx

    # AnthropicSettings is added to config.py in T029.
    # Forward-reference under TYPE_CHECKING avoids a circular import before
    # that task lands; the constructor annotation resolves at runtime via
    # __future__.annotations (PEP 563).
    from code_analyzer.config import AnthropicSettings, CostPricing
```

After:
```python
if TYPE_CHECKING:
    import httpx

    from code_analyzer.config import AnthropicSettings, CostPricing
```

The import itself was unchanged. Only the three-line comment that explained the forward-reference workaround was removed, since the workaround is no longer necessary — `AnthropicSettings` is now a real, fully-defined class.

### 3. Why `TYPE_CHECKING` Is Still Correct

`AnthropicSettings` is imported under `TYPE_CHECKING` (not at runtime). This is intentional and correct:

- **PEP 563 / `from __future__ import annotations`** is active at the top of the file. This defers all annotation evaluation, so `settings: AnthropicSettings` in the constructor is a string at runtime — not a live reference to the class.
- The `TYPE_CHECKING` import makes the annotation resolvable for static type checkers (mypy, pyright) without paying the import cost at runtime.
- `config.py` → `llm/providers/anthropic.py` is a one-directional dependency: `config.py` does not import `AnthropicProvider`. There is no circular import risk. But keeping the import under `TYPE_CHECKING` remains correct practice for consistency with the rest of the codebase.

### 4. Verification Results

```
pytest --tb=no  →  903 passed, 107 skipped, 0 failed  ✅
```

---

---

## T029 — Verify `build_llm_provider` reads from new schema (verification-only)

**Plan phase**: 2F (Config schema refactor) | **Status**: ✅ Complete (no-op)

### 1. What This Task Verified

T029 required updating `build_llm_provider` in `factory.py` so it reads:
- `settings=config.llm.anthropic` (an `AnthropicSettings` instance)
- `cost_pricing=config.cost.pricing_for(config.llm.anthropic.model)`

Rather than the old flat form `settings=config.llm` that was used during the T016 skeleton.

### 2. Why It Was Already Done

When T020 rewrote `LLMClient` to use the factory, and T025 restructured `LLMConfig` to add the nested `anthropic` sub-model, the factory's `AnthropicProvider` construction call was updated in the same pass to consume the new schema. Reading `factory.py` at T029 time confirmed the correct form was already in place:

```python
return AnthropicProvider(
    settings=config.llm.anthropic,                            # ← AnthropicSettings
    cost_pricing=config.cost.pricing_for(config.llm.anthropic.model),  # ← nested path
    httpx_client=httpx_client,
)
```

No file edits were needed. T029 became a verification gate rather than an implementation task — a normal outcome when tasks have strong dependency ordering and early tasks implement ahead of schedule.

---

## T030 — R3 Read-Site Audit: migrate all `config.llm.model` reads to `config.llm.anthropic.model`

**Plan phase**: 2F (Config schema refactor) | **Status**: ✅ Complete

### 1. Why This Task Exists

T025 removed the flat `model` field from `LLMConfig`. Any code that still accessed `config.llm.model` would raise `AttributeError` at runtime once `LLMConfig.model` was gone. T030 executes the pre-planned read-site audit captured in `specs/002-llm-provider-abstraction/_r3_audit.md` to eliminate every remaining such access in the codebase.

### 2. The Read-Site Audit

The audit identified four categories of read-site (A–D):

| Type | Description | T030 action |
|---|---|---|
| **A** | `config.llm.model` in CLI commands (pricing lookup) | **Update** → `config.llm.anthropic.model` |
| **B** | `LLMClient(config=config.llm, ...)` constructor pass | **No change** — façade preserves signature |
| **C** | `self._config.*` inside original `LLMClient` body | **Handled** by T012–T014 (move to `AnthropicProvider`) |
| **D** | Docstrings referencing legacy field path | **Handled** by T012–T014 |

**T030 only touched Type A — 4 sites, 1 file each.**

### 3. The 4 Changed Sites

Each CLI command follows the same pattern: it loads the config, then calls `pricing_for(config.llm.model)` to look up per-model cost pricing before constructing an `LLMClient`. All four received an identical one-line change:

| Row | File | Before | After |
|---|---|---|---|
| A1 | `src/code_analyzer/cli/run_all_cmd.py` | `config.cost.pricing_for(config.llm.model)` | `config.cost.pricing_for(config.llm.anthropic.model)` |
| A2 | `src/code_analyzer/cli/synthesize_cmd.py` | `config.cost.pricing_for(config.llm.model)` | `config.cost.pricing_for(config.llm.anthropic.model)` |
| A3 | `src/code_analyzer/cli/enrich_cmd.py` | `config.cost.pricing_for(config.llm.model)` | `config.cost.pricing_for(config.llm.anthropic.model)` |
| A4 | `src/code_analyzer/cli/audit_cmd.py` | `config.cost.pricing_for(config.llm.model)` | `config.cost.pricing_for(config.llm.anthropic.model)` |

The `pricing_for(model_name: str)` function signature is unchanged — only the argument expression changed.

### 4. Why Type B Sites Were Left Alone

All four CLI commands also call `LLMClient(config=config.llm, cost_pricing=pricing)`. These pass the entire `LLMConfig` object as the `config` parameter. The `LLMClient` façade's public constructor signature — `(config: LLMConfig, cost_pricing: CostPricing, httpx_client: httpx.Client | None = None)` — is preserved unchanged from Feature 001 (FR-006, FR-013). No call-site edits were needed.

### 5. Why `reporting/` Had No Sites

The cost tracker and cost-reporting CLI command read model names from structured log events *after the fact* (parsing `*.log.jsonl`), not from the live config object. Zero files under `src/code_analyzer/reporting/` needed T030 edits.

### 6. Post-Migration Verification

After applying the 4 fixes, a grep confirmed zero residual `config.llm.model` reads in `src/`:

```
# Search result: zero matches
rg -n 'config\.llm\.(model|max_tokens|api_key_env)' src/
```

---

## T031 — Full test suite confirms Checkpoint F (zero regressions)

**Plan phase**: 2F (Config schema refactor) | **Status**: ✅ Complete

### 1. What This Verified

T031 is the Checkpoint F acceptance gate: after all Phase 2F tasks (T024–T030) are complete, run the full test suite and confirm zero failures. This proves:

- The LLM config schema migration (T024–T026) is backward-compatible.
- The factory correctly constructs `AnthropicProvider` with the new schema (T029).
- Every CLI command correctly reads the model name from the new nested path (T030).
- The façade, provider, factory, and config layers are internally consistent.

### 2. Result

```
pytest --tb=no
→ 903 passed, 107 skipped, 0 failed  ✅
```

The 107 skipped tests are Neo4j integration tests that require a running Neo4j instance (expected; unchanged from baseline).

### 3. Checkpoint F Summary

The Phase 2F refactor is complete. The full Feature 002 Phase 2 implementation now encompasses:

| Sub-phase | Tasks | What was done |
|---|---|---|
| 2A | T005–T007 | Type relocation — `LLMCallMetadata`, exception hierarchy to `llm/types.py` |
| 2B | T008–T010 | `LLMProvider` Protocol definition and import boundary tests |
| 2C | T011–T015 | `AnthropicProvider` extraction — skeleton → method migration → `__init__` body |
| 2D | T016–T019 | `build_llm_provider` factory — implementation, tests (unknown, missing SDK, lazy import) |
| 2E | T020–T023 | `LLMClient` façade — wired to factory via `SimpleNamespace` adapter; facade tests |
| 2F | T024–T031 | Config schema — `AnthropicSettings`, `LLMConfig` restructure, `_migrate_legacy_fields`, R3 audit |

**Architectural state at Checkpoint F:**
- `LLMClient` is a pure façade — holds `_provider: LLMProvider`, delegates all calls.
- `AnthropicProvider` owns all Anthropic SDK interaction — the only file with `import anthropic`.
- `build_llm_provider(config)` is the sole factory — dispatches by `config.llm.provider`, lazy-imports SDKs.
- `LLMConfig` has a nested `[llm.anthropic]` sub-model; legacy flat configs auto-migrate at load time.
- All 4 CLI commands read `config.llm.anthropic.model` for pricing — zero legacy read-sites remain.

---

_Document last updated: 2026-05-10_  
_Feature 002 · Plan phases A–F · Only completed tasks are documented here_
