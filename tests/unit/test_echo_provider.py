"""Unit tests for EchoProvider and the with_echo_provider fixture — T052–T056.

US2 acceptance scenarios 2, 3, 4, 5.

These tests prove that:
  - The factory dispatch is extended correctly during the fixture's lifetime (T052).
  - Calls from LLMClient route through EchoProvider end-to-end (T053).
  - Fixture teardown restores the production dispatch (T055, FR-016).
  - Unknown-provider error message is clear and actionable (T056).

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


# ---------------------------------------------------------------------------
# T055 — Dispatch restored after fixture teardown (FR-016, US2 scenario 4)
# ---------------------------------------------------------------------------


class TestDispatchRestoredAfterTeardown:
    """T055, US2 acceptance scenario 4, FR-016.

    Two complementary tests prove the dispatch is closed in production code paths:

    1. ``test_echo_registered_during_fixture`` (uses ``with_echo_provider``) —
       proves "echo" is present while the fixture is active.

    2. ``test_dispatch_restored_after_fixture_teardown`` (no fixture) —
       proves "echo" is ABSENT from the production dispatch AND that calling
       ``build_llm_provider`` with ``provider="echo"`` raises ``ValueError``.

    Together they prove the fixture extension is purely ephemeral.
    The ``with_echo_provider`` fixture also asserts this at teardown via its
    post-yield defensive assertion — this class adds explicit test coverage
    of the same property from the caller's perspective.
    """

    @pytest.mark.usefixtures("with_echo_provider")
    def test_echo_registered_during_fixture(self) -> None:
        """While with_echo_provider is active, 'echo' is in _VALID_PROVIDERS."""
        from code_analyzer.llm import factory as _llm_factory

        assert "echo" in _llm_factory._VALID_PROVIDERS, (
            "'echo' is missing from _VALID_PROVIDERS while the fixture is active."
        )

    def test_dispatch_restored_after_fixture_teardown(self) -> None:
        """Without with_echo_provider, the dispatch is back to the production set.

        This test deliberately does NOT request the with_echo_provider fixture.
        It verifies that:
          (a) _VALID_PROVIDERS == frozenset({"anthropic"}) — production state
          (b) build_llm_provider(echo_config) raises ValueError — dispatch is closed

        FR-016: the factory's dispatch set is closed in production code paths.
        Tests extend it only for their own duration via the fixture mechanism.
        """
        from code_analyzer.config import config_from_dict
        from code_analyzer.llm import factory as _llm_factory
        from code_analyzer.llm.factory import build_llm_provider

        # (a) Production dispatch set — only anthropic
        assert _llm_factory._VALID_PROVIDERS == frozenset({"anthropic"}), (
            f"_VALID_PROVIDERS is not the production set. Got: {_llm_factory._VALID_PROVIDERS!r}. "
            "A previous test may have left the fixture's dispatch extension in place."
        )
        assert "echo" not in _llm_factory._VALID_PROVIDERS, (
            "'echo' is still in _VALID_PROVIDERS without the fixture being active. "
            "The with_echo_provider fixture did not clean up correctly."
        )

        # (b) Dispatch raises ValueError for 'echo' (not registered)
        config = config_from_dict({"llm": {"provider": "echo"}})
        with pytest.raises(ValueError) as exc_info:
            build_llm_provider(config)

        error_text = str(exc_info.value)
        assert "echo" in error_text, (
            f"ValueError must name the unknown provider 'echo'; got: {error_text!r}"
        )
        assert "anthropic" in error_text, (
            f"ValueError must list valid providers (at least 'anthropic'); got: {error_text!r}"
        )


# ---------------------------------------------------------------------------
# T056 — Unknown-provider error message is clear and actionable (US2 scenario 5)
# ---------------------------------------------------------------------------


class TestUnknownProviderErrorMessage:
    """T056, US2 acceptance scenario 5.

    Verifies that the error raised for an unknown provider name is specific,
    lists the valid providers, and is helpful enough for a user to diagnose
    and fix the problem (Constitution Principle X: Error Transparency).

    Distinct from T017 (which checked the error exists) in that it asserts
    the error MESSAGE FORMAT is actionable:
      - contains the bad provider name
      - lists the currently valid providers
    """

    def test_unknown_provider_error_message(self) -> None:
        """ValueError names the bad provider AND lists valid providers."""
        from code_analyzer.config import config_from_dict
        from code_analyzer.llm.factory import build_llm_provider

        config = config_from_dict({"llm": {"provider": "nonsense"}})

        with pytest.raises(ValueError) as exc_info:
            build_llm_provider(config)

        error_text = str(exc_info.value)

        assert "nonsense" in error_text, (
            f"Error must name the bad provider 'nonsense' so the user knows what to fix. "
            f"Got: {error_text!r}"
        )
        assert "anthropic" in error_text, (
            f"Error must list the valid provider(s) so the user knows what to use instead. "
            f"Got: {error_text!r}"
        )

    def test_error_is_valueerror_not_runtime(self) -> None:
        """Unknown provider raises ValueError; RuntimeError is reserved for missing SDK."""
        from code_analyzer.config import config_from_dict
        from code_analyzer.llm.factory import build_llm_provider

        config = config_from_dict({"llm": {"provider": "bad_name"}})

        with pytest.raises(ValueError):
            build_llm_provider(config)

    def test_error_message_lists_only_production_providers(self) -> None:
        """The valid-provider list in the error message contains only 'anthropic'.

        This verifies that the production closed-set has exactly one entry.
        When Feature 003 ships a second provider, this test is updated to
        include it — which also serves as a reminder to update user-facing docs.
        """
        from code_analyzer.config import config_from_dict
        from code_analyzer.llm.factory import build_llm_provider

        config = config_from_dict({"llm": {"provider": "missing_provider"}})

        with pytest.raises(ValueError) as exc_info:
            build_llm_provider(config)

        error_text = str(exc_info.value)
        # 'echo' must never appear in production error messages — it's test-only
        assert "echo" not in error_text, (
            "The production error message must not mention 'echo'. "
            "EchoProvider is a test fixture and must not appear in user-facing output."
        )
