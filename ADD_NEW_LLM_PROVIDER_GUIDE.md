# Add a New LLM Provider — Guide for AI Coding Agents

**Purpose** — This document instructs an AI coding agent (e.g. GitHub Copilot
in VS Code, optionally orchestrated via Spec Kit) how to add a new LLM provider
to the `code-analyzer` codebase. The agent reads this document, follows each
step deterministically, and stops at the first verification failure.

**Audience** — AI coding agents and the humans who supervise them.

**Determinism contract** — Every step has:
1. A precondition (what must already be true).
2. An exact action (file path, code template, or command).
3. A verification command (how the agent confirms the step succeeded).
4. A failure remediation pointer.

The agent **MUST NOT** skip a step or proceed past a failed verification.

**Companion documents** —
- [`ENVIRONMENT_SETUP_GUIDE.md`](./ENVIRONMENT_SETUP_GUIDE.md) — must be
  completed before this guide is used.
- [`specs/002-llm-provider-abstraction/quickstart.md`](./specs/002-llm-provider-abstraction/quickstart.md)
  — the human-readable narrative version of this same recipe; the agent should
  read it once for context before starting Step 1 below.
- [`.specify/memory/constitution.md`](./.specify/memory/constitution.md) —
  the architectural rules the agent **MUST NOT** violate.

---

## 0. Pre-flight checks

The agent **MUST** run all of these before proceeding to Step 1. Stop on any
failure.

```bash
# 0.1 Confirm the project setup completed successfully.
uv run code-analyzer --help | head -5

# 0.2 Confirm the existing test suite is green BEFORE any edit.
uv run pytest -q

# 0.3 Confirm the architectural enforcement test passes.
uv run pytest tests/unit/test_imports.py -v

# 0.4 Confirm the agent has the required context loaded.
test -f src/code_analyzer/llm/provider.py
test -f src/code_analyzer/llm/factory.py
test -f src/code_analyzer/llm/providers/anthropic.py
test -f src/code_analyzer/config.py
test -f tests/unit/test_imports.py
test -f pyproject.toml
test -f config.toml.example
```

If 0.2 reports any failure, the agent **MUST** report the failure to the user
and stop. Do not start a refactor on a broken base.

---

## 1. Architecture summary (read once before editing)

```
┌──────────────────────────────────────────────────────────────────────────┐
│  Pipeline code (CLI, scanner, enricher, synthesizer)                     │
│  imports ONLY from code_analyzer.llm.factory and code_analyzer.llm.types │
└──────────────────────────────────────────────────────────────────────────┘
                                  │
                                  │ build_llm_provider(config)
                                  ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  src/code_analyzer/llm/factory.py                                        │
│    - _VALID_PROVIDERS (closed set, e.g. {"anthropic", "gateway"})        │
│    - dispatch by config.llm.provider                                     │
│    - lazy import of the concrete provider module (R0.3)                  │
└──────────────────────────────────────────────────────────────────────────┘
                                  │
              ┌───────────────────┼───────────────────┐
              ▼                   ▼                   ▼
┌─────────────────────┐ ┌─────────────────────┐ ┌─────────────────────┐
│ providers/          │ │ providers/          │ │ providers/          │
│   anthropic.py      │ │   gateway.py (new)  │ │   <future>.py       │
│ imports `anthropic` │ │ imports vendor SDK  │ │ imports vendor SDK  │
│ Implements          │ │ Implements          │ │ Implements          │
│ LLMProvider         │ │ LLMProvider         │ │ LLMProvider         │
│ Protocol            │ │ Protocol            │ │ Protocol            │
└─────────────────────┘ └─────────────────────┘ └─────────────────────┘
              │                   │                   │
              └───────────────────┼───────────────────┘
                                  ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  src/code_analyzer/llm/provider.py                                       │
│    - LLMProvider Protocol (@runtime_checkable)                           │
│    - complete_with_tool(...) -> (T, LLMCallMetadata)                     │
│    - complete_text(...)       -> (str, LLMCallMetadata)                  │
└──────────────────────────────────────────────────────────────────────────┘
```

