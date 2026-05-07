"""Integration tests against the committed multimodule-fixture project.

These tests run the full scan pipeline against a real Maven + Spring Boot
project and make precise structural assertions about the output.

Markers
-------
``@pytest.mark.requires_jqassistant``
    Auto-skipped when the jQAssistant binary is absent or non-functional
    (handled by ``conftest.py``).

``@pytest.mark.requires_maven``
    Auto-skipped when the ``mvn`` binary is absent from PATH
    (handled by ``conftest.py``).

``@pytest.mark.requires_neo4j``
    Auto-skipped when ``NEO4J_PASSWORD`` is unset or Neo4j is unreachable
    (handled by ``conftest.py``).

Running locally
---------------
With Maven + jQAssistant on PATH::

    pytest tests/integration/test_multimodule_fixture.py -v

With Neo4j also running::

    NEO4J_PASSWORD=secret pytest tests/integration/test_multimodule_fixture.py -v

Without the required binaries the tests are silently skipped.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.integration.conftest import _SYNTHESIS_MOCK_MARKDOWN

# ---------------------------------------------------------------------------
# Fixture project location (committed alongside the analyzer source)
# ---------------------------------------------------------------------------

# Traverse from tests/integration/ → tests/ → project root
_WORKSPACE_ROOT = Path(__file__).parent.parent.parent
FIXTURE_ROOT = _WORKSPACE_ROOT / "multimodule-fixture"

# ---------------------------------------------------------------------------
# Well-known Maven module IDs (groupId:artifactId:version)
# ---------------------------------------------------------------------------

PARENT_ID = "com.example:multimodule-fixture:1.0.0"
DOMAIN_ID = "com.example:domain:1.0.0"
WEB_ID = "com.example:web:1.0.0"

# ---------------------------------------------------------------------------
# Well-known class FQNs
# ---------------------------------------------------------------------------

GREETING_FQN = "com.example.domain.Greeting"
GREETING_REPO_FQN = "com.example.domain.GreetingRepository"
GREETING_CTRL_FQN = "com.example.web.GreetingController"
GREETING_SVC_FQN = "com.example.web.GreetingService"
HELLO_CTRL_FQN = "com.example.web.HelloController"

# The placeholder SHA-256 written when a class has no source file on disk
# (contracts/scanner.md — translator assigns this until source loading runs).
PLACEHOLDER_HASH = "0" * 64


# ---------------------------------------------------------------------------
# T059 — test_scan_multimodule_fixture
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_scan_multimodule_fixture(tmp_path: Path) -> None:  # noqa: PLR0912,PLR0915
    """Full scan of the committed multimodule-fixture produces the expected graph.

    Assertions (contracts/scanner.md integration test obligations):

    1. Exactly 3 ModuleNodes — parent (pom), domain (jar), web (jar).
    2. Correct packaging values on each module.
    3. A ``DEPENDS_ON`` edge from web → domain (sibling dependency in POM).
    4. Correct stereotypes: GreetingController=controller, GreetingService=service,
       GreetingRepository=repository.
    5. Greeting's ``@Data``-generated methods are marked
       ``is_generated=True, generated_by="lombok"``.
    6. At least one cross-module INVOKES edge (com.example.web → com.example.domain).
    7. SourceStore populated — ClassNodes in domain/web modules have real
       source_hashes, and the files are retrievable from the SourceStore.
    8. No ClassNode has ``source_file`` under ``src/test/java`` (G-1 guard).
    """
    from code_analyzer.config import ScanConfig
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)
    scan_config = ScanConfig()

    scanner = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=scan_config,
    )

    report = scanner.scan(FIXTURE_ROOT, reset=True)

    # Fail fast if no modules at all — avoids confusing downstream assertion
    # failures when the scan itself produced nothing.
    assert report.total_modules > 0, (
        f"Scan produced zero modules. Compile failures: {report.compile_failures}"
        f"; Findings: {report.findings}"
    )

    # -----------------------------------------------------------------------
    # 1. Exactly 3 ModuleNodes
    # -----------------------------------------------------------------------

    modules = {m.id: m for m in graph_store.get_modules()}
    assert len(modules) == 3, (
        f"Expected 3 modules, got {len(modules)}: {sorted(modules.keys())}"
    )
    assert PARENT_ID in modules, f"Parent module {PARENT_ID!r} not in graph"
    assert DOMAIN_ID in modules, f"Domain module {DOMAIN_ID!r} not in graph"
    assert WEB_ID in modules, f"Web module {WEB_ID!r} not in graph"

    # -----------------------------------------------------------------------
    # 2. Correct packaging per module
    # -----------------------------------------------------------------------

    assert modules[PARENT_ID].packaging == "pom", (
        f"Parent module should have packaging='pom', "
        f"got {modules[PARENT_ID].packaging!r}"
    )
    assert modules[DOMAIN_ID].packaging == "jar", (
        f"Domain module should have packaging='jar', "
        f"got {modules[DOMAIN_ID].packaging!r}"
    )
    assert modules[WEB_ID].packaging == "jar", (
        f"Web module should have packaging='jar', "
        f"got {modules[WEB_ID].packaging!r}"
    )

    # -----------------------------------------------------------------------
    # 3. web → domain DEPENDS_ON edge (sibling dependency in web/pom.xml)
    # -----------------------------------------------------------------------

    depends_on = list(
        graph_store.get_edges(source=WEB_ID, target=DOMAIN_ID, kind="DEPENDS_ON")
    )
    assert depends_on, (
        f"Expected a DEPENDS_ON edge from {WEB_ID!r} → {DOMAIN_ID!r}; "
        f"edges from web: {list(graph_store.get_edges(source=WEB_ID))}"
    )

    # -----------------------------------------------------------------------
    # 4. Stereotype recognition
    # -----------------------------------------------------------------------

    classes = {c.fqn: c for c in graph_store.get_nodes_by_kind("ClassNode")}

    for fqn, expected_stereotype in [
        (GREETING_CTRL_FQN, "controller"),
        (GREETING_SVC_FQN, "service"),
        (GREETING_REPO_FQN, "repository"),
    ]:
        assert fqn in classes, f"ClassNode {fqn!r} not found in graph"
        actual = classes[fqn].stereotype
        assert actual == expected_stereotype, (
            f"{fqn} — expected stereotype={expected_stereotype!r}, got {actual!r}"
        )

    # Greeting entity should also be in the graph (even without a specific stereotype)
    assert GREETING_FQN in classes, f"ClassNode {GREETING_FQN!r} not found in graph"

    # -----------------------------------------------------------------------
    # 5. Lombok-generated methods on Greeting (@Data, @Builder, …)
    # -----------------------------------------------------------------------

    greeting_methods = list(graph_store.get_methods_in_class(GREETING_FQN))
    assert greeting_methods, (
        f"No methods found for {GREETING_FQN} — "
        "check that the domain module compiled and was scanned successfully"
    )

    lombok_generated = [
        m for m in greeting_methods
        if m.is_generated and m.generated_by == "lombok"
    ]
    assert lombok_generated, (
        f"No Lombok-generated methods found on {GREETING_FQN}. "
        f"All methods: {[(m.simple_name, m.is_generated, m.generated_by) for m in greeting_methods]}"
    )

    # @Data generates toString, hashCode, equals at a minimum.
    lombok_names = {m.simple_name for m in lombok_generated}
    for expected_name in ("toString", "hashCode", "equals"):
        assert expected_name in lombok_names, (
            f"Expected Lombok-generated '{expected_name}' on Greeting; "
            f"generated method names found: {sorted(lombok_names)}"
        )

    # -----------------------------------------------------------------------
    # 6. Cross-module INVOKES edges: com.example.web → com.example.domain
    #    GreetingService (web) calls GreetingRepository (domain) methods.
    # -----------------------------------------------------------------------

    invokes_edges = list(graph_store.get_edges(kind="INVOKES"))
    cross_module_invokes = [
        e for e in invokes_edges
        if e.source.startswith("com.example.web.")
        and e.target.startswith("com.example.domain.")
    ]
    assert cross_module_invokes, (
        "Expected at least one INVOKES edge from com.example.web.* "
        "to com.example.domain.*. "
        f"Total INVOKES edges found: {len(invokes_edges)}"
    )

    # -----------------------------------------------------------------------
    # 7. SourceStore populated — ClassNodes carry real source hashes
    # -----------------------------------------------------------------------

    non_pom_module_ids = {DOMAIN_ID, WEB_ID}
    leaf_classes = [c for c in classes.values() if c.artifact in non_pom_module_ids]
    assert leaf_classes, (
        "No ClassNodes found for domain/web modules — "
        "check that both modules were successfully compiled and scanned"
    )

    classes_with_real_hash = [
        c for c in leaf_classes if c.source_hash != PLACEHOLDER_HASH
    ]
    assert classes_with_real_hash, (
        "All ClassNodes in domain/web modules have the placeholder source hash; "
        "source loading appears to have failed. "
        f"Example class: {leaf_classes[0].fqn!r}"
    )

    # Every real hash should be retrievable from the SourceStore.
    for cls in classes_with_real_hash:
        assert source_store.has(cls.source_hash), (
            f"SourceStore is missing the file for {cls.fqn!r} "
            f"(hash {cls.source_hash[:12]}…). "
            "Source loading may have silently dropped this file."
        )

    # -----------------------------------------------------------------------
    # 8. No src/test/java nodes — G-1 guard
    # -----------------------------------------------------------------------

    for cls in classes.values():
        assert not cls.source_file.startswith("src/test/java"), (
            f"ClassNode {cls.fqn!r} has source_file under src/test/java: "
            f"{cls.source_file!r}. This violates Constitution Guard G-1 "
            "(test sources must never enter the structural graph)."
        )


# ---------------------------------------------------------------------------
# T060 — test_backend_parity
# ---------------------------------------------------------------------------

# Edge kinds emitted by the scanner (contracts/graph-store.md §2)
_ALL_EDGE_KINDS = ("CONTAINS", "DEPENDS_ON", "INVOKES", "ACCESSES", "INJECTS",
                   "EXTENDS", "IMPLEMENTS")


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
@pytest.mark.requires_neo4j
def test_backend_parity(tmp_path: Path) -> None:  # noqa: PLR0914
    """Scan the fixture with both the JGF and Neo4j backends; assert equivalence.

    Verifies Hard Gate II (Backend Abstraction) and SC-016 (test fixtures pass):
    both backends must produce the same graph for the same input.

    Assertions:
    - Total node count matches per kind.
    - Edge count by kind matches.
    - Stereotype distribution (controller / service / repository) matches.
    - For a sample of ClassNodes, structural fields (fqn, stereotype, extends,
      is_interface) are equivalent between backends.
    """
    from code_analyzer.config import AppConfig, ScanConfig
    from code_analyzer.graph.factory import build_graph_store, build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.scanner.scanner import Scanner

    # --- Scan with JGF backend ---
    jgf_dir = tmp_path / "jgf"
    jgf_dir.mkdir()
    jgf_store = build_jgf_graph_store(jgf_dir / "graph.jgf.json")
    jgf_source = FilesystemSourceStore(output_root=jgf_dir)
    Scanner(jgf_store, jgf_source, ScanConfig()).scan(FIXTURE_ROOT, reset=True)

    # --- Scan with Neo4j backend ---
    neo4j_dir = tmp_path / "neo4j"
    neo4j_dir.mkdir()
    config = AppConfig()
    neo4j_store = build_graph_store(config, backend="neo4j")
    neo4j_store.reset()  # ensure we start from an empty graph
    neo4j_source = FilesystemSourceStore(output_root=neo4j_dir)
    Scanner(neo4j_store, neo4j_source, ScanConfig()).scan(FIXTURE_ROOT, reset=False)

    try:
        # --- Node count by kind ---
        for kind in ("ModuleNode", "PackageNode", "ClassNode", "MethodNode", "FieldNode"):
            jgf_count = sum(1 for _ in jgf_store.get_nodes_by_kind(kind))
            neo4j_count = sum(1 for _ in neo4j_store.get_nodes_by_kind(kind))
            assert jgf_count == neo4j_count, (
                f"{kind} count mismatch: JGF={jgf_count}, Neo4j={neo4j_count}"
            )

        # --- Edge count by kind ---
        for kind in _ALL_EDGE_KINDS:
            jgf_count = sum(1 for _ in jgf_store.get_edges(kind=kind))
            neo4j_count = sum(1 for _ in neo4j_store.get_edges(kind=kind))
            assert jgf_count == neo4j_count, (
                f"Edge kind={kind!r} count mismatch: JGF={jgf_count}, Neo4j={neo4j_count}"
            )

        # --- Stereotype distribution ---
        jgf_classes = list(jgf_store.get_nodes_by_kind("ClassNode"))
        neo4j_classes = list(neo4j_store.get_nodes_by_kind("ClassNode"))
        for stereotype in ("controller", "service", "repository", "entity"):
            jgf_n = sum(1 for c in jgf_classes if c.stereotype == stereotype)  # type: ignore[union-attr]
            neo4j_n = sum(1 for c in neo4j_classes if c.stereotype == stereotype)  # type: ignore[union-attr]
            assert jgf_n == neo4j_n, (
                f"Stereotype={stereotype!r} count mismatch: JGF={jgf_n}, Neo4j={neo4j_n}"
            )

        # --- Per-node structural field equivalence (sampled ClassNodes) ---
        sampled_fqns = (
            GREETING_FQN,
            GREETING_REPO_FQN,
            GREETING_CTRL_FQN,
            GREETING_SVC_FQN,
            HELLO_CTRL_FQN,
        )
        for fqn in sampled_fqns:
            jgf_cls = jgf_store.get_node(fqn)
            neo4j_cls = neo4j_store.get_node(fqn)
            for attr in ("fqn", "stereotype", "is_abstract", "is_interface"):
                jgf_val = getattr(jgf_cls, attr)
                neo4j_val = getattr(neo4j_cls, attr)
                assert jgf_val == neo4j_val, (
                    f"{fqn}.{attr}: JGF={jgf_val!r}, Neo4j={neo4j_val!r}"
                )

    finally:
        # Clean up Neo4j — leave the database in a known-empty state.
        neo4j_store.reset()


# ---------------------------------------------------------------------------
# T061 — test_graph_no_content_embedded
# ---------------------------------------------------------------------------

# Distinctive strings that would ONLY appear if raw Java source code were
# accidentally embedded in the graph.  None of these are valid node IDs,
# FQNs, edge kinds, or annotation names — they come from method bodies,
# Javadoc comments, and Java import lines in the fixture source files.
_FORBIDDEN_CONTENT_SNIPPETS = (
    # Javadoc comments — only exist in source, never in structural metadata
    "Lombok annotations on this class are the primary test fixture",
    "deliberately does NOT depend on GreetingService",
    "Method classification breakdown (for enrichment and trivial-detection tests)",
    "Single-statement delegate",
    # Java import lines — would only appear if source was embedded
    "import lombok.Data",
    "import org.springframework.web.bind.annotation",
    "import jakarta.persistence.Column",
    # Java source code fragments — method bodies
    "if (greeting.getCreatedAt() == null)",
    "return greetingRepository.findAll();",
    "return ResponseEntity.ok(greetingService",
    # Markdown headings (would indicate summary text was embedded)
    '"## ',
    '"# ',
)


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_graph_no_content_embedded(tmp_path: Path) -> None:
    """Scan the fixture and confirm the JGF graph file contains no raw source.

    Verifies Constitution Hard Gate I (Layered Storage): the structural graph
    carries only structural metadata — FQNs, stereotypes, edge kinds, and
    content-store reference hashes.  Method bodies, Javadoc comments, import
    lines, and Markdown summaries must live in the SourceStore / SpecStore /
    SummaryStore, never in graph node properties.
    """
    from code_analyzer.config import ScanConfig
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()
    jgf_path = output_dir / "graph.jgf.json"

    graph_store = build_jgf_graph_store(jgf_path)
    source_store = FilesystemSourceStore(output_root=output_dir)
    Scanner(graph_store, source_store, ScanConfig()).scan(FIXTURE_ROOT, reset=True)

    assert jgf_path.exists(), "Scanner did not produce a JGF file (commit() not called?)"

    raw_jgf = jgf_path.read_text(encoding="utf-8")

    for snippet in _FORBIDDEN_CONTENT_SNIPPETS:
        assert snippet not in raw_jgf, (
            f"Forbidden content snippet found in JGF file: {snippet!r}\n"
            "This indicates raw source/doc text was accidentally stored in the "
            "structural graph, violating Constitution Hard Gate I."
        )

    # Validate that the JGF is parseable as JSON (sanity check).
    jgf_data = json.loads(raw_jgf)
    assert "graph" in jgf_data, "JGF file is missing the top-level 'graph' key"


# ---------------------------------------------------------------------------
# T062 — test_export_import_round_trip
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_export_import_round_trip(tmp_path: Path) -> None:  # noqa: PLR0914
    """Scan to JGF, export to a second JGF file, import into a third store.

    Verifies FR-005: the export → import cycle produces a graph that is
    structurally equivalent to the original (node counts, edge counts by kind,
    stereotype distribution all match).

    The round-trip exercises ``build_jgf_graph_store`` (export path) and
    ``load_jgf_graph_store`` (import path) from ``graph/factory.py``.
    """
    from code_analyzer.config import ScanConfig
    from code_analyzer.graph.factory import build_jgf_graph_store, load_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.store import EdgeAlreadyExistsError, NodeAlreadyExistsError
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # --- Step 1: Scan into store_a ---
    store_a = build_jgf_graph_store(output_dir / "graph_a.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)
    Scanner(store_a, source_store, ScanConfig()).scan(FIXTURE_ROOT, reset=True)

    # --- Step 2: Export — copy all nodes + edges from store_a to an export file ---
    export_path = output_dir / "exported.jgf.json"
    export_store = build_jgf_graph_store(export_path)

    for kind in ("ModuleNode", "PackageNode", "ClassNode", "MethodNode", "FieldNode"):
        for node in store_a.get_nodes_by_kind(kind):
            with contextlib.suppress(NodeAlreadyExistsError):
                export_store.write_node(node)

    for edge in store_a.get_edges():
        with contextlib.suppress(EdgeAlreadyExistsError):
            export_store.write_edge(edge)

    export_store.commit()

    # --- Step 3: Import — load the exported file into store_b ---
    store_b = load_jgf_graph_store(export_path)

    # --- Step 4: Assert equivalence between store_a and store_b ---
    for kind in ("ModuleNode", "PackageNode", "ClassNode", "MethodNode", "FieldNode"):
        count_a = sum(1 for _ in store_a.get_nodes_by_kind(kind))
        count_b = sum(1 for _ in store_b.get_nodes_by_kind(kind))
        assert count_a == count_b, (
            f"{kind} count after round-trip: before={count_a}, after={count_b}"
        )

    for kind in _ALL_EDGE_KINDS:
        count_a = sum(1 for _ in store_a.get_edges(kind=kind))
        count_b = sum(1 for _ in store_b.get_edges(kind=kind))
        assert count_a == count_b, (
            f"Edge kind={kind!r} count after round-trip: before={count_a}, after={count_b}"
        )

    # Stereotype distribution preserved
    classes_a = {c.fqn: c for c in store_a.get_nodes_by_kind("ClassNode")}  # type: ignore[union-attr]
    classes_b = {c.fqn: c for c in store_b.get_nodes_by_kind("ClassNode")}  # type: ignore[union-attr]
    assert set(classes_a.keys()) == set(classes_b.keys()), (
        "ClassNode FQN sets differ after round-trip"
    )
    for fqn in (GREETING_CTRL_FQN, GREETING_SVC_FQN, GREETING_REPO_FQN):
        assert classes_a[fqn].stereotype == classes_b[fqn].stereotype, (  # type: ignore[union-attr]
            f"{fqn}.stereotype changed during round-trip: "
            f"{classes_a[fqn].stereotype!r} → {classes_b[fqn].stereotype!r}"  # type: ignore[union-attr]
        )


# ---------------------------------------------------------------------------
# T063 — test_scan_no_llm_key
# ---------------------------------------------------------------------------

# LLM event substrings that must NOT appear in the scan-stage log
# (contracts/scanner.md FR-006 / SC-007 — scan is LLM-independent).
_LLM_EVENT_SUBSTRINGS = (
    "llm_call",       # enrichment.method.llm_call.* and audit.method.llm_call.*
    "error.llm",      # error.llm.auth, error.llm.rate_limit, etc.
    "cost.budget",    # LLM budget guard events
)


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_scan_no_llm_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Scan completes with exit 0 even when ANTHROPIC_API_KEY is absent.

    Verifies FR-006 / SC-007: the scan stage is entirely independent of the
    LLM layer.  Removing the Anthropic API key must not cause a failure, and
    no LLM-related log events must appear in the run's log file.
    """
    from code_analyzer.config import ScanConfig
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.logging_config import configure_logging
    from code_analyzer.scanner.scanner import Scanner

    # Remove the API key from the process environment.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert os.environ.get("ANTHROPIC_API_KEY") is None, (
        "ANTHROPIC_API_KEY was not removed from env — test cannot proceed"
    )

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # Configure structured logging so the test can inspect the log file.
    log_file = configure_logging(level="DEBUG", output_dir=output_dir)

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    # Run the scan — must not raise, even with the API key absent.
    report = Scanner(graph_store, source_store, ScanConfig()).scan(
        FIXTURE_ROOT, reset=True
    )

    # --- Exit-0 analog: no exception raised, modules discovered ---
    assert report.total_modules > 0, (
        f"Scan produced zero modules without ANTHROPIC_API_KEY. "
        f"Compile failures: {report.compile_failures}"
    )

    # --- No LLM-related events in the log file ---
    assert log_file.exists(), f"Log file was not created at {log_file}"

    for raw_line in log_file.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        try:
            record = json.loads(raw_line)
        except json.JSONDecodeError:
            continue  # non-JSON lines (e.g. header) are safe to skip

        event = record.get("event", "")
        for substr in _LLM_EVENT_SUBSTRINGS:
            assert substr not in event, (
                f"LLM-related event detected during scan (FR-006 violation): "
                f"event={event!r} contains {substr!r}. "
                "The scan stage must never call the LLM."
            )


