"""Shared fixtures and auto-skip logic for integration tests.

Tests marked with ``@pytest.mark.requires_jqassistant`` are automatically
skipped when the jQAssistant binary is absent from PATH OR the binary does
not support the embedded-server-mode options used by the code-analyzer
(jQAssistant 2.x with ``-Djqassistant.store.embedded.connector-enabled``).

Tests marked with ``@pytest.mark.requires_maven`` are automatically skipped
when the ``mvn`` binary is absent from PATH.

Tests marked with ``@pytest.mark.requires_neo4j`` are automatically skipped
when ``NEO4J_PASSWORD`` is not set or the Neo4j instance is not reachable at
``bolt://localhost:7687``.
"""

from __future__ import annotations

import datetime as _dt
import os
import shutil
import subprocess
from unittest.mock import MagicMock

import pytest


def _check_jqassistant() -> str | None:
    """Return None if jQAssistant is usable, or a skip reason string if not."""
    binary = shutil.which("jqassistant.sh") or shutil.which("jqassistant")
    if binary is None:
        return (
            "jQAssistant binary not found on PATH. "
            "Install jQAssistant (e.g. at ~/tools/jqassistant/bin) and "
            "re-run with the binary on PATH to enable these tests."
        )
    # Quick smoke-test: run `jqassistant available-scopes` (exits 0 on success).
    try:
        result = subprocess.run(  # noqa: S603
            ["jqassistant.sh", "available-scopes"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0:
            return (
                f"jQAssistant binary found but 'available-scopes' exited "
                f"{result.returncode}. stderr: {result.stderr[:300]}"
            )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return f"jQAssistant binary not usable: {exc}"
    return None


def _check_maven() -> str | None:
    """Return None if the ``mvn`` binary is available, or a skip reason if not."""
    if shutil.which("mvn") is None:
        return (
            "Maven binary (mvn) not found on PATH. "
            "Install Maven and re-run to enable these tests."
        )
    return None


def _check_neo4j() -> str | None:
    """Return None if a Neo4j instance is reachable, or a skip reason."""
    password = os.environ.get("NEO4J_PASSWORD")
    if not password:
        return (
            "NEO4J_PASSWORD environment variable is not set. "
            "Set it (with a running Neo4j at bolt://localhost:7687) "
            "to enable Neo4j integration tests."
        )
    try:
        import neo4j  # type: ignore[import-untyped]

        driver = neo4j.GraphDatabase.driver(
            "bolt://localhost:7687", auth=("neo4j", password)
        )
        driver.verify_connectivity()
        driver.close()
    except Exception as exc:  # noqa: BLE001
        return f"Neo4j not reachable at bolt://localhost:7687: {exc!r}"
    return None


_JQA_SKIP_REASON: str | None = _check_jqassistant()
_MAVEN_SKIP_REASON: str | None = _check_maven()
_NEO4J_SKIP_REASON: str | None = _check_neo4j()


def pytest_collection_modifyitems(
    config: pytest.Config,
    items: list[pytest.Item],
) -> None:
    """Skip tests that require jQAssistant, Maven, or Neo4j when unavailable."""
    for item in items:
        if _JQA_SKIP_REASON is not None and item.get_closest_marker("requires_jqassistant"):
            item.add_marker(pytest.mark.skip(reason=_JQA_SKIP_REASON))
        if _MAVEN_SKIP_REASON is not None and item.get_closest_marker("requires_maven"):
            item.add_marker(pytest.mark.skip(reason=_MAVEN_SKIP_REASON))
        if _NEO4J_SKIP_REASON is not None and item.get_closest_marker("requires_neo4j"):
            item.add_marker(pytest.mark.skip(reason=_NEO4J_SKIP_REASON))


# ---------------------------------------------------------------------------
# Enrichment LLM mock fixture (T073 and subsequent US2 integration tests)
# ---------------------------------------------------------------------------


@pytest.fixture
def mocked_llm_enrichment() -> MagicMock:
    """Pytest fixture: a MagicMock LLM client for enrichment integration tests.

    ``complete_with_tool`` returns a minimal valid ``MethodSpec`` plus
    ``LLMCallMetadata`` without ever calling the Anthropic API.  The
    Enricher will override ``spec_hash``, ``model``, ``prompt_version``, and
    ``generated_at`` with authoritative values before writing to the store.

    The fixture exposes ``mock._call_log`` — a plain list of method FQNs
    that were passed to each ``complete_with_tool`` call, ordered by
    invocation.  Tests may inspect this list to verify call counts and
    which methods triggered FRESH LLM calls.
    """
    from code_analyzer.enrichment.prompt_builder import PROMPT_VERSION_ENRICHMENT_V1
    from code_analyzer.graph.models import (
        FieldConfidence,
        GradedField,
        MethodSpec,
        OutputDescription,
    )
    from code_analyzer.llm.client import LLMCallMetadata

    call_log: list[str] = []

    def _side_effect(*args: object, **kwargs: object) -> tuple[MethodSpec, LLMCallMetadata]:
        user: str = str(kwargs.get("user", ""))
        prompt_version: str = str(kwargs.get("prompt_version", PROMPT_VERSION_ENRICHMENT_V1))

        # Extract method FQN from the prompt header line "## Method: `<fqn>`"
        method_fqn = "unknown"
        for line in user.splitlines():
            if line.startswith("## Method: `"):
                # line format: "## Method: `com.example.Foo.bar`"
                parts = line.split("`")
                if len(parts) >= 2:
                    method_fqn = parts[1]
                break
        call_log.append(method_fqn)

        spec = MethodSpec(
            method_fqn=method_fqn,
            purpose=GradedField(value="Mock purpose.", confidence=FieldConfidence.HIGH),
            outputs=GradedField(
                value=OutputDescription(type="void", role="returns result"),
                confidence=FieldConfidence.HIGH,
            ),
            business_logic_summary=GradedField(
                value="Mock business logic summary.",
                confidence=FieldConfidence.HIGH,
            ),
            # spec_hash will be overridden by the Enricher with the real SHA-256
            spec_hash="a" * 64,
            model="claude-sonnet-4-5",
            prompt_version=prompt_version,
            generated_at=_dt.datetime(2026, 1, 1, tzinfo=_dt.UTC),
        )
        metadata = LLMCallMetadata(
            model="claude-sonnet-4-5",
            tokens_prompt=100,
            tokens_response=50,
            latency_ms=10,
            cost_usd=0.001,
            request_id="mock-request-id",
            prompt_version=prompt_version,
        )
        return spec, metadata

    mock: MagicMock = MagicMock()
    mock.complete_with_tool.side_effect = _side_effect
    mock._call_log = call_log  # type: ignore[attr-defined]
    return mock


# ---------------------------------------------------------------------------
# Audit LLM mock factory fixture (T080 and subsequent US2 audit tests)
# ---------------------------------------------------------------------------


@pytest.fixture
def mocked_llm_audit_factory():
    """Fixture that returns a factory for mock LLM audit clients.

    Usage::

        def test_something(mocked_llm_audit_factory):
            # total_to_audit is the number of methods that will be audited
            mock = mocked_llm_audit_factory(failure_rate=0.15, total_to_audit=10)

    The factory produces a ``MagicMock`` whose ``complete_with_tool``
    side-effect returns ``(AuditResult, LLMCallMetadata)`` pairs.  The first
    ``ceil(failure_rate * total_to_audit)`` calls return ``accurate=False``
    (simulating inaccurate specs), the remaining calls return ``accurate=True``.

    This deterministic failure ordering ensures that threshold assertions are
    exact regardless of the random sample order chosen by the Auditor.
    """
    import math

    from code_analyzer.enrichment.auditor import AuditResult
    from code_analyzer.llm.client import LLMCallMetadata

    def _make_mock(failure_rate: float, total_to_audit: int) -> MagicMock:
        fail_count = math.ceil(failure_rate * total_to_audit)
        counter: list[int] = [0]

        def _side_effect(*args: object, **kwargs: object) -> tuple[AuditResult, LLMCallMetadata]:
            call_index = counter[0]
            counter[0] += 1
            accurate = call_index >= fail_count
            result = AuditResult(
                accurate=accurate,
                field_findings=[],
                overall_rationale=(
                    "Mock: all fields verified as accurate."
                    if accurate
                    else "Mock: simulated inaccuracy for threshold test."
                ),
            )
            metadata = LLMCallMetadata(
                model="claude-sonnet-4-5",
                tokens_prompt=80,
                tokens_response=40,
                latency_ms=5,
                cost_usd=0.0005,
                request_id="mock-audit-request-id",
                prompt_version="audit-v1.0",
            )
            return result, metadata

        mock: MagicMock = MagicMock()
        mock.complete_with_tool.side_effect = _side_effect
        return mock

    return _make_mock


# ---------------------------------------------------------------------------
# Synthesis LLM mock fixture (T095 and subsequent US3 integration tests)
# ---------------------------------------------------------------------------

# FQN references that are known-good (they exist in the fixture graph).
# Included in every mock synthesis response so the reference-lint pass
# always resolves them against the graph, keeping reference_lint_count == 0.
_SYNTHESIS_MOCK_FQNS = (
    "com.example.domain.Greeting",
    "com.example.domain.GreetingRepository",
    "com.example.web.GreetingController",
    "com.example.web.GreetingService",
)

_SYNTHESIS_MOCK_MARKDOWN = f"""\
## Overview

This module provides core domain functionality for the multimodule fixture.

Key classes: `{_SYNTHESIS_MOCK_FQNS[0]}` (entity), `{_SYNTHESIS_MOCK_FQNS[1]}` (repository).

## Architecture

The `{_SYNTHESIS_MOCK_FQNS[2]}` exposes a REST API that delegates to `{_SYNTHESIS_MOCK_FQNS[3]}`,
which in turn persists data via `{_SYNTHESIS_MOCK_FQNS[1]}`.

## Key Components

- `{_SYNTHESIS_MOCK_FQNS[0]}`: JPA entity representing a greeting message.
- `{_SYNTHESIS_MOCK_FQNS[1]}`: Spring Data JPA repository for `{_SYNTHESIS_MOCK_FQNS[0]}`.
- `{_SYNTHESIS_MOCK_FQNS[2]}`: Spring MVC REST controller.
- `{_SYNTHESIS_MOCK_FQNS[3]}`: Spring service layer.

## Dependencies

No external module dependencies beyond Spring Boot.
"""


@pytest.fixture
def mocked_llm_synthesis() -> MagicMock:
    """Pytest fixture: a MagicMock LLM client for synthesis integration tests.

    ``complete_text`` returns a minimal valid Markdown document that:

    - Contains expected section headings (``## Overview``, ``## Architecture``,
      ``## Key Components``, ``## Dependencies``).
    - Includes FQN-shaped strings that resolve to real graph nodes in the
      multimodule-fixture, so the FR-016 reference-lint pass records
      ``reference_lint_count == 0``.
    - Contains no Mermaid code blocks, so the Mermaid validator passes
      immediately without triggering a retry call.
    """
    from code_analyzer.llm.client import LLMCallMetadata

    def _side_effect(
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, LLMCallMetadata]:
        metadata = LLMCallMetadata(
            model="claude-sonnet-4-5",
            tokens_prompt=500,
            tokens_response=200,
            latency_ms=50,
            cost_usd=0.002,
            request_id="mock-synthesis-request-id",
            prompt_version=prompt_version,
        )
        return _SYNTHESIS_MOCK_MARKDOWN, metadata

    mock: MagicMock = MagicMock()
    mock.complete_text.side_effect = _side_effect
    return mock