**The single architectural rule** (Constitution Principle VIII): each provider's
vendor SDK is imported in **exactly one** Python file. The AST gate at
`tests/unit/test_imports.py` enforces this at CI time — your work is incomplete
until that test passes.

---

## 2. Decision matrix — collect the inputs to the recipe

Before editing any file, the agent **MUST** collect the following six values
from the user. The agent **MUST NOT** guess. Ask the user one question at a
time if needed.

| # | Variable | Example values | Where it ends up |
|---|---|---|---|
| 2.1 | **Provider name (lowercase, ASCII, no spaces)** | `gateway`, `openai`, `gemini`, `bedrock` | `_VALID_PROVIDERS`, `[llm.<name>]` sub-table, file name `providers/<name>.py`, extras key |
| 2.2 | **Vendor SDK package name** | `httpx`, `openai`, `google-genai`, `boto3` | `pyproject.toml` `[project.optional-dependencies]` |
| 2.3 | **Vendor SDK import name** | `httpx`, `openai`, `google.genai`, `boto3` | The `import` statement at the top of `providers/<name>.py` |
| 2.4 | **Authentication style** | API key / OAuth2 client credentials / mTLS / IAM role | Determines the settings sub-model fields and the constructor logic |
| 2.5 | **Model identifier** the user will configure | `claude-sonnet-4-5`, `gpt-4o`, `gemini-1.5-pro` | Default value of `<name>Settings.model` |
| 2.6 | **Whether the SDK supports `httpx.Client` injection** | yes / no | Determines whether `__init__` accepts `httpx_client: httpx.Client \| None = None` |

The agent records the answers as a six-line summary at the top of its work
session and refers back to them while editing files.

> For the **Fidelity Gen AI Gateway** specifically, the canonical answers are:
> - 2.1 Provider name: `gateway`
> - 2.2 Vendor SDK package: `httpx` (the gateway is REST-only; no proprietary SDK)
> - 2.3 Vendor SDK import name: `httpx`
> - 2.4 Auth style: OAuth2 client credentials (client_id + client_secret → bearer token)
> - 2.5 Model identifier: whatever the gateway documents (e.g. `claude-sonnet-4-5`)
> - 2.6 `httpx.Client` injection: yes (we control the HTTP client directly)

---

## 3. The recipe — five edits and three new files

The agent applies these edits in **strict order**. Each step has its own
verification gate.

### Step 3.1 — Add the settings sub-model (`config.py`)

**File** — `src/code_analyzer/config.py`

**Action** — add a new Pydantic `BaseModel` for the provider's settings,
modelled after `AnthropicSettings`. Place it immediately after
`AnthropicSettings` (around line 50).

**Template (replace `<NAME>` with the chosen provider name from 2.1, capitalised
appropriately):**

```python
class <NAME>Settings(BaseModel):
    """Provider-specific settings for <NAME>Provider.

    Lives under ``[llm.<name>]`` in config.toml.
    """

    model: str = "<default-model-id-from-2.5>"
    max_tokens: int = 4096
    # Name of the env var that holds the API key (not the key itself).
    api_key_env: str = "<NAME_UPPERCASE>_API_KEY"
    # ── Add provider-specific fields below this line ─────────────────────
    # Examples (uncomment and adjust as needed for the chosen auth style):
    # endpoint: str = "https://gateway.example.com/api/v1"
    # oauth2_token_url: str = "https://idp.example.com/oauth2/token"
    # oauth2_client_id_env: str = "<NAME_UPPERCASE>_CLIENT_ID"
    # oauth2_client_secret_env: str = "<NAME_UPPERCASE>_CLIENT_SECRET"
    # oauth2_scope: str = "genai.invoke"
```

Then **register it** on `LLMConfig` (around line 50):