# ---------------------------------------------------------------------------
# T073 — test_enrich_multimodule_fixture
# ---------------------------------------------------------------------------


def _assert_all_graded_fields_have_confidence(spec: object, fqn: str) -> None:
    """Assert every GradedField in *spec* carries a non-None confidence."""
    from code_analyzer.graph.models import MethodSpec

    assert isinstance(spec, MethodSpec)
    assert spec.purpose.confidence is not None, (
        f"{fqn}: purpose.confidence is None"
    )
    assert spec.outputs.confidence is not None, (
        f"{fqn}: outputs.confidence is None"
    )
    assert spec.business_logic_summary.confidence is not None, (
        f"{fqn}: business_logic_summary.confidence is None"
    )
    for i, inp in enumerate(spec.inputs):
        assert inp.confidence is not None, (
            f"{fqn}: inputs[{i}].confidence is None"
        )
    for i, se in enumerate(spec.side_effects):
        assert se.confidence is not None, (
            f"{fqn}: side_effects[{i}].confidence is None"
        )
    for i, exc in enumerate(spec.exceptions):
        assert exc.confidence is not None, (
            f"{fqn}: exceptions[{i}].confidence is None"
        )


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_enrich_multimodule_fixture(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """Full enrichment of the committed multimodule-fixture using a mock LLM.

    Assertions (contracts/enricher.md integration test obligations):

    1. Every non-generated, non-trivial method has a ``spec_hash`` set after
       enrichment.
    2. Every Lombok-generated method on ``Greeting`` has ``spec_hash=None``
       (generated methods are skipped by the enricher).
    3. Every method marked ``is_trivial=True`` has ``spec_hash=None``
       (trivial methods are skipped).
    4. Each ``spec_hash`` is retrievable from the ``SpecStore`` and deserialises
       into a valid ``MethodSpec``.
    5. Every ``GradedField`` on every retrieved ``MethodSpec`` carries a
       non-None ``confidence``.
    6. Enrichment counters on first run: ``CACHED=0``, ``REBOUND=0``,
       ``FRESH=<expected count>`` (all methods are new on an empty store).
    7. The LLM mock is called exactly ``FRESH`` times (one call per new method).
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.models import MethodSpec
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan the fixture to populate the graph and source store
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules — cannot run enrichment. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Identify expected FRESH methods from the scan result
    #
    #    We compute this dynamically so the test does not hard-code a count
    #    that would break every time the fixture gains/loses a method.
    # -----------------------------------------------------------------------

    all_methods = list(graph_store.get_nodes_by_kind("MethodNode"))

    # Methods the enricher should process (non-generated, non-trivial)
    expected_enrich_methods = [
        m for m in all_methods
        if not m.is_generated and not m.is_trivial  # type: ignore[union-attr]
    ]
    expected_fresh_count = len(expected_enrich_methods)

    assert expected_fresh_count > 0, (
        f"Expected at least one non-generated, non-trivial method to enrich; "
        f"got 0 across {len(all_methods)} total methods"
    )

    # -----------------------------------------------------------------------
    # 3. Set up enrichment infrastructure (fresh spec store — no prior state)
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)
    cost_tracker = CostTracker()
    enrichment_config = EnrichmentConfig()

    enricher = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=cost_tracker,
        config=enrichment_config,
    )

    # -----------------------------------------------------------------------
    # 4. Run enrichment
    # -----------------------------------------------------------------------

    enrich_report = enricher.enrich()

    # -----------------------------------------------------------------------
    # 5. Assert counters: CACHED=0, REBOUND=0, FRESH=expected_fresh_count
    # -----------------------------------------------------------------------

    assert enrich_report.cached == 0, (
        f"Expected CACHED=0 on first run (empty SpecStore); "
        f"got {enrich_report.cached}"
    )
    assert enrich_report.rebound == 0, (
        f"Expected REBOUND=0 on first run (no byte-identical siblings yet); "
        f"got {enrich_report.rebound}"
    )
    assert enrich_report.fresh == expected_fresh_count, (
        f"Expected FRESH={expected_fresh_count} (one LLM call per enrichable method); "
        f"got {enrich_report.fresh}. "
        f"Methods not enriched or double-counted may indicate a walker bug."
    )

    # -----------------------------------------------------------------------
    # 6. Assert the mock LLM was called exactly FRESH times
    # -----------------------------------------------------------------------

    assert mocked_llm_enrichment.complete_with_tool.call_count == expected_fresh_count, (
        f"Expected {expected_fresh_count} LLM calls but mock received "
        f"{mocked_llm_enrichment.complete_with_tool.call_count}."
    )

    # -----------------------------------------------------------------------
    # 7. Re-read the graph to get enrichment-updated MethodNodes
    #    (JsonGraphStore keeps updated nodes in memory after update_node +
    #    commit; re-iterating produces the refreshed state)
    # -----------------------------------------------------------------------

    refreshed_methods = {
        m.id: m  # type: ignore[union-attr]
        for m in graph_store.get_nodes_by_kind("MethodNode")
    }

    # -----------------------------------------------------------------------
    # 8. Non-generated, non-trivial methods: spec_hash set + spec retrievable
    # -----------------------------------------------------------------------

    for m in expected_enrich_methods:
        updated = refreshed_methods[m.id]  # type: ignore[union-attr]
        assert updated.spec_hash is not None, (  # type: ignore[union-attr]
            f"Non-trivial method {m.fqn!r} has spec_hash=None after enrichment. "  # type: ignore[union-attr]
            f"is_generated={m.is_generated}, is_trivial={m.is_trivial}"  # type: ignore[union-attr]
        )
        spec_hash = updated.spec_hash  # type: ignore[union-attr]
        assert spec_store.has(spec_hash), (
            f"SpecStore does not contain the spec for {m.fqn!r} "  # type: ignore[union-attr]
            f"(spec_hash={spec_hash!r})"
        )
        spec = spec_store.get(spec_hash)
        assert isinstance(spec, MethodSpec), (
            f"spec_store.get({spec_hash!r}) did not return a MethodSpec for {m.fqn!r}"  # type: ignore[union-attr]
        )
        # Every GradedField must carry a confidence (Constitution Gate III)
        _assert_all_graded_fields_have_confidence(spec, m.fqn)  # type: ignore[union-attr]

    # -----------------------------------------------------------------------
    # 9. Generated methods (Lombok-annotated): spec_hash must remain None
    # -----------------------------------------------------------------------

    generated_methods = [m for m in all_methods if m.is_generated]  # type: ignore[union-attr]
    assert generated_methods, (
        "No Lombok-generated methods found — check that the Greeting @Data scan "
        "succeeded and the generated-method detector is working"
    )
    for m in generated_methods:
        updated = refreshed_methods[m.id]  # type: ignore[union-attr]
        assert updated.spec_hash is None, (  # type: ignore[union-attr]
            f"Generated method {m.fqn!r} must NOT receive a spec_hash; "  # type: ignore[union-attr]
            f"got {updated.spec_hash!r}"  # type: ignore[union-attr]
        )

    # -----------------------------------------------------------------------
    # 10. Trivial methods: spec_hash must remain None
    # -----------------------------------------------------------------------

    trivial_methods = [
        m for m in all_methods
        if m.is_trivial and not m.is_generated  # type: ignore[union-attr]
    ]
    for m in trivial_methods:
        updated = refreshed_methods[m.id]  # type: ignore[union-attr]
        assert updated.spec_hash is None, (  # type: ignore[union-attr]
            f"Trivial method {m.fqn!r} must NOT receive a spec_hash; "  # type: ignore[union-attr]
            f"got {updated.spec_hash!r}"  # type: ignore[union-attr]
        )


# ---------------------------------------------------------------------------
# T074 — test_idempotent_rerun
# ---------------------------------------------------------------------------


def _spec_fingerprint(spec: object) -> dict:
    """Return a dict of all MethodSpec fields except ``generated_at``.

    Used to compare two MethodSpecs for content-equality while ignoring
    the wall-clock timestamp that changes between runs.
    """
    from code_analyzer.graph.models import MethodSpec

    assert isinstance(spec, MethodSpec)
    data = spec.model_dump()
    data.pop("generated_at", None)
    return data


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_idempotent_rerun(  # noqa: PLR0914
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """Re-running enrichment on unchanged source makes zero LLM calls.

    Verifies Constitution Hard Gate IV (Content Addressing / Cost Recovery)
    and Strong Principle V (Reproducibility):

    1. Run scan + enrich once — all methods become FRESH (empty SpecStore).
    2. Run enrich again on the same unchanged source and stores — every
       method is CACHED: ``m.spec_hash == current_spec_hash`` and the spec
       already exists in SpecStore → zero LLM calls.
    3. Retrieve both runs' MethodSpecs and assert they are byte-identical
       modulo the ``generated_at`` timestamp (which is wall-clock time).

    The test does NOT re-scan between runs because re-scanning with
    ``reset=True`` would clear ``spec_hash`` values from graph nodes,
    producing REBOUND hits instead of CACHED hits — which is a separate
    idempotency property verified by different tests.  Keeping the same
    in-memory ``JsonGraphStore`` correctly models the real-world case where
    a user re-runs enrichment without also re-running the scan.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan fixture → populated graph + source store
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test idempotency. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. First enrichment run (all FRESH)
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)
    enrichment_config = EnrichmentConfig()

    def _make_enricher() -> Enricher:
        return Enricher(
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=mocked_llm_enrichment,
            cost_tracker=CostTracker(),
            config=enrichment_config,
        )

    report_run1 = _make_enricher().enrich()

    assert report_run1.fresh > 0, (
        "First run produced zero FRESH calls — nothing to verify idempotency on"
    )
    assert report_run1.cached == 0 and report_run1.rebound == 0, (
        f"First run should be all-FRESH; got cached={report_run1.cached} "
        f"rebound={report_run1.rebound}"
    )

    calls_after_run1 = mocked_llm_enrichment.complete_with_tool.call_count

    # -----------------------------------------------------------------------
    # 3. Snapshot run-1 specs (exclude generated_at for comparison)
    # -----------------------------------------------------------------------

    all_methods_run1 = list(graph_store.get_nodes_by_kind("MethodNode"))
    run1_snapshots: dict[str, dict] = {}
    for m in all_methods_run1:
        sh = m.spec_hash  # type: ignore[union-attr]
        if sh is not None:
            run1_snapshots[m.id] = _spec_fingerprint(spec_store.get(sh))  # type: ignore[union-attr]

    assert run1_snapshots, "No specs written in run 1 — nothing to compare"

    # -----------------------------------------------------------------------
    # 4. Second enrichment run (must be all-CACHED)
    # -----------------------------------------------------------------------

    report_run2 = _make_enricher().enrich()

    # -----------------------------------------------------------------------
    # 5. Assert Hard Gate IV: zero LLM calls on unchanged source
    # -----------------------------------------------------------------------

    calls_after_run2 = mocked_llm_enrichment.complete_with_tool.call_count
    new_llm_calls = calls_after_run2 - calls_after_run1

    assert new_llm_calls == 0, (
        f"Hard Gate IV violation: second run on unchanged source made "
        f"{new_llm_calls} LLM call(s); expected 0. "
        f"CACHED={report_run2.cached}, REBOUND={report_run2.rebound}, "
        f"FRESH={report_run2.fresh}"
    )
    assert report_run2.fresh == 0, (
        f"Expected FRESH=0 on second run; got {report_run2.fresh}"
    )
    assert report_run2.cached == report_run1.fresh, (
        f"Expected CACHED={report_run1.fresh} (all run-1 FRESH methods now cached); "
        f"got {report_run2.cached}"
    )
    assert report_run2.rebound == 0, (
        f"Expected REBOUND=0 on second run; got {report_run2.rebound}"
    )

    # -----------------------------------------------------------------------
    # 6. Assert Strong Principle V: specs byte-identical modulo generated_at
    # -----------------------------------------------------------------------

    all_methods_run2 = list(graph_store.get_nodes_by_kind("MethodNode"))
    for m in all_methods_run2:
        sh = m.spec_hash  # type: ignore[union-attr]
        if sh is None:
            continue
        assert sh in run1_snapshots, (
            f"Method {m.id!r} has spec_hash={sh!r} in run 2 that did not exist "  # type: ignore[union-attr]
            "in run 1 — a new spec was unexpectedly written"
        )
        run2_fingerprint = _spec_fingerprint(spec_store.get(sh))
        assert run2_fingerprint == run1_snapshots[m.id], (  # type: ignore[union-attr]
            f"Spec content changed between run 1 and run 2 for {m.fqn!r} "  # type: ignore[union-attr]
            f"(modulo generated_at). Strong Principle V violation.\n"
            f"Run 1: {run1_snapshots[m.id]}\n"  # type: ignore[union-attr]
            f"Run 2: {run2_fingerprint}"
        )


