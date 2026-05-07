"""LLMClient — single integration point for the Anthropic API.

Constitution Principle VIII: every LLM call in the analyzer goes through this
class.  No other module imports ``anthropic`` directly.  This gives a clean
test seam: tests inject a ``respx``-mocked ``httpx.Client`` via the
``httpx_client`` constructor parameter; production code passes ``None`` and
lets the SDK create its own client.

Two call patterns are supported:

* ``complete_with_tool`` — forces a named tool call, parses the tool input as
  a Pydantic model.  Used by the enricher and auditor.  Retries once on
  ``ValidationError`` per the contract (contracts/llm-client.md).

* ``complete_text`` — free-form text completion, returns the raw string.
  Used by synthesis prompts that produce Markdown.

Both return ``(response, LLMCallMetadata)`` so callers can log the telemetry
under the appropriate stage-specific event key and feed the cost tracker.
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any, TypeVar, cast

import anthropic
import structlog
from pydantic import BaseModel, ConfigDict, ValidationError

from code_analyzer.logging_events import (
    EVENT_ENRICHMENT_METHOD_LLM_CALL_RETRIED,
    EVENT_ERROR_LLM_AUTH,
    EVENT_ERROR_LLM_MODEL_DEPRECATED,
    EVENT_ERROR_LLM_RATE_LIMIT,
    EVENT_ERROR_LLM_VALIDATION_FAILURE,
)

if TYPE_CHECKING:
    import httpx

    from code_analyzer.config import CostPricing, LLMConfig

logger = structlog.get_logger(__name__)

T = TypeVar("T", bound=BaseModel)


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

    Update ``[llm.model]`` in ``config.toml`` to a current model.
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


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_RETRY_PROMPT_TEMPLATE = (
    "Your previous response could not be parsed as the required schema.\n"
    "The validation error was:\n"
    "{error_json}\n\n"
    "Please call the {tool_name} tool again with valid arguments."
)


def _compute_cost(
    tokens_prompt: int, tokens_response: int, pricing: CostPricing
) -> float:
    return (tokens_prompt * pricing.input_per_million / 1_000_000) + (
        tokens_response * pricing.output_per_million / 1_000_000
    )


def _extract_retry_after(exc: anthropic.RateLimitError) -> float | None:
    """Extract Retry-After seconds from the response headers when available."""
    try:
        header = exc.response.headers.get("retry-after")
        return float(header) if header is not None else None
    except Exception:  # noqa: BLE001 -- retry-after header parsing is best-effort; None means no hint
        return None


def _build_metadata(
    response: anthropic.types.Message,
    start_ms: float,
    pricing: CostPricing,
    prompt_version: str,
    tokens_prompt_extra: int = 0,
    tokens_response_extra: int = 0,
) -> LLMCallMetadata:
    """Build ``LLMCallMetadata`` from a final SDK response object.

    ``tokens_prompt_extra`` / ``tokens_response_extra`` allow callers to
    accumulate tokens from earlier retry attempts so the reported cost is
    the total for the full interaction, not just the last call.
    """
    tokens_prompt = response.usage.input_tokens + tokens_prompt_extra
    tokens_response = response.usage.output_tokens + tokens_response_extra
    return LLMCallMetadata(
        model=response.model,
        tokens_prompt=tokens_prompt,
        tokens_response=tokens_response,
        latency_ms=int(time.monotonic() * 1000 - start_ms),
        cost_usd=_compute_cost(tokens_prompt, tokens_response, pricing),
        request_id=response.id,
        prompt_version=prompt_version,
    )


# ---------------------------------------------------------------------------
# LLMClient
# ---------------------------------------------------------------------------


class LLMClient:
    """Single integration point for Anthropic API calls.

    Args:
        config: ``LLMConfig`` containing model name, max_tokens, api_key_env.
        cost_pricing: ``CostPricing`` used to compute ``cost_usd`` in metadata.
        httpx_client: Optional ``httpx.Client`` to inject for testing.  When
            ``None`` the Anthropic SDK creates its own managed client.
    """

    def __init__(
        self,
        config: LLMConfig,
        cost_pricing: CostPricing,
        httpx_client: httpx.Client | None = None,
    ) -> None:
        self._config = config
        self._pricing = cost_pricing
        api_key = os.environ.get(config.api_key_env, "")
        if httpx_client is not None:
            # When an httpx_client is injected the caller is in test mode and
            # respx intercepts all requests before they reach the network.
            # The SDK validates that api_key is non-empty even for mocked calls,
            # so fall back to a placeholder when the env var is not set.
            _test_key = api_key or "test-placeholder-key"
            self._client = anthropic.Anthropic(
                api_key=_test_key, http_client=httpx_client, max_retries=0
            )
        else:
            self._client = anthropic.Anthropic(api_key=api_key)

    # ------------------------------------------------------------------
    # Public API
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

        Retries once on ``ValidationError`` per contracts/llm-client.md.

        Returns:
            ``(parsed_response, metadata)`` on success.

        Raises:
            LLMSchemaValidationError: response cannot be parsed after one retry.
            LLMConnectionError: network failure.
            LLMRateLimitError: HTTP 429.
            LLMAuthError: HTTP 401/403.
            LLMModelDeprecatedError: HTTP 404 (model not found / deprecated).
            LLMUnexpectedError: any other exception.
        """
        start_ms = time.monotonic() * 1000
        tools: list[dict[str, Any]] = [{"name": tool_name, "input_schema": tool_input_schema}]
        tool_choice: dict[str, Any] = {"type": "tool", "name": tool_name}
        messages: list[dict[str, Any]] = [{"role": "user", "content": user}]

        response = self._call_api(
            system=system,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
        )

        tool_block = self._extract_tool_block(response, tool_name)
        # Accumulate retry tokens for accurate cost reporting
        tokens_prompt_extra = 0
        tokens_response_extra = 0

        tool_input = tool_block.input
        try:
            parsed = response_model.model_validate(tool_input)
        except ValidationError as first_error:
            # --- Retry once with the validation error feedback ---
            logger.info(
                EVENT_ENRICHMENT_METHOD_LLM_CALL_RETRIED,
                tool_name=tool_name,
                prompt_version=prompt_version,
                error=str(first_error),
            )
            tokens_prompt_extra += response.usage.input_tokens
            tokens_response_extra += response.usage.output_tokens

            # The Anthropic API requires a tool_result block immediately after
            # every tool_use block in an assistant message.  We echo the
            # validation error back as the tool_result so the model can
            # self-correct on the next call.
            retry_user = _RETRY_PROMPT_TEMPLATE.format(
                error_json=first_error.json(),
                tool_name=tool_name,
            )
            messages = [
                {"role": "user", "content": user},
                {"role": "assistant", "content": list(response.content)},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_block.id,
                            "content": retry_user,
                        }
                    ],
                },
            ]
            retry_response = self._call_api(
                system=system,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
            )
            retry_tool_block = self._extract_tool_block(retry_response, tool_name)
            retry_input = retry_tool_block.input
            try:
                parsed = response_model.model_validate(retry_input)
            except ValidationError as retry_error:
                metadata = _build_metadata(
                    retry_response,
                    start_ms,
                    self._pricing,
                    prompt_version,
                    tokens_prompt_extra,
                    tokens_response_extra,
                )
                logger.error(
                    EVENT_ERROR_LLM_VALIDATION_FAILURE,
                    tool_name=tool_name,
                    prompt_version=prompt_version,
                    original_error=first_error.json(),
                    retry_error=retry_error.json(),
                )
                raise LLMSchemaValidationError(
                    f"Tool '{tool_name}' response failed validation after one retry.",
                    original_error=first_error,
                    retry_error=retry_error,
                    metadata=metadata,
                ) from retry_error
            response = retry_response

        metadata = _build_metadata(
            response,
            start_ms,
            self._pricing,
            prompt_version,
            tokens_prompt_extra,
            tokens_response_extra,
        )
        return parsed, metadata

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]:
        """Free-form text completion.  Used for synthesis (Markdown output).

        Returns:
            ``(text, metadata)`` where ``text`` is ``response.content[0].text``.

        Raises:
            LLMConnectionError: network failure.
            LLMRateLimitError: HTTP 429.
            LLMAuthError: HTTP 401/403.
            LLMModelDeprecatedError: HTTP 404.
            LLMUnexpectedError: any other exception.
        """
        start_ms = time.monotonic() * 1000
        messages: list[dict[str, Any]] = [{"role": "user", "content": user}]

        response = self._call_api(system=system, messages=messages)
        text = self._extract_text(response)
        metadata = _build_metadata(response, start_ms, self._pricing, prompt_version)
        return text, metadata

    # ------------------------------------------------------------------
    # Private helpers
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
            "model": self._config.model,
            "max_tokens": self._config.max_tokens,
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
                model=self._config.model,
                status_code=404,
            )
            raise LLMModelDeprecatedError(
                f"Model '{self._config.model}' is deprecated or not found: {exc}"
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