```python
class LLMConfig(BaseModel):
    provider: str = "anthropic"
    temperature: float = 0.0
    anthropic: AnthropicSettings = Field(default_factory=AnthropicSettings)
    <name>: <NAME>Settings = Field(default_factory=<NAME>Settings)  # ← NEW
    # ... existing _migrate_legacy_fields validator unchanged ...
```

**Verification:**

```bash
uv run python -c "from code_analyzer.config import LLMConfig, <NAME>Settings; \
                  c = LLMConfig(); print(c.<name>)"
```

The output must be a `<NAME>Settings(...)` instance with the default values.

**Failure remediation** — Pydantic import errors mean a typo in the new class.
Re-read `src/code_analyzer/config.py` lines 36–70 and mirror exactly.

---

### Step 3.2 — Implement the provider (`llm/providers/<name>.py`)

**File** — `src/code_analyzer/llm/providers/<name>.py` (new file)

**Action** — implement a class satisfying the `LLMProvider` Protocol. Use the
template that matches the chosen auth style (Section 4 below).

The provider class **MUST**:
- Have signatures that exactly match `LLMProvider` Protocol (see
  `src/code_analyzer/llm/provider.py`).
- Map every vendor exception to one of the project's `LLMError` subclasses
  defined in `src/code_analyzer/llm/types.py`. **Never** raise a vendor-specific
  exception type out of `complete_with_tool` or `complete_text`.
- Read `temperature` from the constructor's settings or from the caller; pin it
  to `0.0` per Constitution Principle V.
- Compute `LLMCallMetadata.cost_usd` from the response token counts and the
  configured `CostPricing`.
- Implement HTTP 5xx / connection-error retry by raising `LLMConnectionError`
  (not `LLMUnexpectedError`); the enricher's existing retry loop handles those
  with exponential backoff (×3, 1 s / 2 s / 4 s).

The full skeletal template is in **Section 4 — Authentication-pattern
templates** below. Pick the matching subsection.

**Verification:**

```bash
uv run python -c "from code_analyzer.llm.provider import LLMProvider; \
                  from code_analyzer.llm.providers.<name> import <NAME>Provider; \
                  print('class defined:', <NAME>Provider.__name__)"
```

Must print `class defined: <NAME>Provider`. No import errors.

---

### Step 3.3 — Wire the factory (`llm/factory.py`)

**File** — `src/code_analyzer/llm/factory.py`

**Action** — make exactly two edits.

**Edit 1** — extend `_VALID_PROVIDERS`:

```python
_VALID_PROVIDERS = frozenset({"anthropic", "<name>"})  # ← add the new name
```

**Edit 2** — add a new dispatch branch after the existing `anthropic` branch
(around line 87):

```python
    if name == "<name>":
        # Lazy import: the SDK is an optional [<name>] extra (FR-009 / R0.3).
        try:
            from code_analyzer.llm.providers.<name> import <NAME>Provider
        except ImportError as exc:
            raise RuntimeError(
                "Provider '<name>' is configured (via [llm].provider) but "
                "the '<vendor-sdk-package-from-2.2>' Python package is not "
                "installed. Install with: pip install 'code-analyzer[<name>]' "
                "(or: uv add 'code-analyzer[<name>]')."
            ) from exc

        return <NAME>Provider(
            settings=config.llm.<name>,
            cost_pricing=config.cost.pricing_for(config.llm.<name>.model),
            httpx_client=httpx_client,    # OMIT this line if 2.6 was "no"
        )
```

**Critical correctness rule** — the `from code_analyzer.llm.providers.<name>
import <NAME>Provider` line **MUST live inside the function body**, not at
module top-level. The AST gate at
`tests/unit/test_imports.py::test_no_anthropic_at_top_of_factory` enforces this
exact rule for the `anthropic` provider, and the principle applies to every
provider: the factory imports concrete provider modules **lazily**.

**Verification:**

```bash
uv run pytest tests/unit/test_factory.py tests/unit/test_imports.py -v
```

Both files must be green. Particularly important: `test_no_forbidden_imports`
inside `test_imports.py` — see Step 3.5 for the rule that must be added.

---

