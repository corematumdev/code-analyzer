# Contract: LLM Configuration Schema (post-refactor)

**Module**: `src/code_analyzer/config.py`
**Plan**: [../plan.md](../plan.md) | **Research**: [../research.md](../research.md) §R0.1, §R0.2 | **Data model**: [../data-model.md](../data-model.md) §5

**Constitutional principles**: V (Reproducibility, Strong), VIII (Single Integration Points, Strong), X (Error Transparency, Strong)

This contract documents the post-refactor `[llm]` configuration schema, the env-var conventions, the legacy-field migration behavior (FR-015), and worked examples for every supported channel and combination.

---

## Schema (post-refactor canonical form)

### `[llm]` section

| Field | Type | Default | Notes |
|---|---|---|---|
| `provider` | `str` | `"anthropic"` | Selects the implementation produced by `build_llm_provider`. Closed dispatch set per FR-016. |
| `temperature` | `float` | `0.0` | Provider-neutral; pinned to `0.0` per Constitution Principle V. **Stays at top level — does NOT move into `[llm.<provider>]`.** |

### `[llm.anthropic]` sub-section (the only provider-specific sub-table in Feature 002)

| Field | Type | Default | Notes |
|---|---|---|---|
| `model` | `str` | `"claude-sonnet-4-5"` | Anthropic model identifier. Used by `CostConfig.pricing_for(...)` to look up per-model pricing. |
| `max_tokens` | `int` | `4096` | Per-call max output tokens. |
| `api_key_env` | `str` | `"ANTHROPIC_API_KEY"` | Name of the env var holding the API key (not the key itself). |

### Future `[llm.<provider>]` sub-sections

Future providers (Feature 003 onward) add their own sub-table. The shape is provider-specific. Example for the deferred Feature 003 gateway provider:

```toml
[llm.gateway]
model = "claude-sonnet-4-5"
endpoint = "https://genai.fidelity.com/api/v1"
oauth2_client_id_env = "GATEWAY_CLIENT_ID"
oauth2_client_secret_env = "GATEWAY_CLIENT_SECRET"
```

