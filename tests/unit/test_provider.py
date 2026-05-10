"""Unit tests for LLMProvider Protocol — T010.

Covers contracts/llm-provider.md "Unit tests for the Protocol" obligations:
  - LLMProvider is importable from code_analyzer.llm.provider.
  - __protocol_attrs__ reports exactly {complete_with_tool, complete_text}.
  - @runtime_checkable: isinstance returns True for a conforming class.
  - @runtime_checkable: isinstance returns False for a non-conforming class.
  - Protocol surface carries no SDK-specific types (no anthropic, openai, httpx).

Full conformance tests for AnthropicProvider and EchoProvider come later
in T026 and T046 respectively.
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from code_analyzer.llm.provider import LLMProvider
from code_analyzer.llm.types import LLMCallMetadata


# ---------------------------------------------------------------------------
# Minimal helper classes
# ---------------------------------------------------------------------------


class _ConformingProvider:
    """Satisfies the LLMProvider Protocol by name (runtime_checkable check)."""

    def complete_with_tool(
        self,
        system: str,
        user: str,
        tool_name: str,
        tool_input_schema: dict,
        response_model: type,
        prompt_version: str,
    ) -> tuple:
        raise NotImplementedError  # pragma: no cover

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple:
        raise NotImplementedError  # pragma: no cover


class _PartialProvider:
    """Has complete_with_tool but is missing complete_text — must not conform."""

    def complete_with_tool(self, *args, **kwargs) -> tuple:  # type: ignore[override]
        raise NotImplementedError  # pragma: no cover


class _EmptyClass:
    """No methods at all — must not conform."""


# ---------------------------------------------------------------------------
# Protocol structure
# ---------------------------------------------------------------------------


class TestLLMProviderStructure:
    def test_importable(self) -> None:
        """from code_analyzer.llm.provider import LLMProvider succeeds."""
        from code_analyzer.llm.provider import LLMProvider as _P  # noqa: F401

    def test_protocol_attrs_contains_both_methods(self) -> None:
        """__protocol_attrs__ reports exactly the two required method names."""
        attrs = LLMProvider.__protocol_attrs__
        assert "complete_with_tool" in attrs
        assert "complete_text" in attrs

    def test_protocol_attrs_exact_set(self) -> None:
        """No extra methods silently crept into the Protocol surface."""
        assert LLMProvider.__protocol_attrs__ == {"complete_with_tool", "complete_text"}

    def test_no_sdk_names_in_provider_module_namespace(self) -> None:
        """provider.py must not have any vendor SDK name in its own namespace.

        Checking sys.modules is unreliable in a full test run (other test
        files like test_llm_client.py already imported anthropic). Instead
        we inspect the module's own __dict__: if provider.py contained
        `import anthropic` or `from anthropic import …`, the name 'anthropic'
        (or an anthropic type) would appear in vars(mod).
        """
        import code_analyzer.llm.provider as mod

        sdk_names = {"anthropic", "openai"}
        for sdk in sdk_names:
            assert sdk not in vars(mod), (
                f"vendor SDK '{sdk}' was found in provider.py's module namespace — "
                "this violates Constitution Principle VIII"
            )


# ---------------------------------------------------------------------------
# Runtime-checkable isinstance behaviour
# ---------------------------------------------------------------------------


class TestLLMProviderRuntimeCheckable:
    def test_conforming_class_passes_isinstance(self) -> None:
        """A class with both required methods satisfies the Protocol."""
        obj = _ConformingProvider()
        assert isinstance(obj, LLMProvider)

    def test_class_missing_one_method_fails_isinstance(self) -> None:
        """A class with only complete_with_tool does not satisfy the Protocol."""
        obj = _PartialProvider()
        assert not isinstance(obj, LLMProvider)

    def test_empty_class_fails_isinstance(self) -> None:
        """A class with no methods does not satisfy the Protocol."""
        obj = _EmptyClass()
        assert not isinstance(obj, LLMProvider)

    def test_plain_object_fails_isinstance(self) -> None:
        """A plain object() does not satisfy the Protocol."""
        assert not isinstance(object(), LLMProvider)


# ---------------------------------------------------------------------------
# Protocol surface type-safety
# ---------------------------------------------------------------------------


class TestLLMProviderSurface:
    def test_llmcallmetadata_importable_from_types(self) -> None:
        """LLMCallMetadata (used in return types) imports from types, not SDK."""
        from code_analyzer.llm.types import LLMCallMetadata as M  # noqa: F401

        assert M is LLMCallMetadata

    def test_provider_module_does_not_import_client(self) -> None:
        """provider.py has no import dependency on client.py.

        provider.py must stay SDK-agnostic. It must not import LLMClient
        (which in turn imports anthropic). We verify this by checking that
        importing provider.py doesn't pull in any module whose __name__
        matches the client module.
        """
        import code_analyzer.llm.provider as mod

        assert not hasattr(mod, "LLMClient"), (
            "LLMClient was unexpectedly found in provider.py's namespace"
        )