### Step 3.4 — Declare the optional extras (`pyproject.toml`)

**File** — `pyproject.toml`

**Action** — add a single line under `[project.optional-dependencies]`:

```toml
[project.optional-dependencies]
anthropic = ["anthropic>=0.30"]
<name> = ["<vendor-sdk-package-from-2.2>>=<minimum-version>"]   # ← NEW
```

For example, for the Fidelity gateway (which uses `httpx` directly):

```toml
[project.optional-dependencies]
anthropic = ["anthropic>=0.30"]
gateway = ["httpx>=0.27"]
```

Then re-sync the environment:

```bash
uv sync --extra anthropic --extra <name>
```

**Verification:**

```bash
uv run python -c "import <vendor-sdk-import-name-from-2.3>; print('SDK importable')"
```

---

### Step 3.5 — Extend the AST gate (`tests/unit/test_imports.py`)

**File** — `tests/unit/test_imports.py`

**Action** — add a new tuple to the `_RULES` list:

```python
_RULES: list[tuple[frozenset[str], frozenset[Path], str]] = [
    # Existing rules above…

    # Strong Principle VIII: <NAME> SDK boundary.
    (
        frozenset({"<vendor-sdk-import-name-from-2.3>"}),
        frozenset({_SRC_ROOT / "llm" / "providers" / "<name>.py"}),
        "Strong Principle VIII: <NAME> SDK boundary",
    ),
]
```

**Note for the gateway-specific case** — if the chosen SDK is `httpx`, the
exclusion list must **also** include any other source file that already imports
`httpx` for unrelated purposes (e.g. existing test seam in
`AnthropicProvider.__init__`). Run `rg -l "^import httpx|^from httpx" src/`
**before** adding the rule; if any other file appears, that's an existing
violation that must first be fixed (or those files must be added to the
exclusion set with a justification comment).

**Verification:**

```bash
uv run pytest tests/unit/test_imports.py -v
```

Must be green.

---

### Step 3.6 — Add unit tests (`tests/unit/test_<name>_provider.py`)

**File** — `tests/unit/test_<name>_provider.py` (new file)

**Action** — mirror the structure of `tests/unit/test_anthropic_provider.py`.
At minimum cover:

| Test | Assertion |
|---|---|
| `test_<name>_satisfies_protocol` | `isinstance(<NAME>Provider(...), LLMProvider)` |
| `test_complete_with_tool_happy_path` | A canned tool response returns the parsed Pydantic model + correct `LLMCallMetadata` (token counts, cost, latency, request_id, prompt_version) |
| `test_complete_text_happy_path` | A canned text response returns the text + correct metadata |
| `test_connection_error_mapping` | A simulated connection failure raises `LLMConnectionError` |
| `test_rate_limit_mapping` | A simulated 429 raises `LLMRateLimitError` (with `retry_after` if available) |
| `test_auth_error_mapping` | A simulated 401 raises `LLMAuthError` |
| `test_server_error_mapping` | A simulated 500 raises `LLMConnectionError` (so the enricher retries it) — **this matches T075's design** |
| `test_cost_computation` | For known prompt/response token counts and pricing, `metadata.cost_usd` matches the formula |

Use `respx` if the SDK is HTTP-based (`httpx`), or the SDK's own test fixtures
otherwise.

**Verification:**

```bash
uv run pytest tests/unit/test_<name>_provider.py -v
```

All tests pass.

---

### Step 3.7 — Update `config.toml.example`

**File** — `config.toml.example`

**Action** — add a commented-out example sub-table near the existing
`[llm.anthropic]` section showing how to configure the new provider:

```toml
# To use <NAME>, set [llm].provider above to "<name>" and configure:
# [llm.<name>]
# model = "<default-model-id-from-2.5>"
# max_tokens = 4096
# api_key_env = "<NAME_UPPERCASE>_API_KEY"
# # …any provider-specific fields…
```

Also add a pricing entry under `[cost.pricing.<model-id>]` if the new provider
charges per million tokens differently from the existing entries.

