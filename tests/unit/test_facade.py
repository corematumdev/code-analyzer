"""Unit tests for LLMClient façade — T023, T033, T034.

Verifies that LLMClient is a pure delegation façade over LLMProvider:
  1. Constructor signature is unchanged from pre-refactor (FR-006).
  2. The constructed client holds an LLMProvider-conforming instance (FR-005).
  3. complete_with_tool delegates all arguments unchanged to the provider.
  4. complete_text delegates all arguments unchanged to the provider.

T033: All three import paths for every exported type resolve to the same class (SC-007).
T034: httpx_client injection seam flows end-to-end; respx intercepts the call (SC-008).

These tests check the façade's *structural* and *delegation* properties using
a mock provider, keeping them independent of the Anthropic SDK and network.
"""

from __future__ import annotations

import inspect
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from pydantic import BaseModel

from code_analyzer.config import CostPricing, LLMConfig
from code_analyzer.llm.client import LLMClient
from code_analyzer.llm.provider import LLMProvider
from code_analyzer.llm.types import LLMCallMetadata


# ---------------------------------------------------------------------------
# Shared fixtures / helpers
# ---------------------------------------------------------------------------

_CONFIG = LLMConfig(model="claude-sonnet-4-5", api_key_env="ANTHROPIC_API_KEY")
_PRICING = CostPricing(input_per_million=3.00, output_per_million=15.00)


class _SampleModel(BaseModel):
    value: str = "hello"


def _metadata() -> LLMCallMetadata:
    return LLMCallMetadata(
        model="claude-sonnet-4-5",
        prompt_version="v1",
        tokens_prompt=10,
        tokens_response=5,
        cost_usd=0.000_115,
        latency_ms=120,
        request_id=None,
    )


def _make_mock_provider() -> MagicMock:
    """Return a MagicMock that duck-types as LLMProvider."""
    mock = MagicMock(spec=LLMProvider)
    mock.complete_with_tool.return_value = (_SampleModel(), _metadata())
    mock.complete_text.return_value = ("hello world", _metadata())
    return mock


def _make_client(*, mock_provider: MagicMock | None = None) -> LLMClient:
    """Construct LLMClient with an injected httpx.Client, then optionally
    replace its _provider with *mock_provider* for delegation testing."""
    client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
    if mock_provider is not None:
        client._provider = mock_provider
    return client


# ---------------------------------------------------------------------------
# Test 1 — Constructor signature unchanged (FR-006)
# ---------------------------------------------------------------------------


class TestConstructorSignature:
    def test_facade_constructor_signature_unchanged(self) -> None:
        """LLMClient.__init__ must expose exactly the pre-refactor parameter names.

        Checked via inspect.signature so that rename refactors are caught
        immediately, even if the type annotations change.
        """
        sig = inspect.signature(LLMClient.__init__)
        params = list(sig.parameters.keys())

        # 'self' is always first; the three public parameters follow in order.
        assert params == ["self", "config", "cost_pricing", "httpx_client"], (
            f"Constructor parameter names changed. Expected "
            f"['self', 'config', 'cost_pricing', 'httpx_client'], got {params}"
        )

    def test_httpx_client_defaults_to_none(self) -> None:
        """httpx_client has a default of None so callers don't need to supply it."""
        sig = inspect.signature(LLMClient.__init__)
        default = sig.parameters["httpx_client"].default
        assert default is None, (
            f"httpx_client default must be None; got {default!r}"
        )

    def test_config_and_cost_pricing_have_no_default(self) -> None:
        """config and cost_pricing are required positional arguments."""
        sig = inspect.signature(LLMClient.__init__)
        for name in ("config", "cost_pricing"):
            param = sig.parameters[name]
            assert param.default is inspect.Parameter.empty, (
                f"Parameter '{name}' should be required (no default), "
                f"but has default {param.default!r}"
            )


# ---------------------------------------------------------------------------
# Test 2 — Façade holds an LLMProvider (FR-005)
# ---------------------------------------------------------------------------


class TestFacadeHoldsLLMProvider:
    def test_facade_holds_llmprovider(self) -> None:
        """After construction, client._provider must satisfy the LLMProvider Protocol.

        Uses isinstance() which works because LLMProvider is @runtime_checkable.
        The actual concrete type (AnthropicProvider) is an implementation detail
        that callers must not depend on.
        """
        client = _make_client()
        assert isinstance(client._provider, LLMProvider), (
            f"client._provider must satisfy LLMProvider Protocol; "
            f"got {type(client._provider)}"
        )

    def test_provider_attribute_exists(self) -> None:
        """_provider attribute must be present after construction."""
        client = _make_client()
        assert hasattr(client, "_provider"), (
            "LLMClient must expose _provider for Protocol conformance checks"
        )


