# Phase 0 Research: LLM Provider Abstraction

**Feature**: 002-llm-provider-abstraction | **Plan**: [plan.md](./plan.md)

This document resolves the six technical questions enumerated in `plan-prompt.md § Required Phase 0 (research.md) topics`. Each entry follows the SKILL-mandated format: **Decision** / **Rationale** / **Alternatives considered**.

There are zero `NEEDS CLARIFICATION` markers in `plan.md`'s Technical Context — all unknowns are resolved below.

---

## R0.1 — Pydantic v2 legacy-field migration pattern (FR-015)

**Decision.** Implement the legacy-field migration via a `@model_validator(mode="before")` on `LLMConfig`. The validator inspects the input dict and, when `[llm.anthropic]` is absent and one or more legacy top-level keys (`model`, `max_tokens`, `api_key_env`) are present, hoists those keys into a synthesized `anthropic` sub-dict before the model finalizes validation. When both forms set the same key, the sub-table value wins and a structured-log warning is emitted. When the configured provider is non-Anthropic and only legacy fields are present (no matching `[llm.<provider>]` sub-table), the validator raises `ValueError` with a clear message identifying the missing sub-table and listing the legacy fields that cannot be migrated.

**Rationale.**
- `mode="before"` runs against the raw input dict before field validation, which is the correct hook point: it can read both the top-level keys and the (optional) sub-table dict and rewrite the input to the canonical post-refactor shape.
- The validator's behavior table (legacy-only / canonical-only / both-set / neither-set) is data-driven and is unit-testable as a pure function of the input dict.
- Hoisting into a synthesized sub-dict (rather than producing two parallel paths through field validation) keeps `AnthropicSettings` itself simple and provider-symmetric: post-validator, every code path reads from `config.llm.anthropic.<field>` regardless of how the input arrived.
- The structured-log warning emitted on conflict satisfies Constitution Principle X (loud, named, actionable). The user sees exactly which top-level field is redundant and can clean up `config.toml`.
- The non-Anthropic-with-legacy-only error case (e.g., `provider = "gateway"` with only top-level `model`) is a configuration mistake — the legacy migration only knows about Anthropic, and any other provider must use its own sub-table. Failing fast is correct per Principle X.

**Validator shape (sketch, finalized in implementation):**

```python
class LLMConfig(BaseModel):
    provider: str = "anthropic"
    temperature: float = 0.0
    anthropic: AnthropicSettings = Field(default_factory=AnthropicSettings)

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        legacy_keys = {"model", "max_tokens", "api_key_env"}
        legacy_present = {k: data[k] for k in legacy_keys if k in data}
        sub = data.get("anthropic")
        provider = data.get("provider", "anthropic")

        if not legacy_present:
            return data  # canonical-only or neither-set; no migration needed.

        if provider != "anthropic":
            raise ValueError(
                f"Provider {provider!r} is configured, but legacy top-level "
                f"fields {sorted(legacy_present)} are present at [llm].* — "
                f"these only migrate to [llm.anthropic]. Configure {provider} "
                f"under [llm.{provider}] instead."
            )

        # provider == "anthropic"; merge legacy into the sub-table.
        merged_sub = dict(sub) if isinstance(sub, dict) else {}
        conflicts: list[str] = []
        for k, v in legacy_present.items():
            if k in merged_sub:
                conflicts.append(k)
            else:
                merged_sub[k] = v

        if conflicts:
            structlog.get_logger(__name__).warning(
                "config.llm.legacy_field_conflict",
                fields=conflicts,
                resolution="sub_table_value_wins",
            )

        out = dict(data)
        out["anthropic"] = merged_sub
        for k in legacy_present:
            out.pop(k, None)
        return out
```

The `AnthropicSettings` model itself is a plain `BaseModel` with `model: str = "claude-sonnet-4-5"`, `max_tokens: int = 4096`, `api_key_env: str = "ANTHROPIC_API_KEY"` — i.e., the same defaults today's `LLMConfig` carries.

