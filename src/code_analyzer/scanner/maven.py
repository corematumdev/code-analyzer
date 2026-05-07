"""Maven reactor discovery and POM parsing — single integration point for ``mvn``.

Public API
----------
``discover_reactor(project_path, *, timeout_seconds) -> list[ModuleNode]``
    Discover all Maven modules under *project_path*.

``discover_reactor_full(project_path, *, timeout_seconds) -> ReactorInfo``
    Same as ``discover_reactor`` but also returns module-level ``DEPENDS_ON``
    edges derived from POM ``<dependencies>`` analysis.

Internal helpers are exposed (single-underscore prefix) so that unit tests
can exercise POM parsing without invoking ``mvn``.
"""

from __future__ import annotations

import contextlib
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from lxml import etree

from code_analyzer.graph.models import Edge, ModuleNode
from code_analyzer.logging_events import EVENT_SCAN_REACTOR_DISCOVERED

logger = structlog.get_logger(__name__)

# Maven POM default namespace (present in most real-world POMs).
_MAVEN_NS = "http://maven.apache.org/POM/4.0.0"

# Spring Boot parent artifact that signals the SB version.
_SB_PARENT_GROUP = "org.springframework.boot"
_SB_PARENT_ARTIFACT = "spring-boot-starter-parent"
_SB_BOM_ARTIFACT = "spring-boot-dependencies"

# Java versions we consider "supported" (G-2 warning trigger).
_SUPPORTED_JAVA = {"17", "21"}
# Spring Boot major versions we consider "supported" (G-2 warning trigger).
_SUPPORTED_SB_MAJOR = {"2", "3"}


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ProjectNotFoundError(RuntimeError):
    """Raised when the project path does not exist."""


class MavenStructureError(RuntimeError):
    """Raised when the project lacks a valid ``pom.xml`` at its root."""


class MavenBinaryNotFoundError(RuntimeError):
    """Raised when the ``mvn`` binary is not on PATH."""


# ---------------------------------------------------------------------------
# Internal POM data holder
# ---------------------------------------------------------------------------


@dataclass
class _PomData:
    """Raw POM metadata extracted by :func:`_parse_pom`."""

    group_id: str
    artifact_id: str
    version: str
    packaging: str  # "jar" | "pom" | "war"
    pom_path: Path
    relative_path: str  # relative to project root (set by caller)
    child_modules: list[str]  # module names from <modules>
    dep_ga_pairs: list[tuple[str, str]]  # (groupId, artifactId) from <dependencies>
    java_version: str | None
    spring_boot_version: str | None


# ---------------------------------------------------------------------------
# Public output types
# ---------------------------------------------------------------------------


@dataclass
class ReactorInfo:
    """Complete output of :func:`discover_reactor_full`."""

    modules: list[ModuleNode]
    depends_on_edges: list[Edge]  # module-level DEPENDS_ON from POM analysis


# ---------------------------------------------------------------------------
# Low-level XML helpers
# ---------------------------------------------------------------------------


def _find_text(element: Any, *tags: str) -> str | None:
    """Navigate nested XML tags (namespace-agnostic) and return text content."""
    current = element
    for tag in tags:
        child = current.find(f"{{{_MAVEN_NS}}}{tag}")
        if child is None:
            child = current.find(tag)
        if child is None:
            return None
        current = child
    text = (current.text or "").strip()
    return text or None


def _findall(element: Any, *path_tags: str) -> list[Any]:
    """Navigate nested tags and return all elements matching the last tag.

    Handles both Maven-namespaced and non-namespaced POMs.
    """
    containers: list[Any] = [element]
    for tag in path_tags[:-1]:
        next_containers: list[Any] = []
        for el in containers:
            child = el.find(f"{{{_MAVEN_NS}}}{tag}")
            if child is None:
                child = el.find(tag)
            if child is not None:
                next_containers.append(child)
        containers = next_containers

    if not containers:
        return []

    last_tag = path_tags[-1]
    results: list[Any] = []
    for el in containers:
        ns_results = el.findall(f"{{{_MAVEN_NS}}}{last_tag}")
        if ns_results:
            results.extend(ns_results)
        else:
            results.extend(el.findall(last_tag))
    return results


def _extract_properties(root: Any) -> dict[str, str]:
    """Extract all <properties> key-value pairs from a POM root element."""
    props: dict[str, str] = {}
    container = root.find(f"{{{_MAVEN_NS}}}properties")
    if container is None:
        container = root.find("properties")
    if container is None:
        return props
    for child in container:
        # Strip namespace from tag name.
        tag: str = child.tag
        if "}" in tag:
            tag = tag.split("}", 1)[1]
        if child.text:
            props[tag] = child.text.strip()
    return props