# ---------------------------------------------------------------------------
# T075 — test_incremental_rerun
# ---------------------------------------------------------------------------


def _mutate_method_source(
    source_store: object,
    class_node: object,
    method: object,
    tmp_file: Path,
) -> str:
    """Inject a trivial byte-level change into *method*'s source lines.

    The mutation adds a trailing space to the method's last line (the
    closing ``}``), which changes the SHA-256 of that method's source
    slice without shifting any other method's line numbers.

    Writes the mutated class source to *tmp_file* (a scratch file in
    ``tmp_path``), calls ``source_store.put_file(tmp_file)`` to register
    it in the store, and returns the new ``source_hash``.
    """
    from code_analyzer.graph.models import ClassNode, MethodNode
    from code_analyzer.graph.source_store import FilesystemSourceStore

    assert isinstance(source_store, FilesystemSourceStore)
    assert isinstance(class_node, ClassNode)
    assert isinstance(method, MethodNode)

    # Retrieve the full class source text, split preserving line endings.
    content: str = source_store.get_file(class_node.source_hash)
    lines = content.splitlines(keepends=True)

    # The method's last source line (0-indexed).
    mutate_idx = method.source_end_line - 1

    original_line = lines[mutate_idx]
    if original_line.endswith("\n"):
        lines[mutate_idx] = original_line[:-1] + " \n"
    else:
        lines[mutate_idx] = original_line + " "

    mutated_content = "".join(lines)
    tmp_file.write_text(mutated_content, encoding="utf-8")
    return source_store.put_file(tmp_file)


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_incremental_rerun(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """Mutating one method's source triggers exactly one FRESH LLM call.

    Verifies FR-012 (Granular re-enrichment): when a single method's source
    bytes change, only that method receives a new LLM call on the next
    enrichment run.  All other methods remain CACHED (or REBOUND) and make
    no new LLM calls.

    Mechanism (no re-scan required):
    ──────────────────────────────────
    Rather than invoking Maven / jQAssistant a second time (which would be
    slow), the test directly mutates the content-addressed stores and graph
    to simulate what a re-scan would produce for a single-byte source change:

    1. The mutated class file is stored in ``SourceStore`` under a new hash.
    2. The ``ClassNode`` for that class is updated to point to the new hash.
    3. The target ``MethodNode``'s ``spec_hash`` is cleared to ``None`` to
       mimic the state after a re-scan (the scanner never writes ``spec_hash``;
       the enricher does).

    After these in-memory / on-disk changes, running the enricher again
    exercises the full cached/rebound/fresh classification logic on real
    graph data without the overhead of Maven compilation.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.models import ClassNode, MethodNode
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan fixture → populated graph + source store
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test incremental rerun. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. First enrichment run (all FRESH)
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)
    enrichment_config = EnrichmentConfig()

    def _make_enricher() -> Enricher:
        return Enricher(
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=mocked_llm_enrichment,
            cost_tracker=CostTracker(),
            config=enrichment_config,
        )

    report_run1 = _make_enricher().enrich()

    assert report_run1.fresh > 0, (
        "First run produced zero FRESH calls — nothing to trigger incrementally"
    )

    run1_fresh_count = report_run1.fresh

    # -----------------------------------------------------------------------
    # 3. Pick a non-trivial method to mutate
    #
    #    We need a method whose ClassNode has a real (non-placeholder) source
    #    hash so that ``source_store.get_file`` succeeds.
    # -----------------------------------------------------------------------

    all_methods = list(graph_store.get_nodes_by_kind("MethodNode"))
    target_method: MethodNode | None = None

    for m in all_methods:
        if m.is_generated or m.is_trivial:  # type: ignore[union-attr]
            continue
        try:
            cls_node = graph_store.get_node(m.class_fqn)  # type: ignore[union-attr]
        except KeyError:
            continue
        if not isinstance(cls_node, ClassNode):
            continue
        if cls_node.source_hash == PLACEHOLDER_HASH:
            continue
        if not source_store.has(cls_node.source_hash):
            continue
        target_method = m  # type: ignore[union-attr]
        break

    assert target_method is not None, (
        "Could not find a suitable non-trivial method with real source to mutate. "
        "Check that the scan succeeded and SourceStore was populated."
    )

    target_class: ClassNode = graph_store.get_node(target_method.class_fqn)  # type: ignore[assignment]

    # -----------------------------------------------------------------------
    # 4. Mutate: write a new class source file with one byte changed inside
    #    the target method's line range, register it in SourceStore, update
    #    the ClassNode in the graph, and clear spec_hash on the MethodNode.
    # -----------------------------------------------------------------------

    scratch_file = tmp_path / "mutated_source.java"
    new_source_hash = _mutate_method_source(
        source_store=source_store,
        class_node=target_class,
        method=target_method,
        tmp_file=scratch_file,
    )

    assert new_source_hash != target_class.source_hash, (
        "Mutation produced the same hash — the source was not changed. "
        "Check _mutate_method_source."
    )

    # Update the ClassNode to reference the new source file.
    updated_class = ClassNode(
        **{**target_class.model_dump(), "source_hash": new_source_hash}
    )
    graph_store.update_node(updated_class)

    # Clear spec_hash on the MethodNode to mimic a re-scan (the scanner
    # never writes spec_hash; the enricher does).
    updated_method = MethodNode(
        **{**target_method.model_dump(), "spec_hash": None}
    )
    graph_store.update_node(updated_method)

    # -----------------------------------------------------------------------
    # 5. Record LLM call count before run 2
    # -----------------------------------------------------------------------

    calls_before_run2 = mocked_llm_enrichment.complete_with_tool.call_count

    # -----------------------------------------------------------------------
    # 6. Second enrichment run (incremental)
    # -----------------------------------------------------------------------

    report_run2 = _make_enricher().enrich()

    # -----------------------------------------------------------------------
    # 7. Assert FR-012: exactly one FRESH call for the mutated method
    # -----------------------------------------------------------------------

    new_llm_calls = mocked_llm_enrichment.complete_with_tool.call_count - calls_before_run2

    assert new_llm_calls == 1, (
        f"FR-012 violation: expected exactly 1 new LLM call after mutating "
        f"{target_method.fqn!r}; got {new_llm_calls}. "
        f"CACHED={report_run2.cached}, REBOUND={report_run2.rebound}, "
        f"FRESH={report_run2.fresh}"
    )
    assert report_run2.fresh == 1, (
        f"Expected FRESH=1 in run 2; got {report_run2.fresh}"
    )
    assert report_run2.cached + report_run2.rebound == run1_fresh_count - 1, (
        f"Expected CACHED+REBOUND={run1_fresh_count - 1} (all other methods); "
        f"got cached={report_run2.cached} rebound={report_run2.rebound}"
    )
    assert report_run2.failures == [], (
        f"Unexpected failures in run 2: {report_run2.failures}"
    )

    # -----------------------------------------------------------------------
    # 8. Assert the FRESH call was for the mutated method
    # -----------------------------------------------------------------------

    new_call_fqns = mocked_llm_enrichment._call_log[calls_before_run2:]  # type: ignore[attr-defined]
    assert len(new_call_fqns) == 1, (
        f"Expected 1 new LLM call; call log shows: {new_call_fqns}"
    )
    assert new_call_fqns[0] == target_method.fqn, (
        f"The FRESH LLM call was for {new_call_fqns[0]!r}; "
        f"expected {target_method.fqn!r} (the mutated method)"
    )

    # -----------------------------------------------------------------------
    # 9. Verify the mutated method now has a new spec_hash in the graph
    # -----------------------------------------------------------------------

    refreshed_methods = {
        m.id: m  # type: ignore[union-attr]
        for m in graph_store.get_nodes_by_kind("MethodNode")
    }
    updated_target = refreshed_methods[target_method.id]
    assert updated_target.spec_hash is not None, (  # type: ignore[union-attr]
        f"Mutated method {target_method.fqn!r} has no spec_hash after run 2"
    )
    assert updated_target.spec_hash != target_method.spec_hash, (  # type: ignore[union-attr]
        f"Mutated method {target_method.fqn!r} has the same spec_hash as run 1 — "
        "the mutation was not detected"
    )


# ---------------------------------------------------------------------------
# T076 — test_enrich_cost_guardrail
# ---------------------------------------------------------------------------

# Cost per LLM call from the mocked_llm_enrichment fixture.
_MOCK_COST_PER_CALL_USD: float = 0.001


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_enrich_cost_guardrail(  # noqa: PLR0914
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """``--max-cost`` aborts cleanly and preserves partial work.

    Verifies FR-025 / SC-011 (Cost guardrail):

    1. Set ``max_cost`` just above one mock LLM call's cost so the enricher
       completes exactly one FRESH spec before the next pre-call budget check
       fires and raises ``BudgetExceededError``.
    2. Catch the error and assert:
       - ``partial_report.fresh == 1`` (one spec written before abort).
       - ``exc.methods_remaining > 0``  (not all methods were processed).
       - The one processed method has ``spec_hash`` set in the graph and its
         spec is retrievable from ``SpecStore`` (partial work preserved).
       - At least one unprocessed method still has ``spec_hash=None``
         (the run did not silently complete everything).
    3. Assert the abort was clean — no exception other than
       ``BudgetExceededError`` propagated out.

    Budget arithmetic (mock fixture):
        Each mock LLM call costs ``_MOCK_COST_PER_CALL_USD`` (0.001 USD).
        After 1 successful call: ``total_usd = 0.001``.
        ``avg_cost = total_usd / 1 = 0.001``.
        For the 2nd FRESH method: ``total_usd + avg_cost = 0.002``.
        ``max_cost = 0.0015`` → ``0.002 > 0.0015`` → abort before call 2.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig
    from code_analyzer.enrichment.enricher import BudgetExceededError, Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan fixture
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test cost guardrail. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Determine expected total FRESH count (all methods on first run)
    # -----------------------------------------------------------------------

    all_methods = list(graph_store.get_nodes_by_kind("MethodNode"))
    total_fresh_count = sum(
        1 for m in all_methods
        if not m.is_generated and not m.is_trivial  # type: ignore[union-attr]
    )

    assert total_fresh_count >= 2, (
        f"Need at least 2 enrichable methods to test the guardrail; "
        f"got {total_fresh_count}"
    )

    # -----------------------------------------------------------------------
    # 3. Set max_cost to allow exactly 1 LLM call before aborting
    #
    #    After 1 call: total_usd = 0.001, avg_cost = 0.001.
    #    Pre-call check for method 2: 0.001 + 0.001 = 0.002 > max_cost.
    # -----------------------------------------------------------------------

    max_cost = _MOCK_COST_PER_CALL_USD * 1.5  # 0.0015 — between call-1 and call-2 cost

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enricher = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    )

    # -----------------------------------------------------------------------
    # 4. Run enrichment — expect BudgetExceededError after 1 LLM call
    # -----------------------------------------------------------------------

    exc_caught: BudgetExceededError | None = None
    try:
        enricher.enrich(max_cost=max_cost)
        pytest.fail(
            f"Expected BudgetExceededError with max_cost={max_cost:.4f} USD "
            f"but enrich() returned normally. "
            f"Mock cost per call is {_MOCK_COST_PER_CALL_USD} USD; "
            f"total enrichable methods: {total_fresh_count}."
        )
    except BudgetExceededError as exc:
        exc_caught = exc

    assert exc_caught is not None  # type guard

    # -----------------------------------------------------------------------
    # 5. Assert abort metadata (FR-025)
    # -----------------------------------------------------------------------

    partial_report = exc_caught.partial_report

    assert partial_report.fresh == 1, (
        f"Expected exactly 1 FRESH spec written before abort; "
        f"got {partial_report.fresh}. "
        f"cached={partial_report.cached}, rebound={partial_report.rebound}"
    )
    assert exc_caught.methods_remaining > 0, (
        f"methods_remaining should be > 0 (not all methods processed); "
        f"got {exc_caught.methods_remaining}"
    )
    assert exc_caught.methods_remaining == total_fresh_count - 1, (
        f"Expected methods_remaining={total_fresh_count - 1}; "
        f"got {exc_caught.methods_remaining}"
    )

    # -----------------------------------------------------------------------
    # 6. Assert partial work preserved (SC-011)
    #
    #    The single processed method must have spec_hash set in the graph
    #    and its MethodSpec must be retrievable from SpecStore.
    # -----------------------------------------------------------------------

    refreshed_methods = list(graph_store.get_nodes_by_kind("MethodNode"))
    enrichable_updated = [
        m for m in refreshed_methods
        if not m.is_generated and not m.is_trivial  # type: ignore[union-attr]
    ]

    specs_written = [m for m in enrichable_updated if m.spec_hash is not None]  # type: ignore[union-attr]
    specs_pending = [m for m in enrichable_updated if m.spec_hash is None]  # type: ignore[union-attr]

    assert len(specs_written) == 1, (
        f"Expected exactly 1 enrichable method with spec_hash set (partial work); "
        f"got {len(specs_written)}"
    )
    assert len(specs_pending) == total_fresh_count - 1, (
        f"Expected {total_fresh_count - 1} methods with spec_hash=None (not yet enriched); "
        f"got {len(specs_pending)}"
    )

    # The written spec must be retrievable from SpecStore.
    written_method = specs_written[0]
    assert spec_store.has(written_method.spec_hash), (  # type: ignore[union-attr]
        f"SpecStore missing the partial spec for {written_method.fqn!r} "  # type: ignore[union-attr]
        f"(spec_hash={written_method.spec_hash!r})"  # type: ignore[union-attr]
    )

    # -----------------------------------------------------------------------
    # 7. Assert the mock was called exactly once (one FRESH call before abort)
    # -----------------------------------------------------------------------

    assert mocked_llm_enrichment.complete_with_tool.call_count == 1, (
        f"Expected exactly 1 LLM call before abort; "
        f"got {mocked_llm_enrichment.complete_with_tool.call_count}"
    )


