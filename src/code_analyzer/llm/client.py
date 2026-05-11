"""LLMClient — backward-compatible façade over an LLMProvider instance.

Constitution Principle VIII: every LLM call in the analyzer goes through this
class (for pre-refactor callers) or through the LLMProvider Protocol directly
(for new callers).  The façade delegates both methods to the provider it holds.

Public method signatures and constructor parameters are **unchanged** from the
pre-refactor version — every existing caller continues to work without
modification (FR-006, SC-001, SC-007).

T020 state: ``LLMClient.__init__`` constructs the provider via
``build_llm_provider`` using an ``AppConfig``-shaped namespace that bridges the
``LLMConfig`` it receives.  The top-level ``import anthropic`` path that existed
in T014 (via ``AnthropicProvider`` import in this file) is now gone — the SDK
is loaded lazily inside the factory only when the function is actually called.
"""

from __future__ import annotations

from types import SimpleNamespace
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

# Explicit re-export list so mypy --strict recognises these as public API
# of this module (not just transitive imports).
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

if TYPE_CHECKING:
    import httpx

    from code_analyzer.config import CostPricing, LLMConfig
    from code_analyzer.llm.provider import LLMProvider

T = TypeVar("T", bound=BaseModel)


class LLMClient:
    """Backward-compatible façade over an LLMProvider instance.

    Constructs the provider via ``build_llm_provider`` using a minimal
    ``AppConfig``-shaped namespace bridged from the ``LLMConfig`` it receives.

    Args:
        config: ``LLMConfig`` containing model name, max_tokens, api_key_env.
            Used as the ``anthropic`` sub-settings for ``AnthropicProvider``
            (duck-typing bridge; T029 introduces the dedicated
            ``AnthropicSettings`` sub-model).
        cost_pricing: ``CostPricing`` used to compute ``cost_usd`` in metadata.
        httpx_client: Optional ``httpx.Client`` to inject for testing.  Forwarded
            through the factory to ``AnthropicProvider`` — all existing
            ``respx``-based tests continue to work (FR-003, SC-008).
    """

    def __init__(
        self,
        config: LLMConfig,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None:
        from code_analyzer.llm.factory import build_llm_provider

        # Bridge: LLMClient receives LLMConfig but the factory expects an
        # AppConfig-shaped object.  We build a minimal namespace that the
        # factory can traverse without requiring a real AppConfig.
        #
        # config.provider: str field added in T025; always present now.
        # config.anthropic: AnthropicSettings sub-model added in T025;
        #   contains model / max_tokens / api_key_env.
        # config.cost.pricing_for: lambda returning the already-computed
        #   cost_pricing; the factory calls it with the model name.
        _view = SimpleNamespace(
            llm=SimpleNamespace(
                provider=config.provider,
                anthropic=config.anthropic,
            ),
            cost=SimpleNamespace(
                pricing_for=lambda _model: cost_pricing,
            ),
        )
        self._provider: LLMProvider = build_llm_provider(
            _view,  # type: ignore[arg-type]  # SimpleNamespace bridges LLMConfig → AppConfig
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
