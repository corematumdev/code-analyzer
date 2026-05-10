"""Unit tests for llm/factory.py — T017, T018, T019.

Covers:
  T017 — unknown provider name → ValueError with actionable message.
  T018 — vendor SDK not installed → RuntimeError with install command.
  T019 — import factory.py does NOT eagerly load the anthropic SDK.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from code_analyzer.llm.factory import _VALID_PROVIDERS, build_llm_provider


# ---------------------------------------------------------------------------
# Helper: minimal mock config objects
# ---------------------------------------------------------------------------

def _config(provider: str) -> object:
    """Smallest mock AppConfig that satisfies build_llm_provider dispatch."""
    return SimpleNamespace(
        llm=SimpleNamespace(provider=provider),
        cost=None,
    )


# ---------------------------------------------------------------------------
# T017 — unknown provider → ValueError
# ---------------------------------------------------------------------------


class TestUnknownProvider:
    def test_unknown_provider_raises_valueerror(self) -> None:
        """ValueError is raised when the provider name is not in _VALID_PROVIDERS."""
        cfg = _config("nonsense")
        with pytest.raises(ValueError) as exc_info:
            build_llm_provider(cfg)  # type: ignore[arg-type]

        msg = str(exc_info.value)
        assert "nonsense" in msg, f"Error message must name the unknown provider: {msg!r}"
        assert "anthropic" in msg, f"Error message must list valid providers: {msg!r}"

    def test_error_message_lists_sorted_valid_providers(self) -> None:
        """The ValueError message enumerates _VALID_PROVIDERS alphabetically."""
        cfg = _config("xyz-unknown")
        with pytest.raises(ValueError) as exc_info:
            build_llm_provider(cfg)  # type: ignore[arg-type]

        msg = str(exc_info.value)
        # Every known provider must appear in the error.
        for valid in sorted(_VALID_PROVIDERS):
            assert valid in msg, (
                f"Valid provider {valid!r} missing from error message: {msg!r}"
            )

    def test_empty_string_provider_raises_valueerror(self) -> None:
        """Empty string is not a valid provider name."""
        cfg = _config("")
        with pytest.raises(ValueError):
            build_llm_provider(cfg)  # type: ignore[arg-type]

    def test_wrong_case_raises_valueerror(self) -> None:
        """Provider names are case-sensitive; 'Anthropic' is not 'anthropic'."""
        cfg = _config("Anthropic")
        with pytest.raises(ValueError):
            build_llm_provider(cfg)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# T018 — vendor SDK not installed → RuntimeError
# ---------------------------------------------------------------------------


class TestMissingSDKExtra:
    def test_missing_extra_raises_runtimeerror(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """RuntimeError is raised when the anthropic SDK cannot be imported.

        The monkeypatch sets sys.modules["code_analyzer.llm.providers.anthropic"]
        = None, which causes Python to raise ImportError on the next
        `from code_analyzer.llm.providers.anthropic import ...` attempt inside
        the factory's lazy-import branch.
        """
        monkeypatch.setitem(
            sys.modules,
            "code_analyzer.llm.providers.anthropic",
            None,  # sentinel — Python raises ImportError on import
        )

        cfg = _config("anthropic")
        with pytest.raises(RuntimeError) as exc_info:
            build_llm_provider(cfg)  # type: ignore[arg-type]

        msg = str(exc_info.value)
        assert "anthropic" in msg, f"RuntimeError must mention provider name: {msg!r}"
        assert "[anthropic]" in msg, f"RuntimeError must name the extras key: {msg!r}"
        assert "pip install" in msg, f"RuntimeError must include pip install command: {msg!r}"
        assert "uv add" in msg, f"RuntimeError must include uv add command: {msg!r}"

    def test_runtimeerror_is_chained_from_importerror(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The RuntimeError is chained from the underlying ImportError (FR-010)."""
        monkeypatch.setitem(
            sys.modules,
            "code_analyzer.llm.providers.anthropic",
            None,
        )

        cfg = _config("anthropic")
        with pytest.raises(RuntimeError) as exc_info:
            build_llm_provider(cfg)  # type: ignore[arg-type]

        assert exc_info.value.__cause__ is not None, (
            "RuntimeError must be chained from an ImportError via 'raise ... from exc'"
        )
        assert isinstance(exc_info.value.__cause__, ImportError), (
            f"__cause__ should be ImportError, got {type(exc_info.value.__cause__)}"
        )


# ---------------------------------------------------------------------------
# T019 — importing factory.py does NOT eagerly load the anthropic SDK
# ---------------------------------------------------------------------------


class TestLazyImport:
    def test_factory_module_does_not_import_anthropic_at_top(self) -> None:
        """Importing factory.py in a fresh interpreter must NOT load the anthropic SDK.

        This test uses subprocess isolation because in the main test session
        code_analyzer.llm.client (and therefore anthropic) has already been
        imported.  A fresh subprocess gives us a clean sys.modules snapshot.

        The subprocess loads ONLY factory.py via importlib.util.spec_from_file_location
        so that code_analyzer.llm.__init__ (which imports client.py → anthropic)
        is not triggered.  This verifies that factory.py's own module-level code
        carries no SDK import (FR-009, R0.3).
        """
        src_dir = Path(__file__).parent.parent.parent / "src"
        factory_path = src_dir / "code_analyzer" / "llm" / "factory.py"

        # Build the isolation script
        isolation_code = textwrap.dedent(f"""\
            import importlib.util, sys

            # Load factory.py directly — bypasses code_analyzer.llm.__init__
            spec = importlib.util.spec_from_file_location(
                "factory_isolated",
                {str(factory_path)!r},
                submodule_search_locations=[],
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            # Verify the anthropic SDK did NOT appear in sys.modules
            sdk_keys = [k for k in sys.modules if k == "anthropic" or k.startswith("anthropic.")]
            if sdk_keys:
                print("FAIL: SDK modules loaded:", sdk_keys[:5], file=__import__("sys").stderr)
                raise SystemExit(1)

            print("OK: anthropic not in sys.modules after loading factory.py")
        """)

        result = subprocess.run(
            [sys.executable, "-c", isolation_code],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"Lazy-import check failed.\n"
            f"stdout: {result.stdout}\n"
            f"stderr: {result.stderr}"
        )
        assert "OK:" in result.stdout, (
            f"Subprocess did not print the expected confirmation.\n"
            f"stdout: {result.stdout}\n"
            f"stderr: {result.stderr}"
        )

    def test_valid_providers_is_frozenset(self) -> None:
        """_VALID_PROVIDERS must be a frozenset so it cannot be mutated in production."""
        assert isinstance(_VALID_PROVIDERS, frozenset), (
            f"_VALID_PROVIDERS must be frozenset, got {type(_VALID_PROVIDERS)}"
        )

    def test_valid_providers_contains_anthropic(self) -> None:
        """'anthropic' is in the initial closed set."""
        assert "anthropic" in _VALID_PROVIDERS
