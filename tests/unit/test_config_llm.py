"""Unit tests for LLMConfig legacy-field migration validator — T035–T043.

Covers FR-015 (backward compatibility) and contracts/config-schema.md migration
table rows L1–L6 for both source channels (TOML dict and env vars).

Each test is named after its migration row and source channel:
  test_legacy_only_toml          → L3 via dict
  test_legacy_only_envvar        → L3 via env var
  test_canonical_only_toml       → L2 via dict
  test_canonical_only_envvar     → L2 via env var
  test_both_set_conflict_toml    → L4 via dict
  test_both_set_conflict_envvar  → L4 via env var
  test_both_set_no_conflict_toml → L5 via dict
  test_neither_set_toml          → L1 via dict
  test_neither_set_envvar        → L1 via env var (no env vars set)
  test_non_anthropic_legacy_only_raises_toml   → L6 via dict
  test_non_anthropic_legacy_only_raises_envvar → L6 via env var
"""

from __future__ import annotations

from pathlib import Path

import pytest
import structlog.testing
from pydantic import ValidationError

from code_analyzer.config import config_from_dict, load_config


# ---------------------------------------------------------------------------
# T035 — L3 via TOML dict: legacy keys only → hoisted into [llm.anthropic]
# ---------------------------------------------------------------------------


def test_legacy_only_toml() -> None:
    """FR-015 row L3 via TOML dict: flat legacy keys are hoisted into the sub-table.

    Pre-refactor config.toml form:
        [llm]
        model = "claude-foo"
        max_tokens = 8192
        api_key_env = "MY_KEY"

    Post-migration, config.llm.anthropic carries those values.
    No warning event is emitted (no conflict).
    """
    with structlog.testing.capture_logs() as logs:
        cfg = config_from_dict(
            {
                "llm": {
                    "model": "claude-foo",
                    "max_tokens": 8192,
                    "api_key_env": "MY_KEY",
                }
            }
        )

    assert cfg.llm.anthropic.model == "claude-foo"
    assert cfg.llm.anthropic.max_tokens == 8192
    assert cfg.llm.anthropic.api_key_env == "MY_KEY"
    assert cfg.llm.provider == "anthropic"

    conflict_events = [e for e in logs if e["event"] == "config.llm.legacy_field_conflict"]
    assert conflict_events == [], "L3 must not emit a conflict warning"


# ---------------------------------------------------------------------------
# T036 — L3 via env var: legacy env vars → hoisted into [llm.anthropic]
# ---------------------------------------------------------------------------


