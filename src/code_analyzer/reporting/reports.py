"""Markdown report writers for code-analyzer pipeline stages.

Each ``write_*_report`` function accepts a typed data object, renders a
Markdown string, writes it to ``{output_dir}/reports/<stage>-<ISO>.md``, and
returns the ``Path``.

Section structures follow the contracts:
  - ``contracts/scanner.md``     §Verification report
  - ``contracts/enricher.md``    §Enrichment report
  - ``contracts/auditor.md``     §Audit report
  - ``contracts/synthesizer.md`` §Synthesis report
  - ``research.md``              §9 cost projection methodology

Data objects are plain ``@dataclass`` instances populated by the stage
orchestrators and passed here for rendering; no graph-store queries happen
inside this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

# ---------------------------------------------------------------------------
# Internal rendering helpers
# ---------------------------------------------------------------------------


def _iso_ts(dt: datetime) -> str:
    """Compact, filesystem-safe ISO-8601 string — e.g. ``20260430T153045``."""
    return dt.strftime("%Y%m%dT%H%M%S")


def _ts_label(dt: datetime) -> str:
    """Human-readable UTC timestamp for report headers."""
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def _table(headers: list[str], rows: list[list[str]]) -> str:
    """Render a Markdown pipe-table."""
    sep = " | ".join("---" for _ in headers)
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + sep + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(lines) + "\n"


def _write(content: str, output_dir: Path, stage: str, generated_at: datetime) -> Path:
    """Write *content* to ``{output_dir}/reports/{stage}-{ISO}.md``."""
    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"{stage}-{_iso_ts(generated_at)}.md"
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Scan report data model
# ---------------------------------------------------------------------------


@dataclass
class CompileFailure:
    """A module that failed ``mvn compile``."""

    module_id: str
    reason: str


@dataclass
class ScanFinding:
    """An edge-case that produced incomplete data during the scan stage."""

    kind: str
    """One of: ``missing_line_range``, ``malformed_cypher``, ``non_utf8``,
    ``orphaned_class``."""
    entity: str
    detail: str


@dataclass
class VersionWarning:
    """A module whose Java or Spring Boot version is outside supported range."""

    module_id: str
    java_version: str | None
    spring_boot_version: str | None
    message: str


@dataclass
class ModuleScanBreakdown:
    """Per-module scan statistics."""

    module_id: str
    packaging: str
    class_count: int
    stereotype_breakdown: dict[str, int] = field(default_factory=dict)
    """Keys: ``controller``, ``service``, ``repository``, ``component``,
    ``configuration``, ``entity``, ``(none)``."""
    method_count: int = 0
    generated_by_count: dict[str, int] = field(default_factory=dict)
    """Keys: generated_by values, e.g. ``lombok``, ``jpa_metamodel``."""
    trivial_by_reason: dict[str, int] = field(default_factory=dict)


@dataclass
class ScanReportData:
    """Input data for :func:`write_scan_report`."""

    generated_at: datetime
    total_modules: int
    total_classes: int
    total_methods: int
    edge_counts: dict[str, int] = field(default_factory=dict)
    """Keys: edge kinds, e.g. ``INVOKES``, ``DEPENDS_ON``."""
    source_files_written: int = 0
    module_breakdowns: list[ModuleScanBreakdown] = field(default_factory=list)
    compile_failures: list[CompileFailure] = field(default_factory=list)
    findings: list[ScanFinding] = field(default_factory=list)
    version_warnings: list[VersionWarning] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Enrichment report data model
# ---------------------------------------------------------------------------


@dataclass
class EnrichmentFailure:
    """A method that failed enrichment."""

    method_fqn: str
    reason: str


@dataclass
class ModuleEnrichmentBreakdown:
    """Per-module enrichment statistics."""

    module_id: str
    total_methods: int
    fresh: int = 0
    rebound: int = 0
    cached: int = 0
    cost_usd: float = 0.0
    tokens_prompt: int = 0
    tokens_response: int = 0


@dataclass
class EnrichmentReportData:
    """Input data for :func:`write_enrichment_report`."""

    generated_at: datetime
    total_methods: int
    fresh: int
    rebound: int
    cached: int
    total_tokens_prompt: int
    total_tokens_response: int
    total_cost_usd: float
    module_breakdowns: list[ModuleEnrichmentBreakdown] = field(default_factory=list)
    failures: list[EnrichmentFailure] = field(default_factory=list)
    confidence_distribution: dict[str, int] = field(default_factory=dict)
    """Keys: ``HIGH``, ``MEDIUM``, ``LOW``."""
    projected_cost_usd: float | None = None
    fresh_method_ids: list[str] = field(default_factory=list)
    """Method node IDs (FQN-with-signature) that received a FRESH LLM call
    in this run.  Used by the embedded audit to build its sample pool."""


# ---------------------------------------------------------------------------
# Audit report data model
# ---------------------------------------------------------------------------


@dataclass
class FieldFinding:
    """Per-field accuracy finding from the auditor."""

    field_name: str
    accurate: bool
    rationale: str


@dataclass
class AuditFailureDetail:
    """Detailed failure record for one audited spec."""

    method_fqn: str
    overall_rationale: str
    field_findings: list[FieldFinding] = field(default_factory=list)


@dataclass
class AuditReportData:
    """Input data for :func:`write_audit_report`."""

    generated_at: datetime
    total_audited: int
    passed_count: int
    failed_count: int
    pass_rate: float
    """Value in [0.0, 1.0]; use -1.0 when N/A (zero specs audited)."""
    classification: str
    """One of: ``PASSED``, ``WARNED``, ``FAILED``, ``N/A``."""
    sampling_ratio: float
    sampling_seed: int
    sample_pool_size: int
    warn_threshold: float
    fail_threshold: float
    failure_details: list[AuditFailureDetail] = field(default_factory=list)
    confidence_accuracy_crosstab: dict[str, dict[str, int]] = field(default_factory=dict)
    """Outer key: confidence level (``HIGH``, ``MEDIUM``, ``LOW``).
    Inner key: ``passed`` or ``failed``. Value: count."""


# ---------------------------------------------------------------------------
# Synthesis report data model
# ---------------------------------------------------------------------------


@dataclass
class LevelSummary:
    """Statistics for one synthesis hierarchy level."""

    level: str
    """One of: ``class``, ``package``, ``module``, ``subsystem``,
    ``system_overview``."""
    count: int
    tokens_prompt: int = 0
    tokens_response: int = 0
    cost_usd: float = 0.0
    wall_clock_seconds: float = 0.0
    cache_hits: int = 0
    cache_misses: int = 0


@dataclass
class ModuleHierarchyDecision:
    """Which synthesis level was chosen for one module."""

    module_id: str
    level_used: str
    """``collapsed`` (class summaries directly into module doc) or ``package``
    (package-level summaries interposed)."""


@dataclass
class SynthesisReportData:
    """Input data for :func:`write_synthesis_report`."""

    generated_at: datetime
    level_summaries: list[LevelSummary]
    total_tokens_prompt: int
    total_tokens_response: int
    total_cost_usd: float
    module_hierarchy_decisions: list[ModuleHierarchyDecision] = field(default_factory=list)
    subsystem_level_active: bool = False
    mermaid_blocks_generated: int = 0
    mermaid_validation_retries: int = 0
    mermaid_fallback_count: int = 0
    reference_lint_count: int = 0
    projected_cost_usd: float | None = None


# ---------------------------------------------------------------------------
# Cost projection report data model
# ---------------------------------------------------------------------------


@dataclass
class SynthesisLevelProjection:
    """Per-level projection details for a synthesis dry-run."""

    level: str
    count: int
    tokens_prompt: int
    tokens_response: int
    cost_usd: float


@dataclass
class CostProjectionData:
    """Input data for :func:`write_cost_projection_report`.

    Works for all three stages.  ``synthesis_levels`` is populated only for
    the synthesis stage.
    """

    generated_at: datetime
    stage: str
    """One of: ``enrichment``, ``audit``, ``synthesis``."""
    model: str
    pricing_input_per_million: float
    pricing_output_per_million: float
    fresh_count: int
    """Non-cached work units that would require LLM calls."""
    cached_count: int
    estimated_tokens_prompt: int
    estimated_tokens_response: int
    estimated_cost_usd: float
    synthesis_levels: list[SynthesisLevelProjection] = field(default_factory=list)


# ---------------------------------------------------------------------------
# write_scan_report
# ---------------------------------------------------------------------------


def write_scan_report(data: ScanReportData, output_dir: Path) -> Path:
    """Render the scan verification report and write it to disk.

    Returns the ``Path`` of the written file.
    """
    lines: list[str] = []

    lines += [
        "# Scan Verification Report",
        "",
        f"Generated: {_ts_label(data.generated_at)}",
        "",
        "---",
        "",
    ]

    # 1. Summary
    lines += [
        "## 1. Summary",
        "",
        _table(
            ["Metric", "Count"],
            [
                ["Modules discovered", str(data.total_modules)],
                ["Classes", str(data.total_classes)],
                ["Methods", str(data.total_methods)],
                ["Source files written", str(data.source_files_written)],
            ],
        ),
    ]
    if data.edge_counts:
        lines += [
            "",
            "**Edges by kind:**",
            "",
            _table(
                ["Edge kind", "Count"],
                [[k, str(v)] for k, v in sorted(data.edge_counts.items())],
            ),
        ]
    lines.append("")

    # 2. Per-module breakdown
    lines += ["## 2. Per-Module Breakdown", ""]
    if data.module_breakdowns:
        for mb in data.module_breakdowns:
            lines += [
                f"### {mb.module_id} (`{mb.packaging}`)",
                "",
                _table(
                    ["Metric", "Count"],
                    [
                        ["Classes", str(mb.class_count)],
                        ["Methods", str(mb.method_count)],
                    ],
                ),
            ]
            if mb.stereotype_breakdown:
                lines += [
                    "",
                    "**Stereotype breakdown:**",
                    "",
                    _table(
                        ["Stereotype", "Count"],
                        [[k, str(v)] for k, v in sorted(mb.stereotype_breakdown.items())],
                    ),
                ]
            if mb.generated_by_count:
                lines += [
                    "",
                    "**Generated methods by source:**",
                    "",
                    _table(
                        ["Source", "Count"],
                        [[k, str(v)] for k, v in sorted(mb.generated_by_count.items())],
                    ),
                ]
            if mb.trivial_by_reason:
                lines += [
                    "",
                    "**Trivial methods by shape:**",
                    "",
                    _table(
                        ["Shape", "Count"],
                        [[k, str(v)] for k, v in sorted(mb.trivial_by_reason.items())],
                    ),
                ]
            lines.append("")
    else:
        lines += ["*No module breakdowns available.*", ""]

    # 3. Compile failures
    lines += ["## 3. Compile Failures", ""]
    if data.compile_failures:
        lines += [
            _table(
                ["Module", "Reason"],
                [[f.module_id, f.reason] for f in data.compile_failures],
            ),
            "",
        ]
    else:
        lines += ["*No compile failures.*", ""]

    # 4. Findings
    lines += ["## 4. Findings", ""]
    if data.findings:
        lines += [
            _table(
                ["Kind", "Entity", "Detail"],
                [[f.kind, f.entity, f.detail] for f in data.findings],
            ),
            "",
        ]
    else:
        lines += ["*No findings (all data complete).*", ""]

    # 5. Java / Spring Boot version warnings
    lines += ["## 5. Version Warnings", ""]
    if data.version_warnings:
        lines += [
            _table(
                ["Module", "Java version", "Spring Boot version", "Warning"],
                [
                    [
                        w.module_id,
                        w.java_version or "—",
                        w.spring_boot_version or "—",
                        w.message,
                    ]
                    for w in data.version_warnings
                ],
            ),
            "",
        ]
    else:
        lines += ["*No version warnings.*", ""]

    return _write("\n".join(lines), output_dir, "scan", data.generated_at)


# ---------------------------------------------------------------------------
# write_enrichment_report
# ---------------------------------------------------------------------------


def write_enrichment_report(data: EnrichmentReportData, output_dir: Path) -> Path:
    """Render the enrichment report and write it to disk."""
    lines: list[str] = []

    lines += [
        "# Enrichment Report",
        "",
        f"Generated: {_ts_label(data.generated_at)}",
        "",
        "---",
        "",
    ]

    # 1. Summary
    total = data.total_methods or 1  # avoid div-by-zero
    lines += [
        "## 1. Summary",
        "",
        _table(
            ["Metric", "Value"],
            [
                ["Total methods", str(data.total_methods)],
                ["FRESH (LLM calls)", str(data.fresh)],
                ["REBOUND (cache, different method)", str(data.rebound)],
                ["CACHED (no-op)", str(data.cached)],
                ["Total tokens (prompt)", str(data.total_tokens_prompt)],
                ["Total tokens (response)", str(data.total_tokens_response)],
                ["Total cost (USD)", f"${data.total_cost_usd:.6f}"],
                [
                    "Cache hit rate",
                    f"{(data.rebound + data.cached) / total:.1%}",
                ],
            ],
        ),
        "",
    ]
    if data.projected_cost_usd is not None:
        lines += [
            f"> **Projected cost (--dry-run estimate):** ${data.projected_cost_usd:.6f}  ",
            f"> **Actual vs. projection:** "
            f"${data.total_cost_usd - data.projected_cost_usd:+.6f}",
            "",
        ]

    # 2. Per-module breakdown
    lines += ["## 2. Per-Module Breakdown", ""]
    if data.module_breakdowns:
        lines += [
            _table(
                [
                    "Module",
                    "Total",
                    "FRESH",
                    "REBOUND",
                    "CACHED",
                    "Tokens (in)",
                    "Tokens (out)",
                    "Cost (USD)",
                ],
                [
                    [
                        mb.module_id,
                        str(mb.total_methods),
                        str(mb.fresh),
                        str(mb.rebound),
                        str(mb.cached),
                        str(mb.tokens_prompt),
                        str(mb.tokens_response),
                        f"${mb.cost_usd:.6f}",
                    ]
                    for mb in data.module_breakdowns
                ],
            ),
            "",
        ]
    else:
        lines += ["*No per-module breakdown available.*", ""]

    # 3. Failures
    lines += ["## 3. Failures", ""]
    if data.failures:
        lines += [
            _table(
                ["Method FQN", "Reason"],
                [[f.method_fqn, f.reason] for f in data.failures],
            ),
            "",
        ]
    else:
        lines += ["*No enrichment failures.*", ""]

    # 4. Confidence distribution
    lines += ["## 4. Confidence Distribution", ""]
    if data.confidence_distribution:
        total_fields = sum(data.confidence_distribution.values()) or 1
        rows = [
            [level, str(count), f"{count / total_fields:.1%}"]
            for level, count in (
                ("HIGH", data.confidence_distribution.get("HIGH", 0)),
                ("MEDIUM", data.confidence_distribution.get("MEDIUM", 0)),
                ("LOW", data.confidence_distribution.get("LOW", 0)),
            )
        ]
        lines += [_table(["Confidence", "Field count", "Share"], rows), ""]
    else:
        lines += ["*No confidence data available.*", ""]

    # 5. Cost vs. projection (already shown inline in summary if available)
    if data.projected_cost_usd is not None:
        lines += [
            "## 5. Cost vs. Projection",
            "",
            _table(
                ["Metric", "Value"],
                [
                    ["Actual cost (USD)", f"${data.total_cost_usd:.6f}"],
                    ["Projected cost (USD)", f"${data.projected_cost_usd:.6f}"],
                    [
                        "Variance",
                        f"${data.total_cost_usd - data.projected_cost_usd:+.6f}",
                    ],
                ],
            ),
            "",
        ]

    return _write("\n".join(lines), output_dir, "enrichment", data.generated_at)


# ---------------------------------------------------------------------------
# write_audit_report
# ---------------------------------------------------------------------------


def write_audit_report(data: AuditReportData, output_dir: Path) -> Path:
    """Render the audit report and write it to disk."""
    lines: list[str] = []

    pass_rate_str = (
        "N/A" if data.pass_rate < 0 else f"{data.pass_rate:.1%}"
    )
    classification_badge = {
        "PASSED": "✅ PASSED",
        "WARNED": "⚠️ WARNED",
        "FAILED": "❌ FAILED",
    }.get(data.classification, data.classification)

    lines += [
        "# Audit Report",
        "",
        f"Generated: {_ts_label(data.generated_at)}",
        "",
        f"**Overall classification: {classification_badge}**",
        "",
        "---",
        "",
    ]

    # 1. Summary
    lines += [
        "## 1. Summary",
        "",
        _table(
            ["Metric", "Value"],
            [
                ["Total audited", str(data.total_audited)],
                ["Passed", str(data.passed_count)],
                ["Failed", str(data.failed_count)],
                ["Pass rate", pass_rate_str],
                ["Classification", data.classification],
            ],
        ),
        "",
    ]

    # 2. Sampling parameters
    lines += [
        "## 2. Sampling Parameters",
        "",
        _table(
            ["Parameter", "Value"],
            [
                ["Sampling ratio", f"{data.sampling_ratio:.1%}"],
                ["Random seed", str(data.sampling_seed)],
                ["Sample pool size", str(data.sample_pool_size)],
            ],
        ),
        "",
    ]

    # 3. Per-failure detail
    lines += ["## 3. Per-Failure Detail", ""]
    if data.failure_details:
        for fd in data.failure_details:
            lines += [
                f"### `{fd.method_fqn}`",
                "",
                f"**Overall rationale:** {fd.overall_rationale}",
                "",
            ]
            if fd.field_findings:
                lines += [
                    "**Field findings:**",
                    "",
                    _table(
                        ["Field", "Accurate", "Rationale"],
                        [
                            [
                                ff.field_name,
                                "✅ Yes" if ff.accurate else "❌ No",
                                ff.rationale,
                            ]
                            for ff in fd.field_findings
                        ],
                    ),
                    "",
                ]
    else:
        lines += ["*No spec failures — all audited specs passed.*", ""]

    # 4. Confidence vs. accuracy cross-tab
    lines += ["## 4. Confidence vs. Accuracy", ""]
    if data.confidence_accuracy_crosstab:
        rows = []
        for level in ("HIGH", "MEDIUM", "LOW"):
            entry = data.confidence_accuracy_crosstab.get(level, {})
            passed = entry.get("passed", 0)
            failed = entry.get("failed", 0)
            total_level = (passed + failed) or 1
            rows.append(
                [
                    level,
                    str(passed),
                    str(failed),
                    f"{passed / total_level:.1%}",
                ]
            )
        lines += [
            _table(
                ["Confidence", "Passed", "Failed", "Pass rate"],
                rows,
            ),
            "",
            "> *HIGH-confidence specs failing at high rate indicates a calibration "
            "problem in the enrichment prompt.*",
            "",
        ]
    else:
        lines += ["*No cross-tab data available.*", ""]

    # 5. Threshold conformance
    lines += [
        "## 5. Threshold Conformance",
        "",
        _table(
            ["Threshold", "Value", "Met?"],
            [
                [
                    f"Warn threshold (≥ {data.warn_threshold:.0%} pass rate)",
                    pass_rate_str,
                    "✅" if data.pass_rate >= data.warn_threshold else "❌",
                ],
                [
                    f"Fail threshold (≥ {data.fail_threshold:.0%} pass rate)",
                    pass_rate_str,
                    "✅" if data.pass_rate >= data.fail_threshold else "❌",
                ],
            ],
        ),
        "",
    ]

    return _write("\n".join(lines), output_dir, "audit", data.generated_at)


# ---------------------------------------------------------------------------
# write_synthesis_report
# ---------------------------------------------------------------------------


def write_synthesis_report(data: SynthesisReportData, output_dir: Path) -> Path:
    """Render the synthesis report and write it to disk."""
    lines: list[str] = []

    lines += [
        "# Synthesis Report",
        "",
        f"Generated: {_ts_label(data.generated_at)}",
        "",
        "---",
        "",
    ]

    # 1. Summary
    lines += ["## 1. Summary", ""]
    if data.level_summaries:
        level_rows = [
            [
                ls.level,
                str(ls.count),
                str(ls.tokens_prompt),
                str(ls.tokens_response),
                f"${ls.cost_usd:.6f}",
                f"{ls.wall_clock_seconds:.1f}s",
            ]
            for ls in data.level_summaries
        ]
        level_rows.append(
            [
                "**Total**",
                str(sum(ls.count for ls in data.level_summaries)),
                str(data.total_tokens_prompt),
                str(data.total_tokens_response),
                f"${data.total_cost_usd:.6f}",
                f"{sum(ls.wall_clock_seconds for ls in data.level_summaries):.1f}s",
            ]
        )
        lines += [
            _table(
                [
                    "Level",
                    "Summaries",
                    "Tokens (in)",
                    "Tokens (out)",
                    "Cost (USD)",
                    "Wall-clock",
                ],
                level_rows,
            ),
            "",
        ]
    else:
        lines += ["*No level summaries available.*", ""]

    if data.projected_cost_usd is not None:
        lines += [
            f"> **Projected cost (--dry-run):** ${data.projected_cost_usd:.6f}  ",
            f"> **Actual vs. projection:** "
            f"${data.total_cost_usd - data.projected_cost_usd:+.6f}",
            "",
        ]

    # 2. Hierarchy decisions
    lines += ["## 2. Hierarchy Decisions", ""]
    lines += [
        f"**Subsystem level active:** {'Yes' if data.subsystem_level_active else 'No'}",
        "",
    ]
    if data.module_hierarchy_decisions:
        lines += [
            _table(
                ["Module", "Level used"],
                [[d.module_id, d.level_used] for d in data.module_hierarchy_decisions],
            ),
            "",
        ]
    else:
        lines += ["*No hierarchy decision data available.*", ""]

    # 3. Mermaid validation
    lines += [
        "## 3. Mermaid Validation",
        "",
        _table(
            ["Metric", "Count"],
            [
                ["Blocks generated", str(data.mermaid_blocks_generated)],
                ["Validation retries", str(data.mermaid_validation_retries)],
                ["Fallback notes applied", str(data.mermaid_fallback_count)],
            ],
        ),
        "",
    ]

    # 4. Reference lint
    lines += [
        "## 4. Reference Lint",
        "",
        f"**Unresolved FQN-shaped references:** {data.reference_lint_count}",
        "",
    ]
    if data.reference_lint_count > 0:
        lines += [
            "> *One or more generated documents reference FQNs that don't match "
            "known graph nodes. Review synthesis logs for details.*",
            "",
        ]

    # 5. Cache behaviour
    lines += ["## 5. Cache Behaviour", ""]
    if data.level_summaries:
        lines += [
            _table(
                ["Level", "Cache hits", "Cache misses", "Hit rate"],
                [
                    [
                        ls.level,
                        str(ls.cache_hits),
                        str(ls.cache_misses),
                        (
                            f"{ls.cache_hits / (ls.cache_hits + ls.cache_misses):.1%}"
                            if (ls.cache_hits + ls.cache_misses) > 0
                            else "—"
                        ),
                    ]
                    for ls in data.level_summaries
                ],
            ),
            "",
        ]
    else:
        lines += ["*No cache data available.*", ""]

    # 6. Cost vs. projection
    if data.projected_cost_usd is not None:
        lines += [
            "## 6. Cost vs. Projection",
            "",
            _table(
                ["Metric", "Value"],
                [
                    ["Actual cost (USD)", f"${data.total_cost_usd:.6f}"],
                    ["Projected cost (USD)", f"${data.projected_cost_usd:.6f}"],
                    [
                        "Variance",
                        f"${data.total_cost_usd - data.projected_cost_usd:+.6f}",
                    ],
                ],
            ),
            "",
        ]

    return _write("\n".join(lines), output_dir, "synthesis", data.generated_at)


# ---------------------------------------------------------------------------
# write_cost_projection_report
# ---------------------------------------------------------------------------


def write_cost_projection_report(data: CostProjectionData, output_dir: Path) -> Path:
    """Render the ``--dry-run`` cost projection report and write it to disk.

    Written to ``{output_dir}/reports/projection-{stage}-{ISO}.md``.
    """
    lines: list[str] = []

    lines += [
        f"# Cost Projection Report — {data.stage.capitalize()}",
        "",
        f"Generated: {_ts_label(data.generated_at)}",
        "",
        "> *This is a --dry-run estimate.  No LLM calls were made.*",
        "",
        "---",
        "",
    ]

    # Model and pricing
    lines += [
        "## Model and Pricing",
        "",
        _table(
            ["Parameter", "Value"],
            [
                ["Model", data.model],
                ["Input pricing (USD per 1M tokens)", f"${data.pricing_input_per_million:.2f}"],
                [
                    "Output pricing (USD per 1M tokens)",
                    f"${data.pricing_output_per_million:.2f}",
                ],
            ],
        ),
        "",
    ]

    # Work breakdown
    lines += [
        "## Work Breakdown",
        "",
        _table(
            ["Category", "Count"],
            [
                [f"Fresh {data.stage} work units (LLM calls needed)", str(data.fresh_count)],
                ["Cached work units (no LLM call)", str(data.cached_count)],
            ],
        ),
        "",
    ]

    # Synthesis per-level breakdown
    if data.synthesis_levels:
        lines += [
            "## Per-Level Breakdown",
            "",
            _table(
                [
                    "Level",
                    "Count",
                    "Tokens (in)",
                    "Tokens (out)",
                    "Est. cost (USD)",
                ],
                [
                    [
                        sl.level,
                        str(sl.count),
                        str(sl.tokens_prompt),
                        str(sl.tokens_response),
                        f"${sl.cost_usd:.6f}",
                    ]
                    for sl in data.synthesis_levels
                ],
            ),
            "",
        ]

    # Cost summary
    lines += [
        "## Estimated Cost",
        "",
        _table(
            ["Metric", "Value"],
            [
                ["Estimated tokens (prompt)", str(data.estimated_tokens_prompt)],
                ["Estimated tokens (response)", str(data.estimated_tokens_response)],
                [
                    "Estimated total tokens",
                    str(data.estimated_tokens_prompt + data.estimated_tokens_response),
                ],
                ["Estimated cost (USD)", f"${data.estimated_cost_usd:.6f}"],
            ],
        ),
        "",
        "> *Token counts are order-of-magnitude estimates based on configurable "
        "per-call defaults (research.md §9).  Actual costs will vary.*",
        "",
    ]

    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = (
        reports_dir / f"projection-{data.stage}-{_iso_ts(data.generated_at)}.md"
    )
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