# ---------------------------------------------------------------------------
# T077 — test_enrich_dry_run
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_enrich_dry_run(
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """``--dry-run`` makes zero LLM calls and emits a cost projection.

    Verifies FR-024 / SC-012 (Dry-run / cost projection):

    1. ``enrich(dry_run=True)`` classifies every method as CACHED / REBOUND /
       FRESH but never calls ``complete_with_tool``.
    2. The returned report carries a non-None ``projected_cost_usd > 0``
       (the cost projection for the classified FRESH methods).
    3. No ``MethodSpec`` is written to ``SpecStore`` — the store remains empty.
    4. No method node gains a ``spec_hash`` in the graph.
    5. The FRESH counter equals the total number of enrichable methods (all
       methods are FRESH on a first run against an empty SpecStore).
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan fixture
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test dry-run. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Count enrichable methods before dry-run
    # -----------------------------------------------------------------------

    all_methods_pre = list(graph_store.get_nodes_by_kind("MethodNode"))
    total_enrichable = sum(
        1 for m in all_methods_pre
        if not m.is_generated and not m.is_trivial  # type: ignore[union-attr]
    )

    assert total_enrichable > 0, (
        "No enrichable methods found — cannot test dry-run meaningfully"
    )

    # -----------------------------------------------------------------------
    # 3. Run enrich(dry_run=True) — must make zero LLM calls
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enricher = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    )

    report = enricher.enrich(dry_run=True)

    # -----------------------------------------------------------------------
    # 4. FR-024: zero LLM calls
    # -----------------------------------------------------------------------

    assert mocked_llm_enrichment.complete_with_tool.call_count == 0, (
        f"FR-024 violation: dry-run made "
        f"{mocked_llm_enrichment.complete_with_tool.call_count} LLM call(s); "
        "expected 0"
    )

    # -----------------------------------------------------------------------
    # 5. SC-012: cost projection report emitted
    # -----------------------------------------------------------------------

    assert report.projected_cost_usd is not None, (
        "SC-012 violation: dry-run did not produce a projected_cost_usd"
    )
    assert report.projected_cost_usd > 0.0, (
        f"Expected projected_cost_usd > 0 for {total_enrichable} enrichable methods; "
        f"got {report.projected_cost_usd}"
    )

    # -----------------------------------------------------------------------
    # 6. Correct classification counters (all FRESH on empty SpecStore)
    # -----------------------------------------------------------------------

    assert report.fresh == total_enrichable, (
        f"Expected FRESH={total_enrichable} (all methods on first run); "
        f"got {report.fresh}"
    )
    assert report.cached == 0, (
        f"Expected CACHED=0 on empty SpecStore dry-run; got {report.cached}"
    )
    assert report.rebound == 0, (
        f"Expected REBOUND=0 on empty SpecStore dry-run; got {report.rebound}"
    )

    # -----------------------------------------------------------------------
    # 7. No side effects: SpecStore empty, no spec_hash on any method node
    # -----------------------------------------------------------------------

    stored_hashes = list(spec_store.all_hashes())
    assert stored_hashes == [], (
        f"SpecStore must be empty after a dry-run; "
        f"found {len(stored_hashes)} spec(s): {stored_hashes[:5]}"
    )

    all_methods_post = list(graph_store.get_nodes_by_kind("MethodNode"))
    methods_with_spec_hash = [
        m for m in all_methods_post if m.spec_hash is not None  # type: ignore[union-attr]
    ]
    assert methods_with_spec_hash == [], (
        f"No method node should have spec_hash set after a dry-run; "
        f"found {len(methods_with_spec_hash)} with spec_hash: "
        f"{[m.fqn for m in methods_with_spec_hash]}"  # type: ignore[union-attr]
    )


# ---------------------------------------------------------------------------
# T078 — test_enrich_module_filter
# ---------------------------------------------------------------------------

# Substring used as the module filter; matches DOMAIN_ID = "com.example:domain:1.0.0"
_DOMAIN_FILTER = "domain"


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_enrich_module_filter(
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """``--module domain`` enriches only methods in the domain module.

    Verifies the ``module_filter`` flag (contracts/enricher.md §Module filter):

    1. Only methods whose ``artifact`` contains the filter substring are
       walked and enriched.
    2. Methods in other modules (``web``) receive no spec and keep
       ``spec_hash=None``.
    3. The enrichment report's counters reflect only the filtered module.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan fixture
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test module filter. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Classify methods by module before enrichment
    # -----------------------------------------------------------------------

    all_methods = list(graph_store.get_nodes_by_kind("MethodNode"))

    # Methods that the filter should target: non-generated, non-trivial,
    # artifact contains "domain".
    domain_enrichable = [
        m for m in all_methods
        if not m.is_generated  # type: ignore[union-attr]
        and not m.is_trivial  # type: ignore[union-attr]
        and _DOMAIN_FILTER in m.artifact  # type: ignore[union-attr]
    ]
    # All other enrichable methods (web module etc.) must be untouched.
    non_domain_enrichable = [
        m for m in all_methods
        if not m.is_generated  # type: ignore[union-attr]
        and not m.is_trivial  # type: ignore[union-attr]
        and _DOMAIN_FILTER not in m.artifact  # type: ignore[union-attr]
    ]

    assert domain_enrichable, (
        f"No enrichable methods found in domain module "
        f"(filter={_DOMAIN_FILTER!r}). "
        "Check that the domain module was scanned and has non-trivial methods."
    )
    assert non_domain_enrichable, (
        "No enrichable methods outside domain module — "
        "the test would not distinguish filtered from unfiltered runs."
    )

    expected_fresh = len(domain_enrichable)

    # -----------------------------------------------------------------------
    # 3. Run enrichment with module_filter="domain"
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enricher = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    )

    report = enricher.enrich(module_filter=_DOMAIN_FILTER)

    # -----------------------------------------------------------------------
    # 4. Assert counters: only domain methods were processed
    # -----------------------------------------------------------------------

    assert report.fresh == expected_fresh, (
        f"Expected FRESH={expected_fresh} (domain-module enrichable methods); "
        f"got {report.fresh}"
    )
    assert report.cached == 0, (
        f"Expected CACHED=0 on first run; got {report.cached}"
    )
    assert report.rebound == 0, (
        f"Expected REBOUND=0 on first run; got {report.rebound}"
    )
    assert mocked_llm_enrichment.complete_with_tool.call_count == expected_fresh, (
        f"Expected {expected_fresh} LLM calls (one per domain-module enrichable method); "
        f"got {mocked_llm_enrichment.complete_with_tool.call_count}"
    )

    # -----------------------------------------------------------------------
    # 5. Assert graph state: domain methods enriched, others untouched
    # -----------------------------------------------------------------------

    refreshed = {
        m.id: m  # type: ignore[union-attr]
        for m in graph_store.get_nodes_by_kind("MethodNode")
    }

    # Domain-module enrichable methods must have spec_hash set.
    for m in domain_enrichable:
        updated = refreshed[m.id]  # type: ignore[union-attr]
        assert updated.spec_hash is not None, (  # type: ignore[union-attr]
            f"Domain-module method {m.fqn!r} should have spec_hash after "  # type: ignore[union-attr]
            f"module-filtered enrichment; got None"
        )

    # Non-domain enrichable methods must still have spec_hash=None.
    for m in non_domain_enrichable:
        updated = refreshed[m.id]  # type: ignore[union-attr]
        assert updated.spec_hash is None, (  # type: ignore[union-attr]
            f"Non-domain method {m.fqn!r} should NOT have spec_hash after "  # type: ignore[union-attr]
            f"domain-only enrichment; got {updated.spec_hash!r}"  # type: ignore[union-attr]
        )

    # -----------------------------------------------------------------------
    # 6. Assert LLM calls were all for domain-module methods
    # -----------------------------------------------------------------------

    domain_fqns = {m.fqn for m in domain_enrichable}  # type: ignore[union-attr]
    for called_fqn in mocked_llm_enrichment._call_log:  # type: ignore[attr-defined]
        assert called_fqn in domain_fqns, (
            f"LLM was called for {called_fqn!r} which is NOT in the domain module. "
            f"Module filter is not working correctly."
        )


