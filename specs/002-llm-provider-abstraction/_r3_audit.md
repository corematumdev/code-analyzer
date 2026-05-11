# R3 Read-Site Audit — Feature 002 (LLM Provider Abstraction)

**Risk**: R3 — Scattered config read sites  
**Produced by**: T004 (Phase 1 Setup)  
**Used by**: T030 (Phase 2F Config schema migration)  
**Captured**: 2026-05-10  
**Search command**: `rg -n 'config\.llm\.(model|max_tokens|api_key_env)' src/`  
  (also: `rg -n '\.llm\.model|llm\.max_tokens|llm\.api_key_env|self\._config\.(model|max_tokens|api_key_env)' src/`)

---

## Summary

| Type | Count | T030 action |
|---|---|---|
| A — `config.llm.model` via AppConfig (pricing lookup) | 4 | **Update** → `config.llm.anthropic.model` |
| B — `LLMClient(config=config.llm, ...)` constructor pass | 4 | **No change** — façade preserves signature |
| C — `self._config.*` inside LLMClient body | 5 | **Handled by T012–T014** (move to AnthropicProvider) |
| D — Docstrings/comments referencing legacy field path | 1 | **Update as part of T012–T014** |

**T030 targets (Type A only): 4 sites across 4 CLI command files.**

---

## Type A — `config.llm.model` Reads via AppConfig  
### Action at T030: change `config.llm.model` → `config.llm.anthropic.model`

These sites read the model name through the top-level `AppConfig` object
(i.e., `config` was returned by `load_config(...)`). After Phase F (T025),
`LLMConfig.model` is removed from the top-level `LLMConfig` — it moves into
`LLMConfig.anthropic.model`. Every site below breaks at compile-time (mypy)
and at runtime once T025 lands.

| Row | File | Line | Read expression | Post-refactor replacement | Context |
|---|---|---|---|---|---|
| A1 | `src/code_analyzer/cli/run_all_cmd.py` | 192 | `config.llm.model` | `config.llm.anthropic.model` | `pricing = config.cost.pricing_for(config.llm.model)` |
| A2 | `src/code_analyzer/cli/synthesize_cmd.py` | 123 | `config.llm.model` | `config.llm.anthropic.model` | `pricing = config.cost.pricing_for(config.llm.model)` |
| A3 | `src/code_analyzer/cli/enrich_cmd.py` | 162 | `config.llm.model` | `config.llm.anthropic.model` | `pricing = config.cost.pricing_for(config.llm.model)` |
| A4 | `src/code_analyzer/cli/audit_cmd.py` | 153 | `config.llm.model` | `config.llm.anthropic.model` | `pricing = config.cost.pricing_for(config.llm.model)` |

**T030 checklist** (tick each off as the migration is applied):

- [X] A1 — `run_all_cmd.py:192` updated
- [X] A2 — `synthesize_cmd.py:123` updated
- [X] A3 — `enrich_cmd.py:162` updated
- [X] A4 — `audit_cmd.py:153` updated

After each update, re-run `pytest -q` to confirm no regression before proceeding
to the next file.

---

## Type B — `LLMClient(config=config.llm, ...)` Constructor Pass  
### Action at T030: no change required

These sites pass the entire `LLMConfig` object to the `LLMClient` façade.
The façade's public constructor signature — `(config: LLMConfig, cost_pricing:
CostPricing, httpx_client: httpx.Client | None = None)` — is preserved
unchanged (FR-006, FR-013). T020 slims the façade internals but keeps this
external interface. No call-site edits needed.

| Row | File | Line | Pattern | Post-refactor treatment |
|---|---|---|---|---|
| B1 | `src/code_analyzer/cli/run_all_cmd.py` | 221 | `LLMClient(config=config.llm, cost_pricing=pricing)` | Unchanged — façade signature preserved |
| B2 | `src/code_analyzer/cli/synthesize_cmd.py` | 124 | `LLMClient(config=config.llm, cost_pricing=pricing)` | Unchanged |
| B3 | `src/code_analyzer/cli/enrich_cmd.py` | 163 | `LLMClient(config=config.llm, cost_pricing=pricing)` | Unchanged |
| B4 | `src/code_analyzer/cli/audit_cmd.py` | 154 | `LLMClient(config=config.llm, cost_pricing=pricing)` | Unchanged |

---

## Type C — `self._config.*` Field Reads Inside `LLMClient` Body  
### Action: handled by T012–T014 (Phase C — AnthropicProvider extraction)

These sites are inside `LLMClient`'s method bodies and read fields off
`self._config` (which holds the `LLMConfig` passed at construction). During
T012–T014, these method bodies move bodily into `AnthropicProvider`; the
parameter is renamed from `config: LLMConfig` to `settings: AnthropicSettings`,
so every read automatically becomes `self._settings.<field>`.

These sites are **not T030 targets** — they are handled structurally by the
extraction, not by search-and-replace.

| Row | File | Line | Read expression | Post-refactor form | Handled by |
|---|---|---|---|---|---|
| C1 | `src/code_analyzer/llm/client.py` | 235 | `config.api_key_env` | `settings.api_key_env` (in `AnthropicProvider.__init__`) | T014 |
| C2 | `src/code_analyzer/llm/client.py` | 412 | `self._config.model` | `self._settings.model` (in `AnthropicProvider._call_api`) | T012 |
| C3 | `src/code_analyzer/llm/client.py` | 413 | `self._config.max_tokens` | `self._settings.max_tokens` | T012 |
| C4 | `src/code_analyzer/llm/client.py` | 444 | `self._config.model` (error event log) | `self._settings.model` | T013 |
| C5 | `src/code_analyzer/llm/client.py` | 448 | `self._config.model` (error message string) | `self._settings.model` | T013 |

---

## Type D — Docstring/Comment References  
### Action: update as part of T012–T014

| Row | File | Line | Pattern | Post-refactor treatment |
|---|---|---|---|---|
| D1 | `src/code_analyzer/llm/client.py` | 115 | `[llm.model]` in `LLMModelDeprecatedError` docstring | Update to `[llm.anthropic.model]` when the exception class body is relocated to `llm/types.py` (T005) |

---

## Re-run Command (use at T030 to verify all sites are gone post-migration)

```bash
# After T030 completes, this should return zero matches:
rg -n 'config\.llm\.(model|max_tokens|api_key_env)' src/

# The only acceptable residual matches after T030 are:
# - Comments / docstrings (not executable code)
# - Inside config.py itself (field definitions, not reads)
# - Inside tests (which test the legacy migration itself)
```

---

## Notes

1. **`config.llm.temperature`** is intentionally NOT in this audit. Temperature
   stays at the `LLMConfig` top level (`[llm].temperature = 0.0`) throughout
   Feature 002 — it is provider-neutral and does NOT move to `[llm.anthropic]`
   per Constitution Principle V and plan.md.

2. **`config.cost.pricing_for(config.llm.model)`** — after T030, this becomes
   `config.cost.pricing_for(config.llm.anthropic.model)`. The `pricing_for`
   function signature is unchanged; only the argument expression changes.

3. **No sites found in `reporting/`** — the cost tracker and cost command read
   model names from structured log events (after-the-fact), not from the live
   config. No `reporting/` files need T030 edits.

4. **`synthesis/synthesizer.py:539`** — `cost_cfg.pricing_for("claude-sonnet-4-5")`
   uses a hardcoded string literal, not `config.llm.model`. This is a
   pre-existing hardcode. It should be replaced with a config-driven lookup
   (`config.llm.anthropic.model`) as a follow-up cleanup, but it is not a
   T030 target because it does not read `config.llm.model`.