def _extract_java_version(root: Any, properties: dict[str, str]) -> str | None:
    """Extract the Java target version from POM properties.

    Priority order (highest → lowest):
      1. ``java.version``          (Spring Boot convention)
      2. ``maven.compiler.release`` (Maven Compiler Plugin)
      3. ``maven.compiler.source``  (older Maven Compiler Plugin)
      4. ``maven.compiler.target``  (deprecated but still seen)
    """
    for key in (
        "java.version",
        "maven.compiler.release",
        "maven.compiler.source",
        "maven.compiler.target",
    ):
        if key in properties:
            raw = properties[key].strip()
            if not raw or raw.startswith("${"):
                continue
            # Normalize "1.8" → "8", "1.11" → "11", etc.
            if raw.startswith("1.") and len(raw) > 2:
                with contextlib.suppress(ValueError, IndexError):
                    raw = str(int(raw.split(".", 1)[1]))
            return raw
    return None


def _extract_spring_boot_version(
    root: Any,
    parent_group_id: str | None,
    parent_artifact_id: str | None,
    parent_version: str | None,
) -> str | None:
    """Extract Spring Boot version from the POM.

    Checks, in order:
    1. ``<parent>`` is ``spring-boot-starter-parent``.
    2. ``<dependencyManagement>`` contains ``spring-boot-dependencies``.
    """
    if (
        parent_group_id == _SB_PARENT_GROUP
        and parent_artifact_id == _SB_PARENT_ARTIFACT
        and parent_version
        and not parent_version.startswith("${")
    ):
        return parent_version

    # Check dependencyManagement BOM import.
    for dep in _findall(root, "dependencyManagement", "dependencies", "dependency"):
        dep_gid = _find_text(dep, "groupId")
        dep_aid = _find_text(dep, "artifactId")
        dep_ver = _find_text(dep, "version")
        if (
            dep_gid == _SB_PARENT_GROUP
            and dep_aid == _SB_BOM_ARTIFACT
            and dep_ver
            and not dep_ver.startswith("${")
        ):
            return dep_ver

    return None


# ---------------------------------------------------------------------------
# Core POM parser
# ---------------------------------------------------------------------------


def _parse_pom(pom_path: Path) -> _PomData:
    """Parse a POM file at *pom_path* and return a :class:`_PomData` instance.

    Does NOT invoke ``mvn``.  Suitable for unit-testing without Maven.

    Notes
    -----
    - ``groupId``/``version`` may be absent in child POMs (inherited from
      ``<parent>``); the caller must fill them in from the parent.
    - Property placeholders like ``${project.version}`` are left unresolved;
      the caller resolves them using the parent's data.
    """
    if not pom_path.exists():
        raise MavenStructureError(f"POM file not found: {pom_path}")

    try:
        tree = etree.parse(str(pom_path))  # noqa: S320
    except etree.XMLSyntaxError as exc:
        raise MavenStructureError(f"Invalid POM XML at {pom_path}: {exc}") from exc

    root = tree.getroot()

    # --- Parent info ---
    parent_group_id = _find_text(root, "parent", "groupId")
    parent_artifact_id = _find_text(root, "parent", "artifactId")
    parent_version = _find_text(root, "parent", "version")

    # groupId and version may be inherited from <parent>.
    group_id = _find_text(root, "groupId") or parent_group_id or ""
    artifact_id = _find_text(root, "artifactId") or ""
    raw_version = _find_text(root, "version") or parent_version or ""

    # Resolve common placeholder ${project.version} / ${project.parent.version}.
    version = parent_version if raw_version.startswith("${") and parent_version else raw_version

    packaging = _find_text(root, "packaging") or "jar"

    # --- Child modules ---
    child_modules: list[str] = []
    for mod_el in _findall(root, "modules", "module"):
        text = (mod_el.text or "").strip()
        if text:
            child_modules.append(text)

    # --- Properties ---
    properties = _extract_properties(root)

    # --- Java / Spring Boot version ---
    java_version = _extract_java_version(root, properties)
    spring_boot_version = _extract_spring_boot_version(
        root, parent_group_id, parent_artifact_id, parent_version
    )

    # --- Dependency GA pairs (for sibling detection) ---
    dep_ga_pairs: list[tuple[str, str]] = []
    for dep in _findall(root, "dependencies", "dependency"):
        dep_gid = _find_text(dep, "groupId")
        dep_aid = _find_text(dep, "artifactId")
        if dep_gid and dep_aid:
            dep_ga_pairs.append((dep_gid, dep_aid))

    return _PomData(
        group_id=group_id,
        artifact_id=artifact_id,
        version=version,
        packaging=packaging,
        pom_path=pom_path,
        relative_path="",  # filled in by _walk_reactor
        child_modules=child_modules,
        dep_ga_pairs=dep_ga_pairs,
        java_version=java_version,
        spring_boot_version=spring_boot_version,
    )