**Verification** — manual; no automated check. The agent visually confirms the
edit is consistent with the existing `[llm.anthropic]` block.

---

### Step 3.8 — Update `README.md`

**File** — `README.md`

**Action** — under the **LLM providers** section (around line 59), add the new
provider to the documented list. Mention the install command:

```bash
pip install 'code-analyzer[<name>]'   # or: uv add 'code-analyzer[<name>]'
```

If applicable, add a short note about the auth style (e.g. "OAuth2 client
credentials" for the Fidelity gateway).

---

## 4. Authentication-pattern templates

Pick the subsection that matches the answer to question 2.4. Copy the template
to `src/code_analyzer/llm/providers/<name>.py`, replace `<NAME>` placeholders,
and fill in vendor-specific call details.

### 4.1 API-key authentication (e.g. Anthropic, OpenAI direct)

This is the simplest case: the SDK accepts an `api_key` argument; the rest is
the SDK's responsibility. **Use `src/code_analyzer/llm/providers/anthropic.py`
verbatim as the template** — copy that file, rename the class, and replace the
`anthropic` SDK calls with the new vendor's equivalents.

### 4.2 OAuth2 client credentials (e.g. Fidelity Gen AI Gateway)

This is the typical enterprise gateway pattern: a `client_id` + `client_secret`
exchanged with an identity provider for a short-lived bearer token, which is
then sent on every API call.

```python
"""<NAME>Provider — concrete LLMProvider implementation for the <NAME> gateway.

Constitution Principle VIII: this is the **only** source file that imports the
<vendor-sdk-import> SDK.

Authentication: OAuth2 client credentials.  A short-lived bearer token is
fetched from the configured token URL and re-used until it expires; on 401 we
refresh once before failing.
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any, TypeVar, cast

import httpx                         # ← only this provider module imports httpx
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
    EVENT_ERROR_LLM_RATE_LIMIT,
    EVENT_ERROR_LLM_SERVER_ERROR,
    EVENT_ERROR_LLM_VALIDATION_FAILURE,
)

if TYPE_CHECKING:
    from code_analyzer.config import CostPricing, <NAME>Settings

logger = structlog.get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

_TOKEN_REFRESH_LEEWAY_S = 30  # refresh a token <leeway>s before its actual expiry


class _OAuth2TokenCache:
    """Holds a bearer token and its expiry; refreshes on demand."""

    def __init__(self, token_url: str, client_id: str, client_secret: str,
                 scope: str, http_client: httpx.Client) -> None:
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._scope = scope
        self._http = http_client
        self._token: str | None = None
        self._expires_at: float = 0.0

    def get(self) -> str:
        if self._token and time.time() < self._expires_at - _TOKEN_REFRESH_LEEWAY_S:
            return self._token
        return self._refresh()

    def force_refresh(self) -> str:
        self._token = None
        return self._refresh()

    def _refresh(self) -> str:
        try:
            response = self._http.post(
                self._token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "scope": self._scope,
                },
                headers={"Accept": "application/json"},
                timeout=30.0,
            )
        except httpx.HTTPError as exc:
            raise LLMConnectionError(
                f"OAuth2 token endpoint unreachable: {exc}"
            ) from exc

        if response.status_code in (401, 403):
            raise LLMAuthError(
                f"OAuth2 token endpoint rejected credentials: "
                f"HTTP {response.status_code} — verify "
                f"{self._client_id!r} and the client-secret env var."
            )
        if response.status_code >= 500:
            raise LLMConnectionError(
                f"OAuth2 token endpoint returned HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )
        if response.status_code != 200:
            raise LLMUnexpectedError(
                f"OAuth2 token endpoint returned HTTP {response.status_code}: "
                f"{response.text[:200]}",
                cause=RuntimeError("unexpected token endpoint response"),
            )

        body = response.json()
        token = body.get("access_token")
        if not token:
            raise LLMUnexpectedError(
                "OAuth2 token response missing 'access_token'",
                cause=RuntimeError("malformed token response"),
            )
        expires_in = float(body.get("expires_in", 3600))
        self._token = token
        self._expires_at = time.time() + expires_in
        return token


class <NAME>Provider:
    """LLMProvider implementation for the <NAME> gateway (OAuth2)."""

    def __init__(
        self,
        settings: <NAME>Settings,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._pricing = cost_pricing
        self._http = httpx_client or httpx.Client(timeout=120.0)
        self._token_cache = _OAuth2TokenCache(
            token_url=settings.oauth2_token_url,
            client_id=os.environ.get(settings.oauth2_client_id_env, ""),
            client_secret=os.environ.get(settings.oauth2_client_secret_env, ""),
            scope=settings.oauth2_scope,
            http_client=self._http,
        )

    # ------------------------------------------------------------------
    # LLMProvider Protocol surface
    # ------------------------------------------------------------------

    def complete_with_tool(
        self,
        system: str,
        user: str,
        tool_name: str,
        tool_input_schema: dict[str, Any],
        response_model: type[T],
        prompt_version: str,
    ) -> tuple[T, LLMCallMetadata]:
        # Implementation: build the gateway-specific request body
        # (depends on whether the gateway exposes Anthropic-style tools or
        # OpenAI-style functions or its own format), call self._call_api,
        # parse the response, and return (parsed_model, LLMCallMetadata).
        # See AnthropicProvider.complete_with_tool for the validation-retry
        # loop pattern; replicate it identically.
        raise NotImplementedError("Fill in based on gateway request/response shape")

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]:
        raise NotImplementedError("Fill in based on gateway request/response shape")

    # ------------------------------------------------------------------
    # Internal HTTP call
    # ------------------------------------------------------------------

    def _call_api(self, payload: dict[str, Any]) -> dict[str, Any]:
        token = self._token_cache.get()
        try:
            response = self._http.post(
                self._settings.endpoint,
                json=payload,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                timeout=120.0,
            )
        except (httpx.ConnectError, httpx.ReadError) as exc:
            raise LLMConnectionError(f"Connection error: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise LLMConnectionError(f"Timeout: {exc}") from exc

        # 401 → token may have expired mid-request; refresh once and retry.
        if response.status_code == 401:
            token = self._token_cache.force_refresh()
            response = self._http.post(
                self._settings.endpoint,
                json=payload,
                headers={"Authorization": f"Bearer {token}",
                         "Content-Type": "application/json",
                         "Accept": "application/json"},
                timeout=120.0,
            )

        if response.status_code == 401 or response.status_code == 403:
            logger.error(EVENT_ERROR_LLM_AUTH, status_code=response.status_code)
            raise LLMAuthError(f"Auth error after refresh: HTTP {response.status_code}")
        if response.status_code == 429:
            retry_after_header = response.headers.get("retry-after")
            retry_after = float(retry_after_header) if retry_after_header else None
            logger.warning(EVENT_ERROR_LLM_RATE_LIMIT, status_code=429)
            raise LLMRateLimitError(
                f"Rate limit exceeded", retry_after=retry_after,
            )
        if response.status_code == 404:
            raise LLMModelDeprecatedError(
                f"Model {self._settings.model!r} not found / deprecated"
            )
        if response.status_code >= 500:
            # T075 lesson: 5xx is transient — raise LLMConnectionError so the
            # enricher's exponential-backoff retry loop handles it (×3).
            logger.warning(
                EVENT_ERROR_LLM_SERVER_ERROR,
                status_code=response.status_code,
                error=response.text[:200],
            )
            raise LLMConnectionError(
                f"Gateway server error ({response.status_code}) — will retry: "
                f"{response.text[:200]}"
            )
        if response.status_code != 200:
            raise LLMUnexpectedError(
                f"Unexpected HTTP {response.status_code}: {response.text[:200]}",
                cause=RuntimeError("unexpected gateway response"),
            )

        return cast("dict[str, Any]", response.json())
```

The two `NotImplementedError` stubs in `complete_with_tool` and `complete_text`
are gateway-specific. The agent fills them in based on the gateway's published
request / response schema (refer to the user's gateway documentation, which
they will have copied into the working tree as a reference document if
applicable). The agent should:

1. Build the payload (`payload = {"model": self._settings.model,
   "temperature": 0.0, "max_tokens": self._settings.max_tokens, "messages":
   [...], "tool_choice": ...}` — adapt to the gateway's exact JSON shape).
2. Call `self._call_api(payload)` and parse the response body.
3. Build the `LLMCallMetadata` from the response's usage block (`tokens_prompt`,
   `tokens_response`, `request_id`, `latency_ms`, `cost_usd` from
   `_compute_cost`).
4. For `complete_with_tool`, mirror `AnthropicProvider`'s validation-retry loop
   exactly: on first `ValidationError`, send the error back as a tool result
   and retry once; if it fails again, raise `LLMSchemaValidationError`.

### 4.3 mTLS (mutual TLS)

Construct `httpx.Client(cert=(client_cert_path, client_key_path),
verify=ca_cert_path)` in `__init__`, then proceed identically to the OAuth2
template above (skipping the token cache).

### 4.4 IAM role / cloud SDK (e.g. AWS Bedrock)

Use the cloud SDK's default credential chain (`boto3.client("bedrock-runtime")`
in the AWS case). The credential chain is the SDK's responsibility; the
provider only needs to configure the SDK and translate exceptions.

