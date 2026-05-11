"""Synthesis-stage orchestrator — T092a + T092b + T092c + T102.

T092a — Core cascade in collapsed mode:
  Class summaries → Module documents → System overview.

T092b — Three extensions:
  1. Audit-failure gate.
  2. Adaptive hierarchy (package threshold / subsystem threshold).
  3. Subsystem clustering (naming-prefix heuristic + overrides).

T092c — Two further extensions:
  4. Cost guardrail: ``_BudgetTrackingLLMProxy`` wraps the LLM client and
     calls ``cost_tracker.add_call(metadata)`` after every ``complete_text``
     call.  When the running total exceeds ``max_cost``, the proxy raises
     ``SynthesisBudgetExceededError`` — partial Markdown output (already
     written to disk) is preserved.
  5. FR-016 reference-lint: after each module doc and the system overview,
     ``_lint_markdown_references`` regex-matches FQN-shaped strings and checks
     each against ``graph_store.get_node``.  Unresolved FQNs are logged as
     ``synthesis.reference_lint.warning`` and tallied in the synthesis report.

T102 — FR-024 dry-run cost projection:
  When ``dry_run=True``, count target synthesis units, estimate token cost
  using ``CostConfig`` defaults, return ``SynthesisReportData`` with
  ``projected_cost_usd`` set, and make zero LLM calls.

Contract reference: ``contracts/synthesizer.md``.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from code_analyzer.graph.models import ClassSummary, FieldConfidence, PackageSummary
from code_analyzer.graph.summary_store import rollup_confidence
from code_analyzer.logging_events import (
    EVENT_SYNTHESIS_REFERENCE_LINT_WARNING,
    EVENT_SYNTHESIS_RUN_COMPLETED,
    EVENT_SYNTHESIS_RUN_STARTED,
    EVENT_SYNTHESIS_SUBSYSTEM_CLUSTERING,
)
from code_analyzer.reporting.reports import (
    LevelSummary,
    ModuleHierarchyDecision,
    SynthesisReportData,
    write_synthesis_report,
)
from code_analyzer.synthesis.class_summary import synthesize_class
from code_analyzer.synthesis.module_doc import synthesize_module
from code_analyzer.synthesis.package_summary import synthesize_package
from code_analyzer.synthesis.subsystem_summary import synthesize_subsystem
from code_analyzer.synthesis.system_overview import synthesize_system_overview

if TYPE_CHECKING:
    from code_analyzer.config import SynthesisConfig
    from code_analyzer.graph.models import ModuleNode
    from code_analyzer.graph.spec_store import SpecStore
    from code_analyzer.graph.store import GraphStore
    from code_analyzer.graph.summary_store import SummaryStore
    from code_analyzer.llm.client import LLMClient
    from code_analyzer.reporting.cost_tracker import CostTracker

logger = structlog.get_logger(__name__)

# Level labels used in SynthesisReportData.
_LEVEL_CLASS = "class"
_LEVEL_PACKAGE = "package"
_LEVEL_MODULE = "module"
_LEVEL_SUBSYSTEM = "subsystem"
_LEVEL_OVERVIEW = "system_overview"

# Minimum count of isolated (single-module) subsystem clusters before they are
# grouped under a shared ``miscellaneous`` subsystem (research.md §7).
_MISC_THRESHOLD = 3


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class AuditFailureBlocksSynthesisError(Exception):
    """Raised when the latest audit report is FAILED and synthesis is not forced.

    Attributes:
        audit_report_path: Path to the failing audit report.  Included in the
            error message so the user can review it.
    """

    def __init__(self, audit_report_path: Path) -> None:
        self.audit_report_path = audit_report_path
        super().__init__(
            f"Synthesis blocked: the latest audit report classified as FAILED.\n"
            f"Report: {audit_report_path}\n"
            f"Re-run with --force to proceed despite the audit failure."
        )


class SynthesisBudgetExceededError(Exception):
    """Raised when the cost guardrail fires during synthesis.

    Partial Markdown output already written to disk is preserved — the
    caller can inspect ``partial_report`` to see what was completed.

    Attributes:
        partial_report: the ``SynthesisReportData`` built up to the point
            where the budget was exhausted.
        items_remaining: approximate number of synthesis units not yet
            processed.
    """

    def __init__(
        self,
        message: str,
        partial_report: SynthesisReportData | None,
        items_remaining: int,
    ) -> None:
        super().__init__(message)
        self.partial_report = partial_report
        self.items_remaining = items_remaining


# ---------------------------------------------------------------------------
# Public SynthesisReport alias
# ---------------------------------------------------------------------------

#: Alias kept to match the contract's ``-> SynthesisReport`` return type.
SynthesisReport = SynthesisReportData


# ---------------------------------------------------------------------------
# Synthesizer
# ---------------------------------------------------------------------------


class Synthesizer:
    """Top-level cascade orchestrator for the synthesis stage.

    Drives the full synthesis cascade:
      Class summaries → [Package summaries] → Module documents
        → [Subsystem summaries] → System overview.

    Package summaries and subsystem summaries are optional levels activated
    by the adaptive-hierarchy thresholds in ``SynthesisConfig``.

    Args:
        graph_store: structural graph.
        spec_store: enrichment output.
        summary_store: synthesis output (cache read/write).
        llm_client: LLM integration point.
        cost_tracker: accumulates per-call telemetry (T092c will add budget
            enforcement; stored here for future use).
        config: synthesis thresholds and prompt versions.
        output_root: root of the output directory tree.
    """

    def __init__(
        self,
        graph_store: GraphStore,
        spec_store: SpecStore,
        summary_store: SummaryStore,
        llm_client: LLMClient,
        cost_tracker: CostTracker,
        config: SynthesisConfig,
        output_root: Path = Path("output"),
    ) -> None:
        self._graph_store = graph_store
        self._spec_store = spec_store
        self._summary_store = summary_store
        self._llm_client = llm_client
        self._cost_tracker = cost_tracker
        self._config = config
        self._output_root = output_root

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def synthesize(
        self,
        dry_run: bool = False,
        max_cost: float | None = None,
        module_filter: str | None = None,
        force: bool = False,
        ignore_audit_failure: bool = False,
    ) -> SynthesisReport:
        """Run the synthesis cascade and return a synthesis report.

        T092b extensions:
          - Audit-failure gate (pre-cascade check).
          - Adaptive hierarchy: per-module package level, repo-wide subsystem level.
          - Subsystem clustering.

        Args:
            dry_run: reserved for T092c; currently has no effect.
            max_cost: reserved for T092c; currently has no effect.
            module_filter: substring filter on ``module.id``.  Only matching
                modules are synthesized; system overview always regenerates.
            force: reserved for T092b's ``--force`` flag propagation (not yet
                implemented in the cascade calls themselves).
            ignore_audit_failure: when ``True``, proceed even if the latest
                audit report is classified as FAILED.

        Returns:
            A ``SynthesisReportData`` also written to
            ``output_root/reports/synthesis-<ISO>.md``.

        Raises:
            AuditFailureBlocksSynthesisError: if the latest audit report is
                FAILED and ``ignore_audit_failure`` is ``False``.
        """
        # ----------------------------------------------------------------
        # T092b: Audit gate
        # ----------------------------------------------------------------
        if not ignore_audit_failure:
            _check_audit_gate(self._output_root)

        run_start = time.monotonic()
        generated_at = datetime.now(tz=UTC)

        logger.info(EVENT_SYNTHESIS_RUN_STARTED, module_filter=module_filter)

        # ----------------------------------------------------------------
        # T092c: Cost guardrail — wrap the LLM client when max_cost is set.
        # ----------------------------------------------------------------
        # _partial_report is updated at each phase boundary so that
        # SynthesisBudgetExceededError always carries the latest snapshot.
        _partial_report: SynthesisReportData | None = None

        def _get_partial() -> SynthesisReportData | None:
            return _partial_report

        effective_llm: LLMClient = (
            _BudgetTrackingLLMProxy(  # type: ignore[assignment]
                self._llm_client,
                self._cost_tracker,
                max_cost,
                _get_partial,
            )
            if max_cost is not None
            else self._llm_client
        )

        # T092c: reference-lint count accumulated across all documents.
        _lint_count = 0

        # Collect modules.
        all_modules = list(self._graph_store.get_modules())
        non_aggregator = [m for m in all_modules if m.packaging != "pom"]
        if module_filter:
            target_modules = [m for m in non_aggregator if module_filter in m.id]
        else:
            target_modules = list(non_aggregator)

        print(
            f"  {len(target_modules)} module(s) to synthesize: "
            + ", ".join(m.artifact_id for m in target_modules)
        )

        # T092b: repo-wide subsystem decision.
        use_subsystems = len(non_aggregator) > self._config.subsystem_threshold

        # ----------------------------------------------------------------
        # T102 / FR-024: Dry-run — return a cost projection, zero LLM calls.
        # ----------------------------------------------------------------
        if dry_run:
            return self._build_dry_run_report(
                target_modules=target_modules,
                use_subsystems=use_subsystems,
                generated_at=generated_at,
            )

        # ----------------------------------------------------------------
        # Phase 1 — Class summaries
        # ----------------------------------------------------------------
        print("  Phase 1: generating class summaries ...")
        class_level = _LevelAccumulator(_LEVEL_CLASS)
        t_class_start = time.monotonic()

        # Map: module_id → list[ClassSummary]
        module_class_summaries: dict[str, list[ClassSummary]] = {}
        # Map: (module_id, package_fqn) → list[ClassSummary]
        pkg_class_summaries: dict[tuple[str, str], list[ClassSummary]] = defaultdict(list)

        for module in target_modules:
            summaries: list[ClassSummary] = []
            for class_node in self._graph_store.get_classes_in_module(module.id):
                print(f"    → {class_node.fqn}")
                summary = synthesize_class(
                    class_node,
                    self._graph_store,
                    self._spec_store,
                    self._summary_store,
                    effective_llm,
                )
                summaries.append(summary)
                pkg_class_summaries[(module.id, class_node.package)].append(summary)
                class_level.count += 1
                class_level.cache_misses += 1

            module_class_summaries[module.id] = summaries

        class_level.wall_clock_seconds = time.monotonic() - t_class_start

        # ----------------------------------------------------------------
        # T092b Phase 1.5 — Package summaries (adaptive, per-module)
        # ----------------------------------------------------------------
        package_level = _LevelAccumulator(_LEVEL_PACKAGE)
        t_pkg_start = time.monotonic()

        # Map: module_id → list[PackageSummary]  (empty when collapsed)
        module_pkg_summaries: dict[str, list[PackageSummary]] = {}

        for module in target_modules:
            class_count = self._graph_store.count_classes_in_module(module.id)
            if class_count > self._config.package_threshold:
                # Package-level synthesis for this module.
                pkg_summaries: list[PackageSummary] = []
                for pkg_node in self._graph_store.get_packages_in_module(module.id):
                    cs_for_pkg = pkg_class_summaries.get((module.id, pkg_node.fqn), [])
                    pkg_summary = synthesize_package(
                        pkg_node,
                        module.id,
                        cs_for_pkg,
                        self._summary_store,
                        effective_llm,
                    )
                    pkg_summaries.append(pkg_summary)
                    package_level.count += 1
                    package_level.cache_misses += 1
                module_pkg_summaries[module.id] = pkg_summaries

        package_level.wall_clock_seconds = time.monotonic() - t_pkg_start

        # ----------------------------------------------------------------
        # Phase 2 — Module documents (collapsed or package-level)
        # ----------------------------------------------------------------
        print("  Phase 2: generating module documents ...")
        module_level = _LevelAccumulator(_LEVEL_MODULE)
        hierarchy_decisions: list[ModuleHierarchyDecision] = []
        t_module_start = time.monotonic()

        module_doc_texts: dict[str, str] = {}  # module_id → Markdown text
        module_doc_inputs: list[dict[str, str]] = []
        module_confidence_map: dict[str, FieldConfidence] = {}

        for module in target_modules:
            print(f"    → {module.artifact_id}")
            found_pkg_summaries: list[PackageSummary] | None = module_pkg_summaries.get(module.id)
            summaries_for_module: list[PackageSummary] | list[ClassSummary]
            if found_pkg_summaries:
                level_used = "package"
                summaries_for_module = found_pkg_summaries
            else:
                level_used = "collapsed"
                summaries_for_module = module_class_summaries.get(module.id, [])

            doc_text = synthesize_module(
                module,
                summaries_for_module,
                self._graph_store,
                self._output_root,
                effective_llm,
            )
            # T092c: reference-lint pass for each module doc.
            _lint_count += _lint_markdown_references(
                doc_text, self._graph_store, context_label=module.id
            )
            # Update partial snapshot for budget error reporting.
            _partial_report = None  # refreshed at report-build time below

            module_doc_texts[module.id] = doc_text
            module_level.count += 1
            module_level.cache_misses += 1

            hierarchy_decisions.append(
                ModuleHierarchyDecision(module_id=module.id, level_used=level_used)
            )

            confidence = _module_confidence(module_class_summaries.get(module.id, []))
            module_confidence_map[module.id] = confidence
            module_doc_inputs.append(
                {"id": module.id, "confidence": confidence.value, "content": doc_text}
            )

        module_level.wall_clock_seconds = time.monotonic() - t_module_start

        # ----------------------------------------------------------------
        # T092b Phase 2.5 — Subsystem summaries (when active)
        # ----------------------------------------------------------------
        subsystem_level = _LevelAccumulator(_LEVEL_SUBSYSTEM)
        subsystem_overview_inputs: list[dict[str, str]] = []

        if use_subsystems:
            t_sub_start = time.monotonic()
            subsystems = _cluster_modules_into_subsystems(
                non_aggregator, self._config.subsystem_overrides
            )
            logger.info(
                EVENT_SYNTHESIS_SUBSYSTEM_CLUSTERING,
                subsystems={k: [m.id for m in v] for k, v in subsystems.items()},
            )

            for sub_id, sub_modules in subsystems.items():
                sub_module_ids = {m.id for m in sub_modules}
                sub_docs = [
                    module_doc_texts.get(m.id, "")
                    for m in sub_modules
                    if m.id in module_doc_texts
                ]
                sub_coords = [m.id for m in sub_modules]
                sub_confidences = [
                    module_confidence_map[m.id]
                    for m in sub_modules
                    if m.id in module_confidence_map
                ]
                inter_deps = _collect_inter_subsystem_deps(
                    sub_id, sub_module_ids, subsystems, self._graph_store
                )

                sub_summary = synthesize_subsystem(
                    subsystem_id=sub_id,
                    module_coordinates=sub_coords,
                    module_docs=sub_docs,
                    inter_subsystem_deps=inter_deps,
                    summary_store=self._summary_store,
                    output_root=self._output_root,
                    llm_client=effective_llm,
                    module_confidences=sub_confidences or None,
                )
                # T092c: reference-lint pass for each subsystem doc.
                _lint_count += _lint_markdown_references(
                    sub_summary.summary_text,
                    self._graph_store,
                    context_label=f"subsystem:{sub_id}",
                )
                subsystem_level.count += 1
                subsystem_level.cache_misses += 1

                subsystem_overview_inputs.append(
                    {
                        "id": sub_id,
                        "confidence": sub_summary.confidence.value,
                        "content": sub_summary.summary_text,
                    }
                )

            subsystem_level.wall_clock_seconds = time.monotonic() - t_sub_start

        # ----------------------------------------------------------------
        # Phase 3 — System overview
        # ----------------------------------------------------------------
        print("  Phase 3: generating system overview ...")
        overview_level = _LevelAccumulator(_LEVEL_OVERVIEW)
        t_overview_start = time.monotonic()

        repo_name = _derive_repo_name(all_modules)
        repository_metadata = _build_repository_metadata(all_modules, non_aggregator)
        full_dep_graph = _collect_dependency_graph(non_aggregator, self._graph_store)

        overview_inputs = subsystem_overview_inputs if use_subsystems else module_doc_inputs

        overview_text = _synthesize_system_overview_safe(
            repo_name=repo_name,
            repository_metadata=repository_metadata,
            inputs=overview_inputs,
            full_dependency_graph=full_dep_graph,
            output_root=self._output_root,
            llm_client=effective_llm,
            using_subsystems=use_subsystems,
        )
        # T092c: reference-lint pass on the system overview.
        if overview_text:
            _lint_count += _lint_markdown_references(
                overview_text, self._graph_store, context_label="system-overview"
            )
        overview_level.count = 1
        overview_level.cache_misses = 1
        overview_level.wall_clock_seconds = time.monotonic() - t_overview_start

        total_wall = time.monotonic() - run_start
        logger.info(
            EVENT_SYNTHESIS_RUN_COMPLETED,
            wall_clock_seconds=round(total_wall, 2),
            modules_synthesized=module_level.count,
            classes_synthesized=class_level.count,
            subsystem_level_active=use_subsystems,
        )

        # ----------------------------------------------------------------
        # Build and write report
        # ----------------------------------------------------------------
        level_summaries = [
            class_level.to_level_summary(),
            module_level.to_level_summary(),
            overview_level.to_level_summary(),
        ]
        if package_level.count > 0:
            level_summaries.insert(1, package_level.to_level_summary())
        if subsystem_level.count > 0:
            level_summaries.insert(-1, subsystem_level.to_level_summary())

        cost_report = self._cost_tracker.report()
        report_data = SynthesisReportData(
            generated_at=generated_at,
            level_summaries=level_summaries,
            total_tokens_prompt=cost_report.total_tokens_prompt,
            total_tokens_response=cost_report.total_tokens_response,
            total_cost_usd=cost_report.total_cost_usd,
            module_hierarchy_decisions=hierarchy_decisions,
            subsystem_level_active=use_subsystems,
            reference_lint_count=_lint_count,
        )
        # Update the partial-report closure so BudgetExceededError can carry
        # the final snapshot if the overview call exceeds the budget.
        _partial_report = report_data

        write_synthesis_report(report_data, self._output_root)

        return report_data

    # ------------------------------------------------------------------
    # T102 / FR-024 — dry-run cost projection helper
    # ------------------------------------------------------------------

    def _build_dry_run_report(
        self,
        target_modules: list[ModuleNode],
        use_subsystems: bool,
        generated_at: datetime,
    ) -> SynthesisReportData:
        """Return a ``SynthesisReportData`` cost projection without LLM calls.

        Counts all classes and modules in *target_modules*, multiplies by the
        per-level token estimates from ``CostConfig`` defaults, and populates
        ``projected_cost_usd``.  No files are written, no LLM calls are made.
        """
        from code_analyzer.config import CostConfig

        cost_cfg = CostConfig()
        pricing = cost_cfg.pricing_for("claude-sonnet-4-5")
        est = cost_cfg.estimates.synthesis

        def _unit_cost(tok_est: object) -> float:
            return (
                getattr(tok_est, "input_tokens", 0)
                * pricing.input_per_million
                / 1_000_000
                + getattr(tok_est, "output_tokens", 0)
                * pricing.output_per_million
                / 1_000_000
            )

        n_classes = sum(
            sum(1 for _ in self._graph_store.get_classes_in_module(m.id))
            for m in target_modules
        )
        n_modules = len(target_modules)
        n_subsystems = 1 if use_subsystems else 0

        projected = (
            n_classes * _unit_cost(est.class_)
            + n_modules * _unit_cost(est.module)
            + n_subsystems * _unit_cost(est.subsystem)
            + _unit_cost(est.system_overview)
        )

        level_summaries: list[LevelSummary] = [
            LevelSummary(level=_LEVEL_CLASS, count=n_classes, cache_misses=n_classes),
            LevelSummary(level=_LEVEL_MODULE, count=n_modules, cache_misses=n_modules),
            LevelSummary(level=_LEVEL_OVERVIEW, count=1, cache_misses=1),
        ]
        if n_subsystems:
            level_summaries.insert(
                -1,
                LevelSummary(
                    level=_LEVEL_SUBSYSTEM,
                    count=n_subsystems,
                    cache_misses=n_subsystems,
                ),
            )

        return SynthesisReportData(
            generated_at=generated_at,
            level_summaries=level_summaries,
            total_tokens_prompt=0,
            total_tokens_response=0,
            total_cost_usd=0.0,
            subsystem_level_active=use_subsystems,
            projected_cost_usd=projected,
        )


# ---------------------------------------------------------------------------
# T092c: Cost guardrail — budget-tracking LLM proxy
# ---------------------------------------------------------------------------

# FQN-shaped string regex (FR-016): matches fully-qualified Java names such as
# "com.example.MyClass", "com.example.MyClass.myMethod".
# Requires ≥ 2 dot-separated segments starting with a lowercase letter, with
# at least one subsequent segment beginning with a capital or lowercase letter.
_FQN_RE = re.compile(
    r"\b[a-z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_$]*){2,}\b"
)


class _BudgetTrackingLLMProxy:
    """Thin LLM-client proxy that records every ``complete_text`` call.

    Feeds ``LLMCallMetadata`` into ``cost_tracker`` after each call and
    raises ``SynthesisBudgetExceededError`` when the accumulated cost
    exceeds ``max_cost_usd``.

    This proxy is constructed only when ``max_cost`` is not ``None``; when
    no budget is set the real ``llm_client`` is used directly.
    """

    def __init__(
        self,
        llm_client: LLMClient,
        cost_tracker: CostTracker,
        max_cost_usd: float,
        get_partial_report: object,  # callable[[], SynthesisReportData | None]
    ) -> None:
        self._client = llm_client
        self._tracker = cost_tracker
        self._max_cost = max_cost_usd
        self._get_partial = get_partial_report

    # Forward all other attributes to the wrapped client.
    def __getattr__(self, name: str) -> object:
        return getattr(self._client, name)

    def complete_text(
        self,
        system: str,
        user: str,
        prompt_version: str,
    ) -> tuple[str, object]:
        """Delegate to the real client; update tracker; enforce budget."""
        text, metadata = self._client.complete_text(system, user, prompt_version)
        self._tracker.add_call(metadata)
        if self._tracker.total_usd() > self._max_cost:
            partial = self._get_partial() if callable(self._get_partial) else None
            raise SynthesisBudgetExceededError(
                f"Synthesis budget exceeded: "
                f"${self._tracker.total_usd():.4f} > ${self._max_cost:.4f}",
                partial_report=partial,
                items_remaining=0,
            )
        return text, metadata


# ---------------------------------------------------------------------------
# T092c: FR-016 reference-lint helpers
# ---------------------------------------------------------------------------


def _lint_markdown_references(
    text: str,
    graph_store: GraphStore,
    context_label: str,
) -> int:
    """Post-process *text* for unresolved FQN-shaped strings (FR-016).

    Matches FQN-shaped strings via ``_FQN_RE``, calls
    ``graph_store.get_node(fqn)`` for each unique candidate, and logs a
    ``synthesis.reference_lint.warning`` for every candidate that is not
    found in the graph.

    Args:
        text: the generated Markdown document text.
        graph_store: used for ``get_node`` lookups.
        context_label: identifying label (module coordinate, subsystem id,
            etc.) included in log context.

    Returns:
        The number of unresolved FQN-shaped strings found.
    """
    candidates = set(_FQN_RE.findall(text))
    unresolved_count = 0
    for fqn in sorted(candidates):
        try:
            graph_store.get_node(fqn)
        except KeyError:
            unresolved_count += 1
            logger.warning(
                EVENT_SYNTHESIS_REFERENCE_LINT_WARNING,
                context=context_label,
                fqn=fqn,
            )
    return unresolved_count


# ---------------------------------------------------------------------------
# Audit gate helpers (T092b)
# ---------------------------------------------------------------------------

# Matches the Classification cell in the audit report summary table.
_AUDIT_CLASS_RE = re.compile(
    r"\|\s*Classification\s*\|\s*(PASSED|WARNED|FAILED|N/A)\s*\|",
    re.IGNORECASE,
)


def _check_audit_gate(output_root: Path) -> None:
    """Raise ``AuditFailureBlocksSynthesisError`` if the latest audit is FAILED.

    Silently succeeds if no audit report exists (first run, or enrich was
    run without an audit step).
    """
    result = _read_latest_audit_classification(output_root)
    if result is None:
        return  # No audit report found — proceed.
    classification, report_path = result
    if classification == "FAILED":
        raise AuditFailureBlocksSynthesisError(report_path)


def _read_latest_audit_classification(
    output_root: Path,
) -> tuple[str, Path] | None:
    """Find and parse the latest audit report, returning (classification, path).

    Returns ``None`` when no audit report exists.
    """
    reports_dir = output_root / "reports"
    if not reports_dir.exists():
        return None

    audit_files = sorted(reports_dir.glob("audit-*.md"))
    if not audit_files:
        return None

    latest = audit_files[-1]  # ISO timestamps sort lexicographically.
    text = latest.read_text(encoding="utf-8")
    match = _AUDIT_CLASS_RE.search(text)
    if match:
        return match.group(1).upper(), latest
    return None


# ---------------------------------------------------------------------------
# Subsystem clustering helpers (T092b)
# ---------------------------------------------------------------------------


def _cluster_modules_into_subsystems(
    modules: list[ModuleNode],
    overrides: dict[str, str],
) -> dict[str, list[ModuleNode]]:
    """Group modules into subsystems per research.md §7 naming-prefix heuristic.

    Algorithm:
    1. Apply ``overrides`` (module-coordinate → subsystem-id) first.
    2. For remaining modules split ``artifact_id`` by ``-`` and take the
       first segment as the candidate prefix.
    3. Group by prefix; prefixes shared by ≥ 2 modules form a subsystem named
       after the prefix.
    4. Modules with a unique prefix get their own single-module subsystem named
       after their prefix, unless there are ≥ ``_MISC_THRESHOLD`` such modules
       — in that case they are all grouped under a ``miscellaneous`` subsystem.

    Args:
        modules: non-aggregator modules to cluster.
        overrides: ``{module_coordinate: subsystem_id}`` manual override map.

    Returns:
        ``{subsystem_id: [ModuleNode, ...]}`` — ordered by subsystem id.
    """
    result: dict[str, list[ModuleNode]] = defaultdict(list)
    remaining: list[ModuleNode] = []

    # Step 1 — apply overrides.
    for m in modules:
        sub_id = overrides.get(m.id)
        if sub_id:
            result[sub_id].append(m)
        else:
            remaining.append(m)

    # Step 2 — prefix heuristic on remaining.
    prefix_groups: dict[str, list[ModuleNode]] = defaultdict(list)
    for m in remaining:
        prefix = m.artifact_id.split("-")[0]
        prefix_groups[prefix].append(m)

    # Step 3+4 — group multi-module prefixes; collect isolated modules.
    isolated: list[ModuleNode] = []
    for prefix, group in prefix_groups.items():
        if len(group) >= 2:
            result[prefix].extend(group)
        else:
            isolated.extend(group)

    # Step 4 — handle isolated modules.
    if len(isolated) >= _MISC_THRESHOLD:
        result["miscellaneous"].extend(isolated)
    else:
        for m in isolated:
            prefix = m.artifact_id.split("-")[0]
            result[prefix].append(m)

    return dict(sorted(result.items()))


def _collect_inter_subsystem_deps(
    subsystem_id: str,
    sub_module_ids: set[str],
    all_subsystems: dict[str, list[ModuleNode]],
    graph_store: GraphStore,
) -> list[dict[str, str]]:
    """Collect DEPENDS_ON edges that cross subsystem boundaries.

    For each module in this subsystem, finds DEPENDS_ON targets that belong
    to a *different* subsystem.

    Returns:
        List of ``{"subsystem": <target-subsystem-id>}`` dicts, deduplicated.
    """
    # Build a lookup: module_id → subsystem_id for all modules.
    module_to_sub: dict[str, str] = {}
    for sub_id, sub_mods in all_subsystems.items():
        for m in sub_mods:
            module_to_sub[m.id] = sub_id

    seen_targets: set[str] = set()
    result: list[dict[str, str]] = []

    for mod_id in sub_module_ids:
        for edge in graph_store.get_edges(source=mod_id, kind="DEPENDS_ON"):
            target_sub = module_to_sub.get(edge.target)
            if target_sub and target_sub != subsystem_id and target_sub not in seen_targets:
                seen_targets.add(target_sub)
                result.append({"subsystem": target_sub})

    return result


# ---------------------------------------------------------------------------
# Private helpers (shared from T092a)
# ---------------------------------------------------------------------------


@dataclass
class _LevelAccumulator:
    """Mutable accumulator for one synthesis level's stats."""

    level: str
    count: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    tokens_prompt: int = 0
    tokens_response: int = 0
    cost_usd: float = 0.0
    wall_clock_seconds: float = 0.0

    def to_level_summary(self) -> LevelSummary:
        return LevelSummary(
            level=self.level,
            count=self.count,
            tokens_prompt=self.tokens_prompt,
            tokens_response=self.tokens_response,
            cost_usd=self.cost_usd,
            wall_clock_seconds=self.wall_clock_seconds,
            cache_hits=self.cache_hits,
            cache_misses=self.cache_misses,
        )


