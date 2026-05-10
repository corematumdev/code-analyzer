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
    # Private helpers — stubs until T012 / T013
    # ------------------------------------------------------------------

    def _call_api(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: dict[str, Any] | None = None,
    ) -> anthropic.types.Message:
        """Call ``client.messages.create`` and map SDK exceptions to our hierarchy.

        Body moved from LLMClient._call_api in T012.
        """
        raise NotImplementedError("AnthropicProvider._call_api not yet wired (T012)")  # pragma: no cover

    def _extract_tool_block(
        self,
        response: anthropic.types.Message,
        tool_name: str,
    ) -> anthropic.types.ToolUseBlock:
        """Find and return the first ``tool_use`` block in ``response.content``.

        Body moved from LLMClient._extract_tool_block in T012.
        """
        raise NotImplementedError("AnthropicProvider._extract_tool_block not yet wired (T012)")  # pragma: no cover

    def _extract_text(self, response: anthropic.types.Message) -> str:
        """Extract text from ``response.content[0]``.

        Body moved from LLMClient._extract_text in T012.
        """
        raise NotImplementedError("AnthropicProvider._extract_text not yet wired (T012)")  # pragma: no cover
