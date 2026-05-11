"""LLMProvider factory — single function that constructs the correct provider.

Lives inside ``llm/`` so it is permitted to import concrete provider classes
under ``llm/providers/``.  Pipeline code outside ``llm/`` (CLI, scanner,
enricher, synthesizer, every other caller) MUST use this factory rather than
importing concrete providers directly — Constitution Principle VIII.

Usage example::

    from code_analyzer.llm.factory import build_llm_provider
    provider = build_llm_provider(config)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx

    from code_analyzer.config import AppConfig
    from code_analyzer.llm.provider import LLMProvider

# Closed set of providers shipped under src/code_analyzer/llm/providers/
# (FR-016).  Tests use a pytest fixture to monkey-patch _VALID_PROVIDERS for
# the duration of US2 acceptance scenarios (EchoProvider).  Production code
# never extends this set at runtime; it grows only when a real provider module
# is added under src/code_analyzer/llm/providers/.
_VALID_PROVIDERS = frozenset({"anthropic"})


def build_llm_provider(
    config: AppConfig,
    httpx_client: httpx.Client | None = None,
) -> LLMProvider:
    """Construct the LLMProvider selected by ``config.llm.provider``.

    Args:
        config: Loaded :class:`~code_analyzer.config.AppConfig` (or an
            ``AppConfig``-shaped namespace accepted by the façade bridge).
        httpx_client: Optional ``httpx.Client`` to inject for testing.
            Forwarded to providers that support it (currently only
            ``AnthropicProvider``); silently ignored for future providers
            that don't declare the parameter.  Production callers pass
            ``None`` (default).

    Returns:
        An :class:`~code_analyzer.llm.provider.LLMProvider` implementation
        ready for use.

    Raises:
        ValueError: If ``config.llm.provider`` names a provider not in the
            closed dispatch set.  Message includes the unknown value and the
            list of valid providers (mirrors ``build_graph_store`` error shape).
        RuntimeError: If the configured provider's vendor SDK is not installed
            (FR-010).  Message names the missing extra and both the
            ``pip install`` and ``uv add`` install commands so the user can
            act immediately (Constitution Principle X).
    """
    name = config.llm.provider
    if name not in _VALID_PROVIDERS:
        msg = (
            f"Unknown LLM provider {name!r}. "
            f"Valid values are: {', '.join(sorted(_VALID_PROVIDERS))}"
        )
        raise ValueError(msg)

    if name == "anthropic":
        # Lazy import: anthropic is an optional [anthropic] extra (FR-009,
        # R0.3).  Importing factory.py must NOT trigger import of the SDK;
        # the import happens only when the dispatch branch executes.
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
            httpx_client=httpx_client,
        )

    # Each new provider added in Feature 003 onward extends this block.
    # Guard: this line is unreachable while the dispatch set is closed above.
    raise AssertionError(f"unreachable: provider {name!r} passed validation")  # pragma: no cover
