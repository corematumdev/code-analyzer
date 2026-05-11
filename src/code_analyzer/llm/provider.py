"""LLMProvider — the pluggable-provider Protocol boundary.

Constitution Principle VIII: all LLM calls go through a single boundary.
For pipeline code that currently uses ``LLMClient``, nothing changes —
``LLMClient`` continues to be the façade.  For new providers and for tests
that need to inject canned behaviour, ``LLMProvider`` is the contract to
satisfy.

The Protocol surface carries only stdlib/Pydantic types and the project-neutral
``LLMCallMetadata`` — no Anthropic, OpenAI, or ``httpx`` types.  This is what
enables future providers to satisfy the boundary without forcing pipeline-side
type changes.
"""

from __future__ import annotations

from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from code_analyzer.llm.types import LLMCallMetadata

T = TypeVar("T", bound=BaseModel)


@runtime_checkable
class LLMProvider(Protocol):
    """Protocol satisfied by every concrete LLM provider implementation.

    Two call patterns are required:

    * ``complete_with_tool`` — forces a named tool call, parses the tool
      input as a Pydantic model.  Used by the enricher and auditor.
    * ``complete_text`` — free-form text completion, returns the raw string.
      Used by synthesis prompts that produce Markdown.

    Both return ``(response, LLMCallMetadata)`` so callers can log the
    telemetry and feed the cost tracker.

    Note on ``@runtime_checkable``: enables ``isinstance(obj, LLMProvider)``
    in conformance tests.  Only method *names* are checked at runtime, not
    signatures; full signature conformance is verified by behavioural
    call-tests (see contracts/llm-provider.md).
    """

    def complete_with_tool(
        self,
        system: str,
        user: str,
        tool_name: str,
        tool_input_schema: dict[str, Any],
        response_model: type[T],
        prompt_version: str,
    ) -> tuple[T, LLMCallMetadata]: ...

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]: ...