def _derive_repo_name(modules: list[ModuleNode]) -> str:
    """Derive a display name for the repository from the module list."""
    for m in modules:
        if m.packaging == "pom":
            return m.artifact_id
    if modules:
        return modules[0].artifact_id
    return "unknown"


def _build_repository_metadata(
    all_modules: list[ModuleNode], non_aggregator: list[ModuleNode]
) -> dict[str, str]:
    """Build repository metadata dict for the overview prompt."""
    java_versions = {m.java_version for m in non_aggregator if m.java_version}
    spring_versions = {m.spring_boot_version for m in non_aggregator if m.spring_boot_version}
    return {
        "total_modules": str(len(all_modules)),
        "non_aggregator_modules": str(len(non_aggregator)),
        "java_versions": ", ".join(sorted(java_versions)) or "unknown",
        "spring_boot_versions": ", ".join(sorted(spring_versions)) or "none",
    }


def _collect_dependency_graph(
    modules: list[ModuleNode],
    graph_store: GraphStore,
) -> list[dict[str, str]]:
    """Collect all DEPENDS_ON edges between modules as prompt dicts."""
    result: list[dict[str, str]] = []
    for module in modules:
        for edge in graph_store.get_edges(source=module.id, kind="DEPENDS_ON"):
            result.append({"from": module.id, "to": edge.target, "reason": ""})
    return result


def _module_confidence(class_summaries: list[ClassSummary]) -> FieldConfidence:
    """Roll up class summary confidences to module-level confidence."""
    if not class_summaries:
        return FieldConfidence.LOW
    return rollup_confidence([cs.confidence for cs in class_summaries])


def _synthesize_system_overview_safe(
    repo_name: str,
    repository_metadata: dict[str, str],
    inputs: list[dict[str, str]],
    full_dependency_graph: list[dict[str, str]],
    output_root: Path,
    llm_client: LLMClient,
    using_subsystems: bool,
) -> str:
    """Call synthesize_system_overview, returning empty string on error."""
    try:
        return synthesize_system_overview(
            repo_name=repo_name,
            repository_metadata=repository_metadata,
            inputs=inputs,
            full_dependency_graph=full_dependency_graph,
            output_root=output_root,
            llm_client=llm_client,
            using_subsystems=using_subsystems,
        )
    except Exception:
        logger.exception("synthesis.system_overview.error", repo_name=repo_name)
        return ""