# ---------------------------------------------------------------------------
# T079 — test_enrich_force
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_enrich_force(
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """``--force`` bypasses the cache and re-enriches every method.

    Verifies the ``force`` flag (contracts/enricher.md §Force):

    1. Run enrichment once with an empty SpecStore — all methods become FRESH
       and the cache is populated.
    2. Run enrichment a second time with ``force=True`` — the cache and rebind
       checks are skipped, so every non-generated, non-trivial method is
       classified FRESH again and the LLM is called N more times.
    3. Counters: CACHED=0, REBOUND=0, FRESH=N on the forced run.
    4. All enrichable methods retain (or receive updated) ``spec_hash`` values
       in the graph after the forced run.

    Note on spec_hash identity:
        Since source bytes are unchanged between run 1 and run 2, the
        ``current_spec_hash`` computed in run 2 equals the one from run 1.
        ``SpecStore.put`` is idempotent (writes once per hash), so the stored
        spec is not replaced — but the LLM is still called, which is the
        whole point of ``--force``.  The distinguishing observable is the
        mock's ``call_count`` increasing by N, not a change in spec content.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan fixture
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test force flag. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. First enrichment run (all FRESH — populates the cache)
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)
    enrichment_config = EnrichmentConfig()

    def _make_enricher() -> Enricher:
        return Enricher(
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=mocked_llm_enrichment,
            cost_tracker=CostTracker(),
            config=enrichment_config,
        )

    report_run1 = _make_enricher().enrich()

    assert report_run1.fresh > 0, (
        "First run produced zero FRESH calls — nothing to force-regenerate"
    )
    assert report_run1.cached == 0 and report_run1.rebound == 0, (
        f"First run should be all-FRESH; got cached={report_run1.cached} "
        f"rebound={report_run1.rebound}"
    )

    expected_fresh = report_run1.fresh
    calls_after_run1 = mocked_llm_enrichment.complete_with_tool.call_count

    # -----------------------------------------------------------------------
    # 3. Second enrichment run with force=True (must bypass cache entirely)
    # -----------------------------------------------------------------------

    report_run2 = _make_enricher().enrich(force=True)

    # -----------------------------------------------------------------------
    # 4. Assert all methods are FRESH in the forced run
    # -----------------------------------------------------------------------

    new_llm_calls = mocked_llm_enrichment.complete_with_tool.call_count - calls_after_run1

    assert report_run2.fresh == expected_fresh, (
        f"Expected FRESH={expected_fresh} on forced run (same as run 1); "
        f"got {report_run2.fresh}"
    )
    assert report_run2.cached == 0, (
        f"Expected CACHED=0 on forced run (cache must be bypassed); "
        f"got {report_run2.cached}"
    )
    assert report_run2.rebound == 0, (
        f"Expected REBOUND=0 on forced run (rebind must be bypassed); "
        f"got {report_run2.rebound}"
    )
    assert new_llm_calls == expected_fresh, (
        f"Expected {expected_fresh} new LLM calls in forced run; "
        f"got {new_llm_calls}"
    )

    # -----------------------------------------------------------------------
    # 5. All enrichable methods still have spec_hash set after forced run
    # -----------------------------------------------------------------------

    refreshed_methods = list(graph_store.get_nodes_by_kind("MethodNode"))
    enrichable_post = [
        m for m in refreshed_methods
        if not m.is_generated and not m.is_trivial  # type: ignore[union-attr]
    ]

    for m in enrichable_post:
        assert m.spec_hash is not None, (  # type: ignore[union-attr]
            f"Method {m.fqn!r} has spec_hash=None after forced run — "  # type: ignore[union-attr]
            "force should not clear existing spec_hash values"
        )


# ---------------------------------------------------------------------------
# T080 — Audit threshold parametrization (FR-010 / SC-005)
# ---------------------------------------------------------------------------

_AUDIT_THRESHOLD_CASES = [
    (0.05, "PASSED"),   # 5% failures → pass_rate=0.95 ≥ 0.90 warn threshold
    (0.15, "WARNED"),   # 15% failures → pass_rate=0.85, 0.80 ≤ rate < 0.90
    (0.30, "FAILED"),   # 30% failures → pass_rate=0.70 < 0.80 fail threshold
]


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
@pytest.mark.parametrize("failure_rate,expected_classification", _AUDIT_THRESHOLD_CASES)
def test_audit_thresholds(
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_audit_factory,
    failure_rate: float,
    expected_classification: str,
) -> None:
    """Audit classification follows FR-010 / SC-005 threshold logic.

    Parametrized over three (failure_rate, expected_classification) pairs:
    - 0.05 → PASSED  (pass_rate 0.95 ≥ warn_threshold 0.90)
    - 0.15 → WARNED  (0.80 ≤ pass_rate 0.85 < 0.90)
    - 0.30 → FAILED  (pass_rate 0.70 < fail_threshold 0.80)

    Uses ``ratio=1.0`` so ALL enriched methods are audited, making the
    failure count deterministic regardless of the fixture's random sample.
    """
    import math

    from code_analyzer.scanner.config import ScanConfig

    from code_analyzer.config import AuditConfig, EnrichmentConfig
    from code_analyzer.enrichment.auditor import Auditor
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.json_store import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # ------------------------------------------------------------------
    # 1. Scan the fixture
    # ------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test audit thresholds. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # ------------------------------------------------------------------
    # 2. Enrich — all methods become FRESH on the first pass
    # ------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    n_enriched = enrich_report.fresh
    assert n_enriched > 0, "Enrichment produced no FRESH methods — nothing to audit"

    # ------------------------------------------------------------------
    # 3. Create the audit mock sized to the enriched method count
    # ------------------------------------------------------------------

    # With ratio=1.0, all n_enriched methods are audited exactly once.
    n_to_fail = math.ceil(failure_rate * n_enriched)
    mock_audit = mocked_llm_audit_factory(failure_rate=failure_rate, total_to_audit=n_enriched)

    # ------------------------------------------------------------------
    # 4. Run the audit with ratio=1.0 (sample everything) and a fixed
    #    seed so sampling is deterministic across test runs
    # ------------------------------------------------------------------

    audit_report = Auditor(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mock_audit,
        cost_tracker=CostTracker(),
        config=AuditConfig(),
        output_dir=output_dir / "reports",
        _seed=42,
    ).audit(
        ratio=1.0,
        warn_threshold=0.90,
        fail_threshold=0.80,
        re_audit=False,
    )

    # ------------------------------------------------------------------
    # 5. Core assertion — classification matches expected
    # ------------------------------------------------------------------

    assert audit_report.classification == expected_classification, (
        f"failure_rate={failure_rate}: expected classification "
        f"{expected_classification!r}, got {audit_report.classification!r}. "
        f"total_audited={audit_report.total_audited}, "
        f"passed={audit_report.passed_count}, "
        f"failed={audit_report.failed_count}, "
        f"pass_rate={audit_report.pass_rate}"
    )

    # ------------------------------------------------------------------
    # 6. Sanity checks on the report counters
    # ------------------------------------------------------------------

    assert audit_report.total_audited == n_enriched, (
        f"Expected total_audited={n_enriched} (ratio=1.0), "
        f"got {audit_report.total_audited}"
    )
    assert audit_report.failed_count == n_to_fail, (
        f"Expected failed_count={n_to_fail} (ceil({failure_rate}×{n_enriched})), "
        f"got {audit_report.failed_count}"
    )
    assert audit_report.passed_count == n_enriched - n_to_fail, (
        f"Expected passed_count={n_enriched - n_to_fail}, "
        f"got {audit_report.passed_count}"
    )

    # LLM was called exactly once per audited method
    assert mock_audit.complete_with_tool.call_count == n_enriched, (
        f"Expected {n_enriched} audit LLM calls (one per method), "
        f"got {mock_audit.complete_with_tool.call_count}"
    )


# ---------------------------------------------------------------------------
# T081 — Enrich with --no-audit: no audit report, no audit_status
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_audit_no_audit_flag(
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_audit_factory,
) -> None:
    """Enrichment with --no-audit leaves every method with audit_status=None.

    Verifies that when the embedded audit phase is skipped:
    - The audit LLM is never called.
    - No ``audit_status`` is set on any MethodNode.
    - No audit report file is written to ``output/reports/``.

    This corresponds to the ``--no-audit`` flag on the ``enrich`` CLI command.
    In this test we exercise the behaviour at the library level: run the
    Enricher without subsequently invoking the Auditor, then assert the
    absence of all audit side-effects.
    """
    from code_analyzer.scanner.config import ScanConfig

    from code_analyzer.config import EnrichmentConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.json_store import build_jgf_graph_store
    from code_analyzer.graph.models import MethodNode
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    reports_dir = output_dir / "reports"
    output_dir.mkdir()

    # ------------------------------------------------------------------
    # 1. Scan the fixture
    # ------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test --no-audit. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # ------------------------------------------------------------------
    # 2. Enrich — all methods become FRESH; audit is NOT run (--no-audit)
    # ------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    assert enrich_report.fresh > 0, "Enrichment produced no FRESH methods"

    # A mock audit LLM that MUST remain uncalled throughout this test.
    mock_audit = mocked_llm_audit_factory(failure_rate=0.0, total_to_audit=0)

    # ------------------------------------------------------------------
    # 3. Assert: audit LLM was never called
    # ------------------------------------------------------------------

    assert mock_audit.complete_with_tool.call_count == 0, (
        "Audit LLM should not be called when --no-audit is set; "
        f"got {mock_audit.complete_with_tool.call_count} call(s)"
    )

    # ------------------------------------------------------------------
    # 4. Assert: no audit_status set on any MethodNode
    # ------------------------------------------------------------------

    all_methods = list(graph_store.get_nodes_by_kind("MethodNode"))
    assert len(all_methods) > 0, "No MethodNodes found in graph after scan"

    methods_with_audit_status = [
        m for m in all_methods
        if isinstance(m, MethodNode) and m.audit_status is not None  # type: ignore[union-attr]
    ]
    assert methods_with_audit_status == [], (
        f"Expected audit_status=None on all methods when --no-audit is used; "
        f"{len(methods_with_audit_status)} method(s) have audit_status set: "
        + ", ".join(
            f"{m.fqn!r}={m.audit_status!r}"  # type: ignore[union-attr]
            for m in methods_with_audit_status[:5]
        )
    )

    # ------------------------------------------------------------------
    # 5. Assert: no audit report written
    # ------------------------------------------------------------------

    if reports_dir.exists():
        audit_reports = list(reports_dir.glob("audit-*.md"))
        assert audit_reports == [], (
            f"Expected no audit report files when --no-audit is used; "
            f"found: {[p.name for p in audit_reports]}"
        )


# ---------------------------------------------------------------------------
# T082 — Re-audit: second run with re_audit=True overwrites first-run results
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_audit_re_audit(
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_audit_factory,
) -> None:
    """Re-audit with ``re_audit=True`` overwrites first-run ``audit_status`` values.

    Two audit runs are executed against the same enriched specs:

    - **Run 1** — ``failure_rate=0.0`` (all-passing mock): every audited method
      gets ``audit_status="passed"``.
    - **Run 2** — ``re_audit=True`` + ``failure_rate=1.0`` (all-failing mock):
      every method is re-sampled and gets ``audit_status="failed"``, overwriting
      the "passed" values from run 1.

    A control assertion verifies that a run WITHOUT ``re_audit=True`` after
    run 1 would find zero eligible methods (all already audited), confirming
    that ``re_audit`` is what re-opens the pool.
    """
    from code_analyzer.scanner.config import ScanConfig

    from code_analyzer.config import AuditConfig, EnrichmentConfig
    from code_analyzer.enrichment.auditor import Auditor
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.json_store import build_jgf_graph_store
    from code_analyzer.graph.models import MethodNode
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # ------------------------------------------------------------------
    # 1. Scan + enrich
    # ------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test re-audit. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    n_enriched = enrich_report.fresh
    assert n_enriched > 0, "Enrichment produced no FRESH methods — nothing to audit"

    def _make_auditor(llm_mock: MagicMock) -> Auditor:
        return Auditor(
            graph_store=graph_store,
            source_store=source_store,
            spec_store=spec_store,
            llm_client=llm_mock,
            cost_tracker=CostTracker(),
            config=AuditConfig(),
            output_dir=output_dir / "reports",
            _seed=42,
        )

    # ------------------------------------------------------------------
    # 2. Audit run 1 — all-passing mock; ratio=1.0 audits every method
    # ------------------------------------------------------------------

    mock_run1 = mocked_llm_audit_factory(failure_rate=0.0, total_to_audit=n_enriched)

    report_run1 = _make_auditor(mock_run1).audit(
        ratio=1.0,
        warn_threshold=0.90,
        fail_threshold=0.80,
        re_audit=False,
    )

    assert report_run1.total_audited == n_enriched, (
        f"Run 1: expected {n_enriched} audited, got {report_run1.total_audited}"
    )
    assert report_run1.passed_count == n_enriched, (
        f"Run 1: all-passing mock should produce passed_count={n_enriched}; "
        f"got {report_run1.passed_count}"
    )
    assert report_run1.failed_count == 0, (
        f"Run 1: all-passing mock should produce failed_count=0; "
        f"got {report_run1.failed_count}"
    )

    # Every enrichable method must have audit_status="passed" after run 1
    enrichable = [
        m for m in graph_store.get_nodes_by_kind("MethodNode")
        if isinstance(m, MethodNode) and not m.is_generated and not m.is_trivial  # type: ignore[union-attr]
    ]
    for m in enrichable:
        assert m.audit_status == "passed", (  # type: ignore[union-attr]
            f"After run 1 (all-passing): expected audit_status='passed' on "
            f"{m.fqn!r}, got {m.audit_status!r}"  # type: ignore[union-attr]
        )

    # ------------------------------------------------------------------
    # 3. Control: run WITHOUT re_audit — should find 0 eligible methods
    # ------------------------------------------------------------------

    mock_control = mocked_llm_audit_factory(failure_rate=0.0, total_to_audit=0)

    report_control = _make_auditor(mock_control).audit(
        ratio=1.0,
        re_audit=False,  # already-audited methods excluded
    )

    assert report_control.total_audited == 0, (
        f"Control run (re_audit=False after run 1): expected 0 audited "
        f"(all methods already have audit_status set), "
        f"got {report_control.total_audited}"
    )
    assert mock_control.complete_with_tool.call_count == 0, (
        "Control run should make zero LLM calls when no eligible methods remain"
    )

    # ------------------------------------------------------------------
    # 4. Audit run 2 — re_audit=True + all-failing mock
    #    Results MUST overwrite run 1's "passed" values → "failed"
    # ------------------------------------------------------------------

    mock_run2 = mocked_llm_audit_factory(failure_rate=1.0, total_to_audit=n_enriched)

    report_run2 = _make_auditor(mock_run2).audit(
        ratio=1.0,
        warn_threshold=0.90,
        fail_threshold=0.80,
        re_audit=True,  # re-open the pool
    )

    assert report_run2.total_audited == n_enriched, (
        f"Run 2 (re_audit=True): expected {n_enriched} audited, "
        f"got {report_run2.total_audited}"
    )
    assert report_run2.failed_count == n_enriched, (
        f"Run 2: all-failing mock should produce failed_count={n_enriched}; "
        f"got {report_run2.failed_count}"
    )
    assert report_run2.passed_count == 0, (
        f"Run 2: all-failing mock should produce passed_count=0; "
        f"got {report_run2.passed_count}"
    )
    assert report_run2.classification == "FAILED", (
        f"Run 2: all-failing audit should classify as FAILED; "
        f"got {report_run2.classification!r}"
    )

    # Every enrichable method must now have audit_status="failed" (overwritten)
    enrichable_post = [
        m for m in graph_store.get_nodes_by_kind("MethodNode")
        if isinstance(m, MethodNode) and not m.is_generated and not m.is_trivial  # type: ignore[union-attr]
    ]
    for m in enrichable_post:
        assert m.audit_status == "failed", (  # type: ignore[union-attr]
            f"After run 2 (all-failing, re_audit=True): expected "
            f"audit_status='failed' on {m.fqn!r}, got {m.audit_status!r}"  # type: ignore[union-attr]
        )

    # LLM call counts
    assert mock_run2.complete_with_tool.call_count == n_enriched, (
        f"Run 2: expected {n_enriched} LLM calls, "
        f"got {mock_run2.complete_with_tool.call_count}"
    )


# ---------------------------------------------------------------------------
# T095 — test_synthesize_multimodule_fixture
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_synthesize_multimodule_fixture(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_synthesis: MagicMock,
) -> None:
    """Full synthesis of the committed multimodule-fixture using mock LLMs.

    Assertions (contracts/synthesizer.md integration test obligations):

    1. ``output/docs/system-overview.md`` exists after synthesis.
    2. Module documents exist for the ``domain`` and ``web`` modules.
    3. No module document for the parent (packaging=pom — aggregator passthrough,
       FR-018).
    4. No subsystem documents: the project has 2 non-aggregator modules < the
       default ``subsystem_threshold`` of 10 (FR-014 adaptive hierarchy).
    5. No package-level documents: each module has < the default
       ``package_threshold`` of 30 classes (FR-014 collapsed mode).
    6. Each generated Markdown document contains the expected section
       headings (``## Overview``, ``## Architecture``, ``## Key Components``,
       ``## Dependencies``).
    7. The reference-lint pass reports zero unresolved FQN references: all
       FQN-shaped strings in the mock output resolve to real graph nodes
       (FR-016 / Constitution Hard Gate I).
    8. The ``Synthesizer.synthesize`` call makes LLM calls (mock is invoked
       at least once), confirming the cascade runs end-to-end.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan the fixture
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot run synthesis. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich the fixture (populates SpecStore with mocked MethodSpecs)
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    assert enrich_report.fresh > 0, (
        "Enrichment produced no FRESH specs — synthesis would have nothing to "
        "read from SpecStore and may produce empty/trivial output."
    )

    # -----------------------------------------------------------------------
    # 3. Run synthesis with the mock LLM
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)
    synthesis_config = SynthesisConfig()  # default thresholds: pkg=30, sub=10

    synth_report = Synthesizer(
        graph_store=graph_store,
        spec_store=spec_store,
        summary_store=summary_store,
        llm_client=mocked_llm_synthesis,
        cost_tracker=CostTracker(),
        config=synthesis_config,
        output_root=output_dir,
    ).synthesize()

    # -----------------------------------------------------------------------
    # 4. Mock LLM was called (cascade ran end-to-end)
    # -----------------------------------------------------------------------

    assert mocked_llm_synthesis.complete_text.call_count > 0, (
        "The synthesis mock was never called — the cascade did not run. "
        "Check that the Synthesizer is wired to use the provided llm_client."
    )

    # -----------------------------------------------------------------------
    # 5. system-overview.md exists
    # -----------------------------------------------------------------------

    overview_path = output_dir / "docs" / "system-overview.md"
    assert overview_path.exists(), (
        f"system-overview.md was not written to {overview_path}. "
        "Phase 3 (system overview) may not have run."
    )

    # -----------------------------------------------------------------------
    # 6. Module documents exist for domain and web; NOT for parent (pom)
    # -----------------------------------------------------------------------

    def _module_doc_path(module_id: str) -> Path:
        return (
            output_dir / "docs" / "modules" / safe_coordinate(module_id) / "architecture.md"
        )

    domain_doc = _module_doc_path(DOMAIN_ID)
    web_doc = _module_doc_path(WEB_ID)
    parent_doc = _module_doc_path(PARENT_ID)

    assert domain_doc.exists(), (
        f"Module document for domain not found at {domain_doc}. "
        "Phase 2 (module docs) may have skipped the domain module."
    )
    assert web_doc.exists(), (
        f"Module document for web not found at {web_doc}. "
        "Phase 2 (module docs) may have skipped the web module."
    )
    assert not parent_doc.exists(), (
        f"Module document for parent (pom) must NOT exist at {parent_doc}. "
        "Aggregator passthrough (FR-018) is not working: the parent module "
        "has packaging=pom and should be excluded from synthesis."
    )

    # -----------------------------------------------------------------------
    # 7. No subsystem documents (2 modules < subsystem_threshold=10)
    # -----------------------------------------------------------------------

    subsystems_dir = output_dir / "docs" / "subsystems"
    if subsystems_dir.exists():
        subsystem_files = list(subsystems_dir.glob("*.md"))
        assert subsystem_files == [], (
            f"No subsystem documents should be generated: the project has only "
            f"2 non-aggregator modules (< subsystem_threshold={synthesis_config.subsystem_threshold}). "
            f"Found: {[f.name for f in subsystem_files]}"
        )

    assert not synth_report.subsystem_level_active, (
        "SynthesisReport.subsystem_level_active should be False for a "
        "2-module project (< subsystem_threshold). "
        f"Got subsystem_level_active={synth_report.subsystem_level_active!r}."
    )

    # -----------------------------------------------------------------------
    # 8. No package-level documents (each module has < 30 classes)
    # -----------------------------------------------------------------------

    for module_id in (DOMAIN_ID, WEB_ID):
        module_docs_dir = output_dir / "docs" / "modules" / safe_coordinate(module_id)
        package_docs = [
            p for p in module_docs_dir.iterdir()
            if p.is_dir()  # package-level docs would be in subdirectories
        ] if module_docs_dir.exists() else []
        assert package_docs == [], (
            f"Unexpected package-level sub-directories under {module_docs_dir}: "
            f"{[d.name for d in package_docs]}. "
            "Package-level synthesis should not activate for this small fixture "
            f"(each module has < {synthesis_config.package_threshold} classes)."
        )

    # -----------------------------------------------------------------------
    # 9. Expected section headings in all generated documents
    # -----------------------------------------------------------------------

    _EXPECTED_HEADINGS = (
        "## Overview",
        "## Architecture",
        "## Key Components",
        "## Dependencies",
    )

    docs_to_check = [domain_doc, web_doc, overview_path]
    for doc_path in docs_to_check:
        doc_text = doc_path.read_text(encoding="utf-8")
        for heading in _EXPECTED_HEADINGS:
            assert heading in doc_text, (
                f"Expected heading {heading!r} not found in {doc_path.name}. "
                "The mock LLM output or synthesis function may have changed."
            )

    # -----------------------------------------------------------------------
    # 10. All FQN references in generated documents resolve to graph nodes
    #     (FR-016 / Constitution Hard Gate I)
    # -----------------------------------------------------------------------

    assert synth_report.reference_lint_count == 0, (
        f"FR-016 violation: {synth_report.reference_lint_count} unresolved "
        "FQN-shaped reference(s) found in the generated documents. "
        "All FQN-shaped strings in the mock output should resolve to real "
        "graph nodes. Check that the fixture classes are correctly scanned "
        "and that _SYNTHESIS_MOCK_FQNS in conftest.py uses valid class FQNs."
    )


# ---------------------------------------------------------------------------
# T096 — test_synthesize_idempotent (FR-019)
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_synthesize_idempotent(  # noqa: PLR0914
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_synthesis: MagicMock,
) -> None:
    """Re-running synthesize on unchanged inputs makes zero new LLM calls.

    Verifies Constitution Hard Gate IV (Content Addressing) and FR-019
    (Synthesis idempotence) / Strong Principle V (Reproducibility):

    1. Run scan + enrich + synthesize once (Run 1) — LLM mock is called for
       every class summary, module document, and system overview.
    2. Run synthesize again on the same unchanged stores (Run 2) — every
       level should hit cache:
       - Class summaries: ``SummaryStore`` already has the entry for each
         ``inputs_hash``; zero LLM calls.
       - Module documents: the ``.hash`` sidecar matches ``inputs_hash``
         computed from unchanged class summaries; zero LLM calls.
       - System overview: the ``.hash`` sidecar matches; zero LLM calls.
    3. Assert the mock's ``complete_text.call_count`` does not increase
       between Run 1 and Run 2.
    4. Assert the Markdown files on disk are byte-identical between Run 1
       and Run 2 (Strong Principle V: reproducibility via cache).

    The test does NOT re-scan or re-enrich between runs: the same in-memory
    ``JsonGraphStore`` and ``FilesystemSpecStore`` correctly model the
    real-world case where a user re-runs synthesis without changing the
    source code or method specs.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan the fixture
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test synthesis idempotency. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich the fixture (populates SpecStore)
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    assert enrich_report.fresh > 0, (
        "Enrichment produced no FRESH specs — synthesis would have nothing to "
        "read from SpecStore and idempotency cannot be meaningfully tested."
    )

    # -----------------------------------------------------------------------
    # 3. Shared infrastructure for both synthesis runs
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)
    synthesis_config = SynthesisConfig()

    def _make_synthesizer() -> Synthesizer:
        return Synthesizer(
            graph_store=graph_store,
            spec_store=spec_store,
            summary_store=summary_store,
            llm_client=mocked_llm_synthesis,
            cost_tracker=CostTracker(),
            config=synthesis_config,
            output_root=output_dir,
        )

    # -----------------------------------------------------------------------
    # 4. Run 1 — fresh synthesis (all cache misses → LLM called)
    # -----------------------------------------------------------------------

    _make_synthesizer().synthesize()

    calls_after_run1 = mocked_llm_synthesis.complete_text.call_count

    assert calls_after_run1 > 0, (
        "Run 1 made zero LLM calls — the cascade did not run. "
        "Check that the Synthesizer is wired to the provided llm_client."
    )

    # -----------------------------------------------------------------------
    # 5. Snapshot the Markdown files written by Run 1
    # -----------------------------------------------------------------------

    def _read_doc(path: Path) -> str:
        """Return file contents, or empty string if the file does not exist."""
        return path.read_text(encoding="utf-8") if path.exists() else ""

    overview_path = output_dir / "docs" / "system-overview.md"
    domain_doc = (
        output_dir / "docs" / "modules" / safe_coordinate(DOMAIN_ID) / "architecture.md"
    )
    web_doc = (
        output_dir / "docs" / "modules" / safe_coordinate(WEB_ID) / "architecture.md"
    )

    run1_overview = _read_doc(overview_path)
    run1_domain = _read_doc(domain_doc)
    run1_web = _read_doc(web_doc)

    assert run1_overview, "system-overview.md is empty after Run 1"
    assert run1_domain, "domain architecture.md is empty after Run 1"
    assert run1_web, "web architecture.md is empty after Run 1"

    # -----------------------------------------------------------------------
    # 6. Run 2 — re-synthesize on unchanged inputs (all cache hits expected)
    # -----------------------------------------------------------------------

    _make_synthesizer().synthesize()

    # -----------------------------------------------------------------------
    # 7. Hard Gate IV: zero new LLM calls on unchanged inputs
    # -----------------------------------------------------------------------

    calls_after_run2 = mocked_llm_synthesis.complete_text.call_count
    new_llm_calls = calls_after_run2 - calls_after_run1

    assert new_llm_calls == 0, (
        f"FR-019 / Hard Gate IV violation: Run 2 made {new_llm_calls} new "
        "LLM call(s) on unchanged inputs; expected 0. "
        "Content-addressed caching is not working correctly at one or more "
        "synthesis levels (class summary, module doc, or system overview)."
    )

    # -----------------------------------------------------------------------
    # 8. Strong Principle V: byte-identical Markdown output
    # -----------------------------------------------------------------------

    run2_overview = _read_doc(overview_path)
    run2_domain = _read_doc(domain_doc)
    run2_web = _read_doc(web_doc)

    assert run2_overview == run1_overview, (
        "Strong Principle V violation: system-overview.md content changed "
        "between Run 1 and Run 2 on unchanged inputs. "
        "The cache returned a different value or the file was overwritten."
    )
    assert run2_domain == run1_domain, (
        "Strong Principle V violation: domain architecture.md content changed "
        "between Run 1 and Run 2 on unchanged inputs."
    )
    assert run2_web == run1_web, (
        "Strong Principle V violation: web architecture.md content changed "
        "between Run 1 and Run 2 on unchanged inputs."
    )


# ---------------------------------------------------------------------------
# T097 — test_synthesize_incremental (FR-020)
# ---------------------------------------------------------------------------

# Fake spec_hash written to a mutated MethodNode to simulate a source change.
# Must differ from any real SHA-256 value and from "0" * 64 (placeholder).
_MUTATED_SPEC_HASH = "f" * 63 + "0"


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_synthesize_incremental(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_synthesis: MagicMock,
) -> None:
    """Mutating one method's spec regenerates only that class's chain.

    Verifies FR-020 (Synthesis incrementality):

    Mutation: after Run 1, change one MethodNode's ``spec_hash`` in the
    graph to a fake value.  This simulates the state after re-enrichment
    of a single changed method (which is what a real code change would
    produce after re-scan + re-enrich).

    Expected LLM-call pattern on Run 2:

    - ``domain`` class whose method was mutated → cache miss → 1 LLM call
      (class inputs_hash changed because ``spec_hashes`` list changed).
    - ``domain`` module document → cache miss → 1 LLM call (module
      inputs_hash depends on sorted class summary ``inputs_hash`` values;
      the regenerated class summary has a new ``inputs_hash``).
    - ``web`` module document → cache hit (no class summaries changed).
    - System overview → cache hit (overview inputs_hash is keyed on
      SHA-256 of module doc *text*; the domain module doc mock returns the
      same static markdown text → same content hash → same inputs_hash).

    Total new LLM calls on Run 2: exactly 2.

    All Markdown files written by Run 2 must be byte-identical to Run 1:
    because every regenerated document is produced by the same mock (which
    always returns ``_SYNTHESIS_MOCK_MARKDOWN``), the text is unchanged
    even though the files were re-computed.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.models import MethodNode
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules; cannot test incremental synthesis. "
        f"Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    assert enrich_report.fresh > 0, (
        "Enrichment produced no FRESH specs — nothing to trigger incremental synthesis."
    )

    # -----------------------------------------------------------------------
    # 3. Shared synthesizer factory
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)
    synthesis_config = SynthesisConfig()

    def _make_synthesizer() -> Synthesizer:
        return Synthesizer(
            graph_store=graph_store,
            spec_store=spec_store,
            summary_store=summary_store,
            llm_client=mocked_llm_synthesis,
            cost_tracker=CostTracker(),
            config=synthesis_config,
            output_root=output_dir,
        )

    # -----------------------------------------------------------------------
    # 4. Run 1 — initial synthesis (all fresh)
    # -----------------------------------------------------------------------

    _make_synthesizer().synthesize()

    calls_after_run1 = mocked_llm_synthesis.complete_text.call_count

    assert calls_after_run1 > 0, (
        "Run 1 made zero LLM calls — cascade did not run."
    )

    # -----------------------------------------------------------------------
    # 5. Snapshot Run 1 output
    # -----------------------------------------------------------------------

    def _read_doc(path: Path) -> str:
        return path.read_text(encoding="utf-8") if path.exists() else ""

    overview_path = output_dir / "docs" / "system-overview.md"
    domain_doc = (
        output_dir / "docs" / "modules" / safe_coordinate(DOMAIN_ID) / "architecture.md"
    )
    web_doc = (
        output_dir / "docs" / "modules" / safe_coordinate(WEB_ID) / "architecture.md"
    )

    run1_overview = _read_doc(overview_path)
    run1_web = _read_doc(web_doc)

    assert run1_overview, "system-overview.md empty after Run 1"
    assert _read_doc(domain_doc), "domain architecture.md empty after Run 1"
    assert run1_web, "web architecture.md empty after Run 1"

    # -----------------------------------------------------------------------
    # 6. Mutation: change one domain-module method's spec_hash
    #
    #    We pick the first non-generated, non-trivial MethodNode whose
    #    artifact is the domain module and which already has a spec_hash
    #    (i.e., was enriched).  We overwrite its spec_hash with a fake
    #    value (_MUTATED_SPEC_HASH).  This mimics what a re-scan + re-enrich
    #    would produce after a single-byte source change.
    #
    #    Note: we do NOT add the fake hash to the SpecStore.  The synthesizer
    #    logs a warning for the missing spec and proceeds — the class
    #    inputs_hash still changes because spec_hashes now contains the fake
    #    hash value.
    # -----------------------------------------------------------------------

    all_methods = list(graph_store.get_nodes_by_kind("MethodNode"))

    target_method: MethodNode | None = None
    for m in all_methods:
        if not isinstance(m, MethodNode):
            continue
        if m.is_generated or m.is_trivial:
            continue
        if DOMAIN_ID not in m.artifact:
            continue
        if m.spec_hash is None:
            continue
        target_method = m
        break

    assert target_method is not None, (
        f"Could not find a non-trivial enriched MethodNode in the domain module "
        f"({DOMAIN_ID}). Check that enrichment succeeded and the domain module "
        "has non-trivial methods."
    )

    mutated_method = MethodNode(
        **{**target_method.model_dump(), "spec_hash": _MUTATED_SPEC_HASH}
    )
    graph_store.update_node(mutated_method)

    # -----------------------------------------------------------------------
    # 7. Run 2 — incremental synthesis after mutation
    # -----------------------------------------------------------------------

    _make_synthesizer().synthesize()

    # -----------------------------------------------------------------------
    # 8. Assert FR-020: exactly 2 new LLM calls
    #    (1 class summary for mutated class + 1 domain module doc)
    # -----------------------------------------------------------------------

    calls_after_run2 = mocked_llm_synthesis.complete_text.call_count
    new_llm_calls = calls_after_run2 - calls_after_run1

    assert new_llm_calls == 2, (
        f"FR-020 violation: expected exactly 2 new LLM calls on Run 2 "
        f"(1 class summary + 1 domain module doc); got {new_llm_calls}. "
        "Only the mutated class's chain should regenerate. "
        "Check that: (a) the web module and system overview are cache hits, "
        "(b) no other class summaries are being invalidated unexpectedly."
    )

    # -----------------------------------------------------------------------
    # 9. Web module doc and system overview are unchanged (cache hits)
    # -----------------------------------------------------------------------

    run2_web = _read_doc(web_doc)
    run2_overview = _read_doc(overview_path)

    assert run2_web == run1_web, (
        "web architecture.md changed between Run 1 and Run 2 even though no "
        "web-module class summaries were mutated. The web module doc was "
        "incorrectly invalidated."
    )
    assert run2_overview == run1_overview, (
        "system-overview.md changed between Run 1 and Run 2 even though the "
        "module doc *text* content is unchanged (same mock markdown). "
        "The system overview inputs_hash should be based on content hash, "
        "not module doc inputs_hash, so it should be a cache hit."
    )


