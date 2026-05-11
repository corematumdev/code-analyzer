"""Scanner stage orchestrator — coordinates the 10-step scan workflow.

Implements the ``Scanner`` class and the ``VerificationReport`` Pydantic model
described in ``contracts/scanner.md``.

10-step workflow
----------------
1.  Reactor discovery — ``scanner/maven.py``
2.  Compile — ``scanner/compile.py`` per non-aggregator module
3.  jQAssistant scan — ``scanner/jqassistant.py`` per successfully-compiled module
4.  Cypher queries — seven queries via the open session
5.  Translation — ``scanner/translator.py``
6.  Source loading — ``scanner/source_loader.py`` per non-aggregator module
7.  Generated-method detection — ``scanner/generated_detector.py``
8.  Trivial-method detection — ``scanner/trivial_detector.py``
9.  Graph write — ``GraphStore.write_node`` / ``write_edge`` + ``commit``
10. Verification report — written to ``output/reports/scan-<ISO>.md``

Error handling
--------------
* Setup failures (project not found, Maven/jQAssistant binary missing) are raised
  immediately — the caller must handle them.
* Per-module failures (compile, jQAssistant scan, encoding errors) are recorded in
  the verification report without aborting the run (Constitution Principle X).
"""

from __future__ import annotations

import contextlib
import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog
from pydantic import BaseModel, ConfigDict, Field

from code_analyzer.graph.models import ClassNode, MethodNode, ModuleNode
from code_analyzer.graph.store import EdgeAlreadyExistsError, NodeAlreadyExistsError
from code_analyzer.logging_events import (
    EVENT_ERROR_SCAN_JQASSISTANT,
    EVENT_SCAN_GENERATED_DETECTOR_COMPLETED,
    EVENT_SCAN_REACTOR_DISCOVERED,
    EVENT_SCAN_TRIVIAL_DETECTOR_COMPLETED,
)
from code_analyzer.scanner.compile import compile_modules
from code_analyzer.scanner.cypher_queries import (
    QUERY_ANNOTATION_ATTRIBUTE_VALUES,
    QUERY_CLASSES_WITH_ANNOTATIONS,
    QUERY_FIELD_ACCESSES,
    QUERY_INHERITANCE_AND_INTERFACES,
    QUERY_METHOD_ANNOTATION_ATTRIBUTES,
    QUERY_METHOD_INVOCATIONS,
    QUERY_METHODS_WITH_DETAILS,
)
from code_analyzer.scanner.generated_detector import (
    classify_method as classify_generated,
)
from code_analyzer.scanner.jqassistant import (
    JqassistantSession,
)
from code_analyzer.scanner.maven import (
    ProjectNotFoundError,
    discover_reactor_full,
)
from code_analyzer.scanner.source_loader import load_module_sources
from code_analyzer.scanner.translator import Translator
from code_analyzer.scanner.trivial_detector import classify_method as classify_trivial

if TYPE_CHECKING:
    from code_analyzer.config import ScanConfig
    from code_analyzer.graph.source_store import SourceStore
    from code_analyzer.graph.store import GraphStore

logger = structlog.get_logger(__name__)

# Supported Java versions — modules outside this set trigger a G-2 warning.
_SUPPORTED_JAVA: frozenset[str] = frozenset({"17", "21"})
# Supported Spring Boot major version strings — "2" or "3".
_SUPPORTED_SB_MAJOR: frozenset[str] = frozenset({"2", "3"})


# ---------------------------------------------------------------------------
# VerificationReport sub-models (FR-033 / contracts/scanner.md §Verification report)
# ---------------------------------------------------------------------------


class ModuleBreakdown(BaseModel):
    """Per-module statistics for the verification report §2."""

    model_config = ConfigDict(frozen=True)

    module_id: str
    packaging: str
    class_count: int
    stereotype_counts: dict[str, int] = Field(default_factory=dict)
    method_count: int
    generated_method_counts: dict[str, int] = Field(default_factory=dict)
    trivial_method_counts: dict[str, int] = Field(default_factory=dict)