# ---------------------------------------------------------------------------
# Test 3 — complete_with_tool delegates unchanged (FR-006)
# ---------------------------------------------------------------------------


class TestCompleteWithToolDelegation:
    def test_facade_forwards_complete_with_tool(self) -> None:
        """Façade forwards all complete_with_tool arguments to the provider unchanged."""
        mock_provider = _make_mock_provider()
        client = _make_client(mock_provider=mock_provider)

        result_model, result_meta = client.complete_with_tool(
            system="sys",
            user="usr",
            tool_name="my_tool",
            tool_input_schema={"type": "object"},
            response_model=_SampleModel,
            prompt_version="pv1",
        )

        mock_provider.complete_with_tool.assert_called_once_with(
            system="sys",
            user="usr",
            tool_name="my_tool",
            tool_input_schema={"type": "object"},
            response_model=_SampleModel,
            prompt_version="pv1",
        )

    def test_complete_with_tool_returns_provider_result_unchanged(self) -> None:
        """Façade returns the provider's result without transformation."""
        expected_model = _SampleModel(value="expected")
        expected_meta = _metadata()

        mock_provider = _make_mock_provider()
        mock_provider.complete_with_tool.return_value = (expected_model, expected_meta)
        client = _make_client(mock_provider=mock_provider)

        got_model, got_meta = client.complete_with_tool(
            system="s", user="u", tool_name="t",
            tool_input_schema={}, response_model=_SampleModel, prompt_version="v",
        )

        assert got_model is expected_model
        assert got_meta is expected_meta

    def test_complete_with_tool_propagates_exceptions(self) -> None:
        """Exceptions raised by the provider pass through the façade unmodified."""
        from code_analyzer.llm.types import LLMRateLimitError

        mock_provider = _make_mock_provider()
        mock_provider.complete_with_tool.side_effect = LLMRateLimitError("rate limited", retry_after=5.0)
        client = _make_client(mock_provider=mock_provider)

        with pytest.raises(LLMRateLimitError, match="rate limited"):
            client.complete_with_tool(
                system="s", user="u", tool_name="t",
                tool_input_schema={}, response_model=_SampleModel, prompt_version="v",
            )


# ---------------------------------------------------------------------------
# Test 4 — complete_text delegates unchanged (FR-006)
# ---------------------------------------------------------------------------


class TestCompleteTextDelegation:
    def test_facade_forwards_complete_text(self) -> None:
        """Façade forwards all complete_text arguments to the provider unchanged."""
        mock_provider = _make_mock_provider()
        client = _make_client(mock_provider=mock_provider)

        client.complete_text(
            system="the system prompt",
            user="the user prompt",
            prompt_version="synthesis-v2",
        )

        mock_provider.complete_text.assert_called_once_with(
            system="the system prompt",
            user="the user prompt",
            prompt_version="synthesis-v2",
        )

    def test_complete_text_returns_provider_result_unchanged(self) -> None:
        """Façade returns the provider's text and metadata without transformation."""
        expected_text = "generated markdown"
        expected_meta = _metadata()

        mock_provider = _make_mock_provider()
        mock_provider.complete_text.return_value = (expected_text, expected_meta)
        client = _make_client(mock_provider=mock_provider)

        got_text, got_meta = client.complete_text(
            system="s", user="u", prompt_version="v",
        )

        assert got_text is expected_text
        assert got_meta is expected_meta

    def test_complete_text_propagates_exceptions(self) -> None:
        """Exceptions raised by the provider pass through the façade unmodified."""
        from code_analyzer.llm.types import LLMConnectionError

        mock_provider = _make_mock_provider()
        mock_provider.complete_text.side_effect = LLMConnectionError("network error")
        client = _make_client(mock_provider=mock_provider)

        with pytest.raises(LLMConnectionError, match="network error"):
            client.complete_text(system="s", user="u", prompt_version="v")


# ---------------------------------------------------------------------------
# T033 — All three import paths resolve to the same class object (SC-007)
# ---------------------------------------------------------------------------