# ---------------------------------------------------------------------------
# Effective-POM invocation
# ---------------------------------------------------------------------------


def _run_effective_pom(
    project_path: Path,
    module_rel_path: str,
    timeout_seconds: int,
) -> _PomData | None:
    """Run ``mvn help:effective-pom`` for *module_rel_path* and parse the result.

    Returns a partial :class:`_PomData` (only ``java_version`` and
    ``spring_boot_version`` are populated) or *None* if ``mvn`` fails.

    Raises
    ------
    MavenBinaryNotFoundError
        If ``mvn`` is not on PATH.
    """
    with tempfile.NamedTemporaryFile(suffix=".xml", delete=False) as tmp_file:
        tmp_path = Path(tmp_file.name)

    try:
        try:
            result = subprocess.run(  # noqa: S603
                [
                    "mvn",
                    "help:effective-pom",
                    "-pl",
                    module_rel_path,
                    f"-Doutput={tmp_path}",
                    "-q",
                ],
                capture_output=True,
                text=True,
                cwd=project_path,
                timeout=timeout_seconds,
                check=False,
            )
        except FileNotFoundError:
            raise MavenBinaryNotFoundError(
                "Maven binary 'mvn' not found on PATH. "
                "Install Maven (e.g. 'brew install maven' on macOS) and re-run."
            ) from None

        if result.returncode != 0:
            logger.warning(
                EVENT_SCAN_REACTOR_DISCOVERED,
                warning="mvn help:effective-pom failed; using raw POM data",
                module=module_rel_path,
                returncode=result.returncode,
                stderr=result.stderr[:400],
            )
            return None

        if not tmp_path.exists():
            logger.warning(
                EVENT_SCAN_REACTOR_DISCOVERED,
                warning="mvn help:effective-pom produced no output file",
                module=module_rel_path,
            )
            return None

        xml_content = tmp_path.read_text(encoding="utf-8")
        if not xml_content.strip():
            return None

        # Parse effective POM — reuse _parse_pom on the temp file.
        return _parse_pom(tmp_path)

    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Recursive reactor walker
# ---------------------------------------------------------------------------


def _walk_reactor(
    project_path: Path,
    pom_path: Path,
    relative_path: str,
    parent_data: _PomData | None,
) -> list[_PomData]:
    """Recursively walk the Maven reactor starting at *pom_path*.

    Returns a list of :class:`_PomData` instances, one per discovered module.
    The root module is always the first element.
    """
    data = _parse_pom(pom_path)
    data.relative_path = relative_path

    # Inherit groupId / version from parent when absent.
    if not data.group_id and parent_data:
        data.group_id = parent_data.group_id
    if (not data.version or data.version.startswith("${")) and parent_data:
        data.version = parent_data.version

    results: list[_PomData] = [data]
    module_dir = pom_path.parent

    for child_name in data.child_modules:
        child_dir = module_dir / child_name
        child_pom = child_dir / "pom.xml"
        if not child_pom.exists():
            logger.warning(
                EVENT_SCAN_REACTOR_DISCOVERED,
                warning="Module POM not found; skipping",
                module=child_name,
                expected_path=str(child_pom),
            )
            continue
        child_rel = str(child_dir.relative_to(project_path))
        results.extend(_walk_reactor(project_path, child_pom, child_rel, data))

    return results


# ---------------------------------------------------------------------------
# G-2 version warnings
# ---------------------------------------------------------------------------


def _warn_java_version(java_version: str, coordinate: str) -> None:
    """Emit a structured warning if the Java version is outside supported range."""
    # Normalize: strip ".x" suffix for comparison ("17.x" → "17")
    major = java_version.split(".")[0]
    if major not in _SUPPORTED_JAVA:
        logger.warning(
            EVENT_SCAN_REACTOR_DISCOVERED,
            warning="Unsupported Java version (G-2) — analyzer optimised for Java 17/21",
            coordinate=coordinate,
            java_version=java_version,
        )