---

## 5. Acceptance gate (run before declaring the work done)

The agent **MUST** run all of the following and confirm every check passes
before reporting completion. This is the same set of acceptance criteria as
Feature 002's SC-001 through SC-007.

```bash
# 5.1 Full test suite green.
uv run pytest -q

# 5.2 The new provider's unit tests pass.
uv run pytest tests/unit/test_<name>_provider.py -v

# 5.3 The architectural enforcement test passes.
uv run pytest tests/unit/test_imports.py -v

# 5.4 Lint clean.
uv run ruff check .

# 5.5 Type-check clean.
uv run mypy src/

# 5.6 The factory recognises the new provider AND rejects unknown names.
uv run python -c "
from code_analyzer.config import AppConfig
from code_analyzer.llm.factory import _VALID_PROVIDERS
assert '<name>' in _VALID_PROVIDERS, '<name> not registered'
print('factory dispatch:', sorted(_VALID_PROVIDERS))
"

# 5.7 Selecting the new provider in config and missing its extras yields the
# prescribed actionable error (FR-010 / SC-006).
# (Manual: temporarily uninstall the SDK, set provider in config, run a
# command, observe the RuntimeError mentions both `pip install` and `uv add`,
# then re-install the SDK.)

# 5.8 Smoke run against the synthetic fixture (incurs API budget on the new
# provider — gate this on the user's explicit consent).
export <NAME_UPPERCASE>_API_KEY="<user-supplied>"
# Edit config.toml: provider = "<name>"
uv run code-analyzer scan multimodule-fixture/ --backend jgf --output-dir output/ --reset
uv run code-analyzer enrich --max-cost 1.00
ls output/specs/                            # specs were written
uv run code-analyzer synthesize --max-cost 0.50
ls output/docs/                             # docs were written
```