**Alternatives considered.**
- **`mode="after"` validator that mutates the validated model.** Rejected — by then, `AnthropicSettings` defaults have already been applied, and distinguishing "user wrote nothing" from "user wrote only legacy fields" requires re-reading the input source. The "before" hook is the right phase.
- **Field-level validators on each legacy-name alias** (e.g., `Field(..., alias="model")` on `AnthropicSettings.model` plus matching alias on `LLMConfig.model`). Rejected — cannot encode the cross-field "sub-table absence" precondition cleanly; the conflict-detection branch becomes contorted.
- **Two parallel resolution paths in the consumer** (e.g., `model = config.llm.anthropic.model or config.llm.model`). Rejected explicitly: it pushes the legacy detection to every read site (R3 catalogues 5+ such sites), violates Principle VIII (single integration point), and makes the deprecation path harder. The migration must happen at config-load time so every read site sees a single canonical path.
- **Refuse legacy form and require manual config edits.** Rejected because Spec FR-015 explicitly mandates that "pre-refactor `config.toml` files in active use MUST continue to work without manual edits."

---

## R0.2 — Env-var legacy migration

**Decision.** The `model_validator(mode="before")` from R0.1 also covers env-var-sourced values. No parallel mechanism is required.

**Rationale.** `pydantic-settings` 2.x merges values from all configured `SettingsSource`s (init args, env vars, dotenv, TOML, secret files) into a single dict that the model receives at validation time. The `mode="before"` validator runs against this merged dict, so an env var like `CODE_ANALYZER_LLM__MODEL=…` lands as `data["model"] = "…"` exactly as it would from a TOML `[llm].model = "…"` line. The migration logic is identical for both channels.

**Verification.** A unit test (under the "Config migration table" category) parameterizes the same five rows × two source channels and asserts identical post-validation `LLMConfig` shape. The test fixture sets env vars via `monkeypatch.setenv(...)` for the env channel and via an in-memory TOML dict for the TOML channel.

**One subtle correctness condition.** The env-var double-underscore nesting (`CODE_ANALYZER_LLM__ANTHROPIC__MODEL`) produces nested dicts (`{"llm": {"anthropic": {"model": "…"}}}`); the legacy form (`CODE_ANALYZER_LLM__MODEL`) produces flat keys (`{"llm": {"model": "…"}}`). Both are valid inputs to the `mode="before"` validator. The validator must handle both shapes, which it does naturally because it reads from `data` as a dict.

**Alternatives considered.**
- **Parallel env-var-only migration in `settings_customise_sources`.** Rejected — it would duplicate the migration logic and introduce a divergence risk (TOML migration says one thing, env-var migration says another). The shared `mode="before"` path is simpler and correct.
- **Document env-var legacy form as deprecated and not migrate it.** Rejected because Spec FR-015 / SC-010 makes no distinction between TOML and env-var sources for the legacy form; a user with `CODE_ANALYZER_LLM__MODEL` set in their CI runner deserves the same backward compatibility as a user with a legacy `config.toml`.

---

## R0.3 — Lazy SDK imports inside the factory

**Decision.** `build_llm_provider(config)` follows the `graph/factory.py` pattern: provider modules are imported **inside** the dispatch function body, not at module top. The dispatch table itself is a small in-function `if`/`elif` chain (mirroring `graph/factory.py` lines 45–63), not a module-level dict mapping names to already-imported classes.

**Rationale.**
- **Correctness.** With `anthropic` moved to optional `[anthropic]` extras (FR-009), `import anthropic` at module top in `factory.py` would fail at module-load time for users who installed without the extra — even if they configured a different provider. Lazy imports localize the failure to the point of provider selection.
- **Symmetry with `graph/factory.py`.** That file has been in production since 001 and demonstrates the pattern works (lines 52–63: `if backend == "jgf": from code_analyzer.graph.json_store import JsonGraphStore; return JsonGraphStore(...)`). Reusing the pattern minimizes design surface and reviewer cognitive load.
- **Compatibility with the `[anthropic]` extras (FR-009).** The acceptance test for selective installation (US3) requires `pip install '.'` to succeed without `anthropic`, and require it only when `provider = "anthropic"` is selected. Lazy imports are the mechanism that makes this work.
- **Testability.** The closed-dispatch verification test (FR-016, SC-005) can introspect the function's source via `inspect.getsource` and assert that no provider module is imported at top of `llm/factory.py` (using AST). Combined with the runtime test that asserts `python -c "from code_analyzer.llm.factory import build_llm_provider"` runs without `anthropic` being importable, this gives both static and dynamic confirmation.

**Concrete sketch:**