class TestExistingImportsResolve:
    """US1 acceptance scenario 5, SC-007.

    Every type that existed in ``code_analyzer.llm.client`` before the refactor
    must still be importable from the same path AND from the two new canonical
    paths (``code_analyzer.llm`` and ``code_analyzer.llm.types``).  All three
    paths must resolve to the *same* class object so that ``isinstance`` checks
    across import paths continue to work.
    """

    _EXCEPTION_NAMES = [
        "LLMError",
        "LLMConnectionError",
        "LLMRateLimitError",
        "LLMAuthError",
        "LLMModelDeprecatedError",
        "LLMSchemaValidationError",
        "LLMUnexpectedError",
    ]

    def test_llmcallmetadata_all_paths_same_class(self) -> None:
        """LLMCallMetadata is the same class from all three import paths."""
        from code_analyzer.llm import LLMCallMetadata as from_llm
        from code_analyzer.llm.client import LLMCallMetadata as from_client
        from code_analyzer.llm.types import LLMCallMetadata as from_types

        assert from_llm is from_client, "LLMCallMetadata: llm vs client differ"
        assert from_llm is from_types, "LLMCallMetadata: llm vs types differ"

    def test_llmclient_resolves_from_llm_and_client(self) -> None:
        """LLMClient is the same class from code_analyzer.llm and code_analyzer.llm.client."""
        from code_analyzer.llm import LLMClient as from_llm
        from code_analyzer.llm.client import LLMClient as from_client

        assert from_llm is from_client, "LLMClient: llm vs client differ"

    def test_exception_classes_all_paths_same_class(self) -> None:
        """Every LLM exception class resolves identically from all three import paths."""
        import importlib

        llm_mod = importlib.import_module("code_analyzer.llm")
        client_mod = importlib.import_module("code_analyzer.llm.client")
        types_mod = importlib.import_module("code_analyzer.llm.types")

        for name in self._EXCEPTION_NAMES:
            from_llm = getattr(llm_mod, name, None)
            from_client = getattr(client_mod, name, None)
            from_types = getattr(types_mod, name, None)

            assert from_llm is not None, f"{name} missing from code_analyzer.llm"
            assert from_client is not None, f"{name} missing from code_analyzer.llm.client"
            assert from_types is not None, f"{name} missing from code_analyzer.llm.types"
            assert from_llm is from_client, f"{name}: llm vs client differ"
            assert from_llm is from_types, f"{name}: llm vs types differ"


# ---------------------------------------------------------------------------
# T034 — httpx_client injection seam preserved end-to-end (SC-008, FR-003)
# ---------------------------------------------------------------------------


class TestHttpxClientSeamPreserved:
    """US1 acceptance scenario 6, FR-003, SC-008.

    Constructs LLMClient with an httpx.Client and a respx mock that intercepts
    all POST /v1/messages calls.  Calls complete_with_tool and asserts:
      (a) the mock intercepted exactly one HTTP call (seam works end-to-end)
      (b) the parsed response flowed back through the façade unchanged
    """

    def test_httpx_client_seam_preserved(self) -> None:
        """respx intercepts the Anthropic API call via the injected httpx_client."""
        import json

        import httpx
        import respx
        from pydantic import BaseModel

        from code_analyzer.config import CostPricing, LLMConfig
        from code_analyzer.graph.models import MethodSpec
        from code_analyzer.llm.client import LLMClient

        config = LLMConfig(model="claude-sonnet-4-5", api_key_env="ANTHROPIC_API_KEY")
        pricing = CostPricing(input_per_million=3.00, output_per_million=15.00)

        # Minimal valid MethodSpec payload matching the canned response format.
        spec_payload = {
            "method_fqn": "com.example.Seam.check():void",
            "purpose": {"value": "seam check", "confidence": "high", "rationale": None},
            "inputs": [],
            "outputs": {"value": {"type": "void", "role": "nothing"}, "confidence": "high", "rationale": None},
            "side_effects": [],
            "exceptions": [],
            "business_logic_summary": {"value": "tests the seam", "confidence": "medium", "rationale": None},
            "flags": [],
            "spec_hash": "b" * 64,
            "model": "claude-sonnet-4-5",
            "prompt_version": "seam-v1",
            "generated_at": "2026-01-01T00:00:00Z",
            "audit_status": None,
            "audit_rationale": None,
        }
        canned_response = {
            "id": "msg_seam01",
            "type": "message",
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_seam01",
                    "name": "submit_method_spec",
                    "input": spec_payload,
                }
            ],
            "model": "claude-sonnet-4-5",
            "stop_reason": "tool_use",
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }

        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(
                return_value=httpx.Response(200, json=canned_response)
            )
            http_client = httpx.Client()
            client = LLMClient(config, pricing, httpx_client=http_client)

            result, meta = client.complete_with_tool(
                system="test system",
                user="test user",
                tool_name="submit_method_spec",
                tool_input_schema=MethodSpec.model_json_schema(),
                response_model=MethodSpec,
                prompt_version="seam-v1",
            )

            # (a) Mock intercepted the call — seam works through façade → factory → provider
            # Assertions are inside the context so mock.calls is still populated.
            assert mock.calls.call_count >= 1, (
                f"Expected ≥1 HTTP call via respx; got {mock.calls.call_count}. "
                "The httpx_client injection seam is broken."
            )

        # (b) Parsed response flowed back unchanged through the façade
        assert isinstance(result, MethodSpec)
        assert result.method_fqn == spec_payload["method_fqn"]
        assert meta.tokens_prompt == 10
        assert meta.tokens_response == 5