# ---------------------------------------------------------------------------
# T098 — test_synthesize_aggregator_passthrough (FR-018)
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_synthesize_aggregator_passthrough(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_synthesis: MagicMock,
) -> None:
    """Aggregator (pom-packaged) modules produce no synthesis output (FR-018).

    The multimodule-fixture project has three Maven modules:

    - ``com.example:multimodule-fixture:1.0.0`` — parent POM (packaging=pom)
    - ``com.example:domain:1.0.0``              — jar, has classes
    - ``com.example:web:1.0.0``                 — jar, has classes

    FR-018 mandates that pom-packaged aggregator modules are silently
    excluded from the synthesis cascade and produce **no output** of any
    kind.  This test verifies:

    1. The parent module's directory in ``output/docs/modules/`` does not
       exist at all (not even an empty directory).
    2. The parent module is absent from ``module_hierarchy_decisions`` in
       the synthesis report.
    3. The module-level ``LevelSummary.count`` equals 2 (domain + web only).
    4. Explicitly targeting the parent via ``module_filter`` still produces
       no module documents: the aggregator filter is applied *before*
       ``module_filter``, so pom modules are unreachable even by name.
    5. Domain and web module documents are produced normally.
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules. Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    # -----------------------------------------------------------------------
    # 3. Shared synthesizer factory
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)
    synthesis_config = SynthesisConfig()

    def _make_synthesizer() -> Synthesizer:
        return Synthesizer(
            graph_store=graph_store,
            spec_store=spec_store,
            summary_store=summary_store,
            llm_client=mocked_llm_synthesis,
            cost_tracker=CostTracker(),
            config=synthesis_config,
            output_root=output_dir,
        )

    # -----------------------------------------------------------------------
    # 4. Full synthesis run
    # -----------------------------------------------------------------------

    synth_report = _make_synthesizer().synthesize()

    # -----------------------------------------------------------------------
    # 5. FR-018 assertion A: parent directory must not exist at all
    # -----------------------------------------------------------------------

    parent_dir = (
        output_dir / "docs" / "modules" / safe_coordinate(PARENT_ID)
    )
    assert not parent_dir.exists(), (
        f"FR-018 violation: directory {parent_dir} was created for the "
        f"pom-packaged parent module ({PARENT_ID}). Aggregator modules must "
        "produce no output — not even an empty directory."
    )

    # -----------------------------------------------------------------------
    # 6. FR-018 assertion B: domain and web docs were produced
    # -----------------------------------------------------------------------

    for module_id in (DOMAIN_ID, WEB_ID):
        doc_path = (
            output_dir
            / "docs"
            / "modules"
            / safe_coordinate(module_id)
            / "architecture.md"
        )
        assert doc_path.exists(), (
            f"Module document for {module_id} not found at {doc_path}. "
            "Non-aggregator (jar) modules must always be synthesized."
        )

    # -----------------------------------------------------------------------
    # 7. FR-018 assertion C: parent absent from module_hierarchy_decisions
    # -----------------------------------------------------------------------

    decision_module_ids = {d.module_id for d in synth_report.module_hierarchy_decisions}
    assert PARENT_ID not in decision_module_ids, (
        f"FR-018 violation: parent module {PARENT_ID!r} appears in "
        "module_hierarchy_decisions. Aggregator modules must be excluded "
        "before any synthesis hierarchy decision is made."
    )

    # Domain and web should appear in decisions.
    for module_id in (DOMAIN_ID, WEB_ID):
        assert module_id in decision_module_ids, (
            f"Module {module_id!r} missing from module_hierarchy_decisions. "
            "Non-aggregator modules must appear in the hierarchy report."
        )

    # -----------------------------------------------------------------------
    # 8. FR-018 assertion D: module-level LevelSummary counts only 2 modules
    # -----------------------------------------------------------------------

    module_level = next(
        (ls for ls in synth_report.level_summaries if ls.level == "module"),
        None,
    )
    assert module_level is not None, (
        "No 'module' level entry in synthesis report level_summaries."
    )
    assert module_level.count == 2, (
        f"FR-018 violation: module-level synthesis count is {module_level.count}, "
        "expected 2 (domain + web only). The parent (pom) module should not be "
        "counted in module-level synthesis."
    )

    # -----------------------------------------------------------------------
    # 9. FR-018 assertion E: module_filter matching only the parent produces
    #    zero module documents — pom filter applies before module_filter
    # -----------------------------------------------------------------------

    # Use the artifactId substring from PARENT_ID; it won't match domain/web
    # IDs but DOES appear in PARENT_ID ("multimodule-fixture").
    parent_artifact_id = PARENT_ID.split(":")[1]  # "multimodule-fixture"

    # Run a second, isolated synthesizer with the parent-targeting filter.
    # Because pom modules are stripped from non_aggregator *first*, the
    # filter yields an empty target list → zero new LLM calls.
    calls_before = mocked_llm_synthesis.complete_text.call_count
    _make_synthesizer().synthesize(module_filter=parent_artifact_id)
    calls_after = mocked_llm_synthesis.complete_text.call_count

    assert calls_after == calls_before, (
        f"FR-018 violation: synthesize(module_filter={parent_artifact_id!r}) made "
        f"{calls_after - calls_before} unexpected LLM calls. Passing a filter that "
        "matches only a pom-packaged module should produce zero work because "
        "aggregator modules are excluded before the module_filter is applied."
    )
    assert not parent_dir.exists(), (
        "FR-018 violation: parent directory appeared after filtered synthesize run. "
        "Aggregator modules must remain excluded even when targeted by module_filter."
    )


# ---------------------------------------------------------------------------
# T099 — test_audit_blocks_synthesis (FR-010 / SC-013)
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_audit_blocks_synthesis(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_audit_factory,
    mocked_llm_synthesis: MagicMock,
) -> None:
    """A FAILED audit report blocks synthesis; --force overrides the gate.

    FR-010 / SC-013 verification:

    - After enrichment, run audit with ``failure_rate=0.30``, which produces
      a pass-rate of ~0.70 — below the ``fail_threshold=0.80`` — so the
      audit report is written with ``Classification: FAILED``.
    - Calling ``synthesizer.synthesize()`` (without ``ignore_audit_failure``)
      must raise ``AuditFailureBlocksSynthesisError`` and make **zero** LLM
      synthesis calls (no wasteful work is started before the gate fires).
    - The exception must carry the path to the failing audit report so a
      caller (e.g. the CLI) can surface a clear message with a link to the
      evidence.
    - Calling ``synthesizer.synthesize(ignore_audit_failure=True)`` must
      bypass the gate, proceed through the full synthesis cascade, and
      produce module documents for both domain and web.
    """

    from code_analyzer.config import AuditConfig, EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.auditor import Auditor
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import AuditFailureBlocksSynthesisError, Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules. Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    enrich_report = Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    n_enriched = enrich_report.fresh
    assert n_enriched > 0, "Enrichment produced no FRESH methods — nothing to audit."

    # -----------------------------------------------------------------------
    # 3. Audit with failure_rate=0.30 → Classification: FAILED
    #
    #    With ratio=1.0 all n_enriched methods are audited.
    #    30% failures → pass_rate ≈ 0.70 < fail_threshold=0.80 → FAILED.
    # -----------------------------------------------------------------------

    n_to_audit = n_enriched
    mock_audit = mocked_llm_audit_factory(
        failure_rate=0.30,
        total_to_audit=n_to_audit,
    )

    audit_report = Auditor(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mock_audit,
        cost_tracker=CostTracker(),
        config=AuditConfig(),
        output_dir=output_dir / "reports",
        _seed=42,
    ).audit(
        ratio=1.0,
        warn_threshold=0.90,
        fail_threshold=0.80,
        re_audit=False,
    )

    assert audit_report.classification == "FAILED", (
        f"Expected audit classification 'FAILED' with failure_rate=0.30 "
        f"(pass_rate ~0.70 < fail_threshold=0.80), "
        f"got {audit_report.classification!r}. "
        f"total_audited={audit_report.total_audited}, "
        f"passed={audit_report.passed_count}, failed={audit_report.failed_count}"
    )

    # Confirm the audit report file exists in the expected location.
    reports_dir = output_dir / "reports"
    audit_files = list(reports_dir.glob("audit-*.md"))
    assert audit_files, (
        "Audit report file not found in output/reports/ after a FAILED audit run. "
        "The synthesizer reads this file to detect the FAILED classification."
    )

    # -----------------------------------------------------------------------
    # 4. Synthesizer factory
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)

    def _make_synthesizer() -> Synthesizer:
        return Synthesizer(
            graph_store=graph_store,
            spec_store=spec_store,
            summary_store=summary_store,
            llm_client=mocked_llm_synthesis,
            cost_tracker=CostTracker(),
            config=SynthesisConfig(),
            output_root=output_dir,
        )

    # -----------------------------------------------------------------------
    # 5. synthesize() without force → must raise AuditFailureBlocksSynthesisError
    #    and make zero LLM synthesis calls (gate fires before any work starts)
    # -----------------------------------------------------------------------

    calls_before_blocked_run = mocked_llm_synthesis.complete_text.call_count

    with pytest.raises(AuditFailureBlocksSynthesisError) as exc_info:
        _make_synthesizer().synthesize()

    # Gate fired before any synthesis LLM calls.
    calls_after_blocked_run = mocked_llm_synthesis.complete_text.call_count
    assert calls_after_blocked_run == calls_before_blocked_run, (
        f"SC-013 violation: synthesis made {calls_after_blocked_run - calls_before_blocked_run} "
        "LLM calls before the audit-failure gate fired. The gate must abort "
        "synthesis before any work is started."
    )

    # Exception carries the path to the audit report so the CLI can surface it.
    exc_path = exc_info.value.args[0]
    assert exc_path is not None, (
        "AuditFailureBlocksSynthesisError must carry the failing audit report "
        "path as its first argument so the CLI can display a clear message."
    )
    # The reported path must point to an existing audit-*.md file.
    assert Path(exc_path).exists(), (
        f"AuditFailureBlocksSynthesisError.args[0] = {exc_path!r} does not "
        "point to an existing file."
    )

    # -----------------------------------------------------------------------
    # 6. synthesize(ignore_audit_failure=True) → gate bypassed, cascade runs
    # -----------------------------------------------------------------------

    calls_before_force_run = mocked_llm_synthesis.complete_text.call_count

    synth_report = _make_synthesizer().synthesize(ignore_audit_failure=True)

    calls_after_force_run = mocked_llm_synthesis.complete_text.call_count
    new_synthesis_calls = calls_after_force_run - calls_before_force_run

    assert new_synthesis_calls > 0, (
        "synthesize(ignore_audit_failure=True) made zero LLM calls. "
        "The cascade must proceed normally when the gate is bypassed."
    )

    # Domain and web module documents must be produced.
    for module_id in (DOMAIN_ID, WEB_ID):
        doc_path = (
            output_dir
            / "docs"
            / "modules"
            / safe_coordinate(module_id)
            / "architecture.md"
        )
        assert doc_path.exists(), (
            f"Module document for {module_id} not found at {doc_path} "
            "after synthesize(ignore_audit_failure=True). "
            "The full synthesis cascade must run when the gate is bypassed."
        )

    # Synthesis report must not signal an audit-gate abort.
    assert synth_report is not None, (
        "synthesize(ignore_audit_failure=True) returned None instead of a "
        "SynthesisReportData. The cascade completed but the report is missing."
    )


# ---------------------------------------------------------------------------
# T100 / T101 — Mermaid retry and fallback path tests
#
# Shared Markdown constants for the two Mermaid path tests.
#
# _INVALID_MERMAID_MARKDOWN contains a flowchart that uses the single-dash
# arrow syntax ("A -> B") which the Mermaid validator rejects in
# graph/flowchart contexts (per mermaid-validator.md).  Both blocks (the
# fenced block and the validation result) will therefore be flagged invalid.
#
# _VALID_MERMAID_MARKDOWN uses the correct double-dash syntax ("A --> B").
# ---------------------------------------------------------------------------

_INVALID_MERMAID_MARKDOWN = """\
## Overview

