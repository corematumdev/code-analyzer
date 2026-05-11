"""Closed dotted-namespace event-key constants for code-analyzer structured logs.

Every ``logger.info()``, ``logger.warning()``, ``logger.error()``, and
``logger.debug()`` call in the codebase **must** use a constant from this module
as its first argument.  The unit test
``tests/unit/test_logging_config.py::test_event_keys_in_namespace`` enforces this
automatically by AST-scanning all source files.

The namespace is the contract that the ``cost`` CLI command (T105) parses to
aggregate token / cost totals across runs — ad-hoc event keys break it silently.

Naming convention: ``EVENT_<STAGE>_<OPERATION>`` in SCREAMING_SNAKE_CASE,
mapping to ``"stage.operation"`` dotted strings (research.md §11).

To add a new event:
  1. Add a constant here.
  2. Use it in the call site: ``logger.info(EVENT_MY_NEW_EVENT, **fields)``.
  3. The AST linter test will automatically pick it up — no manual update needed.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

EVENT_RUN_STARTED = "run.started"
EVENT_RUN_FINISHED = "run.finished"
EVENT_STAGE_STARTED = "stage.started"
EVENT_STAGE_FINISHED = "stage.finished"

# ---------------------------------------------------------------------------
# Scan stage
# ---------------------------------------------------------------------------

EVENT_SCAN_REACTOR_DISCOVERED = "scan.reactor.discovered"
EVENT_SCAN_MODULE_COMPILE_STARTED = "scan.module.compile.started"
EVENT_SCAN_MODULE_COMPILE_FINISHED = "scan.module.compile.finished"
EVENT_SCAN_MODULE_COMPILE_FAILED = "scan.module.compile.failed"
EVENT_SCAN_MODULE_JQASSISTANT_STARTED = "scan.module.jqassistant.started"
EVENT_SCAN_MODULE_JQASSISTANT_FINISHED = "scan.module.jqassistant.finished"
EVENT_SCAN_TRANSLATOR_COMPLETED = "scan.translator.completed"
EVENT_SCAN_SOURCE_LOADER_COMPLETED = "scan.source_loader.completed"
EVENT_SCAN_GENERATED_DETECTOR_COMPLETED = "scan.generated_detector.completed"
EVENT_SCAN_TRIVIAL_DETECTOR_COMPLETED = "scan.trivial_detector.completed"

# ---------------------------------------------------------------------------
# Enrichment stage
# ---------------------------------------------------------------------------

EVENT_ENRICHMENT_WALKER_STARTED = "enrichment.walker.started"
EVENT_ENRICHMENT_RUN_STARTED = "enrichment.run.started"
EVENT_ENRICHMENT_RUN_FINISHED = "enrichment.run.finished"
EVENT_ENRICHMENT_FORCE_REGENERATE = "enrichment.force_regenerate"
EVENT_ENRICHMENT_METHOD_LOOKUP_CACHED = "enrichment.method.lookup.cached"
EVENT_ENRICHMENT_METHOD_LOOKUP_REBOUND = "enrichment.method.lookup.rebound"
EVENT_ENRICHMENT_METHOD_LOOKUP_FRESH = "enrichment.method.lookup.fresh"
EVENT_ENRICHMENT_METHOD_LLM_CALL_STARTED = "enrichment.method.llm_call.started"
EVENT_ENRICHMENT_METHOD_LLM_CALL_COMPLETED = "enrichment.method.llm_call.completed"
EVENT_ENRICHMENT_METHOD_LLM_CALL_RETRIED = "enrichment.method.llm_call.retried"
EVENT_ENRICHMENT_METHOD_COMPLETED = "enrichment.method.completed"
EVENT_ENRICHMENT_RATE_LIMIT_SLEEP = "enrichment.rate_limit.sleep"
EVENT_ENRICHMENT_CONNECTION_RETRY = "enrichment.connection.retry"

# ---------------------------------------------------------------------------
# Audit stage
# ---------------------------------------------------------------------------

EVENT_AUDIT_PHASE_STARTED = "audit.phase.started"
EVENT_AUDIT_METHOD_SAMPLED = "audit.method.sampled"
EVENT_AUDIT_METHOD_LLM_CALL_STARTED = "audit.method.llm_call.started"
EVENT_AUDIT_METHOD_LLM_CALL_COMPLETED = "audit.method.llm_call.completed"
EVENT_AUDIT_METHOD_COMPLETED = "audit.method.completed"
EVENT_AUDIT_THRESHOLD_WARN_CROSSED = "audit.threshold.warn_crossed"
EVENT_AUDIT_THRESHOLD_FAIL_CROSSED = "audit.threshold.fail_crossed"
EVENT_AUDIT_PHASE_FINISHED = "audit.phase.finished"
EVENT_AUDIT_RATE_LIMIT_SLEEP = "audit.rate_limit.sleep"
EVENT_AUDIT_CONNECTION_RETRY = "audit.connection.retry"

# ---------------------------------------------------------------------------
# Synthesis stage
# ---------------------------------------------------------------------------

EVENT_SYNTHESIS_RUN_STARTED = "synthesis.run.started"
EVENT_SYNTHESIS_RUN_COMPLETED = "synthesis.run.completed"
EVENT_SYNTHESIS_SUBSYSTEM_CLUSTERING = "synthesis.subsystem.clustering"
EVENT_SYNTHESIS_REFERENCE_LINT_WARNING = "synthesis.reference_lint.warning"
EVENT_SYNTHESIS_CLASS_LOOKUP_CACHED = "synthesis.class.lookup.cached"
EVENT_SYNTHESIS_CLASS_LOOKUP_FRESH = "synthesis.class.lookup.fresh"
EVENT_SYNTHESIS_CLASS_COMPLETED = "synthesis.class.completed"
EVENT_SYNTHESIS_CLASS_SPEC_LOAD_ERROR = "synthesis.class.spec_load_error"
EVENT_SYNTHESIS_PACKAGE_LOOKUP_CACHED = "synthesis.package.lookup.cached"
EVENT_SYNTHESIS_PACKAGE_LOOKUP_FRESH = "synthesis.package.lookup.fresh"
EVENT_SYNTHESIS_PACKAGE_COMPLETED = "synthesis.package.completed"
EVENT_SYNTHESIS_MODULE_LOOKUP_CACHED = "synthesis.module.lookup.cached"
EVENT_SYNTHESIS_MODULE_LOOKUP_FRESH = "synthesis.module.lookup.fresh"
EVENT_SYNTHESIS_MODULE_COMPLETED = "synthesis.module.completed"
EVENT_SYNTHESIS_SUBSYSTEM_LOOKUP_CACHED = "synthesis.subsystem.lookup.cached"
EVENT_SYNTHESIS_SUBSYSTEM_LOOKUP_FRESH = "synthesis.subsystem.lookup.fresh"
EVENT_SYNTHESIS_SUBSYSTEM_COMPLETED = "synthesis.subsystem.completed"
EVENT_SYNTHESIS_SYSTEM_OVERVIEW_LOOKUP_CACHED = "synthesis.system_overview.lookup.cached"
EVENT_SYNTHESIS_SYSTEM_OVERVIEW_LOOKUP_FRESH = "synthesis.system_overview.lookup.fresh"
EVENT_SYNTHESIS_SYSTEM_OVERVIEW_COMPLETED = "synthesis.system_overview.completed"
EVENT_SYNTHESIS_MERMAID_VALIDATED = "synthesis.mermaid.validated"
EVENT_SYNTHESIS_MERMAID_RETRY = "synthesis.mermaid.retry"
EVENT_SYNTHESIS_MERMAID_FALLBACK = "synthesis.mermaid.fallback"

# ---------------------------------------------------------------------------
# Config layer
# ---------------------------------------------------------------------------

EVENT_CONFIG_LLM_LEGACY_FIELD_CONFLICT = "config.llm.legacy_field_conflict"

# ---------------------------------------------------------------------------
# Cost tracking
# ---------------------------------------------------------------------------

EVENT_COST_BUDGET_CHECKED = "cost.budget.checked"
EVENT_COST_BUDGET_EXCEEDED = "cost.budget.exceeded"
EVENT_COST_PROJECTION_COMPUTED = "cost.projection.computed"

# ---------------------------------------------------------------------------
# Errors  (pattern: error.<stage>.<operation>)
# ---------------------------------------------------------------------------
# These cover the specific error paths named in contracts; additional
# error events should follow the same pattern.

EVENT_ERROR_AUDIT_MISSING_SPEC = "error.audit.missing_spec"
EVENT_ERROR_AUDIT_VALIDATION_FAILURE = "error.audit.validation_failure"
EVENT_ERROR_AUDIT_RATE_LIMIT_EXHAUSTED = "error.audit.rate_limit_exhausted"
EVENT_ERROR_AUDIT_CONNECTION_FAILED = "error.audit.connection_failed"
EVENT_ERROR_ENRICHMENT_MISSING_SOURCE = "error.enrichment.missing_source"
EVENT_ERROR_ENRICHMENT_VALIDATION = "error.enrichment.validation"
EVENT_ERROR_ENRICHMENT_RATE_LIMIT_EXHAUSTED = "error.enrichment.rate_limit_exhausted"
EVENT_ERROR_ENRICHMENT_CONNECTION_FAILED = "error.enrichment.connection_failed"
EVENT_ERROR_SCAN_CYPHER_QUERY = "error.scan.cypher_query"
EVENT_ERROR_SCAN_MAVEN_COMPILE = "error.scan.maven_compile"
EVENT_ERROR_SCAN_JQASSISTANT = "error.scan.jqassistant"
EVENT_ERROR_SCAN_SOURCE_ENCODING = "error.scan.source_encoding"
EVENT_ERROR_LLM_VALIDATION_FAILURE = "error.llm.validation_failure"
EVENT_ERROR_LLM_RATE_LIMIT = "error.llm.rate_limit"
EVENT_ERROR_LLM_AUTH = "error.llm.auth"
EVENT_ERROR_LLM_MODEL_DEPRECATED = "error.llm.model_deprecated"
EVENT_ERROR_LLM_SERVER_ERROR = "error.llm.server_error"
EVENT_ERROR_GRAPH_BACKEND_UNAVAILABLE = "error.graph.backend_unavailable"
EVENT_ERROR_SYNTHESIS_MERMAID = "error.synthesis.mermaid"

# ---------------------------------------------------------------------------
# Convenience: the full set of valid event-key strings (used by the linter test)
# ---------------------------------------------------------------------------

ALL_EVENT_KEYS: frozenset[str] = frozenset(
    v
    for k, v in globals().items()
    if k.startswith("EVENT_") and isinstance(v, str)
)