```python
# src/code_analyzer/llm/factory.py — top of file: NO `import anthropic`.

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from code_analyzer.config import AppConfig
    from code_analyzer.llm.provider import LLMProvider

_VALID_PROVIDERS = frozenset({"anthropic"})  # closed set; future providers extend this and the dispatch.


def build_llm_provider(config: AppConfig) -> LLMProvider:
    name = config.llm.provider
    if name not in _VALID_PROVIDERS:
        msg = (
            f"Unknown LLM provider {name!r}. "
            f"Valid values are: {', '.join(sorted(_VALID_PROVIDERS))}"
        )
        raise ValueError(msg)

    if name == "anthropic":
        try:
            from code_analyzer.llm.providers.anthropic import AnthropicProvider
        except ImportError as exc:
            raise RuntimeError(
                "Provider 'anthropic' is configured (via [llm].provider) but "
                "the 'anthropic' Python package is not installed. Install it "
                "with: pip install 'code-analyzer[anthropic]' "
                "(or: uv add 'code-analyzer[anthropic]')."
            ) from exc
        return AnthropicProvider(
            settings=config.llm.anthropic,
            cost_pricing=config.cost.pricing_for(config.llm.anthropic.model),
        )

    raise AssertionError(f"unreachable: provider {name!r} passed validation")  # defensive
```

The factory MAY include a one-line comment naming where Feature 003 will plug in (e.g., `# Feature 003 will add: if name == "gateway": ...`) — this is permitted by the plan-prompt's anchoring rules. No gateway code, configuration, or stub is introduced.

**Alternatives considered.**
- **Module-level dispatch dict mapping names to constructor functions.** Tempting because it's slightly more declarative, but it requires the constructor functions to be importable at module load — which means they're closures over a top-level `from code_analyzer.llm.providers.anthropic import AnthropicProvider`, which violates the lazy-import requirement. Rejected.
- **Plugin-discovery via `importlib.metadata` entry points.** Way over-engineered for a closed dispatch set (FR-016). Adds runtime complexity, complicates testing, and obscures the integration boundary (Principle VIII). Rejected explicitly; deferred indefinitely.

---

## R0.4 — `typing.Protocol` vs `abc.ABC` for `LLMProvider`; runtime checkability

**Decision.**
1. Use `typing.Protocol` (PEP 544) with the `@runtime_checkable` decorator.
2. The Protocol declares the two methods `complete_with_tool` and `complete_text` exactly matching today's `LLMClient` signatures (preserving the generic `T = TypeVar("T", bound=BaseModel)` pattern).
3. Document the well-known `@runtime_checkable` limitation: it checks method *names*, not *signatures*. Protect against signature drift via call-level tests (the EchoProvider end-to-end flow plus the existing enrichment / audit / synthesis call paths).