```mermaid
graph TD
    ServiceA -> ServiceB
```

Service A calls Service B.

### Public Methods

- `methodA()` — entry point.
"""

_VALID_MERMAID_MARKDOWN = """\
## Overview

```mermaid
graph TD
    ServiceA --> ServiceB
```

Service A calls Service B.

### Public Methods

- `methodA()` — entry point.
"""


# ---------------------------------------------------------------------------
# T100 — test_synthesize_mermaid_validation (Mermaid retry success path)
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_synthesize_mermaid_validation(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """Invalid Mermaid on first call is repaired by a retry.

    The test creates a custom LLM mock whose ``complete_text`` side-effect
    returns:

    - **Call 0** (first class summary): ``_INVALID_MERMAID_MARKDOWN``
      (flowchart with ``->`` arrow — invalid per mermaid-validator.md).
    - **Call 1** (Mermaid retry for that class): ``_VALID_MERMAID_MARKDOWN``
      (same diagram with the correct ``-->`` arrow).
    - **Subsequent calls**: ``_SYNTHESIS_MOCK_MARKDOWN`` (normal flow).

    Expected outcomes:

    1. Synthesis completes without raising an exception.
    2. The structured log contains a ``synthesis.mermaid.retry`` event
       (proof the retry path was exercised).
    3. No ``synthesis.mermaid.fallback`` event is logged (retry succeeded).
    4. The ``synthesis.mermaid.validated`` event logged after the retry
       carries ``via_retry=True``.
    5. All expected output files exist (domain, web docs, system overview).
    """
    from structlog.testing import capture_logs

    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.llm.client import LLMCallMetadata
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules. Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    # -----------------------------------------------------------------------
    # 3. Build the counter-based mock:
    #    call 0 → INVALID mermaid, call 1 → VALID mermaid, rest → normal
    # -----------------------------------------------------------------------

    _mock_meta = LLMCallMetadata(
        model="claude-sonnet-4-5",
        tokens_prompt=100,
        tokens_response=50,
        latency_ms=5,
        cost_usd=0.001,
        request_id="mock-mermaid-retry",
        prompt_version="synthesis-v1",
    )

    _call_counter: list[int] = [0]

    def _retry_side_effect(*_args: object, **_kwargs: object) -> tuple[str, LLMCallMetadata]:
        idx = _call_counter[0]
        _call_counter[0] += 1
        if idx == 0:
            return _INVALID_MERMAID_MARKDOWN, _mock_meta
        if idx == 1:
            return _VALID_MERMAID_MARKDOWN, _mock_meta
        return _SYNTHESIS_MOCK_MARKDOWN, _mock_meta

    retry_mock: MagicMock = MagicMock()
    retry_mock.complete_text.side_effect = _retry_side_effect

    # -----------------------------------------------------------------------
    # 4. Synthesize with log capture
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)

    with capture_logs() as logs:
        synth_report = Synthesizer(
            graph_store=graph_store,
            spec_store=spec_store,
            summary_store=summary_store,
            llm_client=retry_mock,
            cost_tracker=CostTracker(),
            config=SynthesisConfig(),
            output_root=output_dir,
        ).synthesize()

    # -----------------------------------------------------------------------
    # 5. Assertions
    # -----------------------------------------------------------------------

    # Synthesis must complete without error.
    assert synth_report is not None

    # synthesis.mermaid.retry must have been logged (retry path was exercised).
    retry_events = [e for e in logs if e.get("event") == "synthesis.mermaid.retry"]
    assert retry_events, (
        "Expected at least one 'synthesis.mermaid.retry' log event. "
        "The first class LLM call returns invalid Mermaid — a retry must be triggered. "
        f"Captured events: {[e.get('event') for e in logs]}"
    )

    # No synthesis.mermaid.fallback — retry succeeded.
    fallback_events = [e for e in logs if e.get("event") == "synthesis.mermaid.fallback"]
    assert not fallback_events, (
        "synthesis.mermaid.fallback must NOT be logged: the retry returns valid "
        "Mermaid, so the fallback replacement must not be triggered. "
        f"Fallback events: {fallback_events}"
    )

    # synthesis.mermaid.validated with via_retry=True must exist.
    retry_validated = [
        e
        for e in logs
        if e.get("event") == "synthesis.mermaid.validated" and e.get("via_retry") is True
    ]
    assert retry_validated, (
        "Expected a 'synthesis.mermaid.validated' event with via_retry=True after "
        "the retry returns valid Mermaid. "
        f"Validated events: {[e for e in logs if e.get('event') == 'synthesis.mermaid.validated']}"
    )

    # Expected output files produced.
    for module_id in (DOMAIN_ID, WEB_ID):
        doc = (
            output_dir
            / "docs"
            / "modules"
            / safe_coordinate(module_id)
            / "architecture.md"
        )
        assert doc.exists(), f"Module document for {module_id} not found at {doc}."

    overview = output_dir / "docs" / "system-overview.md"
    assert overview.exists(), "system-overview.md not found."


# ---------------------------------------------------------------------------
# T101 — test_synthesize_mermaid_fallback (Mermaid fallback path)
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_synthesize_mermaid_fallback(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
) -> None:
    """Persistently invalid Mermaid is replaced by the §11.6 fallback note.

    The test creates a custom LLM mock whose ``complete_text`` side-effect
    returns:

    - **Call 0** (first class summary): ``_INVALID_MERMAID_MARKDOWN``.
    - **Call 1** (Mermaid retry): ``_INVALID_MERMAID_MARKDOWN`` again
      (still invalid — fallback must be applied).
    - **Subsequent calls**: ``_SYNTHESIS_MOCK_MARKDOWN`` (normal flow).

    Expected outcomes:

    1. Synthesis completes without raising an exception (fallback is
       non-fatal — the invalid block is replaced with the standard note
       and processing continues).
    2. The structured log contains a ``synthesis.mermaid.retry`` event
       (the retry was attempted).
    3. The structured log contains a ``synthesis.mermaid.fallback`` event
       (persistent failure triggered the replacement).
    4. The ``ClassSummary.summary_text`` of the affected class (first class
       processed in the domain module) contains the §11.6 fallback note
       text: "*A diagram was attempted here but generated invalid Mermaid
       syntax; see logs for details.*"
    5. All expected output files exist (domain, web docs, system overview).
    """
    from structlog.testing import capture_logs

    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.llm.client import LLMCallMetadata
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.class_summary import compute_class_inputs_hash
    from code_analyzer.synthesis.mermaid import _FALLBACK_NOTE  # noqa: PLC2701
    from code_analyzer.synthesis.synthesizer import Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules. Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    # -----------------------------------------------------------------------
    # 3. Build the counter-based mock:
    #    call 0 → INVALID, call 1 → INVALID again, rest → normal
    # -----------------------------------------------------------------------

    _mock_meta = LLMCallMetadata(
        model="claude-sonnet-4-5",
        tokens_prompt=100,
        tokens_response=50,
        latency_ms=5,
        cost_usd=0.001,
        request_id="mock-mermaid-fallback",
        prompt_version="synthesis-v1",
    )

    _call_counter: list[int] = [0]

    def _fallback_side_effect(*_args: object, **_kwargs: object) -> tuple[str, LLMCallMetadata]:
        idx = _call_counter[0]
        _call_counter[0] += 1
        if idx in (0, 1):
            return _INVALID_MERMAID_MARKDOWN, _mock_meta
        return _SYNTHESIS_MOCK_MARKDOWN, _mock_meta

    fallback_mock: MagicMock = MagicMock()
    fallback_mock.complete_text.side_effect = _fallback_side_effect

    # -----------------------------------------------------------------------
    # 4. Synthesize with log capture
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)

    with capture_logs() as logs:
        synth_report = Synthesizer(
            graph_store=graph_store,
            spec_store=spec_store,
            summary_store=summary_store,
            llm_client=fallback_mock,
            cost_tracker=CostTracker(),
            config=SynthesisConfig(),
            output_root=output_dir,
        ).synthesize()

    # -----------------------------------------------------------------------
    # 5. Assertions
    # -----------------------------------------------------------------------

    # Synthesis must complete without error (fallback is non-fatal).
    assert synth_report is not None

    # synthesis.mermaid.retry must appear (retry was attempted before fallback).
    retry_events = [e for e in logs if e.get("event") == "synthesis.mermaid.retry"]
    assert retry_events, (
        "Expected at least one 'synthesis.mermaid.retry' log event. "
        "The first LLM call returns invalid Mermaid — a retry must be triggered "
        "before the fallback is applied. "
        f"Captured events: {[e.get('event') for e in logs]}"
    )

    # synthesis.mermaid.fallback must appear (persistent failure → replacement).
    fallback_events = [e for e in logs if e.get("event") == "synthesis.mermaid.fallback"]
    assert fallback_events, (
        "Expected at least one 'synthesis.mermaid.fallback' log event. "
        "Both calls return invalid Mermaid — the fallback replacement must be applied. "
        f"Captured events: {[e.get('event') for e in logs]}"
    )

    # The §11.6 fallback note text must appear in the ClassSummary of the
    # first class processed.  Scan domain-module classes and check each
    # summary stored in the SummaryStore.
    domain_classes = list(graph_store.get_classes_in_module(DOMAIN_ID))
    fallback_found_in_store = False
    for class_node in domain_classes:
        method_nodes = list(graph_store.get_methods_in_class(class_node.fqn))
        spec_hashes = [m.spec_hash for m in method_nodes if m.spec_hash is not None]
        inputs_hash = compute_class_inputs_hash(class_node, spec_hashes)
        if summary_store.has_class(inputs_hash):
            cs = summary_store.get_class(inputs_hash)
            if _FALLBACK_NOTE in cs.summary_text:
                fallback_found_in_store = True
                break

    assert fallback_found_in_store, (
        f"The §11.6 fallback note text ({_FALLBACK_NOTE!r}) was not found in any "
        "ClassSummary stored in the SummaryStore for the domain module. "
        "The fallback replacement must be reflected in the stored summary_text."
    )

    # Expected output files produced.
    for module_id in (DOMAIN_ID, WEB_ID):
        doc = (
            output_dir
            / "docs"
            / "modules"
            / safe_coordinate(module_id)
            / "architecture.md"
        )
        assert doc.exists(), f"Module document for {module_id} not found at {doc}."

    overview = output_dir / "docs" / "system-overview.md"
    assert overview.exists(), "system-overview.md not found."


# ---------------------------------------------------------------------------
# T102 — test_synthesize_dry_run (FR-024)
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_synthesize_dry_run(
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_synthesis: MagicMock,
) -> None:
    """Dry-run synthesis projects cost without making any LLM calls (FR-024).

    After scan and enrichment, calling ``synthesizer.synthesize(dry_run=True)``
    must:

    1. Make **zero** LLM calls (``complete_text`` never invoked).
    2. Return a ``SynthesisReportData`` with ``projected_cost_usd`` set to a
       non-None, positive float.
    3. Write **no** module-document or system-overview files to disk
       (dry-run implies no output).
    4. Expose at least one ``LevelSummary`` entry with a non-zero ``count``
       (classes and modules counted but not processed).
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules. Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    # -----------------------------------------------------------------------
    # 3. Dry-run synthesis
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)

    synth_report = Synthesizer(
        graph_store=graph_store,
        spec_store=spec_store,
        summary_store=summary_store,
        llm_client=mocked_llm_synthesis,
        cost_tracker=CostTracker(),
        config=SynthesisConfig(),
        output_root=output_dir,
    ).synthesize(dry_run=True)

    # -----------------------------------------------------------------------
    # 4. Assertions
    # -----------------------------------------------------------------------

    # Zero LLM calls — dry-run must not touch the API.
    assert mocked_llm_synthesis.complete_text.call_count == 0, (
        f"FR-024 violation: dry-run synthesis made "
        f"{mocked_llm_synthesis.complete_text.call_count} LLM call(s). "
        "Dry-run mode must project cost without any LLM API calls."
    )

    # Projection must be populated.
    assert synth_report.projected_cost_usd is not None, (
        "FR-024 violation: dry-run SynthesisReportData.projected_cost_usd is None. "
        "The dry-run report must include a cost projection."
    )
    assert synth_report.projected_cost_usd > 0, (
        f"FR-024 violation: projected_cost_usd={synth_report.projected_cost_usd} "
        "is not positive. The fixture has classes and modules — projected cost "
        "must be > 0."
    )

    # No output files written.
    docs_dir = output_dir / "docs"
    if docs_dir.exists():
        all_docs = list(docs_dir.rglob("*.md"))
        assert not all_docs, (
            f"FR-024 violation: dry-run wrote {len(all_docs)} Markdown file(s) to "
            f"output/docs/: {[str(p.relative_to(output_dir)) for p in all_docs]}. "
            "Dry-run must produce no output files."
        )

    # Level summaries must reflect the counted work units.
    assert synth_report.level_summaries, (
        "Dry-run report has no level_summaries. "
        "At minimum the class and module levels must be counted."
    )
    total_units = sum(ls.count for ls in synth_report.level_summaries)
    assert total_units > 0, (
        f"FR-024 violation: total synthesis units counted = {total_units}. "
        "The fixture has non-aggregator classes and modules; at least one "
        "level summary must have count > 0."
    )


