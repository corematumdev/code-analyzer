"""Unit tests for scanner/maven.py.

Tests exercise POM parsing and version detection directly via ``_parse_pom``
and the helper functions — no ``mvn`` subprocess is invoked.  Tests that
need ``discover_reactor`` mock out ``_run_effective_pom``.

Contract obligations from contracts/scanner.md:
  - Reactor discovery: walk <modules>, populate ModuleNode fields.
  - Java / Spring Boot version detection from <properties> and <parent>.
  - Sibling-dependency resolution (DEPENDS_ON edges).
  - Error contract: ProjectNotFoundError, MavenStructureError.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from code_analyzer.scanner.maven import (
    MavenBinaryNotFoundError,
    MavenStructureError,
    ProjectNotFoundError,
    _extract_java_version,
    _parse_pom,
    _walk_reactor,
    discover_reactor,
    discover_reactor_full,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_pom(tmp_path: Path, name: str, content: str) -> Path:
    """Write a POM XML file and return its path."""
    pom_file = tmp_path / name
    pom_file.write_text(textwrap.dedent(content), encoding="utf-8")
    return pom_file


def _pom_xml(
    *,
    group_id: str = "com.example",
    artifact_id: str = "my-app",
    version: str = "1.0-SNAPSHOT",
    packaging: str = "jar",
    parent_block: str = "",
    modules_block: str = "",
    properties_block: str = "",
    dependencies_block: str = "",
    dep_mgmt_block: str = "",
    namespace: bool = True,
) -> str:
    """Produce a minimal POM XML string."""
    ns_decl = (
        ' xmlns="http://maven.apache.org/POM/4.0.0"' if namespace else ""
    )
    gid = f"<groupId>{group_id}</groupId>" if group_id else ""
    ver = f"<version>{version}</version>" if version else ""
    return f"""\
<?xml version="1.0" encoding="UTF-8"?>
<project{ns_decl}>
  <modelVersion>4.0.0</modelVersion>
  {parent_block}
  {gid}
  <artifactId>{artifact_id}</artifactId>
  {ver}
  <packaging>{packaging}</packaging>
  {modules_block}
  {properties_block}
  {dependencies_block}
  {dep_mgmt_block}