**Steps 5.1 through 5.6 must all pass automatically.** Step 5.7 is a manual
sanity check. Step 5.8 requires real credentials and incurs cost — only run it
with the user's explicit consent.

---

## 6. Common errors and remediation

### 6.1 `test_imports.py::test_no_forbidden_imports` fails with "<name> SDK leaked outside provider module"

**Cause** — the SDK was imported at module top-level somewhere other than
`providers/<name>.py`. Most common culprit: a test file imports the SDK
directly, or a CLI command was edited to import the provider class instead of
calling `build_llm_provider`.

**Fix** — `rg -l '^import <vendor>|^from <vendor>' src/ tests/` to find every
offending file. Tests are excluded from the gate (`tests/` is not under
`_SRC_ROOT`). Production source under `src/` must import only from
`code_analyzer.llm.factory` and `code_analyzer.llm.types`. Restructure the
offending edit to use the factory.

### 6.2 `test_factory.py::TestUnknownProvider::test_raises_value_error` fails

**Cause** — `_VALID_PROVIDERS` was extended but the dispatch branch was not
added, or vice versa. The factory must be able to (a) recognise the name and
(b) construct the provider when called.

**Fix** — re-read Step 3.3; both edits to `factory.py` must be present.

### 6.3 `complete_with_tool` raises `LLMUnexpectedError` instead of the documented exception

