"""LLMClient — backward-compatible façade over an LLMProvider instance.

Constitution Principle VIII: every LLM call in the analyzer goes through this
class (for pre-refactor callers) or through the LLMProvider Protocol directly
(for new callers).  The façade delegates both methods to the provider it holds.

Public method signatures and constructor parameters are **unchanged** from the
pre-refactor version — every existing caller continues to work without
modification (FR-006, SC-001, SC-007).

T014 state: ``LLMClient.__init__`` constructs ``AnthropicProvider`` directly
(``from code_analyzer.llm.providers.anthropic import AnthropicProvider``).
T020 will replace this direct construction with factory-based construction
(``build_llm_provider(config)``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel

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
from code_analyzer.llm.providers.anthropic import AnthropicProvider

if TYPE_CHECKING:
    import httpx

    from code_analyzer.config import CostPricing, LLMConfig
    from code_analyzer.llm.provider import LLMProvider

T = TypeVar("T", bound=BaseModel)


class LLMClient:
    """Backward-compatible façade over an LLMProvider instance.

    Args:
        config: ``LLMConfig`` containing model name, max_tokens, api_key_env.
            Passed directly as the ``settings`` argument to ``AnthropicProvider``
            (both share the same field names in T014; T029 introduces the
            dedicated ``AnthropicSettings`` sub-model and T020 switches
            construction to the factory).
        cost_pricing: ``CostPricing`` used to compute ``cost_usd`` in metadata.
        httpx_client: Optional ``httpx.Client`` to inject for testing.  Forwarded
            to ``AnthropicProvider`` unchanged — all existing ``respx``-based
            tests continue to work (FR-003, SC-008).
    """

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

    # ------------------------------------------------------------------
    # Public API — delegates to self._provider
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

        Delegates to ``self._provider.complete_with_tool``.  All exception
        types and metadata semantics are preserved (FR-013, SC-001).
        """
        return self._provider.complete_with_tool(
            system=system,
            user=user,
            tool_name=tool_name,
            tool_input_schema=tool_input_schema,
            response_model=response_model,
            prompt_version=prompt_version,
        )

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]:
        """Free-form text completion.  Used for synthesis (Markdown output).

        Delegates to ``self._provider.complete_text``.
        """
        return self._provider.complete_text(
            system=system,
            user=user,
            prompt_version=prompt_version,
        )