class CompileFailure(BaseModel):
    """A module that failed ``mvn compile`` (verification report §3)."""

    model_config = ConfigDict(frozen=True)

    module_id: str
    reason: str  # trimmed Maven output tail


class Finding(BaseModel):
    """An edge case that produced incomplete data (verification report §4).

    Kinds: ``"encoding_error"``, ``"jqassistant_scan_failure"``,
    ``"missing_line_range"``, ``"orphaned_class"``.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    module_id: str | None = None
    entity: str | None = None  # class FQN, method id, or file path
    description: str


class VersionWarning(BaseModel):
    """A module whose Java/Spring Boot version is outside the supported set (§5)."""

    model_config = ConfigDict(frozen=True)

    module_id: str
    java_version: str | None = None
    spring_boot_version: str | None = None
    message: str


class VerificationReport(BaseModel):
    """Full verification report produced by ``Scanner.scan`` (FR-033).

    Written to ``output/reports/scan-<ISO>.md`` and also returned to the
    caller so the CLI can render it.
    """

    model_config = ConfigDict(frozen=True)

    scan_timestamp: str  # ISO-8601 compact (e.g. "20260504T142300")
    project_path: str

    # --- §1 Summary ---
    total_modules: int
    total_classes: int
    total_methods: int
    total_edges: int
    edges_by_kind: dict[str, int]
    source_files_written: int

    # --- §2 Per-module breakdown ---
    module_breakdown: tuple[ModuleBreakdown, ...] = ()

    # --- §3 Compile failures ---
    compile_failures: tuple[CompileFailure, ...] = ()

    # --- §4 Findings ---
    findings: tuple[Finding, ...] = ()

    # --- §5 Version warnings ---
    version_warnings: tuple[VersionWarning, ...] = ()

    # Path where the Markdown report was written (None if write failed).
    report_path: str | None = None


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------


class Scanner:
    """Orchestrates the 10-step scan workflow.

    Parameters
    ----------
    graph_store:
        The ``GraphStore`` backend (JGF or Neo4j) that accumulates the
        structural graph.
    source_store:
        The ``SourceStore`` backend for raw Java source files.
    config:
        ``ScanConfig`` with timeouts and jQAssistant settings.
    """

    def __init__(
        self,
        graph_store: GraphStore,
        source_store: SourceStore,
        config: ScanConfig,
    ) -> None:
        self._graph_store = graph_store
        self._source_store = source_store
        self._config = config

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def scan(
        self,
        project_path: Path,
        *,
        reset: bool = False,
        module_filter: str | None = None,
    ) -> VerificationReport:
        """Run the full 10-step scan and return a ``VerificationReport``.

        Parameters
        ----------
        project_path:
            Absolute path to the Maven project root (directory containing
            the root ``pom.xml``).
        reset:
            When ``True``, clears the graph store and the jQAssistant
            embedded store before scanning.
        module_filter:
            Optional substring.  When set, only modules whose ``id``
            (``groupId:artifactId:version``) contains this string are
            compiled, scanned, and source-loaded.  All modules are still
            written to the graph for structural completeness.

        Raises
        ------
        ProjectNotFoundError:
            *project_path* does not exist.
        MavenStructureError:
            Root ``pom.xml`` is missing.
        MavenBinaryNotFoundError:
            ``mvn`` is not on PATH.
        JqassistantBinaryNotFoundError:
            jQAssistant binary is not on PATH.
        """
        timestamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")

        # --- Guard: project path must exist ---
        if not project_path.exists():
            raise ProjectNotFoundError(
                f"Project path does not exist: {project_path}"
            )

        # --- Optional store reset ---
        if reset:
            self._graph_store.reset()

        # ----------------------------------------------------------------
        # Step 1 — Reactor discovery
        # ----------------------------------------------------------------
        reactor_info = discover_reactor_full(
            project_path,
            timeout_seconds=self._config.maven_timeout_seconds,
        )
        modules: list[ModuleNode] = reactor_info.modules
        depends_on_edges = reactor_info.depends_on_edges

        logger.info(
            EVENT_SCAN_REACTOR_DISCOVERED,
            module_count=len(modules),
            project_path=str(project_path),
        )

        non_agg_modules = [m for m in modules if m.packaging != "pom"]
        print(
            f"  Discovered {len(modules)} module(s) "
            f"({len(non_agg_modules)} non-aggregator): "
            + ", ".join(m.artifact_id for m in non_agg_modules)
        )

        # ----------------------------------------------------------------
        # Step 2 — Compile
        # ----------------------------------------------------------------
        print(f"  Compiling {len(non_agg_modules)} module(s) with Maven ...")
        compile_results = compile_modules(
            modules,
            project_path,
            timeout_seconds=self._config.maven_timeout_seconds,
        )

        failed_module_ids: set[str] = {
            r.module.id for r in compile_results if not r.succeeded
        }
        compile_failures = [
            CompileFailure(
                module_id=r.module.id,
                reason=r.output[-800:] if r.output else "unknown",
            )
            for r in compile_results
            if not r.succeeded
        ]

        # ----------------------------------------------------------------
        # Steps 3 & 4 — jQAssistant scan + Cypher queries
        # ----------------------------------------------------------------
        jqa_findings: list[Finding] = []
        query_results: dict[str, list[dict[str, Any]]] = {}

        # Modules eligible for jQAssistant scanning.
        # Apply the optional module_filter (CLI --module substring).
        scannable = [
            m for m in modules
            if m.packaging != "pom"
            and m.id not in failed_module_ids
            and (module_filter is None or module_filter in m.id)
        ]

        if scannable:
            print(f"  Running jQAssistant on {len(scannable)} module(s) ...")
            with JqassistantSession(self._config.jqassistant) as session:
                if reset:
                    try:
                        session.reset_store()
                    except Exception as exc:  # noqa: BLE001 -- reset failure is non-fatal; scan proceeds with potentially stale data
                        logger.warning(
                            EVENT_ERROR_SCAN_JQASSISTANT,
                            warning="Failed to reset jQAssistant store; proceeding",
                            error=str(exc),
                        )

                # Step 3: Scan each module.
                for module in scannable:
                    print(f"    → Scanning {module.artifact_id} ...")
                    classes_dir = (
                        project_path / module.relative_path / "target" / "classes"
                    )
                    scan_result = session.scan_module(module, classes_dir)
                    if not scan_result.succeeded:
                        jqa_findings.append(
                            Finding(
                                kind="jqassistant_scan_failure",
                                module_id=module.id,
                                entity=str(classes_dir),
                                description=scan_result.error or "scan failed",
                            )
                        )

                # Step 4: Run all 7 Cypher queries.
                query_results["q1"] = session.query(QUERY_CLASSES_WITH_ANNOTATIONS)
                query_results["q2"] = session.query(QUERY_METHODS_WITH_DETAILS)
                query_results["q3"] = session.query(QUERY_METHOD_INVOCATIONS)
                query_results["q4"] = session.query(QUERY_FIELD_ACCESSES)
                query_results["q5"] = session.query(QUERY_INHERITANCE_AND_INTERFACES)
                query_results["q6"] = session.query(QUERY_ANNOTATION_ATTRIBUTE_VALUES)
                query_results["q7"] = session.query(QUERY_METHOD_ANNOTATION_ATTRIBUTES)
        else:
            # No modules to scan — produce empty results.
            for key in ("q1", "q2", "q3", "q4", "q5", "q6", "q7"):
                query_results[key] = []

        # ----------------------------------------------------------------
        # Step 5 — Translation
        # ----------------------------------------------------------------
        translator = Translator(modules)
        translation = translator.translate(
            classes_rows=query_results["q1"],
            methods_rows=query_results["q2"],
            invocations_rows=query_results["q3"],
            field_access_rows=query_results["q4"],
            inheritance_rows=query_results["q5"],
            annotation_attr_rows=query_results["q6"],
            method_annotation_attr_rows=query_results["q7"],
            module_depends_on=depends_on_edges,
        )

        # ----------------------------------------------------------------
        # Step 6 — Source loading + ClassNode source_hash update
        # ----------------------------------------------------------------
        source_findings: list[Finding] = []
        all_class_hashes: dict[str, str] = {}  # class FQN → SHA-256

        for module in modules:
            if module.packaging == "pom":
                continue
            # Honour module_filter for source loading too.
            if module_filter is not None and module_filter not in module.id:
                continue
            load_result = load_module_sources(module, project_path, self._source_store)
            all_class_hashes.update(load_result.class_source_hashes)
            for rel_path, error_msg in load_result.encoding_errors:
                source_findings.append(
                    Finding(
                        kind="encoding_error",
                        module_id=module.id,
                        entity=rel_path,
                        description=error_msg,
                    )
                )

        # Rebuild ClassNode list with populated source_hash values.
        updated_classes: list[ClassNode] = []
        for cls in translation.classes:
            new_hash = all_class_hashes.get(cls.fqn)
            if new_hash is not None:
                updated_classes.append(cls.model_copy(update={"source_hash": new_hash}))
            else:
                updated_classes.append(cls)

        class_map: dict[str, ClassNode] = {cls.fqn: cls for cls in updated_classes}

        # ----------------------------------------------------------------
        # Step 7 — Generated-method detection
        # ----------------------------------------------------------------
        generated_count = 0
        updated_methods: list[MethodNode] = []
        for method in translation.methods:
            class_node = class_map.get(method.class_fqn)
            if class_node is None:
                updated_methods.append(method)
                continue
            is_gen, generated_by = classify_generated(
                class_node,
                method,
                list(method.annotations),
            )
            if is_gen:
                updated_methods.append(
                    method.model_copy(
                        update={
                            "is_generated": True,
                            "generated_by": generated_by,
                        }
                    )
                )
                generated_count += 1
            else:
                updated_methods.append(method)

        logger.info(
            EVENT_SCAN_GENERATED_DETECTOR_COMPLETED,
            methods_total=len(updated_methods),
            methods_generated=generated_count,
        )

        # ----------------------------------------------------------------
        # Step 8 — Trivial-method detection
        # ----------------------------------------------------------------
        trivial_count = 0
        final_methods: list[MethodNode] = []
        for method in updated_methods:
            if method.is_generated:
                final_methods.append(method)
                continue
            class_node = class_map.get(method.class_fqn)
            if class_node is None:
                final_methods.append(method)
                continue
            is_trivial, trivial_reason = classify_trivial(
                class_node,
                method,
                self._source_store,
            )
            if is_trivial:
                final_methods.append(
                    method.model_copy(
                        update={
                            "is_trivial": True,
                            "trivial_reason": trivial_reason,
                        }
                    )
                )
                trivial_count += 1
            else:
                final_methods.append(method)

        logger.info(
            EVENT_SCAN_TRIVIAL_DETECTOR_COMPLETED,
            methods_total=len(final_methods),
            methods_trivial=trivial_count,
        )

        # ----------------------------------------------------------------
        # Step 9 — Graph write
        # ----------------------------------------------------------------
        all_edges = list(translation.edges)
        print(
            f"  Writing graph: {len(updated_classes)} classes, "
            f"{len(final_methods)} methods, {len(all_edges)} edges ..."
        )

        for module in modules:
            _safe_write_node(self._graph_store, module)
        for package in translation.packages:
            _safe_write_node(self._graph_store, package)
        for cls in updated_classes:
            _safe_write_node(self._graph_store, cls)
        for method in final_methods:
            _safe_write_node(self._graph_store, method)
        for field_node in translation.fields:
            _safe_write_node(self._graph_store, field_node)
        for edge in all_edges:
            _safe_write_edge(self._graph_store, edge)

        self._graph_store.commit()

        # ----------------------------------------------------------------
        # Step 10 — Build and write the verification report
        # ----------------------------------------------------------------
        # Collect version warnings (G-2).
        version_warnings = _collect_version_warnings(modules)

        # Collect methods with unknown line ranges as findings.
        line_range_findings = [
            Finding(
                kind="missing_line_range",
                module_id=None,
                entity=m.id,
                description=(
                    f"Method has source_start_line={m.source_start_line}; "
                    "trivial detection skipped"
                ),
            )
            for m in final_methods
            if m.source_start_line < 1
        ]

        all_findings = jqa_findings + source_findings + line_range_findings
        source_files_written = len(all_class_hashes)

        # Per-module breakdown.
        module_breakdown = _build_module_breakdown(
            modules, updated_classes, final_methods
        )

        # Edge kind counts.
        edges_by_kind: dict[str, int] = {}
        for edge in all_edges:
            edges_by_kind[edge.kind] = edges_by_kind.get(edge.kind, 0) + 1

        report = VerificationReport(
            scan_timestamp=timestamp,
            project_path=str(project_path),
            total_modules=len(modules),
            total_classes=len(updated_classes),
            total_methods=len(final_methods),
            total_edges=len(all_edges),
            edges_by_kind=edges_by_kind,
            source_files_written=source_files_written,
            module_breakdown=tuple(module_breakdown),
            compile_failures=tuple(compile_failures),
            findings=tuple(all_findings),
            version_warnings=tuple(version_warnings),
        )

        report_path = _write_report(report)
        report = report.model_copy(update={"report_path": str(report_path)})

        return report


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _safe_write_node(graph_store: GraphStore, node: Any) -> None:
    """Write *node* to the store; silently ignore duplicate-id conflicts."""
    with contextlib.suppress(NodeAlreadyExistsError):
        graph_store.write_node(node)


def _safe_write_edge(graph_store: GraphStore, edge: Any) -> None:
    """Write *edge* to the store; silently ignore duplicate conflicts."""
    with contextlib.suppress(EdgeAlreadyExistsError):
        graph_store.write_edge(edge)


def _collect_version_warnings(modules: list[ModuleNode]) -> list[VersionWarning]:
    """Emit G-2 warnings for modules outside the supported Java/SB version range."""
    warnings: list[VersionWarning] = []
    for module in modules:
        parts: list[str] = []

        java = module.java_version
        if java is not None and java not in _SUPPORTED_JAVA:
            parts.append(f"Java {java!r} is outside the supported set {sorted(_SUPPORTED_JAVA)}")

        sb = module.spring_boot_version
        if sb is not None:
            major = sb.split(".")[0]
            if major not in _SUPPORTED_SB_MAJOR:
                parts.append(
                    f"Spring Boot {sb!r} (major={major!r}) is outside "
                    f"the supported set {sorted(_SUPPORTED_SB_MAJOR)}"
                )

        if parts:
            warnings.append(
                VersionWarning(
                    module_id=module.id,
                    java_version=module.java_version,
                    spring_boot_version=module.spring_boot_version,
                    message="; ".join(parts),
                )
            )
    return warnings


def _build_module_breakdown(
    modules: list[ModuleNode],
    classes: list[ClassNode],
    methods: list[MethodNode],
) -> list[ModuleBreakdown]:
    """Compute per-module statistics for the verification report §2."""
    breakdowns: list[ModuleBreakdown] = []
    for module in modules:
        module_classes = [c for c in classes if c.artifact == module.id]
        module_methods = [m for m in methods if m.artifact == module.id]

        stereotype_counts: dict[str, int] = {}
        for cls in module_classes:
            if cls.stereotype:
                stereotype_counts[cls.stereotype] = (
                    stereotype_counts.get(cls.stereotype, 0) + 1
                )

        generated_counts: dict[str, int] = {}
        trivial_counts: dict[str, int] = {}
        for method in module_methods:
            if method.is_generated and method.generated_by:
                generated_counts[method.generated_by] = (
                    generated_counts.get(method.generated_by, 0) + 1
                )
            if method.is_trivial and method.trivial_reason:
                trivial_counts[method.trivial_reason] = (
                    trivial_counts.get(method.trivial_reason, 0) + 1
                )

        breakdowns.append(
            ModuleBreakdown(
                module_id=module.id,
                packaging=module.packaging,
                class_count=len(module_classes),
                stereotype_counts=stereotype_counts,
                method_count=len(module_methods),
                generated_method_counts=generated_counts,
                trivial_method_counts=trivial_counts,
            )
        )
    return breakdowns


def _write_report(report: VerificationReport) -> Path:
    """Render the verification report to Markdown and write to output/reports/."""
    report_dir = Path("output") / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"scan-{report.scan_timestamp}.md"

    lines: list[str] = [
        f"# Scan Verification Report — {report.scan_timestamp}",
        "",
        f"**Project**: `{report.project_path}`  ",
        f"**Scanned at**: {report.scan_timestamp}",
        "",
        "---",
        "",
        "## 1. Summary",
        "",
        "| Metric | Value |",
        "|--------|-------|",
        f"| Modules discovered | {report.total_modules} |",
        f"| Classes | {report.total_classes} |",
        f"| Methods | {report.total_methods} |",
        f"| Edges (total) | {report.total_edges} |",
        f"| Source files stored | {report.source_files_written} |",
        "",
        "**Edges by kind:**",
        "",
    ]

    if report.edges_by_kind:
        for kind, count in sorted(report.edges_by_kind.items()):
            lines.append(f"- {kind}: {count}")
    else:
        lines.append("- *(none)*")

    lines += [
        "",
        "---",
        "",
        "## 2. Per-Module Breakdown",
        "",
    ]

    for bd in report.module_breakdown:
        lines.append(f"### `{bd.module_id}` (`{bd.packaging}`)")
        lines.append("")
        lines.append(
            f"- Classes: {bd.class_count}  "
        )
        if bd.stereotype_counts:
            stereo_str = ", ".join(
                f"{k}={v}" for k, v in sorted(bd.stereotype_counts.items())
            )
            lines.append(f"- Stereotypes: {stereo_str}  ")
        lines.append(f"- Methods: {bd.method_count}  ")
        if bd.generated_method_counts:
            gen_str = ", ".join(
                f"{k}={v}" for k, v in sorted(bd.generated_method_counts.items())
            )
            lines.append(f"- Generated methods: {gen_str}  ")
        if bd.trivial_method_counts:
            triv_str = ", ".join(
                f"shape-{k}={v}" for k, v in sorted(bd.trivial_method_counts.items())
            )
            lines.append(f"- Trivial methods: {triv_str}  ")
        lines.append("")

    lines += [
        "---",
        "",
        "## 3. Compile Failures",
        "",
    ]

    if report.compile_failures:
        for failure in report.compile_failures:
            lines.append(f"### `{failure.module_id}`")
            lines.append("")
            lines.append("```")
            lines.append(failure.reason)
            lines.append("```")
            lines.append("")
    else:
        lines.append("*(no compile failures)*")
        lines.append("")

    lines += [
        "---",
        "",
        "## 4. Findings",
        "",
    ]

    if report.findings:
        for finding in report.findings:
            entity_str = f" — `{finding.entity}`" if finding.entity else ""
            module_str = f" (module `{finding.module_id}`)" if finding.module_id else ""
            lines.append(f"- **{finding.kind}**{module_str}{entity_str}: {finding.description}")
    else:
        lines.append("*(no findings — all data complete)*")
    lines.append("")

    lines += [
        "---",
        "",
        "## 5. Java / Spring Boot Version Warnings",
        "",
    ]

    if report.version_warnings:
        for warning in report.version_warnings:
            lines.append(f"- `{warning.module_id}`: {warning.message}")
    else:
        lines.append("*(no version warnings)*")
    lines.append("")

    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path