</project>
"""


# ---------------------------------------------------------------------------
# TestParsePomBasic — basic groupId / artifactId / version / packaging
# ---------------------------------------------------------------------------


class TestParsePomBasic:
    def test_simple_jar_pom(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(group_id="com.example", artifact_id="app", version="2.0.0"),
        )
        data = _parse_pom(pom)
        assert data.group_id == "com.example"
        assert data.artifact_id == "app"
        assert data.version == "2.0.0"
        assert data.packaging == "jar"

    def test_pom_packaging(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(packaging="pom"),
        )
        data = _parse_pom(pom)
        assert data.packaging == "pom"

    def test_war_packaging(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(packaging="war"),
        )
        data = _parse_pom(pom)
        assert data.packaging == "war"

    def test_no_namespace_pom(self, tmp_path: Path) -> None:
        """POMs without the Maven namespace are also supported."""
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(namespace=False),
        )
        data = _parse_pom(pom)
        assert data.artifact_id == "my-app"

    def test_missing_pom_raises(self, tmp_path: Path) -> None:
        with pytest.raises(MavenStructureError, match="not found"):
            _parse_pom(tmp_path / "nonexistent.xml")

    def test_invalid_xml_raises(self, tmp_path: Path) -> None:
        bad_pom = tmp_path / "pom.xml"
        bad_pom.write_text("<project>NOT CLOSED", encoding="utf-8")
        with pytest.raises(MavenStructureError, match="Invalid POM XML"):
            _parse_pom(bad_pom)


# ---------------------------------------------------------------------------
# TestParsePomParentInheritance — groupId / version inheritance from <parent>
# ---------------------------------------------------------------------------


class TestParsePomParentInheritance:
    _PARENT_BLOCK = """\
    <parent>
      <groupId>com.corp</groupId>
      <artifactId>parent-pom</artifactId>
      <version>3.0.0</version>
    </parent>
    """

    def test_inherits_group_id_from_parent(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                group_id="",  # absent — should inherit from parent
                artifact_id="child",
                version="3.0.0",
                parent_block=self._PARENT_BLOCK,
            ),
        )
        data = _parse_pom(pom)
        assert data.group_id == "com.corp"

    def test_inherits_version_from_parent(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                artifact_id="child",
                version="",  # absent — should inherit from parent
                parent_block=self._PARENT_BLOCK,
            ),
        )
        data = _parse_pom(pom)
        assert data.version == "3.0.0"

    def test_resolves_project_version_placeholder(self, tmp_path: Path) -> None:
        """${project.version} placeholder is resolved using parent version."""
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                artifact_id="child",
                version="${project.version}",
                parent_block=self._PARENT_BLOCK,
            ),
        )
        data = _parse_pom(pom)
        assert data.version == "3.0.0"

    def test_explicit_version_overrides_parent(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                artifact_id="child",
                version="1.0.0",  # explicit
                parent_block=self._PARENT_BLOCK,
            ),
        )
        data = _parse_pom(pom)
        assert data.version == "1.0.0"


# ---------------------------------------------------------------------------
# TestParsePomModules — parent POM with <modules>
# ---------------------------------------------------------------------------


class TestParsePomModules:
    def test_parent_with_modules_list(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                packaging="pom",
                modules_block="""\
                <modules>
                  <module>api</module>
                  <module>service</module>
                  <module>domain</module>
                </modules>
                """,
            ),
        )
        data = _parse_pom(pom)
        assert data.packaging == "pom"
        assert data.child_modules == ["api", "service", "domain"]

    def test_no_modules_block_gives_empty_list(self, tmp_path: Path) -> None:
        pom = _write_pom(tmp_path, "pom.xml", _pom_xml())
        data = _parse_pom(pom)
        assert data.child_modules == []


# ---------------------------------------------------------------------------
# TestJavaVersionDetection
# ---------------------------------------------------------------------------


class TestJavaVersionDetection:
    def _props(self, **kv: str) -> dict[str, str]:
        return dict(kv)

    def test_java_version_property(self, tmp_path: Path) -> None:
        """Spring Boot convention: <java.version>17</java.version>."""
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                properties_block="""\
                <properties>
                  <java.version>17</java.version>
                </properties>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.java_version == "17"

    def test_maven_compiler_release(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                properties_block="""\
                <properties>
                  <maven.compiler.release>21</maven.compiler.release>
                </properties>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.java_version == "21"

    def test_maven_compiler_source(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                properties_block="""\
                <properties>
                  <maven.compiler.source>11</maven.compiler.source>
                </properties>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.java_version == "11"

    def test_old_style_1x_version_normalized(self, tmp_path: Path) -> None:
        """'1.8' should be normalized to '8'."""
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                properties_block="""\
                <properties>
                  <maven.compiler.source>1.8</maven.compiler.source>
                </properties>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.java_version == "8"

    def test_missing_java_version_returns_none(self, tmp_path: Path) -> None:
        pom = _write_pom(tmp_path, "pom.xml", _pom_xml())
        data = _parse_pom(pom)
        assert data.java_version is None

    def test_unresolved_placeholder_skipped(self, tmp_path: Path) -> None:
        """${some.prop} is not resolved — skip and try next property."""
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                properties_block="""\
                <properties>
                  <java.version>${some.prop}</java.version>
                  <maven.compiler.release>17</maven.compiler.release>
                </properties>
                """
            ),
        )
        data = _parse_pom(pom)
        # First property is unresolved; should fall through to release.
        assert data.java_version == "17"

    def test_priority_java_version_over_compiler_source(
        self, tmp_path: Path
    ) -> None:
        """java.version has higher priority than maven.compiler.source."""
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                properties_block="""\
                <properties>
                  <java.version>21</java.version>
                  <maven.compiler.source>17</maven.compiler.source>
                </properties>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.java_version == "21"

    def test_extract_java_version_helper_direct(self) -> None:
        """Test _extract_java_version standalone with fake root."""
        from lxml import etree

        root = etree.fromstring("<project/>")
        assert _extract_java_version(root, {"java.version": "17"}) == "17"
        assert _extract_java_version(root, {"maven.compiler.release": "21"}) == "21"
        assert _extract_java_version(root, {}) is None


# ---------------------------------------------------------------------------
# TestSpringBootVersionDetection
# ---------------------------------------------------------------------------


class TestSpringBootVersionDetection:
    def test_spring_boot_parent(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                parent_block="""\
                <parent>
                  <groupId>org.springframework.boot</groupId>
                  <artifactId>spring-boot-starter-parent</artifactId>
                  <version>3.2.0</version>
                </parent>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.spring_boot_version == "3.2.0"

    def test_spring_boot_parent_2x(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                parent_block="""\
                <parent>
                  <groupId>org.springframework.boot</groupId>
                  <artifactId>spring-boot-starter-parent</artifactId>
                  <version>2.7.18</version>
                </parent>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.spring_boot_version == "2.7.18"

    def test_spring_boot_bom_in_dep_management(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                dep_mgmt_block="""\
                <dependencyManagement>
                  <dependencies>
                    <dependency>
                      <groupId>org.springframework.boot</groupId>
                      <artifactId>spring-boot-dependencies</artifactId>
                      <version>3.1.5</version>
                      <type>pom</type>
                      <scope>import</scope>
                    </dependency>
                  </dependencies>
                </dependencyManagement>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.spring_boot_version == "3.1.5"

    def test_non_spring_boot_parent_returns_none(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                parent_block="""\
                <parent>
                  <groupId>com.mycorp</groupId>
                  <artifactId>corp-parent</artifactId>
                  <version>1.0</version>
                </parent>
                """
            ),
        )
        data = _parse_pom(pom)
        assert data.spring_boot_version is None

    def test_missing_spring_boot_returns_none(self, tmp_path: Path) -> None:
        pom = _write_pom(tmp_path, "pom.xml", _pom_xml())
        data = _parse_pom(pom)
        assert data.spring_boot_version is None

    def test_unresolved_version_in_parent_ignored(self, tmp_path: Path) -> None:
        """Placeholder ${spring.boot.version} in parent version is skipped."""
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                parent_block="""\
                <parent>
                  <groupId>org.springframework.boot</groupId>
                  <artifactId>spring-boot-starter-parent</artifactId>
                  <version>${spring.boot.version}</version>
                </parent>
                """
            ),
        )
        data = _parse_pom(pom)
        # Unresolved placeholder — should return None
        assert data.spring_boot_version is None


# ---------------------------------------------------------------------------
# TestParsePomDependencies — child POM with <dependencies>
# ---------------------------------------------------------------------------


class TestParsePomDependencies:
    def test_extracts_dep_ga_pairs(self, tmp_path: Path) -> None:
        pom = _write_pom(
            tmp_path,
            "pom.xml",
            _pom_xml(
                dependencies_block="""\
                <dependencies>
                  <dependency>
                    <groupId>com.example</groupId>
                    <artifactId>domain</artifactId>
                    <version>1.0</version>
                  </dependency>
                  <dependency>
                    <groupId>org.springframework.boot</groupId>
                    <artifactId>spring-boot-starter-web</artifactId>
                  </dependency>
                </dependencies>
                """
            ),
        )
        data = _parse_pom(pom)
        assert ("com.example", "domain") in data.dep_ga_pairs
        assert ("org.springframework.boot", "spring-boot-starter-web") in data.dep_ga_pairs

    def test_no_dependencies_gives_empty_list(self, tmp_path: Path) -> None:
        pom = _write_pom(tmp_path, "pom.xml", _pom_xml())
        data = _parse_pom(pom)
        assert data.dep_ga_pairs == []


# ---------------------------------------------------------------------------
# TestWalkReactor — multi-module project structure
# ---------------------------------------------------------------------------


class TestWalkReactor:
    def _make_multimodule_project(self, tmp_path: Path) -> None:
        """Create a minimal multi-module Maven project on disk."""
        # Root POM
        (tmp_path / "pom.xml").write_text(
            _pom_xml(
                group_id="com.example",
                artifact_id="root",
                version="1.0-SNAPSHOT",
                packaging="pom",
                modules_block="""\
                <modules>
                  <module>api</module>
                  <module>domain</module>
                </modules>
                """,
            ),
            encoding="utf-8",
        )
        # api child
        (tmp_path / "api").mkdir()
        (tmp_path / "api" / "pom.xml").write_text(
            _pom_xml(
                group_id="",  # inherited
                artifact_id="api",
                version="${project.version}",  # placeholder
                parent_block="""\
                <parent>
                  <groupId>com.example</groupId>
                  <artifactId>root</artifactId>
                  <version>1.0-SNAPSHOT</version>
                </parent>
                """,
                dependencies_block="""\
                <dependencies>
                  <dependency>
                    <groupId>com.example</groupId>
                    <artifactId>domain</artifactId>
                  </dependency>
                </dependencies>
                """,
            ),
            encoding="utf-8",
        )
        # domain child
        (tmp_path / "domain").mkdir()
        (tmp_path / "domain" / "pom.xml").write_text(
            _pom_xml(
                group_id="",  # inherited
                artifact_id="domain",
                version="${project.version}",  # placeholder
                parent_block="""\
                <parent>
                  <groupId>com.example</groupId>
                  <artifactId>root</artifactId>
                  <version>1.0-SNAPSHOT</version>
                </parent>
                """,
            ),
            encoding="utf-8",
        )

    def test_discovers_all_modules(self, tmp_path: Path) -> None:
        self._make_multimodule_project(tmp_path)
        pom_data_list = _walk_reactor(
            tmp_path, tmp_path / "pom.xml", ".", None
        )
        artifact_ids = [d.artifact_id for d in pom_data_list]
        assert "root" in artifact_ids
        assert "api" in artifact_ids
        assert "domain" in artifact_ids
        assert len(pom_data_list) == 3

    def test_child_inherits_group_id(self, tmp_path: Path) -> None:
        self._make_multimodule_project(tmp_path)
        pom_data_list = _walk_reactor(
            tmp_path, tmp_path / "pom.xml", ".", None
        )
        api_data = next(d for d in pom_data_list if d.artifact_id == "api")
        assert api_data.group_id == "com.example"

    def test_child_resolves_project_version_placeholder(
        self, tmp_path: Path
    ) -> None:
        self._make_multimodule_project(tmp_path)
        pom_data_list = _walk_reactor(
            tmp_path, tmp_path / "pom.xml", ".", None
        )
        api_data = next(d for d in pom_data_list if d.artifact_id == "api")
        assert api_data.version == "1.0-SNAPSHOT"

    def test_root_relative_path(self, tmp_path: Path) -> None:
        self._make_multimodule_project(tmp_path)
        pom_data_list = _walk_reactor(
            tmp_path, tmp_path / "pom.xml", ".", None
        )
        root_data = pom_data_list[0]
        assert root_data.relative_path == "."

    def test_child_relative_path(self, tmp_path: Path) -> None:
        self._make_multimodule_project(tmp_path)
        pom_data_list = _walk_reactor(
            tmp_path, tmp_path / "pom.xml", ".", None
        )
        api_data = next(d for d in pom_data_list if d.artifact_id == "api")
        assert "api" in api_data.relative_path

    def test_missing_module_pom_is_skipped(self, tmp_path: Path) -> None:
        """If a referenced <module> has no pom.xml, skip it (warn + continue)."""
        (tmp_path / "pom.xml").write_text(
            _pom_xml(
                packaging="pom",
                modules_block="""\
                <modules>
                  <module>existing</module>
                  <module>missing-module</module>
                </modules>
                """,
            ),
            encoding="utf-8",
        )
        (tmp_path / "existing").mkdir()
        (tmp_path / "existing" / "pom.xml").write_text(
            _pom_xml(artifact_id="existing"), encoding="utf-8"
        )
        # no missing-module/ directory

        pom_data_list = _walk_reactor(
            tmp_path, tmp_path / "pom.xml", ".", None
        )
        artifact_ids = [d.artifact_id for d in pom_data_list]
        assert "existing" in artifact_ids
        assert "missing-module" not in artifact_ids


# ---------------------------------------------------------------------------
# TestDiscoverReactorFull — sibling DEPENDS_ON edges
# ---------------------------------------------------------------------------


class TestDiscoverReactorFull:
    def _make_project(self, tmp_path: Path) -> None:
        """Same project as TestWalkReactor._make_multimodule_project."""
        (tmp_path / "pom.xml").write_text(
            _pom_xml(
                group_id="com.example",
                artifact_id="root",
                version="1.0-SNAPSHOT",
                packaging="pom",
                modules_block="""\
                <modules>
                  <module>api</module>
                  <module>domain</module>
                </modules>
                """,
            ),
            encoding="utf-8",
        )
        (tmp_path / "api").mkdir()
        (tmp_path / "api" / "pom.xml").write_text(
            _pom_xml(
                group_id="",
                artifact_id="api",
                version="${project.version}",
                parent_block="""\
                <parent>
                  <groupId>com.example</groupId>
                  <artifactId>root</artifactId>
                  <version>1.0-SNAPSHOT</version>
                </parent>
                """,
                dependencies_block="""\
                <dependencies>
                  <dependency>
                    <groupId>com.example</groupId>
                    <artifactId>domain</artifactId>
                  </dependency>
                </dependencies>
                """,
            ),
            encoding="utf-8",
        )
        (tmp_path / "domain").mkdir()
        (tmp_path / "domain" / "pom.xml").write_text(
            _pom_xml(
                group_id="",
                artifact_id="domain",
                version="${project.version}",
                parent_block="""\
                <parent>
                  <groupId>com.example</groupId>
                  <artifactId>root</artifactId>
                  <version>1.0-SNAPSHOT</version>
                </parent>
                """,
            ),
            encoding="utf-8",
        )

    def test_sibling_depends_on_edge_created(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """api → domain DEPENDS_ON edge should be derived from POM deps."""
        self._make_project(tmp_path)
        # Suppress mvn invocation.
        monkeypatch.setattr(
            "code_analyzer.scanner.maven._run_effective_pom",
            lambda *_a, **_kw: None,
        )
        info = discover_reactor_full(tmp_path)
        edge_kinds = [(e.source, e.target, e.kind) for e in info.depends_on_edges]
        api_module = next(m for m in info.modules if m.artifact_id == "api")
        domain_module = next(m for m in info.modules if m.artifact_id == "domain")
        assert (api_module.id, domain_module.id, "DEPENDS_ON") in edge_kinds

    def test_no_self_edge(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A module must not have a DEPENDS_ON edge pointing to itself."""
        self._make_project(tmp_path)
        monkeypatch.setattr(
            "code_analyzer.scanner.maven._run_effective_pom",
            lambda *_a, **_kw: None,
        )
        info = discover_reactor_full(tmp_path)
        for edge in info.depends_on_edges:
            assert edge.source != edge.target

    def test_external_dep_not_in_edges(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """spring-boot-starter-web is not a sibling — no edge for it."""
        self._make_project(tmp_path)
        monkeypatch.setattr(
            "code_analyzer.scanner.maven._run_effective_pom",
            lambda *_a, **_kw: None,
        )
        info = discover_reactor_full(tmp_path)
        for edge in info.depends_on_edges:
            assert "springframework" not in edge.target


# ---------------------------------------------------------------------------
# TestDiscoverReactorErrors — error contract
# ---------------------------------------------------------------------------


class TestDiscoverReactorErrors:
    def test_missing_project_path_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProjectNotFoundError):
            discover_reactor(tmp_path / "nonexistent")

    def test_no_root_pom_raises(self, tmp_path: Path) -> None:
        with pytest.raises(MavenStructureError):
            discover_reactor(tmp_path)

    def test_maven_binary_not_found_propagated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """MavenBinaryNotFoundError from _run_effective_pom propagates out."""
        (tmp_path / "pom.xml").write_text(
            _pom_xml(
                packaging="jar",  # non-aggregator → triggers effective-pom call
            ),
            encoding="utf-8",
        )

        def _raise(*_a: object, **_kw: object) -> None:
            raise MavenBinaryNotFoundError("mvn not found")

        monkeypatch.setattr(
            "code_analyzer.scanner.maven._run_effective_pom", _raise
        )
        with pytest.raises(MavenBinaryNotFoundError):
            discover_reactor(tmp_path)
