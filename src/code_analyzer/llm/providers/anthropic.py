"""AnthropicProvider — concrete LLMProvider implementation for the Anthropic API.

This is the **only** source file in ``src/code_analyzer/`` that imports the
``anthropic`` SDK (Constitution Principle VIII; the AST gate in
``tests/unit/test_imports.py`` enforces this boundary).

The factory (``code_analyzer.llm.factory.build_llm_provider``) is the only
module that imports *this* module — all other production code accesses the LLM
boundary through ``LLMClient`` or the ``LLMProvider`` Protocol.

Phase 2C implementation schedule:
    T011 (this task) — skeleton: constructor + method signatures; stubs raise
                       NotImplementedError.
    T012 — move _call_api, _extract_tool_block, _extract_text from client.py.
    T013 — move complete_with_tool, complete_text bodies; move free helpers.
    T014 — move __init__ body; wire up SDK construction and httpx_client seam.
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any, TypeVar, cast

import anthropic                 # ← only permitted SDK import in src/code_analyzer/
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

    # AnthropicSettings is added to config.py in T029.
    # Forward-reference under TYPE_CHECKING avoids a circular import before
    # that task lands; the constructor annotation resolves at runtime via
    # __future__.annotations (PEP 563).
    from code_analyzer.config import AnthropicSettings, CostPricing

logger = structlog.get_logger(__name__)

T = TypeVar("T", bound=BaseModel)


# ---------------------------------------------------------------------------
# Module-level helpers (moved from client.py; used by AnthropicProvider._call_api)
# ---------------------------------------------------------------------------


def _extract_retry_after(exc: anthropic.RateLimitError) -> float | None:
    """Extract Retry-After seconds from the response headers when available."""
    try:
        header = exc.response.headers.get("retry-after")
        return float(header) if header is not None else None
    except Exception:  # noqa: BLE001 -- retry-after header parsing is best-effort; None means no hint
        return None


class AnthropicProvider:
    """Concrete LLMProvider implementation for the Anthropic API.

    The only source file in src/code_analyzer/ that imports the ``anthropic``
    SDK (Constitution Principle VIII; AST gate enforces this).

    Args:
        settings: Provider-specific config sub-model (model, max_tokens,
            api_key_env).  Replaces the pre-refactor ``LLMConfig`` — the
            constructor signature deliberately uses the narrower sub-model so
            the provider has no knowledge of other providers' settings.
        cost_pricing: Model-specific pricing entry used to compute ``cost_usd``
            in every ``LLMCallMetadata`` response.
        httpx_client: Optional ``httpx.Client`` to inject for testing.  When
            ``None`` the Anthropic SDK creates its own managed client.  Semantics
            identical to the pre-refactor ``LLMClient.__init__(httpx_client=…)``.
    """

    def __init__(
        self,
        settings: AnthropicSettings,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None:
        # Full body moved from LLMClient.__init__ in T014.
        raise NotImplementedError("AnthropicProvider.__init__ not yet wired (T014)")  # pragma: no cover

    # ------------------------------------------------------------------
    # Public API — LLMProvider Protocol surface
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
        """Force the model to call ``tool_name``; parse its input as ``response_model``.

        Body moved from LLMClient.complete_with_tool in T013.
        """
        raise NotImplementedError("AnthropicProvider.complete_with_tool not yet wired (T013)")  # pragma: no cover

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]:
        """Free-form text completion.  Used for synthesis (Markdown output).

        Body moved from LLMClient.complete_text in T013.
        """
        raise NotImplementedError("AnthropicProvider.complete_text not yet wired (T013)")  # pragma: no cover

    # ------------------------------------------------------------------
    # Private helpers (moved from client.py in T012)
    # ------------------------------------------------------------------

    def _call_api(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: dict[str, Any] | None = None,
    ) -> anthropic.types.Message:
        """Call ``client.messages.create`` and map SDK exceptions to our hierarchy."""
        kwargs: dict[str, Any] = {
            "model": self._settings.model,
            "max_tokens": self._settings.max_tokens,
            "temperature": 0.0,
            "system": system,
            "messages": messages,
        }
        if tools is not None:
            kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice

        try:
            return cast("anthropic.types.Message", self._client.messages.create(**kwargs))
        except anthropic.APIConnectionError as exc:
            raise LLMConnectionError(f"Connection error: {exc}") from exc
        except anthropic.APITimeoutError as exc:
            raise LLMConnectionError(f"Timeout: {exc}") from exc
        except anthropic.RateLimitError as exc:
            logger.warning(EVENT_ERROR_LLM_RATE_LIMIT, status_code=429)
            raise LLMRateLimitError(
                f"Rate limit exceeded: {exc}",
                retry_after=_extract_retry_after(exc),
            ) from exc
        except anthropic.AuthenticationError as exc:
            logger.error(EVENT_ERROR_LLM_AUTH, status_code=exc.status_code)
            raise LLMAuthError(f"Authentication error: {exc}") from exc
        except anthropic.PermissionDeniedError as exc:
            logger.error(EVENT_ERROR_LLM_AUTH, status_code=exc.status_code)
            raise LLMAuthError(f"Permission denied: {exc}") from exc
        except anthropic.NotFoundError as exc:
            logger.error(
                EVENT_ERROR_LLM_MODEL_DEPRECATED,
                model=self._settings.model,
                status_code=404,
            )
            raise LLMModelDeprecatedError(
                f"Model '{self._settings.model}' is deprecated or not found: {exc}"
            ) from exc
        except anthropic.APIStatusError as exc:
            raise LLMUnexpectedError(
                f"Unexpected API status {exc.status_code}: {exc}",
                cause=exc,
            ) from exc
        except Exception as exc:
            raise LLMUnexpectedError(
                f"Unexpected error during LLM call: {exc}",
                cause=exc,
            ) from exc

    def _extract_tool_block(
        self,
        response: anthropic.types.Message,
        tool_name: str,
    ) -> anthropic.types.ToolUseBlock:
        """Find and return the first ``tool_use`` block in ``response.content``.

        Raises:
            LLMUnexpectedError: no ``tool_use`` block found (model disobeyed
                ``tool_choice``).
        """
        for block in response.content:
            tool_block = cast("anthropic.types.ToolUseBlock", block)
            if block.type == "tool_use" and tool_block.name == tool_name:
                return tool_block
        raise LLMUnexpectedError(
            f"No tool_use block for '{tool_name}' in response. "
            f"Content types: {[b.type for b in response.content]}",
            cause=RuntimeError("missing tool_use block"),
        )

    def _extract_text(self, response: anthropic.types.Message) -> str:
        """Extract text from ``response.content[0]``.

        Raises:
            LLMUnexpectedError: first content block is not a text block.
        """
        if response.content and response.content[0].type == "text":
            return response.content[0].text
        raise LLMUnexpectedError(
            f"Expected text response, got content types: "
            f"{[b.type for b in response.content]}",
            cause=RuntimeError("missing text block"),
        )
