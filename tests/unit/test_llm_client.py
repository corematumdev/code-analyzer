"""Unit tests for LLMClient — T035.

Covers contracts/llm-client.md test obligations:
  - complete_with_tool happy path (parsed model, accurate metadata).
  - complete_text happy path (text, metadata).
  - Retry-on-validation-failure: invalid first → valid second → success.
  - Retry-then-fail: invalid twice → LLMSchemaValidationError.
  - Model deprecation: 404 → LLMModelDeprecatedError.
  - Rate limit: 429 → LLMRateLimitError (with retry_after).
  - Auth error: 401 / 403 → LLMAuthError.
  - Cost computation: assert cost_usd = (in × in_price + out × out_price) / 1e6.
  - prompt_version pass-through to LLMCallMetadata.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx
import pytest
import respx
from pydantic import BaseModel

from code_analyzer.config import CostPricing, LLMConfig
from code_analyzer.graph.models import MethodSpec
from code_analyzer.llm.client import (
    LLMAuthError,
    LLMClient,
    LLMModelDeprecatedError,
    LLMRateLimitError,
    LLMSchemaValidationError,
)
from tests.conftest import (
    _SYNTHESIS_MARKDOWN,
    ENRICHMENT_SPEC_INPUT,
    _tool_use_response,
)

if TYPE_CHECKING:
    from tests.conftest import _LLMFixture

# ---------------------------------------------------------------------------
# Shared test helpers
# ---------------------------------------------------------------------------

_MODEL = "claude-sonnet-4-5"
_CONFIG = LLMConfig(model=_MODEL, api_key_env="ANTHROPIC_API_KEY")
_PRICING = CostPricing(input_per_million=3.00, output_per_million=15.00)
_PROMPT_VER = "enrichment-v1.0"
_SCHEMA = MethodSpec.model_json_schema()


def _make_client_in_context(
    mock: respx.MockRouter,  # type: ignore[type-arg]
) -> LLMClient:
    """Return an LLMClient whose httpx calls are intercepted by *mock*."""
    return LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())


def _error_response(status: int, error_type: str, message: str) -> httpx.Response:
    return httpx.Response(
        status,
        json={"type": "error", "error": {"type": error_type, "message": message}},
    )


# ---------------------------------------------------------------------------
# TestCompleteWithTool
# ---------------------------------------------------------------------------


class TestCompleteWithTool:
    def test_returns_parsed_model(self, mocked_llm_enrichment: _LLMFixture) -> None:
        result, _ = mocked_llm_enrichment.client.complete_with_tool(
            system="sys",
            user="Describe this method.",
            tool_name="submit_method_spec",
            tool_input_schema=_SCHEMA,
            response_model=MethodSpec,
            prompt_version=_PROMPT_VER,
        )
        assert isinstance(result, MethodSpec)
        assert result.method_fqn == ENRICHMENT_SPEC_INPUT["method_fqn"]

    def test_metadata_model_name(self, mocked_llm_enrichment: _LLMFixture) -> None:
        _, meta = mocked_llm_enrichment.client.complete_with_tool(
            system="sys",
            user="Describe this method.",
            tool_name="submit_method_spec",
            tool_input_schema=_SCHEMA,
            response_model=MethodSpec,
            prompt_version=_PROMPT_VER,
        )
        assert meta.model == _MODEL

    def test_metadata_token_counts(self, mocked_llm_enrichment: _LLMFixture) -> None:
        _, meta = mocked_llm_enrichment.client.complete_with_tool(
            system="sys",
            user="Describe this method.",
            tool_name="submit_method_spec",
            tool_input_schema=_SCHEMA,
            response_model=MethodSpec,
            prompt_version=_PROMPT_VER,
        )
        # Default mock returns tokens_in=100, tokens_out=50
        assert meta.tokens_prompt == 100
        assert meta.tokens_response == 50

    def test_prompt_version_pass_through(self, mocked_llm_enrichment: _LLMFixture) -> None:
        version = "enrichment-v2.1-test"
        _, meta = mocked_llm_enrichment.client.complete_with_tool(
            system="sys",
            user="Describe this method.",
            tool_name="submit_method_spec",
            tool_input_schema=_SCHEMA,
            response_model=MethodSpec,
            prompt_version=version,
        )
        assert meta.prompt_version == version

    def test_request_count_tracked(self, mocked_llm_enrichment: _LLMFixture) -> None:
        assert mocked_llm_enrichment.request_count == 0
        mocked_llm_enrichment.client.complete_with_tool(
            system="sys",
            user="Describe.",
            tool_name="submit_method_spec",
            tool_input_schema=_SCHEMA,
            response_model=MethodSpec,
            prompt_version=_PROMPT_VER,
        )
        assert mocked_llm_enrichment.request_count == 1

    def test_cache_hit_always_false(self, mocked_llm_enrichment: _LLMFixture) -> None:
        _, meta = mocked_llm_enrichment.client.complete_with_tool(
            system="sys",
            user="Describe.",
            tool_name="submit_method_spec",
            tool_input_schema=_SCHEMA,
            response_model=MethodSpec,
            prompt_version=_PROMPT_VER,
        )
        assert meta.cache_hit is False


# ---------------------------------------------------------------------------
# TestCompleteText
# ---------------------------------------------------------------------------


class TestCompleteText:
    def test_returns_text(self, mocked_llm_synthesis: _LLMFixture) -> None:
        text, _ = mocked_llm_synthesis.client.complete_text(
            system="sys",
            user="Summarize this class.",
            prompt_version="synthesis-class-v1.0",
        )
        assert text == _SYNTHESIS_MARKDOWN

    def test_metadata_token_counts(self, mocked_llm_synthesis: _LLMFixture) -> None:
        # Default mock returns tokens_in=100, tokens_out=80
        _, meta = mocked_llm_synthesis.client.complete_text(
            system="sys",
            user="Summarize.",
            prompt_version="synthesis-class-v1.0",
        )
        assert meta.tokens_prompt == 100
        assert meta.tokens_response == 80

    def test_prompt_version_pass_through(self, mocked_llm_synthesis: _LLMFixture) -> None:
        version = "synthesis-module-v1.0"
        _, meta = mocked_llm_synthesis.client.complete_text(
            system="sys",
            user="Summarize.",
            prompt_version=version,
        )
        assert meta.prompt_version == version

    def test_request_count_tracked(self, mocked_llm_synthesis: _LLMFixture) -> None:
        assert mocked_llm_synthesis.request_count == 0
        mocked_llm_synthesis.client.complete_text(
            system="sys", user="Summarize.", prompt_version="v1"
        )
        assert mocked_llm_synthesis.request_count == 1


# ---------------------------------------------------------------------------
# TestCostComputation
# ---------------------------------------------------------------------------


class TestCostComputation:
    def test_cost_formula(self, mocked_llm_enrichment: _LLMFixture) -> None:
        """cost_usd = (in_tokens * in_price + out_tokens * out_price) / 1_000_000."""
        # Mock returns tokens_in=100, tokens_out=50; pricing is $3/M in, $15/M out.
        expected = (100 * 3.00 + 50 * 15.00) / 1_000_000  # = 0.00105
        _, meta = mocked_llm_enrichment.client.complete_with_tool(
            system="sys",
            user="Describe.",
            tool_name="submit_method_spec",
            tool_input_schema=_SCHEMA,
            response_model=MethodSpec,
            prompt_version=_PROMPT_VER,
        )
        assert abs(meta.cost_usd - expected) < 1e-9

    def test_cost_with_custom_pricing(self) -> None:
        """Different pricing tables produce different cost_usd values."""
        pricing_cheap = CostPricing(input_per_million=1.00, output_per_million=5.00)
        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(
                return_value=httpx.Response(
                    200,
                    json=_tool_use_response(
                        "submit_method_spec",
                        ENRICHMENT_SPEC_INPUT,
                        tokens_in=1000,
                        tokens_out=500,
                    ),
                )
            )
            client = LLMClient(_CONFIG, pricing_cheap, httpx_client=httpx.Client())
            _, meta = client.complete_with_tool(
                system="sys",
                user="Describe.",
                tool_name="submit_method_spec",
                tool_input_schema=_SCHEMA,
                response_model=MethodSpec,
                prompt_version=_PROMPT_VER,
            )
        # (1000 × 1.00 + 500 × 5.00) / 1_000_000 = 0.0035
        assert abs(meta.cost_usd - 0.0035) < 1e-9


# ---------------------------------------------------------------------------
# TestRetryOnValidationFailure
# ---------------------------------------------------------------------------

# A minimal Pydantic model that the mock can return invalid JSON for.


class _SimpleModel(BaseModel):
    value: int
    label: str


class TestRetryOnValidationFailure:
    def test_retry_succeeds_on_second_attempt(self) -> None:
        """First call → invalid JSON; second call → valid → client returns parsed model."""
        call_count = [0]

        def _side_effect(request: httpx.Request) -> httpx.Response:
            call_count[0] += 1
            if call_count[0] == 1:
                # Missing required fields → ValidationError
                bad_input: dict[str, Any] = {"not_a_value": "oops"}
                return httpx.Response(
                    200, json=_tool_use_response("my_tool", bad_input)
                )
            good_input: dict[str, Any] = {"value": 42, "label": "ok"}
            return httpx.Response(
                200, json=_tool_use_response("my_tool", good_input)
            )

        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(side_effect=_side_effect)
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            result, meta = client.complete_with_tool(
                system="sys",
                user="Call the tool.",
                tool_name="my_tool",
                tool_input_schema=_SimpleModel.model_json_schema(),
                response_model=_SimpleModel,
                prompt_version=_PROMPT_VER,
            )
        assert result.value == 42
        assert result.label == "ok"
        assert call_count[0] == 2  # one retry

    def test_retry_accumulates_token_counts(self) -> None:
        """Retry tokens from the first (failed) call are added to the final metadata."""
        call_count = [0]

        def _side_effect(request: httpx.Request) -> httpx.Response:
            call_count[0] += 1
            if call_count[0] == 1:
                bad: dict[str, Any] = {}
                # First call: 80 prompt, 30 response
                return httpx.Response(
                    200,
                    json=_tool_use_response("my_tool", bad, tokens_in=80, tokens_out=30),
                )
            good: dict[str, Any] = {"value": 7, "label": "retry"}
            # Second call: 120 prompt, 40 response
            return httpx.Response(
                200,
                json=_tool_use_response("my_tool", good, tokens_in=120, tokens_out=40),
            )

        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(side_effect=_side_effect)
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            _, meta = client.complete_with_tool(
                system="sys",
                user="Call.",
                tool_name="my_tool",
                tool_input_schema=_SimpleModel.model_json_schema(),
                response_model=_SimpleModel,
                prompt_version=_PROMPT_VER,
            )
        # Total = first call + second call
        assert meta.tokens_prompt == 80 + 120
        assert meta.tokens_response == 30 + 40

    def test_retry_exhausted_raises_schema_error(self) -> None:
        """Both calls return invalid JSON → LLMSchemaValidationError."""

        def _always_bad(request: httpx.Request) -> httpx.Response:
            bad: dict[str, Any] = {"wrong": True}
            return httpx.Response(200, json=_tool_use_response("my_tool", bad))

        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(side_effect=_always_bad)
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            with pytest.raises(LLMSchemaValidationError) as exc_info:
                client.complete_with_tool(
                    system="sys",
                    user="Call.",
                    tool_name="my_tool",
                    tool_input_schema=_SimpleModel.model_json_schema(),
                    response_model=_SimpleModel,
                    prompt_version=_PROMPT_VER,
                )
            # Assertion inside the context: mock still active
            assert mock.calls.call_count == 2
        err = exc_info.value
        assert err.original_error is not None
        assert err.retry_error is not None

    def test_schema_error_carries_metadata(self) -> None:
        """LLMSchemaValidationError.metadata is populated after double failure."""

        def _bad(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json=_tool_use_response("my_tool", {"wrong": 1})
            )

        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(side_effect=_bad)
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            with pytest.raises(LLMSchemaValidationError) as exc_info:
                client.complete_with_tool(
                    system="sys",
                    user="Call.",
                    tool_name="my_tool",
                    tool_input_schema=_SimpleModel.model_json_schema(),
                    response_model=_SimpleModel,
                    prompt_version=_PROMPT_VER,
                )
        assert exc_info.value.metadata is not None
        assert exc_info.value.metadata.prompt_version == _PROMPT_VER


# ---------------------------------------------------------------------------
# TestErrorMapping  (rate limit, auth, model deprecated)
# ---------------------------------------------------------------------------


class TestErrorMapping:
    def _run_tool_call(self, client: LLMClient) -> None:
        """Fire a complete_with_tool call (return value not used)."""
        client.complete_with_tool(
            system="sys",
            user="Call.",
            tool_name="submit_method_spec",
            tool_input_schema=_SCHEMA,
            response_model=MethodSpec,
            prompt_version=_PROMPT_VER,
        )

    def test_429_raises_rate_limit_error(self) -> None:
        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(
                return_value=_error_response(429, "rate_limit_error", "Too many requests")
            )
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            with pytest.raises(LLMRateLimitError):
                self._run_tool_call(client)

    def test_429_exposes_retry_after(self) -> None:
        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(
                return_value=httpx.Response(
                    429,
                    json={
                        "type": "error",
                        "error": {"type": "rate_limit_error", "message": "Slow down"},
                    },
                    headers={"retry-after": "60"},
                )
            )
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            with pytest.raises(LLMRateLimitError) as exc_info:
                self._run_tool_call(client)
        assert exc_info.value.retry_after == 60.0

    def test_401_raises_auth_error(self) -> None:
        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(
                return_value=_error_response(401, "authentication_error", "Bad API key")
            )
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            with pytest.raises(LLMAuthError):
                self._run_tool_call(client)

    def test_403_raises_auth_error(self) -> None:
        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(
                return_value=_error_response(403, "permission_error", "No access")
            )
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            with pytest.raises(LLMAuthError):
                self._run_tool_call(client)

    def test_404_raises_model_deprecated_error(self) -> None:
        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(
                return_value=_error_response(
                    404,
                    "not_found_error",
                    "model: claude-sonnet-4-5 is deprecated",
                )
            )
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            with pytest.raises(LLMModelDeprecatedError):
                self._run_tool_call(client)

    def test_model_deprecated_error_message_contains_model(self) -> None:
        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(
                return_value=_error_response(404, "not_found_error", "deprecated")
            )
            client = LLMClient(_CONFIG, _PRICING, httpx_client=httpx.Client())
            with pytest.raises(LLMModelDeprecatedError) as exc_info:
                self._run_tool_call(client)
        assert _MODEL in str(exc_info.value)


# ---------------------------------------------------------------------------
# TestMockedLlmAuditFixture  (smoke-tests for the mocked_llm_audit factory)
# ---------------------------------------------------------------------------


class _AuditResult(BaseModel):
    accurate: bool
    rationale: str = ""


class TestMockedLlmAuditFixture:
    def test_default_returns_accurate(self, mocked_llm_audit: Any) -> None:
        with mocked_llm_audit() as ctx:
            result, _ = ctx.client.complete_with_tool(
                system="audit",
                user="Is this spec accurate?",
                tool_name="submit_audit_result",
                tool_input_schema=_AuditResult.model_json_schema(),
                response_model=_AuditResult,
                prompt_version="audit-v1.0",
            )
        assert result.accurate is True

    def test_failure_rate_1_returns_inaccurate(self, mocked_llm_audit: Any) -> None:
        with mocked_llm_audit(failure_rate=1.0) as ctx:
            result, _ = ctx.client.complete_with_tool(
                system="audit",
                user="Is this spec accurate?",
                tool_name="submit_audit_result",
                tool_input_schema=_AuditResult.model_json_schema(),
                response_model=_AuditResult,
                prompt_version="audit-v1.0",
            )
        assert result.accurate is False