**Rationale.**
- **Structural conformance is the right semantic for a multi-provider boundary.** Future providers (Feature 003's gateway provider, OpenAI direct, etc.) will have wildly different internal class hierarchies and constructor signatures (OAuth2 token caching for the gateway, base-URL configuration for OpenAI, etc.). Forcing inheritance from a common ABC would couple them to a base class whose constructor contract isn't applicable to all subclasses. `typing.Protocol` decouples conformance from inheritance — a class is an `LLMProvider` if it has the two methods, regardless of its base classes.
- **`@runtime_checkable` enables the runtime conformance assertion in tests.** The "Protocol conformance" test category (`test_provider.py`) asserts both `AnthropicProvider` and `EchoProvider` satisfy `isinstance(p, LLMProvider)`. Without `@runtime_checkable` this would be a `TypeError` at runtime. The decorator has no impact on static analysis (mypy / pyright treat it as an ordinary Protocol).
- **Signature-drift caveat is real but has a mechanical mitigation.** `@runtime_checkable` only verifies method *names* exist — a subclass with `complete_with_tool(self, **kwargs)` would pass `isinstance` even if the kwargs don't match the Protocol's declared signature. The mitigation: every concrete provider is exercised by a behavioural test that calls the methods with the canonical signature (the EchoProvider flow exercises the call path for the test fixture; the existing enricher/auditor/synthesizer tests exercise it for `AnthropicProvider`). Signature mismatches will fail those call tests immediately, before they can ship.
- **Static-AST gate is a separate, unrelated mechanism.** The AST gate in `tests/unit/test_imports.py` enforces the *import* boundary (no `import anthropic` outside `AnthropicProvider`). It uses `ast`, not `isinstance`. The two checks are orthogonal: the AST gate proves the SDK boundary, and the Protocol-conformance test proves the contract boundary.

**Concrete shape:**

```python
# src/code_analyzer/llm/provider.py

from __future__ import annotations

from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from code_analyzer.llm.types import LLMCallMetadata

T = TypeVar("T", bound=BaseModel)


@runtime_checkable
class LLMProvider(Protocol):
    """The integration boundary for any LLM API.

    Implementations import their vendor SDK only inside the implementation
    module (Constitution Principle VIII). The Protocol carries no SDK-specific
    types; it carries provider-neutral types (`LLMCallMetadata` and the
    project's exception hierarchy) and Pydantic generics for tool-call
    structured output.

    Note on @runtime_checkable: the decorator enables `isinstance(p, LLMProvider)`
    for runtime conformance checks (used by tests/unit/test_provider.py). It
    only verifies method *names*, not *signatures*. Concrete providers MUST
    additionally pass behavioural tests that exercise the methods with the
    canonical call shape to detect signature drift.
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
```

**Alternatives considered.**
- **`abc.ABC` with `@abstractmethod`.** Rejected for the inheritance-coupling reason above. Future providers should not be required to inherit from a common base.
- **`typing.Protocol` without `@runtime_checkable`.** Rejected because the test obligation in `test_provider.py` requires `isinstance` to work. Adding the decorator costs nothing beyond the documented signature-drift caveat.
- **`zope.interface` or other third-party interface libraries.** Out of scope; adds a dependency for no incremental benefit over PEP 544.

---

## R0.5 — Static AST gate extension (FR-008)

**Decision.** Extend `tests/unit/test_imports.py` with a new test function `test_no_anthropic_imports_outside_provider()` that:

1. Walks all `.py` files under `src/code_analyzer/`, scanning each via `ast.parse`.
2. Records every `Import` / `ImportFrom` node whose target is `anthropic` (or starts with `anthropic.`).
3. Asserts that the only file containing such imports is `src/code_analyzer/llm/providers/anthropic.py`.

The implementation reuses the same AST-walk infrastructure already in `test_imports.py` (the `_collect_pipeline_files`, `_check_imports`, `_check_isinstance_calls` helpers from lines 50–110). The forbidden-list and exclusion-path are externalized into a small per-rule data structure so that future providers (Feature 003 onward) add their boundary by appending one tuple — no major edits required.

**Rationale.**
- **Reuses existing infrastructure.** The AST gate already exists for `GraphStore` (lines 35–42 define `_FORBIDDEN_MODULES = {"code_analyzer.graph.json_store", "code_analyzer.graph.neo4j_store"}`). Adding the `anthropic` rule is a small extension, not new infrastructure.
- **The exclusion-path mechanism generalizes.** The current code excludes `_GRAPH_DIR` from the scan; the new rule excludes `_ANTHROPIC_PROVIDER_PATH = _SRC_ROOT / "llm" / "providers" / "anthropic.py"`. The scan loops once over all source files; each rule contributes its own (forbidden-imports-set, exclusion-path) pair. Future provider rules append their pair.
- **Symmetry with v1.1.0 Constitution.** The amended Principle VIII names `tests/unit/test_imports.py` explicitly as the CI-time enforcement mechanism that "is extended in Feature 002 to also enforce that `import anthropic` … appears in exactly one source file — `AnthropicProvider`. Each new provider added in subsequent features extends this gate with its own vendor-SDK rule." This research item operationalizes that promise.

**Generalized rule structure (sketch):**

```python
# Each rule is (forbidden_modules, exclusion_paths, human_label).
_RULES = [
    (
        frozenset({"code_analyzer.graph.json_store", "code_analyzer.graph.neo4j_store"}),
        frozenset({_SRC_ROOT / "graph"}),  # entire directory excluded
        "Hard Gate II: GraphStore boundary",
    ),
    (
        frozenset({"anthropic"}),  # also matches `from anthropic.X import …` via prefix check
        frozenset({_SRC_ROOT / "llm" / "providers" / "anthropic.py"}),
        "Strong Principle VIII: Anthropic SDK boundary",
    ),
]
```

When Feature 003 adds the gateway provider, it appends a third tuple (e.g., forbidden = `{"httpx"}` with the gateway provider path excluded — though `httpx` is also a legitimate transitive import elsewhere so the gateway rule's exact shape is Feature 003's design call, not 002's).

**Alternatives considered.**
- **Single combined forbidden-set.** Rejected because exclusion paths differ per rule. The combined approach would require an exclusion list keyed by source-file granularity, which is harder to read than per-rule pairs.
- **Use `ruff`'s `tidy-imports` rule to enforce the boundary.** Rejected because `ruff` doesn't (today) support per-file exclusion of specific module imports with the granularity needed. The custom AST test is more flexible and self-documenting.
- **Replace the AST test with a `grep`-based pre-commit hook.** Rejected because grep matches inside strings and comments, producing false positives. AST is the right tool.

---

## R0.6 — `pyproject.toml` extras pattern with `uv`

**Decision.** Move the `anthropic` dependency from `[project.dependencies]` to `[project.optional-dependencies]` under the key `anthropic`. The startup-error message in `build_llm_provider` (FR-010) shows both the `pip` form and the `uv` form so users on either tool can copy-paste the fix.

**Concrete pyproject.toml diff (sketch):**

```toml
# Before (Feature 001):
[project]
dependencies = [
    "anthropic>=0.45.0",
    # ... other deps unchanged
]

# After (Feature 002):
[project]
dependencies = [
    # anthropic removed from required deps
    # ... other deps unchanged
]

[project.optional-dependencies]
anthropic = ["anthropic>=0.45.0"]
# Future: gateway = ["httpx>=0.27", "authlib>=1.3"]  # Feature 003
# Future: openai = ["openai>=1.30"]                  # Speculative
```

**Canonical install commands shown in the FR-010 error message:**

```text
Provider 'anthropic' is configured (via [llm].provider) but the 'anthropic'
Python package is not installed. Install it with:

  pip install 'code-analyzer[anthropic]'

or with uv:

  uv add 'code-analyzer[anthropic]'

(See README.md for the full installation matrix.)
```

**Rationale.**
- **PEP 621 extras are the standard mechanism for optional deps in Python.** Both `pip` and `uv` honor `[project.optional-dependencies]` natively. No tool-specific shim required.
- **Dual-tool error message** is a Principle X obligation: the user shouldn't have to consult external documentation to fix a misconfiguration. Showing both `pip` and `uv` forms covers ~100% of real installs.
- **`uv` specifics.** The user's project is `uv`-managed. `uv add 'code-analyzer[anthropic]'` adds the extra to `pyproject.toml` AND installs it; `uv pip install '.[anthropic]'` only installs it without modifying pyproject.toml. Either works; `uv add` is the more common choice for development environments. The error message lists `uv add`.
- **Verification path** (US3 acceptance):
  1. Fresh venv + `pip install '.'` (no extras) → `python -c "import code_analyzer.llm"` succeeds (no top-level `import anthropic`).
  2. Fresh venv + `pip install '.'` + `provider = "anthropic"` configured → first invocation of `build_llm_provider` raises the FR-010 error with the prescribed message shape.
  3. Fresh venv + `pip install '.[anthropic]'` + `provider = "anthropic"` → analyzer runs end-to-end on `multimodule-fixture` (SC-006).

**Alternatives considered.**
- **Keep `anthropic` as a required dependency, install always.** Rejected because Spec FR-009 / SC-006 mandate selective installation. Also forecloses the Feature 003 case where a deployment never wants the Anthropic SDK in its install footprint (the gateway routes Anthropic transparently).
- **Use a dependency-discovery shim that imports the SDK at startup if present, gracefully degrades if missing.** Rejected — Spec FR-010 mandates a clear, actionable error rather than silent degradation. Constitution Principle X reinforces this.
- **Vendor a stub `anthropic` shim that produces the FR-010 error if the real SDK is missing.** Rejected as over-engineering; the lazy-import + try/except pattern in `build_llm_provider` (R0.3) achieves the same outcome with less surface area.

---

## Summary of decisions

| Topic | Decision (one-liner) |
|---|---|
| R0.1 | `model_validator(mode="before")` on `LLMConfig` performs the legacy-field migration; sub-table wins on conflict; non-Anthropic + legacy-only is a hard error. |
| R0.2 | The R0.1 validator covers env-var-sourced values too; no parallel mechanism needed. |
| R0.3 | Lazy SDK imports inside `build_llm_provider`'s function body, mirroring `graph/factory.py`. |
| R0.4 | `typing.Protocol` + `@runtime_checkable`; document signature-drift caveat; rely on call-level tests for signature verification. |
| R0.5 | Extend `tests/unit/test_imports.py` with a generalized per-rule structure; `anthropic` boundary is the second rule (after GraphStore). |
| R0.6 | `[project.optional-dependencies] anthropic`; FR-010 error message shows both `pip` and `uv` install forms. |

Zero unknowns remain. The plan proceeds to Phase 1 (Design & Contracts).
