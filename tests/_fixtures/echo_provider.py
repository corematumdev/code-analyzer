"""EchoProvider — a minimal LLMProvider for testing the extension path.

Returns canned responses without any external API call.  Used by US2 acceptance
scenarios to demonstrate that adding a new provider is a single-module change.

This file lives under tests/_fixtures/ deliberately — it is NEVER importable
from production code paths and is NEVER registered in the production factory's
dispatch set (FR-016).  Tests inject it via the ``with_echo_provider`` pytest
fixture which monkey-patches the factory's dispatch for the test's duration.

Design properties:
- No SDK imports anywhere in this file (the whole point of the abstraction).
- Satisfies ``LLMProvider`` Protocol at runtime (isinstance check returns True).
- ``complete_with_tool`` returns ``(canned_response, LLMCallMetadata)`` with
  fully-deterministic stub metadata so tests can assert exact values.
- ``complete_text`` returns ``("echo: " + user, metadata)`` — deterministic.
"""

from __future__ import annotations

from typing import Any, TypeVar

from pydantic import BaseModel

from code_analyzer.llm.types import LLMCallMetadata

T = TypeVar("T", bound=BaseModel)

# Deterministic stub values used in every LLMCallMetadata produced by this provider.
_ECHO_MODEL = "echo-1"
_ECHO_REQUEST_ID = "echo-test"


class EchoProvider:
    """Returns the canned response the test injects.  No I/O, no SDK.

    Constructor takes an optional ``canned_response: BaseModel | None``.
    ``complete_with_tool`` returns the canned response as-is.  If no canned
    response was provided it raises ``RuntimeError`` — this is intentional: a
    test that forgot to supply a canned response would otherwise get ``None``
    silently, which is worse than an explicit error.
    """

    def __init__(self, canned_response: BaseModel | None = None) -> None:
        self._canned = canned_response

    # ------------------------------------------------------------------
    # LLMProvider Protocol surface (no SDK-specific types here)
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
        """Return the canned response plus deterministic stub metadata.

        Raises:
            RuntimeError: If no canned_response was provided at construction.
        """
        if self._canned is None:
            raise RuntimeError(
                "EchoProvider.complete_with_tool called but no canned_response "
                "was provided at construction.  Pass canned_response=<model> "
                "when constructing EchoProvider (or via the with_echo_provider fixture)."
            )
        meta = LLMCallMetadata(
            model=_ECHO_MODEL,
            tokens_prompt=0,
            tokens_response=0,
            latency_ms=0,
            cost_usd=0.0,
            request_id=_ECHO_REQUEST_ID,
            prompt_version=prompt_version,
            cache_hit=False,
        )
        return self._canned, meta  # type: ignore[return-value]

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]:
        """Return a deterministic echo string plus stub metadata."""
        meta = LLMCallMetadata(
            model=_ECHO_MODEL,
            tokens_prompt=0,
            tokens_response=0,
            latency_ms=0,
            cost_usd=0.0,
            request_id=_ECHO_REQUEST_ID,
            prompt_version=prompt_version,
            cache_hit=False,
        )
        return f"echo: {user}", meta