**Cause** — the new provider's `_call_api` did not catch the vendor's specific
exception types and re-raise as the project's hierarchy.

**Fix** — re-read Step 3.2's "MUST" list. Every vendor exception type must be
mapped to one of: `LLMAuthError`, `LLMConnectionError`, `LLMRateLimitError`,
`LLMModelDeprecatedError`, `LLMSchemaValidationError`, `LLMUnexpectedError`.
The mapping is the boundary that keeps Constitution Principle VIII intact.

### 6.4 The factory imports the new provider eagerly (lazy-import test fails)

**Cause** — the `from code_analyzer.llm.providers.<name> import <NAME>Provider`
statement was placed at the top of `factory.py` instead of inside the dispatch
branch.

**Fix** — move the import inside the `if name == "<name>":` block in
`build_llm_provider`. The AST gate
(`test_no_anthropic_at_top_of_factory` and any analogous gate for the new
provider) enforces this.

### 6.5 Provider works but `LLMCallMetadata.cost_usd` is `0.0`

**Cause** — `_compute_cost` was not called, or the pricing table in
`config.toml.example` does not have an entry for the configured model.

**Fix** — add a `[cost.pricing.<model-id>]` block with `input_per_million` and
`output_per_million` values. The agent **MUST** ask the user for the correct
pricing — never invent these numbers.

### 6.6 OAuth2 token refresh storm (one refresh per request)

**Cause** — the `_OAuth2TokenCache` is constructed inside every method call
instead of in `__init__`.

**Fix** — re-read the template in 4.2; the cache is an instance attribute set
in `__init__` and reused across all requests.

---

## 7. What to do on completion

After Section 5 passes:

1. **Run the full pytest suite once more** to be safe: `uv run pytest -q`.
2. **Document the new provider in this guide's "Authentication-pattern
   templates" section** if the agent invented a new auth pattern not previously
   covered.
3. **Open a Git commit** with the format:

   ```
   feat(00X-<name>-provider): add <NAME>Provider implementing LLMProvider Protocol

   - settings sub-model + factory dispatch
   - OAuth2 token cache with refresh-on-401
   - exception mapping → project's LLMError hierarchy
   - HTTP 5xx → LLMConnectionError (matches T075's transient-retry design)
   - unit tests covering all error-mapping branches
   - extras key in pyproject.toml; AST gate updated

   Resolves FR-XXX (if a new feature spec was filed).
   ```

4. **Push the branch and open a pull request**. The PR description **MUST**
   include the Section 5 acceptance-gate output.

If the user is using Spec Kit and the new provider deserves its own feature
folder (likely for the Fidelity gateway, given the OAuth2 + corporate concerns),
the agent should suggest creating `specs/003-<name>-provider/` via the standard
Spec Kit `/speckit.specify` flow **before** writing any code. This document
remains the implementation guide; the spec captures the requirements.

---

## 8. Document maintenance contract

When the project's provider abstraction evolves (e.g. the Protocol grows a
third method, the factory signature changes, a new auth pattern is added), the
agent that performs the change **MUST** update this document in the same
commit. Treat the addition of a new provider as a normal opportunity to
discover and fix gaps in this guide.

The single source of truth for the architectural rule (Principle VIII) is
[`.specify/memory/constitution.md`](./.specify/memory/constitution.md). If
this document and the constitution disagree, the constitution wins and this
document gets fixed.
