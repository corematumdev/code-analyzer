"""LLM type definitions — canonical home for all provider-neutral types.

This module contains the ``LLMCallMetadata`` telemetry model and the seven
LLM exception classes.  They lived in ``client.py`` before Feature 002 and
were relocated here to keep the abstract contract (``provider.py``) cleanly
separated from the data types it returns.

Backward-compatible re-exports are in place so all pre-refactor import paths
continue to resolve:

* ``from code_analyzer.llm.client import LLMCallMetadata, LLMError, …``
  (re-exported from ``client.py`` via ``from code_analyzer.llm.types import …``)
* ``from code_analyzer.llm import LLMCallMetadata, LLMError, …``
  (re-exported from ``__init__.py``)
* ``from code_analyzer.llm.types import LLMCallMetadata, LLMError, …``
  (canonical path; preferred for new code)

No deprecation warnings are emitted on the old paths — the relocation is
internal-only; callers are not required to update their imports.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, ValidationError


# ---------------------------------------------------------------------------
# LLMCallMetadata
# ---------------------------------------------------------------------------


class LLMCallMetadata(BaseModel):
    """Canonical telemetry produced by every LLM call (build prompt §6.9).

    Returned alongside the parsed response so callers can log it under the
    appropriate stage-specific event key and update the cost tracker.
    """

    model_config = ConfigDict(frozen=True)

    model: str
    tokens_prompt: int
    tokens_response: int
    latency_ms: int
    cost_usd: float
    request_id: str | None
    prompt_version: str
    cache_hit: bool = False  # always False for LLMClient calls; True on store-cache hits


# ---------------------------------------------------------------------------
# Exception hierarchy  (contracts/llm-client.md)
# ---------------------------------------------------------------------------


class LLMError(Exception):
    """Base class for all LLMClient errors."""

    def __init__(self, message: str, metadata: LLMCallMetadata | None = None) -> None:
        super().__init__(message)
        self.metadata = metadata


class LLMConnectionError(LLMError):
    """Network failure or timeout communicating with the Anthropic API."""


class LLMRateLimitError(LLMError):
    """HTTP 429 — Anthropic rate limit exceeded.

    ``retry_after`` carries the suggested wait in seconds when provided
    in the ``Retry-After`` response header.
    """

    def __init__(
        self,
        message: str,
        retry_after: float | None = None,
        metadata: LLMCallMetadata | None = None,
    ) -> None:
        super().__init__(message, metadata)
        self.retry_after = retry_after


class LLMAuthError(LLMError):
    """HTTP 401 / 403 — bad API key or insufficient permissions."""


class LLMModelDeprecatedError(LLMError):
    """The configured model is deprecated or not found (HTTP 404).

    Update ``[llm.anthropic.model]`` in ``config.toml`` to a current model.
    Constitution Principle X: no silent model switch — fail fast and loudly.
    """


class LLMSchemaValidationError(LLMError):
    """Tool-call response could not be parsed after one retry.

    ``original_error`` is the ``ValidationError`` from the first attempt;
    ``retry_error`` is from the retry attempt.  Both are preserved for
    debugging.
    """

    def __init__(
        self,
        message: str,
        original_error: ValidationError,
        retry_error: ValidationError,
        metadata: LLMCallMetadata | None = None,
    ) -> None:
        super().__init__(message, metadata)
        self.original_error = original_error
        self.retry_error = retry_error


class LLMUnexpectedError(LLMError):
    """Wraps any unexpected exception not covered by the typed subclasses.

    The ``cause`` attribute holds the original exception for diagnostics.
    """

    def __init__(
        self,
        message: str,
        cause: BaseException,
        metadata: LLMCallMetadata | None = None,
    ) -> None:
        super().__init__(message, metadata)
        self.cause = cause
