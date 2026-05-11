"""Unit tests for EchoProvider and the with_echo_provider fixture — T052, T053.

US2 acceptance scenarios 2, 3, 4, 5.

These tests prove that:
  - The factory dispatch is extended correctly during the fixture's lifetime (T052).
  - Calls from LLMClient route through EchoProvider end-to-end (T053).
  - (T055, T056 added later: fixture teardown and unknown-provider error message.)

No real API call is made in any test in this file — EchoProvider returns
canned responses synchronously with zero I/O.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from pydantic import BaseModel

if TYPE_CHECKING:
    from collections.abc import Callable


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _DummyResponse(BaseModel):
    """Minimal Pydantic model used as a canned tool-use response."""

    value: str = "dummy"


# ---------------------------------------------------------------------------
# T052 — Factory dispatch extended correctly during fixture (US2 scenario 2)
# ---------------------------------------------------------------------------


class TestProviderRegisteredDuringFixture:
    """T052, US2 acceptance scenario 2.

    With the ``with_echo_provider`` fixture active, calling
    ``build_llm_provider(config_with_echo)`` must return an ``EchoProvider``
    instance — proving that the abstraction extension mechanism works and the
    factory dispatch is not hard-wired to Anthropic.
    """

    def test_provider_registered_during_fixture(
        self, with_echo_provider: Callable[..., None]
    ) -> None:
        """build_llm_provider returns EchoProvider when provider='echo'."""
        from code_analyzer.config import config_from_dict
        from code_analyzer.llm.factory import build_llm_provider
        from tests._fixtures.echo_provider import EchoProvider

        with_echo_provider()  # no canned response needed for this test

        config = config_from_dict({"llm": {"provider": "echo"}})
        provider = build_llm_provider(config)

        assert isinstance(provider, EchoProvider), (
            f"Expected EchoProvider; got {type(provider).__name__}. "
            "The with_echo_provider fixture did not register 'echo' in the dispatch."
        )

    def test_echo_in_valid_providers_during_fixture(
        self, with_echo_provider: Callable[..., None]
    ) -> None:
        """'echo' is present in _VALID_PROVIDERS while the fixture is active."""
        from code_analyzer.llm import factory as _llm_factory

        with_echo_provider()

        assert "echo" in _llm_factory._VALID_PROVIDERS, (
            "'echo' is not in _VALID_PROVIDERS while with_echo_provider is active."
        )

    def test_anthropic_still_works_during_fixture(
        self, with_echo_provider: Callable[..., None]
    ) -> None:
        """The original 'anthropic' dispatch still works alongside 'echo'.

        The fixture must EXTEND the dispatch, not replace it.
        """
        from code_analyzer.llm import factory as _llm_factory

        with_echo_provider()

        assert "anthropic" in _llm_factory._VALID_PROVIDERS, (
            "'anthropic' was removed from _VALID_PROVIDERS by the with_echo_provider fixture. "
            "The fixture must extend the dispatch, not replace it."
        )


# ---------------------------------------------------------------------------
# T053 — LLMClient routes through EchoProvider end-to-end (US2 scenarios 2+3)
# ---------------------------------------------------------------------------


class TestFacadeRoutesThroughEchoProvider:
    """T053, US2 acceptance scenarios 2 + 3.

    With the fixture active and a canned response set, LLMClient must:
      (a) construct EchoProvider (not AnthropicProvider) from the factory
      (b) return the canned response unchanged through the façade
      (c) return LLMCallMetadata with model="echo-1" (EchoProvider's stub)

    This proves the entire delegation chain — façade → factory → EchoProvider —
    works without any code change to LLMClient, Enricher, or any pipeline code.
    """

    def test_facade_routes_through_echoprovider(
        self, with_echo_provider: Callable[..., None]
    ) -> None:
        """complete_with_tool returns canned response with echo-1 metadata."""
        from code_analyzer.config import CostPricing, LLMConfig
        from code_analyzer.llm.client import LLMClient
        from code_analyzer.llm.types import LLMCallMetadata

        canned = _DummyResponse(value="from echo provider")
        with_echo_provider(canned_response=canned)

        # LLMConfig(provider="echo") — the migration validator passes this through
        # unchanged because no legacy fields are present.
        config = LLMConfig(provider="echo")
        pricing = CostPricing(input_per_million=3.00, output_per_million=15.00)
        client = LLMClient(config, pricing)

        result, meta = client.complete_with_tool(
            system="test system",
            user="test user",
            tool_name="submit_method_spec",
            tool_input_schema={},
            response_model=_DummyResponse,
            prompt_version="test-v1",
        )

        # (b) canned response returned unchanged through the façade
        assert result is canned, (
            f"Expected the exact canned response object; got {result!r}. "
            "The façade must return the provider's result without transformation."
        )

        # (c) metadata identifies EchoProvider's stub
        assert isinstance(meta, LLMCallMetadata)
        assert meta.model == "echo-1", (
            f"Expected meta.model='echo-1' (EchoProvider stub); got {meta.model!r}."
        )
        assert meta.tokens_prompt == 0
        assert meta.tokens_response == 0
        assert meta.cost_usd == 0.0
        assert meta.latency_ms == 0
        assert meta.prompt_version == "test-v1"
        assert meta.request_id == "echo-test"

    def test_complete_text_routes_through_echoprovider(
        self, with_echo_provider: Callable[..., None]
    ) -> None:
        """complete_text returns deterministic echo string with echo-1 metadata."""
        from code_analyzer.config import CostPricing, LLMConfig
        from code_analyzer.llm.client import LLMClient

        with_echo_provider()  # no canned response needed for complete_text

        config = LLMConfig(provider="echo")
        pricing = CostPricing(input_per_million=3.00, output_per_million=15.00)
        client = LLMClient(config, pricing)

        text, meta = client.complete_text(
            system="test system",
            user="hello world",
            prompt_version="synthesis-v1",
        )

        assert text == "echo: hello world", (
            f"Expected 'echo: hello world'; got {text!r}."
        )
        assert meta.model == "echo-1"
        assert meta.prompt_version == "synthesis-v1"

    def test_facade_holds_echo_provider_instance(
        self, with_echo_provider: Callable[..., None]
    ) -> None:
        """client._provider is an EchoProvider (not AnthropicProvider) when echo is selected."""
        from code_analyzer.config import CostPricing, LLMConfig
        from code_analyzer.llm.client import LLMClient
        from tests._fixtures.echo_provider import EchoProvider

        with_echo_provider()

        config = LLMConfig(provider="echo")
        pricing = CostPricing(input_per_million=3.00, output_per_million=15.00)
        client = LLMClient(config, pricing)

        assert isinstance(client._provider, EchoProvider), (
            f"client._provider is {type(client._provider).__name__}, expected EchoProvider. "
            "The factory dispatch did not route 'echo' to EchoProvider."
        )