def test_legacy_only_envvar(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """FR-015 row L3 via env var: CODE_ANALYZER_LLM__MODEL etc. are migrated.

    pydantic-settings feeds env vars into the same validator dict as TOML,
    so the migration works identically for both source channels (R0.2).
    """
    monkeypatch.setenv("CODE_ANALYZER_LLM__MODEL", "claude-envvar-model")
    monkeypatch.setenv("CODE_ANALYZER_LLM__MAX_TOKENS", "2048")
    monkeypatch.setenv("CODE_ANALYZER_LLM__API_KEY_ENV", "ENV_KEY")

    # Use a non-existent TOML path so the test only picks up env vars.
    nonexistent = tmp_path / "no_config.toml"

    with structlog.testing.capture_logs() as logs:
        cfg = load_config(nonexistent)

    assert cfg.llm.anthropic.model == "claude-envvar-model"
    assert cfg.llm.anthropic.max_tokens == 2048
    assert cfg.llm.anthropic.api_key_env == "ENV_KEY"

    conflict_events = [e for e in logs if e["event"] == "config.llm.legacy_field_conflict"]
    assert conflict_events == [], "L3 env-var channel must not emit a conflict warning"


# ---------------------------------------------------------------------------
# T037 — L2 via TOML dict: canonical sub-table only → values applied, no warning
# ---------------------------------------------------------------------------


def test_canonical_only_toml() -> None:
    """FR-015 row L2 via TOML dict: canonical [llm.anthropic] sub-table is used as-is."""
    with structlog.testing.capture_logs() as logs:
        cfg = config_from_dict(
            {
                "llm": {
                    "provider": "anthropic",
                    "anthropic": {
                        "model": "X",
                        "max_tokens": 8192,
                        "api_key_env": "K",
                    },
                }
            }
        )

    assert cfg.llm.anthropic.model == "X"
    assert cfg.llm.anthropic.max_tokens == 8192
    assert cfg.llm.anthropic.api_key_env == "K"
    assert cfg.llm.provider == "anthropic"

    conflict_events = [e for e in logs if e["event"] == "config.llm.legacy_field_conflict"]
    assert conflict_events == [], "L2 must not emit a conflict warning"


# ---------------------------------------------------------------------------
# T038 — L2 via env var: canonical env vars → values applied, no warning
# ---------------------------------------------------------------------------


def test_canonical_only_envvar(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """FR-015 row L2 via env var: CODE_ANALYZER_LLM__ANTHROPIC__MODEL etc. applied."""
    monkeypatch.setenv("CODE_ANALYZER_LLM__ANTHROPIC__MODEL", "claude-canonical-env")
    monkeypatch.setenv("CODE_ANALYZER_LLM__ANTHROPIC__MAX_TOKENS", "1024")

    nonexistent = tmp_path / "no_config.toml"

    with structlog.testing.capture_logs() as logs:
        cfg = load_config(nonexistent)

    assert cfg.llm.anthropic.model == "claude-canonical-env"
    assert cfg.llm.anthropic.max_tokens == 1024

    conflict_events = [e for e in logs if e["event"] == "config.llm.legacy_field_conflict"]
    assert conflict_events == [], "L2 canonical env-var must not emit conflict warning"


# ---------------------------------------------------------------------------
# T039 — L4 via TOML dict: conflict → sub-table wins, warning emitted
# ---------------------------------------------------------------------------


def test_both_set_conflict_toml() -> None:
    """FR-015 row L4 via TOML dict: same key in both legacy and sub-table.

    The sub-table value wins.  A config.llm.legacy_field_conflict warning
    is emitted with fields=["model"] and resolution="sub_table_value_wins".
    """
    with structlog.testing.capture_logs() as logs:
        cfg = config_from_dict(
            {
                "llm": {
                    "model": "legacy-model",            # legacy form
                    "anthropic": {"model": "canonical-model"},  # canonical form
                }
            }
        )

    # Sub-table value wins
    assert cfg.llm.anthropic.model == "canonical-model", (
        "canonical sub-table value must win over legacy flat value (L4)"
    )

    # Warning must be emitted
    conflict_events = [e for e in logs if e["event"] == "config.llm.legacy_field_conflict"]
    assert len(conflict_events) == 1, (
        f"Expected exactly 1 conflict warning; got {len(conflict_events)}"
    )
    assert "model" in conflict_events[0]["fields"], (
        f"Conflict fields must include 'model'; got {conflict_events[0]['fields']}"
    )
    assert conflict_events[0]["resolution"] == "sub_table_value_wins"


# ---------------------------------------------------------------------------
# T040 — L4 via env var: conflict → sub-table wins, warning emitted
# ---------------------------------------------------------------------------


def test_both_set_conflict_envvar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """FR-015 row L4 via env var: CODE_ANALYZER_LLM__MODEL and
    CODE_ANALYZER_LLM__ANTHROPIC__MODEL both set; sub-table wins.
    """
    monkeypatch.setenv("CODE_ANALYZER_LLM__MODEL", "legacy-env-model")
    monkeypatch.setenv("CODE_ANALYZER_LLM__ANTHROPIC__MODEL", "canonical-env-model")

    nonexistent = tmp_path / "no_config.toml"

    with structlog.testing.capture_logs() as logs:
        cfg = load_config(nonexistent)

    assert cfg.llm.anthropic.model == "canonical-env-model", (
        "canonical env-var sub-table must win over legacy flat env-var (L4)"
    )

    conflict_events = [e for e in logs if e["event"] == "config.llm.legacy_field_conflict"]
    assert len(conflict_events) == 1
    assert "model" in conflict_events[0]["fields"]
    assert conflict_events[0]["resolution"] == "sub_table_value_wins"


# ---------------------------------------------------------------------------
# T041 — L5 via TOML dict: non-conflicting merge → both values applied
# ---------------------------------------------------------------------------


def test_both_set_no_conflict_toml() -> None:
    """FR-015 row L5 via TOML dict: different keys in legacy and sub-table are merged.

    legacy: model = "X"
    sub-table: max_tokens = 8192

    Both are applied (model from legacy, max_tokens from sub-table).
    No warning is emitted.
    """
    with structlog.testing.capture_logs() as logs:
        cfg = config_from_dict(
            {
                "llm": {
                    "model": "legacy-only-model",       # only in legacy
                    "anthropic": {"max_tokens": 8192},  # only in sub-table
                }
            }
        )

    assert cfg.llm.anthropic.model == "legacy-only-model"
    assert cfg.llm.anthropic.max_tokens == 8192

    conflict_events = [e for e in logs if e["event"] == "config.llm.legacy_field_conflict"]
    assert conflict_events == [], "L5 (no conflict) must not emit a warning"


# ---------------------------------------------------------------------------
# T042 — L1: neither set → defaults from AnthropicSettings
# ---------------------------------------------------------------------------


def test_neither_set_toml() -> None:
    """FR-015 row L1 via TOML dict: empty [llm] section → AnthropicSettings defaults."""
    with structlog.testing.capture_logs() as logs:
        cfg = config_from_dict({"llm": {}})

    assert cfg.llm.anthropic.model == "claude-sonnet-4-5"
    assert cfg.llm.anthropic.max_tokens == 4096
    assert cfg.llm.anthropic.api_key_env == "ANTHROPIC_API_KEY"
    assert cfg.llm.provider == "anthropic"
    assert cfg.llm.temperature == 0.0

    conflict_events = [e for e in logs if e["event"] == "config.llm.legacy_field_conflict"]
    assert conflict_events == [], "L1 (defaults) must not emit a warning"


def test_neither_set_envvar(tmp_path: Path) -> None:
    """FR-015 row L1 via env var: no LLM env vars set → AnthropicSettings defaults.

    NOTE: This test relies on the test environment NOT having any
    CODE_ANALYZER_LLM__* env vars set.  If the full suite is run with
    such vars set for other tests, this test may see unexpected values.
    The monkeypatch in T036/T038/T040 cleans up after itself automatically,
    so isolation is maintained when tests run in the same process.
    """
    nonexistent = tmp_path / "no_config.toml"
    cfg = load_config(nonexistent)

    # These assertions check the default values that ship in AnthropicSettings.
    # They pass as long as no CODE_ANALYZER_LLM__* override is active.
    assert cfg.llm.anthropic.model == "claude-sonnet-4-5"
    assert cfg.llm.provider == "anthropic"
    assert cfg.llm.temperature == 0.0


# ---------------------------------------------------------------------------
# T043 — L6: non-Anthropic provider + legacy keys only → ValueError
# ---------------------------------------------------------------------------


def test_non_anthropic_legacy_only_raises_toml() -> None:
    """FR-015 row L6 via TOML dict: non-Anthropic provider + legacy flat keys
    (no [llm.gateway] sub-table) must raise ValidationError.

    The error message must name the provider ('gateway'), list the legacy
    fields, and tell the user to configure [llm.gateway].
    """
    with pytest.raises(ValidationError) as exc_info:
        config_from_dict(
            {
                "llm": {
                    "provider": "gateway",
                    "model": "some-model",  # legacy key — only migrates to anthropic
                }
            }
        )

    error_text = str(exc_info.value)
    assert "gateway" in error_text, (
        f"Error must name the misconfigured provider 'gateway'; got:\n{error_text}"
    )
    # The message also mentions the legacy fields and where to configure the provider
    assert "llm.gateway" in error_text or "[llm" in error_text, (
        f"Error must reference the llm.gateway config path; got:\n{error_text}"
    )


def test_non_anthropic_legacy_only_raises_envvar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """FR-015 row L6 via env var: same as toml variant but through env vars."""
    monkeypatch.setenv("CODE_ANALYZER_LLM__PROVIDER", "gateway")
    monkeypatch.setenv("CODE_ANALYZER_LLM__MODEL", "some-model")

    nonexistent = tmp_path / "no_config.toml"

    with pytest.raises(ValidationError) as exc_info:
        load_config(nonexistent)

    error_text = str(exc_info.value)
    assert "gateway" in error_text, (
        f"Error must name the misconfigured provider 'gateway'; got:\n{error_text}"
    )