(The `[llm.gateway]` table is documented here only to illustrate the schema's generality. No `gateway` provider, no `[llm.gateway]` table validation, and no Feature 003 code ships in Feature 002.)

---

## Canonical example — `config.toml.example` post-refactor

```toml
# code-analyzer configuration.
# This is the canonical post-Feature-002 form. Pre-Feature-002 configurations
# that placed [llm].model, [llm].max_tokens, [llm].api_key_env at the top
# level are still accepted; see "Legacy compatibility" below.

[llm]
provider = "anthropic"

# Constitution Principle V: temperature MUST be 0.0 for reproducibility.
temperature = 0.0

[llm.anthropic]
model = "claude-sonnet-4-5"
max_tokens = 4096
api_key_env = "ANTHROPIC_API_KEY"

# ... rest of the config (graph, scan, enrichment, audit, synthesis, cost)
# unchanged from Feature 001 ...
```

---

## Env-var equivalents

`pydantic-settings` maps nested config keys to env vars via the `CODE_ANALYZER_` prefix and `__` (double underscore) as the nesting delimiter (see `src/code_analyzer/config.py` lines 217–222 — unchanged from 001).

| TOML | Env var | Channel |
|---|---|---|
| `[llm].provider = "anthropic"` | `CODE_ANALYZER_LLM__PROVIDER=anthropic` | canonical |
| `[llm].temperature = 0.0` | `CODE_ANALYZER_LLM__TEMPERATURE=0.0` | canonical |
| `[llm.anthropic].model = "claude-sonnet-4-5"` | `CODE_ANALYZER_LLM__ANTHROPIC__MODEL=claude-sonnet-4-5` | canonical |
| `[llm.anthropic].max_tokens = 4096` | `CODE_ANALYZER_LLM__ANTHROPIC__MAX_TOKENS=4096` | canonical |
| `[llm.anthropic].api_key_env = "ANTHROPIC_API_KEY"` | `CODE_ANALYZER_LLM__ANTHROPIC__API_KEY_ENV=ANTHROPIC_API_KEY` | canonical |
| `[llm].model = "claude-sonnet-4-5"` (legacy form) | `CODE_ANALYZER_LLM__MODEL=claude-sonnet-4-5` | legacy |
| `[llm].max_tokens = 4096` (legacy form) | `CODE_ANALYZER_LLM__MAX_TOKENS=4096` | legacy |
| `[llm].api_key_env = "ANTHROPIC_API_KEY"` (legacy form) | `CODE_ANALYZER_LLM__API_KEY_ENV=ANTHROPIC_API_KEY` | legacy |

The legacy env-var forms (last three rows) are accepted via the same `model_validator(mode="before")` that handles the legacy TOML form (research.md R0.2 establishes that env-var values feed into the same input dict the validator processes).

---

## Legacy compatibility (FR-015) — the migration table

`LLMConfig` carries a `model_validator(mode="before")` that migrates pre-refactor inputs to the canonical post-refactor shape. The validator is implemented in `src/code_analyzer/config.py` per `data-model.md` §5; the behavior table is reproduced here as the contract:

### Migration behavior table

| Row | Top-level legacy keys (`[llm].{model,max_tokens,api_key_env}`) | Sub-table `[llm.anthropic].*` | `provider` value | Action | Resulting state | Warning emitted? |
|---|---|---|---|---|---|---|
| **L1** | absent | absent | `"anthropic"` (default or explicit) | None — pass-through. | Defaults from `AnthropicSettings`. | No |
| **L2** | absent | present | `"anthropic"` (default or explicit) | None — pass-through. | Sub-table values. | No |
| **L3** | present | absent | `"anthropic"` (default or explicit) | Hoist legacy keys into a synthesized `anthropic` sub-dict; pop them from top-level. | Sub-table values populated from legacy. | No |
| **L4** | present (e.g., `model`) | present (e.g., `model`) — same key | `"anthropic"` | Sub-table value wins; legacy value discarded. | Sub-table value. | **Yes** — `config.llm.legacy_field_conflict` event with `fields=["model", …]` |
| **L5** | present (e.g., `model = "X"`) | present (e.g., `max_tokens = 8192`) — different key | `"anthropic"` | Hoist non-conflicting legacy keys; sub-table values pre-existing. | `model = "X"`, `max_tokens = 8192`. | No |
| **L6** | present | absent | `"<non-anthropic>"` (e.g., `"gateway"`) | Raise `ValueError`. | Configuration fails to load. | N/A (errors loudly per Principle X) |
| **L7** | present | present (matching `<non-anthropic>` sub-table also present) | `"<non-anthropic>"` | Hoist legacy keys into `anthropic` sub-dict per L3 logic (anthropic is always migrated, regardless of selected provider) | `anthropic` sub-table populated; the configured non-anthropic provider's sub-table is also present. | No |

**Why row L7 is anthropic-specific.** The legacy form `[llm].model = …` historically meant Anthropic's model. The migration treats those keys as Anthropic-specific. If a user has `provider = "gateway"` with `[llm.gateway].model = …` AND legacy `[llm].model = …`, the legacy value is migrated into `[llm.anthropic]` (where it doesn't override anything because `[llm.anthropic]` is unused with `provider = "gateway"`). This is harmless but slightly weird; users in this state should clean up their `config.toml`. A future feature MAY emit a structured-log notice when this case is detected, but Feature 002 does not.

### Conflict-warning event

When row L4 fires, the validator emits this structlog event:

```python
structlog.get_logger("code_analyzer.config").warning(
    "config.llm.legacy_field_conflict",
    fields=["model"],                       # list of conflicting keys
    resolution="sub_table_value_wins",
)
```

**Event name**: `config.llm.legacy_field_conflict` (new for Feature 002; declared in `logging_events.py`).
**Level**: `warning`.
**Logger**: `code_analyzer.config`.
**Fields**:
- `fields: list[str]` — the conflicting key names (e.g., `["model"]` or `["model", "max_tokens"]`).
- `resolution: str` — always `"sub_table_value_wins"` for now (single resolution mode).

Downstream consumers of the structured log (cost reports, audit reports) do not consume this event today; it exists for user visibility.

### Non-Anthropic with legacy-only error message (row L6)

```text
Provider 'gateway' is configured, but legacy top-level fields ['model']
are present at [llm].* — these only migrate to [llm.anthropic]. Configure
gateway under [llm.gateway] instead.
```

The error is raised as `ValueError` from the `model_validator`, which `pydantic-settings` wraps in `pydantic.ValidationError` at config-load time. The user sees a clear, actionable message indicating exactly what to fix.

---

## Read-site audit (Risk R3)

Pre-refactor, code reads the model name as `config.llm.model`. Post-refactor, the canonical path is `config.llm.anthropic.model`. Every read site in `src/code_analyzer/` that today references `config.llm.model` (or any of `config.llm.{max_tokens,api_key_env}`) must be updated.

**Audit method**: `grep -rn 'llm\\.model' src/` (and `llm\\.max_tokens`, `llm\\.api_key_env`). The Phase F (Config schema) sub-task list in `tasks.md` will enumerate every read site found and assign each a renaming task. Today's known read sites (from inspection of `src/code_analyzer/llm/client.py` and the cost-tracker code) include:

- `LLMClient._call_api` line 412 — reads `self._config.model`. Post-refactor: this code is in `AnthropicProvider._call_api` and reads `self._settings.model`.
- `LLMClient._call_api` line 413 — reads `self._config.max_tokens`. Post-refactor: `self._settings.max_tokens`.
- `LLMClient.__init__` line 235 — reads `config.api_key_env`. Post-refactor: `settings.api_key_env`.
- `LLMClient.__init__` (LLMModelDeprecatedError handling) line 444, 448 — reads `self._config.model`. Post-refactor: `self._settings.model`.
- Cost-tracker / dry-run (`reporting/cost_tracker.py`) — reads `config.llm.model` for pricing lookup. Post-refactor: `config.llm.anthropic.model`.
- CLI commands that surface model identity in startup banners / dry-run output — reads `config.llm.model`. Post-refactor: `config.llm.anthropic.model`.

The exhaustive list is finalized in `tasks.md`; the contract here is that every such site is updated and verified by tests that load both legacy and canonical configs and assert behavior parity.

---

## Documentation surface

The configuration schema is referenced in three documents that must be kept consistent (FR-017, SC-011):

1. **`config.toml.example`** at the repository root: REWRITTEN to the canonical form shown above. A short comment near the `[llm]` section notes that pre-refactor top-level form is still accepted via the FR-015 legacy migration. The legacy form is NOT shown as a parallel commented-out alternative.
2. **`README.md`** at the repository root: every LLM-config example is updated to the canonical form.
3. **Feature 002's `quickstart.md`**: shows the canonical form and walks through the recipe for adding a new provider (which is what would benefit from a new sub-table).
4. **Feature 001's `quickstart.md`** (`specs/001-mvp-pipeline/quickstart.md`): out of scope per FR-017's explicit exclusion. Feature 001's quickstart records the pre-refactor schema as it was at 001's acceptance gate; future updates to 001's quickstart are not part of Feature 002.

---

## Test obligations

### Test category "Config migration table" — five rows × two source channels

Per `data-model.md` §9 worked examples and the migration table above, a parameterized test exercises each combination:

| Test | Channel | Row | Expected outcome |
|---|---|---|---|
| `test_legacy_only_toml` | TOML | L3 | sub-table populated from legacy; no warning |
| `test_legacy_only_envvar` | env var | L3 | same |
| `test_canonical_only_toml` | TOML | L2 | sub-table values; no warning |
| `test_canonical_only_envvar` | env var | L2 | same |
| `test_both_set_conflict_toml` | TOML | L4 | sub-table wins; structured-log warning emitted with correct `fields` |
| `test_both_set_conflict_envvar` | env var | L4 | same |
| `test_both_set_no_conflict_toml` | TOML | L5 | both values applied; no warning |
| `test_both_set_no_conflict_envvar` | env var | L5 | same |
| `test_neither_set_toml` | TOML | L1 | defaults applied |
| `test_neither_set_envvar` | env var | L1 | defaults applied (env vars unset) |
| `test_non_anthropic_legacy_only_toml` | TOML | L6 | `pydantic.ValidationError` with prescribed message |
| `test_non_anthropic_legacy_only_envvar` | env var | L6 | same |

**Total: 12 parameterized cases** covering 6 rows × 2 channels.

The structured-log warning for row L4 is verified using `structlog.testing.capture_logs()` — the canonical pattern in 001's test suite for asserting log events.

### Test category "Read-site parity"

For each pre-refactor read site of `config.llm.{model,max_tokens,api_key_env}`, a small test loads both the legacy form and the canonical form via `config_from_dict` and asserts the same downstream behavior. The simplest assertion: load both, call the relevant code path, observe identical output (e.g., identical `LLMCallMetadata`, identical pricing lookup, identical model name in the dry-run banner).

This is partially redundant with SC-003 (which verifies end-to-end byte-identity) but serves as a faster-running smoke test for the config layer specifically.

---

## Out of scope for this contract

- Provider-specific schemas beyond `[llm.anthropic]`. Feature 003 will add `[llm.gateway]`.
- Validation that the `model` value is a real Anthropic model identifier (the Anthropic API rejects unknown models with `LLMModelDeprecatedError`; that's the appropriate failure mode).
- Encrypted config storage / secrets management. The `api_key_env` indirection (env-var name, not key value) is the only secret-handling primitive.
- Migration of the Feature 001 `quickstart.md` to canonical form (FR-017 explicitly excludes per-feature quickstart documents from this feature's update scope).