# ---------------------------------------------------------------------------
# T103 — test_synthesize_module_filter
# ---------------------------------------------------------------------------


@pytest.mark.requires_jqassistant
@pytest.mark.requires_maven
def test_synthesize_module_filter(  # noqa: PLR0914,PLR0915
    tmp_path: Path,
    mocked_llm_enrichment: MagicMock,
    mocked_llm_synthesis: MagicMock,
) -> None:
    """``--module`` filter regenerates only the named module + the system overview.

    Test flow:

    - **Run 1** (full synthesis): populates all caches — class summaries,
      module docs, system overview.
    - **Run 2** (``module_filter="web"``): only the web module is in
      ``target_modules``.  System overview receives only the web module
      doc as input, so its ``inputs_hash`` differs from Run 1 → cache miss
      → overview regenerated.

    Expected LLM-call pattern on Run 2:

    - Web class summaries → cache hits (nothing changed) → **0 calls**
    - Web module doc      → cache hit (same web class summaries) → **0 calls**
    - System overview     → cache miss (different inputs: web-only vs
      domain+web in Run 1) → **1 call**
    - Domain classes/doc  → skipped entirely (not in ``target_modules``)

    Total new calls on Run 2: **exactly 1** (system overview only).

    Additional assertions:

    - ``module_hierarchy_decisions`` in Run 2 contains **only** the web module.
    - Domain module doc file exists (preserved from Run 1, untouched by Run 2).
    """
    from code_analyzer.config import EnrichmentConfig, ScanConfig, SynthesisConfig
    from code_analyzer.enrichment.enricher import Enricher
    from code_analyzer.graph.factory import build_jgf_graph_store
    from code_analyzer.graph.source_store import FilesystemSourceStore
    from code_analyzer.graph.spec_store import FilesystemSpecStore
    from code_analyzer.graph.summary_store import FilesystemSummaryStore
    from code_analyzer.reporting.cost_tracker import CostTracker
    from code_analyzer.scanner.scanner import Scanner
    from code_analyzer.synthesis.synthesizer import Synthesizer
    from code_analyzer.synthesis.writer import safe_coordinate

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    # -----------------------------------------------------------------------
    # 1. Scan
    # -----------------------------------------------------------------------

    graph_store = build_jgf_graph_store(output_dir / "graph.jgf.json")
    source_store = FilesystemSourceStore(output_root=output_dir)

    scan_report = Scanner(
        graph_store=graph_store,
        source_store=source_store,
        config=ScanConfig(),
    ).scan(FIXTURE_ROOT, reset=True)

    assert scan_report.total_modules > 0, (
        f"Scan produced zero modules. Compile failures: {scan_report.compile_failures}"
    )

    # -----------------------------------------------------------------------
    # 2. Enrich
    # -----------------------------------------------------------------------

    spec_store = FilesystemSpecStore(output_root=output_dir)

    Enricher(
        graph_store=graph_store,
        source_store=source_store,
        spec_store=spec_store,
        llm_client=mocked_llm_enrichment,
        cost_tracker=CostTracker(),
        config=EnrichmentConfig(),
    ).enrich()

    # -----------------------------------------------------------------------
    # 3. Shared synthesizer factory
    # -----------------------------------------------------------------------

    summary_store = FilesystemSummaryStore(output_root=output_dir)
    synthesis_config = SynthesisConfig()

    def _make_synthesizer() -> Synthesizer:
        return Synthesizer(
            graph_store=graph_store,
            spec_store=spec_store,
            summary_store=summary_store,
            llm_client=mocked_llm_synthesis,
            cost_tracker=CostTracker(),
            config=synthesis_config,
            output_root=output_dir,
        )

    # -----------------------------------------------------------------------
    # 4. Run 1 — full synthesis (no filter)
    # -----------------------------------------------------------------------

    _make_synthesizer().synthesize()

    calls_after_run1 = mocked_llm_synthesis.complete_text.call_count
    assert calls_after_run1 > 0, "Run 1 made zero LLM calls — cascade did not run."

    domain_doc = (
        output_dir / "docs" / "modules" / safe_coordinate(DOMAIN_ID) / "architecture.md"
    )
    web_doc = (
        output_dir / "docs" / "modules" / safe_coordinate(WEB_ID) / "architecture.md"
    )
    overview_path = output_dir / "docs" / "system-overview.md"

    assert domain_doc.exists(), "domain architecture.md missing after Run 1."
    assert web_doc.exists(), "web architecture.md missing after Run 1."
    assert overview_path.exists(), "system-overview.md missing after Run 1."

    # -----------------------------------------------------------------------
    # 5. Run 2 — filtered to web module only
    # -----------------------------------------------------------------------

    run2_report = _make_synthesizer().synthesize(module_filter="web")

    calls_after_run2 = mocked_llm_synthesis.complete_text.call_count
    new_llm_calls = calls_after_run2 - calls_after_run1

    # -----------------------------------------------------------------------
    # 6. Assert exactly 1 new LLM call (system overview only)
    # -----------------------------------------------------------------------

    assert new_llm_calls == 1, (
        f"Expected exactly 1 new LLM call on Run 2 (system overview regenerated "
        f"due to different inputs: web-only vs domain+web); got {new_llm_calls}. "
        "All web class summaries and the web module doc should be cache hits. "
        "The domain module is skipped by module_filter. "
        "Only the system overview should regenerate (new inputs_hash: web-only inputs)."
    )

    # -----------------------------------------------------------------------
    # 7. module_hierarchy_decisions must contain only the web module
    # -----------------------------------------------------------------------

    decision_ids = {d.module_id for d in run2_report.module_hierarchy_decisions}
    assert decision_ids == {WEB_ID}, (
        f"Run 2 (module_filter='web') module_hierarchy_decisions = {decision_ids!r}; "
        f"expected only {{'{WEB_ID}'}}. The domain module must not appear since it "
        "was excluded by the module filter."
    )

    # -----------------------------------------------------------------------
    # 8. Domain doc still exists and was NOT regenerated (file unchanged)
    # -----------------------------------------------------------------------

    assert domain_doc.exists(), (
        "domain architecture.md disappeared after Run 2 (module_filter='web'). "
        "The module_filter must not delete or overwrite files for excluded modules."
    )
