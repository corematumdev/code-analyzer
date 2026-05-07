# Contract: Audit phase

**Module**: `src/code_analyzer/enrichment/auditor.py` | **Plan**: [../plan.md](../plan.md)
**FRs**: FR-009 (Audit phase, 10% sampling default), FR-010 (Audit thresholds)
**Constitutional Gates**: III (Grounded Specifications with Confidence), X (Error Transparency)

## Purpose

The audit phase is the automated grounding check (Constitution Principle III, lines 124–127): after bulk enrichment, sample a configurable fraction of the freshly-generated `MethodSpec`s and verify each one against the source via a second LLM call. Aggregate results determine whether the run is audit-passed, audit-warned, or audit-failed; below the fail threshold, downstream synthesis refuses to run without `--force`.

## Interface

```python
class Auditor:
    def __init__(
        self,
        graph_store: GraphStore,
        source_store: SourceStore,
        spec_store: SpecStore,
        llm_client: LLMClient,
        cost_tracker: CostTracker,
        config: AuditConfig,
    ) -> None: ...

    def audit(
        self,
        sample_pool: Iterable[MethodNode] | None = None,
        ratio: float = 0.10,
        warn_threshold: float = 0.90,
        fail_threshold: float = 0.80,
        re_audit: bool = False,
        dry_run: bool = False,
        max_cost: float | None = None,
    ) -> AuditReport:
        """Run the audit phase. Default behavior runs as part of `enrich`
        on freshly-generated specs from the current run. Standalone mode
        (`audit` CLI command) audits across the entire SpecStore."""
```

`AuditConfig` carries defaults from `config.toml` `[audit]`. CLI flags override config.

## Semantics

### Sampling

Two modes:

1. **Embedded mode (default of `enrich` command).** `sample_pool` is the methods that received FRESH spec generation in this run. Sample `ceil(ratio × len(sample_pool))` of them via deterministic selection (seeded random with a per-run seed, recorded in the report so the same sample can be re-audited).
2. **Standalone mode (`audit` CLI command).** `sample_pool` is the entire `SpecStore` (or filtered by `--module`). Same sampling logic.

**Deterministic seeding.** The seed defaults to a hash of the run start timestamp; tests inject a fixed seed for reproducibility.

### Per-method audit (per build prompt §10)

For each sampled method:

1. Retrieve the spec from `SpecStore`.
2. Build the audit prompt: source code of the method, the spec's claimed fields, instruction to verify each claim against source.
3. Call `llm_client.complete_with_tool(...)` with `tool_name="submit_audit_result"`, `tool_input_schema=AuditResult.model_json_schema()`, `response_model=AuditResult`. Forced `tool_choice`. `temperature=0`.
4. Parse the response. The `AuditResult` includes:
   - `accurate: bool` — top-level pass/fail for the spec.
   - `field_findings: list[FieldFinding]` — per-field accuracy assessments with rationale.
   - `overall_rationale: str` — one-paragraph summary.
5. Update `method_node.audit_status = "passed" if accurate else "failed"` via `graph_store.update_node(...)`.
6. If `accurate is False`, store the audit rationale on the method's spec (in `MethodSpec.audit_status` and `MethodSpec.audit_rationale`).
7. Log `audit.method.completed` with `accurate`, `method_fqn`, `cost_usd`.

### Per-element vs. aggregate failures (Constitution Principle X)

Per Principle X (lines 393–399), the constitution distinguishes:

- **Per-element audit failures** (a single spec marked inaccurate by the auditor): the failure is recorded on the method node (`audit_status = "failed"`) and contributes to the aggregate pass-rate calculation. The run does NOT abort. Downstream synthesis can still consume failed specs (they are flagged so the synthesizer can hedge confidence).
- **Aggregate audit failures** (overall pass-rate below `--audit-fail-threshold`): the run is **marked audit-failed**. The structured log records `audit.threshold.fail_crossed`. The audit report (below) declares the run audit-failed. Downstream `synthesize` refuses to run without `--force` (FR-010 / SC-013).

### Threshold logic

After all sampled specs are audited:

1. `pass_rate = passed_count / total_audited`.
2. If `pass_rate >= warn_threshold` (default 0.90): **PASSED.**
3. Else if `pass_rate >= fail_threshold` (default 0.80): **WARNED.** Log `audit.threshold.warn_crossed`. The audit report flags the warning. Synthesis proceeds.
4. Else (`pass_rate < fail_threshold`): **FAILED.** Log `audit.threshold.fail_crossed`. The audit report declares failed. Synthesis blocked unless `--force`.

The result is recorded in `output/reports/audit-<ISO>.md`.

### `--re-audit`

When `re_audit=True`, the audit pool includes already-audited specs. Their `audit_status` is overwritten with the new result. Used to re-validate after fixing a known issue or after upgrading the auditor prompt.

### `--no-audit` on `enrich`

When the user passes `--no-audit` to the `enrich` command, the embedded audit phase is skipped. The run completes without an audit report. Synthesis still runs (no audit-failed gate, since no audit happened). This is for cost-conscious users who want to skip the audit phase entirely; the standalone `audit` command can be run later.

### Dry-run / cost-guardrail

Same semantics as enrichment (`contracts/enricher.md`): dry-run computes a cost projection without LLM calls; `--max-cost` enforces a clean abort at the threshold.

## Error contract

| Condition | Behavior |
|---|---|
| Sampled method has no `spec_hash` | Logged as `error.audit.missing_spec`; method skipped; included in report. |
| `LLMSchemaValidationError` for an audit response | After the in-`LLMClient` retry-once exhausted, log `error.audit.validation_failure`; method's `audit_status` left as None; included in report. NOT counted toward pass-rate denominator. |
| `LLMRateLimitError` / `LLMConnectionError` | Same as enrichment. |
| `BudgetExceededError` | Clean abort. Audit report records partial completion. Aggregate threshold not computed (insufficient sample). |
| Aggregate pass-rate computation has zero audited specs | Edge case: e.g., all sampled methods had validation failures. Logged as warning; report declares `pass_rate=N/A`. Synthesis does NOT block (no failure to gate on). |

No silent fallback. Every audit error is surfaced in the audit report.

## Test obligations

**Unit tests** (in `tests/unit/test_auditor.py`):
- Sampling determinism: same seed produces same sample.
- Threshold logic: parametrized over (pass_rate, warn_threshold, fail_threshold) — assert PASSED / WARNED / FAILED classification.
- Per-element vs aggregate distinction: a single failed spec doesn't abort; aggregate failure marks the run.

**Integration tests** (in `tests/integration/test_multimodule_fixture.py`, using `mocked_llm_audit` fixture):
- `test_audit_default_ratio`: with `audit_ratio=0.10` against the fixture (which has ~15 non-generated methods), assert ~1–2 methods sampled (deterministic by seed).
- `test_audit_warn_threshold`: with `mocked_llm_audit(failure_rate=0.15)`, assert WARNED classification.
- `test_audit_fail_threshold`: with `mocked_llm_audit(failure_rate=0.30)`, assert FAILED classification AND that subsequent `synthesize` (without `--force`) refuses to run with a clear error.
- `test_audit_force`: with FAILED result, run `synthesize --force`; synthesis proceeds.
- `test_no_audit`: run `enrich --no-audit`; assert no audit report and no audit_status set on any method.
- `test_re_audit`: run audit, then re-audit on the same specs, assert second-run results overwrite first-run results.
- `test_audit_dry_run`: assert zero LLM calls.
- `test_audit_module_filter`: with `--module domain`, assert only domain methods sampled.

## Audit report (build prompt §6.10)

Written to `output/reports/audit-<ISO>.md`. Sections:

1. **Summary.** Total audited, passed count, failed count, pass-rate, classification (PASSED / WARNED / FAILED).
2. **Sampling parameters.** Ratio, seed, sample pool size.
3. **Per-failure detail.** For each failed spec: method FQN, the auditor's `overall_rationale`, the per-field findings.
4. **Confidence vs. accuracy.** Cross-tab of `MethodSpec` overall confidence (rolled up from `GradedField`s) vs. audit `accurate` result. This validates the confidence rubric: HIGH-confidence specs should rarely fail; LOW-confidence specs failing is expected and acceptable.
5. **Threshold conformance.** The thresholds used and the result against each.