def _warn_spring_boot_version(spring_boot_version: str, coordinate: str) -> None:
    """Emit a structured warning if the Spring Boot version is outside supported range."""
    major = spring_boot_version.split(".")[0]
    if major not in _SUPPORTED_SB_MAJOR:
        logger.warning(
            EVENT_SCAN_REACTOR_DISCOVERED,
            warning=(
                "Unsupported Spring Boot version (G-2) — "
                "analyzer optimised for Spring Boot 2.7+ / 3.x"
            ),
            coordinate=coordinate,
            spring_boot_version=spring_boot_version,
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def discover_reactor(
    project_path: Path,
    *,
    timeout_seconds: int = 60,
) -> list[ModuleNode]:
    """Discover all Maven modules in the project reactor.

    Parses the root ``pom.xml``, recursively walks ``<modules>`` entries, and
    for each non-aggregator module invokes ``mvn help:effective-pom`` to
    resolve property-substituted values (Java version, Spring Boot version).

    Args:
        project_path: Absolute path to the Maven project root.
        timeout_seconds: Per-module ``mvn`` timeout.

    Returns:
        A list of :class:`~code_analyzer.graph.models.ModuleNode` instances,
        one per discovered module (including aggregator ``packaging=pom``
        modules).

    Raises:
        ProjectNotFoundError: If *project_path* does not exist.
        MavenStructureError: If no ``pom.xml`` is found at *project_path*.
        MavenBinaryNotFoundError: If ``mvn`` is not on PATH.
    """
    return discover_reactor_full(project_path, timeout_seconds=timeout_seconds).modules


def discover_reactor_full(
    project_path: Path,
    *,
    timeout_seconds: int = 60,
) -> ReactorInfo:
    """Discover all Maven modules and module-level DEPENDS_ON edges.

    Args:
        project_path: Absolute path to the Maven project root.
        timeout_seconds: Per-module ``mvn`` timeout.

    Returns:
        A :class:`ReactorInfo` with ``modules`` and ``depends_on_edges``.
    """
    if not project_path.exists():
        raise ProjectNotFoundError(
            f"Project path does not exist: {project_path}"
        )

    root_pom = project_path / "pom.xml"
    if not root_pom.exists():
        raise MavenStructureError(
            f"No pom.xml found at {project_path}. "
            "Ensure the path points to a Maven project root."
        )

    # --- Phase 1: raw POM walk ---
    all_pom_data = _walk_reactor(project_path, root_pom, ".", None)

    # --- Phase 2: effective-POM resolution for non-aggregator modules ---
    for pom_data in all_pom_data:
        if pom_data.packaging == "pom":
            continue  # Aggregator: raw POM data is sufficient.
        eff = _run_effective_pom(
            project_path, pom_data.relative_path, timeout_seconds
        )
        if eff is not None:
            # Prefer effective-POM values (they're property-resolved).
            if eff.java_version:
                pom_data.java_version = eff.java_version
            if eff.spring_boot_version:
                pom_data.spring_boot_version = eff.spring_boot_version

    # --- Phase 3: build ModuleNode list ---
    modules: list[ModuleNode] = []
    for pom_data in all_pom_data:
        coordinate = (
            f"{pom_data.group_id}:{pom_data.artifact_id}:{pom_data.version}"
        )
        if pom_data.java_version:
            _warn_java_version(pom_data.java_version, coordinate)
        if pom_data.spring_boot_version:
            _warn_spring_boot_version(pom_data.spring_boot_version, coordinate)

        modules.append(
            ModuleNode(
                id=coordinate,
                group_id=pom_data.group_id,
                artifact_id=pom_data.artifact_id,
                version=pom_data.version,
                packaging=pom_data.packaging,
                relative_path=pom_data.relative_path,
                artifact=coordinate,
                java_version=pom_data.java_version,
                spring_boot_version=pom_data.spring_boot_version,
            )
        )

    # --- Phase 4: sibling DEPENDS_ON edges ---
    module_id_by_ga: dict[tuple[str, str], str] = {
        (m.group_id, m.artifact_id): m.id for m in modules
    }
    edges: list[Edge] = []
    for pom_data, module in zip(all_pom_data, modules, strict=True):
        for dep_gid, dep_aid in pom_data.dep_ga_pairs:
            sibling_id = module_id_by_ga.get((dep_gid, dep_aid))
            if sibling_id and sibling_id != module.id:
                edges.append(
                    Edge(source=module.id, target=sibling_id, kind="DEPENDS_ON")
                )

    logger.info(
        EVENT_SCAN_REACTOR_DISCOVERED,
        module_count=len(modules),
        depends_on_edge_count=len(edges),
    )

    return ReactorInfo(modules=modules, depends_on_edges=edges)
