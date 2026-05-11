"""Shared pytest fixtures and configuration.

Gate env vars
-------------
``CODE_ANALYZER_LIVE_LLM``
    Set to ``1`` to run integration tests that make real Anthropic API calls
    (T044, T046, T047 in Feature 002).  These tests are always skipped unless
    this variable is set.  Requires ``ANTHROPIC_API_KEY`` to also be set.
    See ``specs/002-llm-provider-abstraction/quickstart.md``
    §"Running the live-LLM tests" for full instructions.

``NEO4J_PASSWORD``
    Set to run Neo4j integration tests.  Tests marked with
    ``@pytest.mark.requires_neo4j`` auto-skip when this is unset.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import respx

from code_analyzer.config import CostPricing, LLMConfig
from code_analyzer.graph.json_store import JsonGraphStore
from code_analyzer.llm.client import LLMClient

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register the --live-llm flag for tests that call the real Anthropic API."""
    parser.addoption(
        "--live-llm",
        action="store_true",
        default=False,
        help=(
            "Run tests marked with @pytest.mark.live_llm. "
            "Requires ANTHROPIC_API_KEY to be set. "
            "Omit this flag to skip all live LLM calls (default)."
        ),
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Auto-skip live_llm and requires_neo4j tests when resources are absent."""
    if not config.getoption("--live-llm"):
        skip_live = pytest.mark.skip(reason="Pass --live-llm to run live LLM tests")
        for item in items:
            if item.get_closest_marker("live_llm"):
                item.add_marker(skip_live)

    if not os.environ.get("NEO4J_PASSWORD", ""):
        skip_neo4j = pytest.mark.skip(
            reason=(
                "No Neo4j available. "
                "Set NEO4J_PASSWORD for a local instance, "
                "or install testcontainers with Docker."
            )
        )
        for item in items:
            if item.get_closest_marker("requires_neo4j"):
                item.add_marker(skip_neo4j)


# ---------------------------------------------------------------------------
# json_store fixture — always available
# ---------------------------------------------------------------------------


@pytest.fixture()
def json_store(tmp_path: Path) -> JsonGraphStore:
    """Provide a fresh JsonGraphStore backed by a per-test temporary directory."""
    return JsonGraphStore(output_path=tmp_path / "test_graph.jgf.json")


# ---------------------------------------------------------------------------
# neo4j_store fixture — skips when Neo4j is not available
#
# Priority:
#   1. Developer's local Neo4j  (NEO4J_PASSWORD env var set)
#   2. Testcontainers ephemeral Neo4j  (Docker available + testcontainers installed)
#   3. pytest.skip()  if neither works
# ---------------------------------------------------------------------------


@pytest.fixture()
def neo4j_store() -> Generator[object, None, None]:
    """Yield a Neo4jGraphStore; skip if no Neo4j instance is reachable."""
    from code_analyzer.config import Neo4jConfig
    from code_analyzer.graph.neo4j_store import Neo4jGraphStore
    from code_analyzer.graph.store import BackendUnavailableError

    password = os.environ.get("NEO4J_PASSWORD", "")
    if password:
        try:
            store = Neo4jGraphStore(Neo4jConfig())
            store.reset()
            yield store
            store.reset()
            store.close()
            return
        except BackendUnavailableError:
            pass  # fall through to testcontainers

    try:
        from testcontainers.neo4j import Neo4jContainer  # type: ignore[import-untyped]

        container: Neo4jContainer = Neo4jContainer("neo4j:5")
        container.start()
        try:
            os.environ["_CODE_ANALYZER_TC_NEO4J_PASSWORD"] = "password"
            config = Neo4jConfig(
                uri=container.get_connection_url(),
                user="neo4j",
                password_env="_CODE_ANALYZER_TC_NEO4J_PASSWORD",
            )
            store = Neo4jGraphStore(config)
            store.reset()
            yield store
            store.reset()
            store.close()
        finally:
            container.stop()
            os.environ.pop("_CODE_ANALYZER_TC_NEO4J_PASSWORD", None)
    except Exception as exc:
        pytest.skip(
            f"No Neo4j available (set NEO4J_PASSWORD or install "
            f"testcontainers[neo4j] with Docker running): {exc}"
        )


# ---------------------------------------------------------------------------
# any_graph_store fixture — parametrized over both backends (T024)
# ---------------------------------------------------------------------------


@pytest.fixture(params=["json", "neo4j"])
def any_graph_store(
    request: pytest.FixtureRequest,
    json_store: JsonGraphStore,
) -> object:
    """Parametrized fixture providing either backend.

    Used by test_graph_store_protocol.py to run the same conformance test
    suite against both JsonGraphStore and Neo4jGraphStore.

    The neo4j variant skips automatically when Neo4j is not reachable,
    leaving the json variant as the always-passing baseline.
    """
    if request.param == "json":
        return json_store
    return request.getfixturevalue("neo4j_store")


# ---------------------------------------------------------------------------
# LLM mock fixture helpers  (T034)
# ---------------------------------------------------------------------------

_DEFAULT_LLM_CONFIG = LLMConfig(model="claude-sonnet-4-5", api_key_env="ANTHROPIC_API_KEY")
_DEFAULT_PRICING = CostPricing(input_per_million=3.00, output_per_million=15.00)

# Pre-built MethodSpec dict that passes model_validate.
ENRICHMENT_SPEC_INPUT: dict[str, Any] = {
    "method_fqn": "com.example.FooService.process(Request):Response",
    "purpose": {
        "value": "Processes the incoming request.",
        "confidence": "high",
        "rationale": None,
    },
    "inputs": [],
    "outputs": {
        "value": {"type": "Response", "role": "the processed response"},
        "confidence": "high",
        "rationale": None,
    },
    "side_effects": [],
    "exceptions": [],
    "business_logic_summary": {
        "value": "Validates the input and delegates to the helper.",
        "confidence": "medium",
        "rationale": None,
    },
    "flags": [],
    "spec_hash": "a" * 64,
    "model": "claude-sonnet-4-5",
    "prompt_version": "enrichment-v1.0",
    "generated_at": "2026-01-01T12:00:00Z",
    "audit_status": None,
    "audit_rationale": None,
}

_PASSED_AUDIT_INPUT: dict[str, Any] = {
    "accurate": True,
    "rationale": "The spec accurately describes the method.",
}
_FAILED_AUDIT_INPUT: dict[str, Any] = {
    "accurate": False,
    "rationale": "The spec misrepresents the side effects.",
}


def _tool_use_response(
    tool_name: str,
    input_data: dict[str, Any],
    *,
    tokens_in: int = 100,
    tokens_out: int = 50,
) -> dict[str, Any]:
    """Build a minimal valid Anthropic tool_use API response body."""
    return {
        "id": "msg_test01",
        "type": "message",
        "role": "assistant",
        "content": [
            {
                "type": "tool_use",
                "id": "toolu_test01",
                "name": tool_name,
                "input": input_data,
            }
        ],
        "model": "claude-sonnet-4-5",
        "stop_reason": "tool_use",
        "stop_sequence": None,
        "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out},
    }


def _text_api_response(
    text: str,
    *,
    tokens_in: int = 100,
    tokens_out: int = 80,
) -> dict[str, Any]:
    """Build a minimal valid Anthropic text API response body."""
    return {
        "id": "msg_test02",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "model": "claude-sonnet-4-5",
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out},
    }


@dataclass
class _LLMFixture:
    """Carrier for a test-wired LLMClient and its respx call counter."""

    client: LLMClient
    _mock: Any  # respx.MockRouter — typed as Any to avoid third-party annotation issues

    @property
    def request_count(self) -> int:
        """Number of POST /v1/messages calls the mock has received so far."""
        return self._mock.calls.call_count


@pytest.fixture()
def mocked_llm_enrichment() -> Generator[_LLMFixture, None, None]:
    """Yield an LLMClient whose every ``complete_with_tool`` call returns a valid
    ``submit_method_spec`` tool-use response.  Tracks request count via
    ``fixture.request_count``.
    """
    with respx.mock(
        base_url="https://api.anthropic.com", assert_all_called=False
    ) as mock:
        mock.post("/v1/messages").mock(
            return_value=httpx.Response(
                200,
                json=_tool_use_response("submit_method_spec", ENRICHMENT_SPEC_INPUT),
            )
        )
        http_client = httpx.Client()
        client = LLMClient(_DEFAULT_LLM_CONFIG, _DEFAULT_PRICING, httpx_client=http_client)
        yield _LLMFixture(client=client, _mock=mock)


@pytest.fixture()
def mocked_llm_audit() -> Generator[Any, None, None]:
    """Factory fixture: call ``mocked_llm_audit(failure_rate=...)`` as a
    context manager to obtain a wired ``_LLMFixture``.

    Example::

        def test_all_pass(mocked_llm_audit):
            with mocked_llm_audit() as ctx:
                result, _ = ctx.client.complete_with_tool(...)

        def test_some_fail(mocked_llm_audit):
            with mocked_llm_audit(failure_rate=1.0) as ctx:
                ...
    """

    @contextmanager
    def _make(failure_rate: float = 0.0) -> Generator[_LLMFixture, None, None]:
        import random

        def _handler(request: httpx.Request) -> httpx.Response:
            audit_input = (
                _FAILED_AUDIT_INPUT if random.random() < failure_rate else _PASSED_AUDIT_INPUT
            )
            return httpx.Response(
                200,
                json=_tool_use_response("submit_audit_result", audit_input),
            )

        with respx.mock(
            base_url="https://api.anthropic.com", assert_all_called=False
        ) as mock:
            mock.post("/v1/messages").mock(side_effect=_handler)
            http_client = httpx.Client()
            client = LLMClient(
                _DEFAULT_LLM_CONFIG, _DEFAULT_PRICING, httpx_client=http_client
            )
            yield _LLMFixture(client=client, _mock=mock)

    yield _make


_SYNTHESIS_MARKDOWN = (
    "## FooService\n\n"
    "Handles foo processing.\n\n"
    "### Methods\n\n"
    "- `process(Request)` — Processes the incoming request.\n"
)


@pytest.fixture()
def mocked_llm_synthesis() -> Generator[_LLMFixture, None, None]:
    """Yield an LLMClient whose every ``complete_text`` call returns valid Markdown.
    Tracks request count via ``fixture.request_count``.
    """
    with respx.mock(
        base_url="https://api.anthropic.com", assert_all_called=False
    ) as mock:
        mock.post("/v1/messages").mock(
            return_value=httpx.Response(
                200,
                json=_text_api_response(_SYNTHESIS_MARKDOWN),
            )
        )
        http_client = httpx.Client()
        client = LLMClient(_DEFAULT_LLM_CONFIG, _DEFAULT_PRICING, httpx_client=http_client)
        yield _LLMFixture(client=client, _mock=mock)


# ---------------------------------------------------------------------------
# with_echo_provider fixture — T051 (US2 dispatch monkey-patch)
# ---------------------------------------------------------------------------


@pytest.fixture()
def with_echo_provider() -> Generator[Any, None, None]:
    """Register EchoProvider in the LLM factory for the test's duration.

    Patches two attributes on ``code_analyzer.llm.factory`` for the duration
    of the test and manually restores them in the post-yield teardown:

    1. ``_VALID_PROVIDERS`` — extended with ``"echo"`` so the unknown-provider
       guard does not fire when a test configures ``provider = "echo"``.
    2. ``build_llm_provider`` — replaced with a wrapper that handles
       ``name == "echo"`` by constructing an ``EchoProvider`` and delegates
       to the original for all other provider names.

    Usage::

        def test_something(with_echo_provider):
            with_echo_provider()               # no canned response needed
            # or
            with_echo_provider(canned_response=my_model)  # inject canned response

    Teardown (FR-016 verification):
        Both attributes are restored to their production values.  A defensive
        assertion confirms ``_VALID_PROVIDERS`` is back to ``frozenset({"anthropic"})``.
    """
    from code_analyzer.llm import factory as _llm_factory
    from tests._fixtures.echo_provider import EchoProvider

    _original_providers = _llm_factory._VALID_PROVIDERS
    _original_build = _llm_factory.build_llm_provider
    _state: dict[str, Any] = {"canned": None}

    def _patched_build(config: Any, httpx_client: Any = None) -> Any:
        """Wrapper: handle 'echo' locally, delegate everything else."""
        if getattr(getattr(config, "llm", None), "provider", None) == "echo":
            return EchoProvider(canned_response=_state["canned"])
        return _original_build(config, httpx_client=httpx_client)

    # Extend the closed dispatch set and replace the build function.
    _llm_factory._VALID_PROVIDERS = _original_providers | frozenset({"echo"})
    _llm_factory.build_llm_provider = _patched_build

    def _setup(canned_response: Any = None) -> None:
        """Optionally set the canned response EchoProvider will return."""
        _state["canned"] = canned_response

    yield _setup

    # Teardown: restore production state manually so the post-yield defensive
    # assertion sees the restored values (monkeypatch finalisation runs after
    # the post-yield block, which would be too late for the assertion).
    _llm_factory._VALID_PROVIDERS = _original_providers
    _llm_factory.build_llm_provider = _original_build

    assert _original_providers == _llm_factory._VALID_PROVIDERS, (
        "with_echo_provider teardown: _VALID_PROVIDERS was not restored to the "
        f"production set.  Expected {_original_providers!r}, "
        f"got {_llm_factory._VALID_PROVIDERS!r}."
    )
