"""Translate jQAssistant Cypher query results into typed Pydantic graph models.

This is the single data-transformation step between the raw Neo4j rows
produced by :mod:`~code_analyzer.scanner.cypher_queries` and the
:class:`~code_analyzer.graph.models` objects written to the
:class:`~code_analyzer.graph.store.GraphStore`.

Public API
----------
``Translator(modules, class_to_artifact=None)``
    Construct a translator, seeded with the list of discovered
    :class:`~code_analyzer.graph.models.ModuleNode` objects.

``Translator.translate(classes_rows, methods_rows, invocations_rows,
                       field_access_rows, inheritance_rows,
                       annotation_attr_rows,
                       method_annotation_attr_rows=None)``
    Produce a :class:`TranslationResult` from the seven query result sets.

Design notes
------------
- Source hashes are left as ``PLACEHOLDER_HASH`` (all-zeros SHA-256).
  The source loader (``scanner/source_loader.py``) replaces them after
  reading the ``.java`` files.
- Line numbers default to ``-1`` when jQAssistant did not record them.
- INJECTS edges are inferred from constructors of Spring-managed beans
  (classes with a Spring stereotype) whose parameter types are also
  known classes in the reactor.
- The ``artifact`` field of every node is resolved by longest-prefix
  matching against the module coordinates.  An explicit
  ``class_to_artifact`` mapping (built by the scanner orchestrator during
  the jQAssistant scan phase) takes precedence over the heuristic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import structlog

from code_analyzer.graph.models import (
    Annotation,
    ClassNode,
    Edge,
    FieldNode,
    MethodNode,
    ModuleNode,
    PackageNode,
    Parameter,
    RequestMapping,
)
from code_analyzer.logging_events import EVENT_SCAN_TRANSLATOR_COMPLETED

logger = structlog.get_logger(__name__)

# Placeholder used for ClassNode.source_hash before the source loader runs.
PLACEHOLDER_HASH: str = "0" * 64

# ---------------------------------------------------------------------------
# Spring stereotype annotation FQN → stereotype name
# ---------------------------------------------------------------------------

_STEREOTYPE_MAP: dict[str, str] = {
    "org.springframework.stereotype.Controller": "controller",
    "org.springframework.web.bind.annotation.RestController": "controller",
    "org.springframework.stereotype.Service": "service",
    "org.springframework.stereotype.Repository": "repository",
    "org.springframework.stereotype.Component": "component",
    "org.springframework.context.annotation.Configuration": "configuration",
    "jakarta.persistence.Entity": "entity",
    "javax.persistence.Entity": "entity",
}

# ---------------------------------------------------------------------------
# Spring HTTP-method mapping annotation FQN → HTTP method string
# ---------------------------------------------------------------------------

_REQUEST_MAPPING_METHODS: dict[str, str] = {
    "org.springframework.web.bind.annotation.RequestMapping": "",  # resolved via method attr
    "org.springframework.web.bind.annotation.GetMapping": "GET",
    "org.springframework.web.bind.annotation.PostMapping": "POST",
    "org.springframework.web.bind.annotation.PutMapping": "PUT",
    "org.springframework.web.bind.annotation.DeleteMapping": "DELETE",
    "org.springframework.web.bind.annotation.PatchMapping": "PATCH",
}

# Annotation FQNs used to detect Spring-managed beans (for INJECTS inference).
_SPRING_MANAGED_ANNOTATIONS: frozenset[str] = frozenset(
    {
        "org.springframework.stereotype.Controller",
        "org.springframework.web.bind.annotation.RestController",
        "org.springframework.stereotype.Service",
        "org.springframework.stereotype.Repository",
        "org.springframework.stereotype.Component",
        "org.springframework.context.annotation.Configuration",
    }
)

# @Autowired FQNs — used to detect explicitly annotated constructors / setters.
_AUTOWIRED_FQNS: frozenset[str] = frozenset(
    {
        "org.springframework.beans.factory.annotation.Autowired",
        "jakarta.inject.Inject",
        "javax.inject.Inject",
    }
)


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass
class TranslationResult:
    """All graph objects produced by a single translation pass.

    These are written to the :class:`~code_analyzer.graph.store.GraphStore`
    by the scanner orchestrator.
    """

    packages: list[PackageNode] = field(default_factory=list)
    classes: list[ClassNode] = field(default_factory=list)
    methods: list[MethodNode] = field(default_factory=list)
    fields: list[FieldNode] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _clean_annotations(raw: list[Any]) -> list[dict[str, Any]]:
    """Filter null/empty annotation entries from a jQAssistant collect() result."""
    result: list[dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        if item.get("annotation_fqn") is None:
            continue
        result.append(item)
    return result


def _to_annotation_objects(raw_list: list[dict[str, Any]]) -> tuple[Annotation, ...]:
    """Convert raw annotation dicts (from Q1/Q2) to :class:`Annotation` tuples."""
    seen: set[str] = set()
    result: list[Annotation] = []
    for item in _clean_annotations(raw_list):
        fqn = item.get("annotation_fqn") or ""
        if not fqn or fqn in seen:
            continue
        seen.add(fqn)
        result.append(Annotation(fqn=fqn, attributes={}))
    return tuple(result)


def _package_from_fqn(fqn: str) -> str:
    """Return the package FQN for a class FQN, e.g. 'com.example.Foo' → 'com.example'."""
    if "." not in fqn:
        return ""
    # Handle nested classes: 'com.example.Outer$Inner' → package is 'com.example'
    base = fqn.split("$")[0]
    parts = base.rsplit(".", 1)
    return parts[0] if len(parts) > 1 else ""


def _source_file_from_fqn(fqn: str, source_file_name: str | None) -> str:
    """Construct a module-relative source file path.

    Examples
    --------
    'com.example.web.GreetingController' → 'src/main/java/com/example/web/GreetingController.java'
    'com.example.Foo$Bar' (nested) → 'src/main/java/com/example/Foo.java'
    """
    # For nested classes, use the outer class name for the file.
    outer = fqn.split("$")[0]
    pkg = _package_from_fqn(outer)
    simple = outer.rsplit(".", 1)[-1]
    pkg_path = pkg.replace(".", "/") if pkg else ""

    if source_file_name:
        # jQAssistant often gives just the file name (no path).
        if "/" not in source_file_name:
            fname = source_file_name
        else:
            fname = source_file_name.rsplit("/", 1)[-1]
    else:
        fname = f"{simple}.java"

    if pkg_path:
        return f"src/main/java/{pkg_path}/{fname}"
    return f"src/main/java/{fname}"


_BYTECODE_PRIMITIVES: dict[str, str] = {
    "V": "void",
    "Z": "boolean",
    "I": "int",
    "J": "long",
    "F": "float",
    "D": "double",
    "B": "byte",
    "S": "short",
    "C": "char",
}


def _decode_type_descriptor(descriptor: str) -> str:
    """Decode a single Java type descriptor to a readable type name."""
    descriptor = descriptor.strip()
    if not descriptor:
        return "void"
    if descriptor in _BYTECODE_PRIMITIVES:
        return _BYTECODE_PRIMITIVES[descriptor]
    if descriptor.startswith("["):
        return _decode_type_descriptor(descriptor[1:]) + "[]"
    if descriptor.startswith("L") and descriptor.endswith(";"):
        return descriptor[1:-1].replace("/", ".")
    return descriptor


def _parse_return_type(signature: str | None) -> str:
    """Extract the return type from a jQAssistant or bytecode method signature."""
    if not signature:
        return "void"
    # jQAssistant readable format: "(TypeA, TypeB) : ReturnType"
    if " : " in signature:
        return signature.split(" : ", 1)[1].strip() or "void"
    # Bytecode format: "(descriptor)ReturnDescriptor"
    if ")" in signature:
        after = signature.rsplit(")", 1)[1]
        return _decode_type_descriptor(after) if after else "void"
    return "void"


def _method_id(class_fqn: str, method_name: str, signature: str | None) -> str:
    """Construct the MethodNode.id (FQN-with-signature)."""
    sig = signature or "()"
    return f"{class_fqn}.{method_name}{sig}"


# ---------------------------------------------------------------------------
# Module / artifact resolution
# ---------------------------------------------------------------------------


def _build_prefix_table(
    modules: list[ModuleNode],
) -> list[tuple[str, str]]:
    """Build a list of (package_prefix, module_id) pairs sorted by prefix length desc.

    The heuristic: for module 'com.example:api:1.0', try to derive a
    package prefix by combining groupId parts with artifactId:
      com.example + api → com.example.api
    This covers the most common Spring Boot project layout.
    """
    prefixes: list[tuple[str, str]] = []
    for m in modules:
        # Convention: group_id + "." + artifact_id, e.g. "com.example.api"
        candidate = f"{m.group_id}.{m.artifact_id}"
        prefixes.append((candidate, m.id))
        # Also add group_id alone (lower priority, matched later due to shorter prefix)
        prefixes.append((m.group_id, m.id))
    # Sort longest-first so the most specific prefix wins.
    return sorted(prefixes, key=lambda t: len(t[0]), reverse=True)


# ---------------------------------------------------------------------------
# Translator class
# ---------------------------------------------------------------------------


class Translator:
    """Convert jQAssistant Cypher query results into Pydantic graph models.

    Parameters
    ----------
    modules:
        All Maven modules discovered by ``discover_reactor``.
    class_to_artifact:
        Optional explicit mapping from class FQN to module coordinate.
        When provided, overrides the prefix-heuristic for matched FQNs.
        The scanner orchestrator builds this during the jQAssistant scan
        phase (it knows which module's classes dir was scanned per call).
    """

    def __init__(
        self,
        modules: list[ModuleNode],
        class_to_artifact: dict[str, str] | None = None,
    ) -> None:
        self._modules = modules
        self._class_to_artifact: dict[str, str] = class_to_artifact or {}
        self._module_by_id: dict[str, ModuleNode] = {m.id: m for m in modules}
        self._prefix_table = _build_prefix_table(modules)

    def _artifact_for(self, class_fqn: str) -> str:
        """Resolve the owning module coordinate for a class FQN."""
        if class_fqn in self._class_to_artifact:
            return self._class_to_artifact[class_fqn]
        for prefix, module_id in self._prefix_table:
            if class_fqn.startswith(prefix + ".") or class_fqn == prefix:
                return module_id
        # No match — use first module if available, else empty.
        return self._modules[0].id if self._modules else ""

    # ------------------------------------------------------------------
    # Build look-up tables from Q6 / Q7 annotation-attribute rows
    # ------------------------------------------------------------------

    def _build_class_annotation_attrs(
        self, rows: list[dict[str, Any]]
    ) -> dict[tuple[str, str], dict[str, str]]:
        """Map (class_fqn, annotation_type_fqn) → {attr_name: attr_value} from Q6."""
        result: dict[tuple[str, str], dict[str, str]] = {}
        for row in rows:
            class_fqn = row.get("annotated_type_fqn") or ""
            ann_fqn = row.get("annotation_type_fqn") or ""
            attr_name = row.get("attribute_name") or ""
            attr_value = row.get("attribute_value") or ""
            if class_fqn and ann_fqn and attr_name:
                key = (class_fqn, ann_fqn)
                result.setdefault(key, {})[attr_name] = str(attr_value)
        return result

    def _build_method_annotation_attrs(
        self, rows: list[dict[str, Any]]
    ) -> dict[tuple[str, str, str, str], dict[str, str]]:
        """Map (type_fqn, method_name, signature, annotation_fqn) → attrs from Q7."""
        result: dict[tuple[str, str, str, str], dict[str, str]] = {}
        for row in rows:
            type_fqn = row.get("declaring_type_fqn") or ""
            m_name = row.get("method_name") or ""
            sig = row.get("method_signature") or ""
            ann_fqn = row.get("annotation_type_fqn") or ""
            attr_name = row.get("attribute_name") or ""
            attr_value = row.get("attribute_value") or ""
            if type_fqn and m_name and ann_fqn and attr_name:
                key = (type_fqn, m_name, sig, ann_fqn)
                result.setdefault(key, {})[attr_name] = str(attr_value)
        return result

    # ------------------------------------------------------------------
    # Translate Q1 → ClassNode + PackageNode
    # ------------------------------------------------------------------

    def _translate_classes(
        self,
        rows: list[dict[str, Any]],
        class_ann_attrs: dict[tuple[str, str], dict[str, str]],
    ) -> tuple[dict[str, ClassNode], dict[str, PackageNode]]:
        """Produce ClassNode and PackageNode objects from Q1 rows."""
        classes: dict[str, ClassNode] = {}
        packages: dict[str, PackageNode] = {}

        for row in rows:
            fqn = (row.get("fqn") or "").strip()
            if not fqn:
                continue
            simple_name = (row.get("name") or fqn.rsplit(".", 1)[-1]).strip()
            is_abstract = bool(row.get("abstract"))
            source_file_name: str | None = row.get("source_file_name")
            raw_annotations = row.get("annotations") or []
            annotation_dicts = _clean_annotations(raw_annotations)

            # Determine stereotype from annotation FQNs.
            stereotype: str | None = None
            ann_objects: list[Annotation] = []
            for ad in annotation_dicts:
                ann_fqn = ad.get("annotation_fqn") or ""
                if not ann_fqn:
                    continue
                # Pull any stored attributes from Q6 for this annotation.
                attrs = class_ann_attrs.get((fqn, ann_fqn), {})
                ann_objects.append(Annotation(fqn=ann_fqn, attributes=attrs))
                if stereotype is None:
                    stereotype = _STEREOTYPE_MAP.get(ann_fqn)

            artifact = self._artifact_for(fqn)
            package_fqn = _package_from_fqn(fqn)
            source_file = _source_file_from_fqn(fqn, source_file_name)

            # Ensure PackageNode exists.
            if package_fqn and package_fqn not in packages:
                packages[package_fqn] = PackageNode(
                    id=package_fqn,
                    fqn=package_fqn,
                    artifact=artifact,
                )

            classes[fqn] = ClassNode(
                id=fqn,
                fqn=fqn,
                simple_name=simple_name,
                package=package_fqn,
                artifact=artifact,
                stereotype=stereotype,
                annotations=tuple(ann_objects),
                is_abstract=is_abstract,
                is_interface=False,  # jQAssistant type:Interface rows handled below
                extends=None,
                implements=(),
                source_file=source_file,
                source_hash=PLACEHOLDER_HASH,
            )

        return classes, packages

    # ------------------------------------------------------------------
    # Translate Q2 → MethodNode
    # ------------------------------------------------------------------

    def _translate_methods(
        self,
        rows: list[dict[str, Any]],
        method_ann_attrs: dict[tuple[str, str, str, str], dict[str, str]],
    ) -> dict[str, MethodNode]:
        """Produce MethodNode objects from Q2 rows."""
        methods: dict[str, MethodNode] = {}

        for row in rows:
            class_fqn = (row.get("declaring_type_fqn") or "").strip()
            name = (row.get("name") or "").strip()
            signature: str | None = row.get("signature")
            if not class_fqn or not name:
                continue

            method_id_val = _method_id(class_fqn, name, signature)
            if method_id_val in methods:
                continue  # De-duplicate (Q2 can have multiple rows per method due to joins)

            visibility_raw = (row.get("visibility") or "package").lower()
            visibility = (
                visibility_raw
                if visibility_raw in {"public", "protected", "private", "package"}
                else "package"
            )
            is_static = bool(row.get("is_static"))
            is_abstract = bool(row.get("is_abstract"))
            first_line = row.get("first_line")
            last_line = row.get("last_line")
            raw_annotations = row.get("annotations") or []
            raw_parameters = row.get("parameters") or []

            annotation_dicts = _clean_annotations(raw_annotations)
            ann_objects: list[Annotation] = []
            request_mapping: RequestMapping | None = None

            for ad in annotation_dicts:
                ann_fqn = ad.get("annotation_fqn") or ""
                if not ann_fqn:
                    continue
                # Pull attribute values from Q7 for this method annotation.
                attrs = method_ann_attrs.get(
                    (class_fqn, name, signature or "", ann_fqn), {}
                )
                ann_objects.append(Annotation(fqn=ann_fqn, attributes=attrs))

                # RequestMapping recognition.
                if ann_fqn in _REQUEST_MAPPING_METHODS and request_mapping is None:
                    http_method = _REQUEST_MAPPING_METHODS[ann_fqn]
                    if ann_fqn == "org.springframework.web.bind.annotation.RequestMapping":
                        # Extract HTTP method from "method" attribute (e.g., "GET").
                        http_method = attrs.get("method", "").upper().strip()
                    path = (
                        attrs.get("value")
                        or attrs.get("path")
                        or ""
                    )
                    if http_method:  # Only create RequestMapping if HTTP method is known
                        request_mapping = RequestMapping(
                            method=http_method,
                            path=path,
                        )

            # Build Parameter objects from Q2's collected parameters.
            params: list[Parameter] = []
            param_index_seen: set[int] = set()
            for p in raw_parameters:
                if not isinstance(p, dict):
                    continue
                p_name = p.get("name") or ""
                p_type = p.get("type") or "Object"
                p_index = p.get("index")
                if p_index is not None and p_index in param_index_seen:
                    continue
                if p_index is not None:
                    param_index_seen.add(p_index)
                params.append(Parameter(name=p_name or f"arg{p_index}", type=str(p_type)))

            artifact = self._artifact_for(class_fqn)
            return_type = _parse_return_type(signature)

            is_synthetic = bool(row.get("is_synthetic"))

            methods[method_id_val] = MethodNode(
                id=method_id_val,
                fqn=f"{class_fqn}.{name}",
                simple_name=name,
                class_fqn=class_fqn,
                artifact=artifact,
                visibility=visibility,
                is_static=is_static,
                is_abstract=is_abstract,
                is_synthetic=is_synthetic,
                parameters=tuple(params),
                return_type=return_type,
                annotations=tuple(ann_objects),
                request_mapping=request_mapping,
                source_start_line=int(first_line) if first_line is not None else -1,
                source_end_line=int(last_line) if last_line is not None else -1,
            )

        return methods

    # ------------------------------------------------------------------
    # Translate Q4 → FieldNode
    # ------------------------------------------------------------------

    def _translate_fields(
        self, rows: list[dict[str, Any]]
    ) -> dict[str, FieldNode]:
        """Produce FieldNode objects from Q4 field-access rows."""
        fields: dict[str, FieldNode] = {}
        for row in rows:
            field_type_fqn = (row.get("field_type_fqn") or "").strip()
            field_name = (row.get("field_name") or "").strip()
            if not field_type_fqn or not field_name:
                continue
            field_id = f"{field_type_fqn}.{field_name}"
            if field_id in fields:
                continue
            declared_type = row.get("field_declared_type") or "Object"
            artifact = self._artifact_for(field_type_fqn)
            fields[field_id] = FieldNode(
                id=field_id,
                fqn=field_id,
                simple_name=field_name,
                class_fqn=field_type_fqn,
                artifact=artifact,
                type=str(declared_type),
                visibility="package",  # Q4 does not expose field visibility
                is_static=False,
                is_final=False,
            )
        return fields

    # ------------------------------------------------------------------
    # Build all edges
    # ------------------------------------------------------------------

    def _build_edges(
        self,
        classes: dict[str, ClassNode],
        packages: dict[str, PackageNode],
        methods: dict[str, MethodNode],
        fields: dict[str, FieldNode],
        invocations_rows: list[dict[str, Any]],
        field_access_rows: list[dict[str, Any]],
        inheritance_rows: list[dict[str, Any]],
        module_depends_on: list[Edge] | None = None,
    ) -> list[Edge]:
        edges: list[Edge] = list(module_depends_on or [])

        # ------ CONTAINS: Module → Package ------
        # Build a map from package → module for owned packages.
        pkg_to_module: dict[str, str] = {}
        for pkg in packages.values():
            pkg_to_module[pkg.id] = pkg.artifact

        for pkg in packages.values():
            if pkg.artifact:
                edges.append(
                    Edge(source=pkg.artifact, target=pkg.id, kind="CONTAINS")
                )

        # ------ CONTAINS: Package → Class ------
        for cls in classes.values():
            if cls.package:
                edges.append(
                    Edge(source=cls.package, target=cls.id, kind="CONTAINS")
                )

        # ------ CONTAINS: Class → Method ------
        for method in methods.values():
            edges.append(
                Edge(source=method.class_fqn, target=method.id, kind="CONTAINS")
            )

        # ------ CONTAINS: Class → Field ------
        for fld in fields.values():
            edges.append(
                Edge(source=fld.class_fqn, target=fld.id, kind="CONTAINS")
            )

        # ------ EXTENDS / IMPLEMENTS (Q5) ------
        for row in inheritance_rows:
            from_fqn = (row.get("from_fqn") or "").strip()
            to_fqn = (row.get("to_fqn") or "").strip()
            kind = (row.get("kind") or "").strip()
            if from_fqn and to_fqn and kind in ("EXTENDS", "IMPLEMENTS"):
                edges.append(Edge(source=from_fqn, target=to_fqn, kind=kind))

        # ------ INVOKES (Q3) ------
        for row in invocations_rows:
            caller_type = (row.get("caller_type_fqn") or "").strip()
            caller_name = (row.get("caller_name") or "").strip()
            caller_sig = row.get("caller_signature")
            callee_type = (row.get("callee_type_fqn") or "").strip()
            callee_name = (row.get("callee_name") or "").strip()
            callee_sig = row.get("callee_signature")
            if caller_type and caller_name and callee_type and callee_name:
                caller_id = _method_id(caller_type, caller_name, caller_sig)
                callee_id = _method_id(callee_type, callee_name, callee_sig)
                edges.append(Edge(source=caller_id, target=callee_id, kind="INVOKES"))

        # ------ ACCESSES (Q4 — method reads/writes a field) ------
        for row in field_access_rows:
            m_type = (row.get("method_type_fqn") or "").strip()
            m_name = (row.get("method_name") or "").strip()
            m_sig = row.get("method_signature")
            f_type = (row.get("field_type_fqn") or "").strip()
            f_name = (row.get("field_name") or "").strip()
            if m_type and m_name and f_type and f_name:
                method_id_val = _method_id(m_type, m_name, m_sig)
                field_id = f"{f_type}.{f_name}"
                edges.append(
                    Edge(source=method_id_val, target=field_id, kind="ACCESSES")
                )

        # ------ INJECTS: Class → Class (constructor injection heuristic) ------
        known_class_fqns = set(classes.keys())
        for method in methods.values():
            if method.simple_name != "<init>":
                continue
            class_node = classes.get(method.class_fqn)
            if class_node is None:
                continue
            # Class must be a Spring-managed bean.
            ann_fqns = {a.fqn for a in class_node.annotations}
            is_managed = bool(ann_fqns & _SPRING_MANAGED_ANNOTATIONS)
            # Allow if constructor is @Autowired regardless of class stereotype.
            method_ann_fqns = {a.fqn for a in method.annotations}
            is_autowired = bool(method_ann_fqns & _AUTOWIRED_FQNS)
            if not (is_managed or is_autowired):
                continue
            for param in method.parameters:
                if param.type in known_class_fqns and param.type != method.class_fqn:
                    edges.append(
                        Edge(
                            source=method.class_fqn,
                            target=param.type,
                            kind="INJECTS",
                        )
                    )

        return edges

    # ------------------------------------------------------------------
    # Public translate() method
    # ------------------------------------------------------------------

    def translate(
        self,
        classes_rows: list[dict[str, Any]],
        methods_rows: list[dict[str, Any]],
        invocations_rows: list[dict[str, Any]],
        field_access_rows: list[dict[str, Any]],
        inheritance_rows: list[dict[str, Any]],
        annotation_attr_rows: list[dict[str, Any]],
        method_annotation_attr_rows: list[dict[str, Any]] | None = None,
        module_depends_on: list[Edge] | None = None,
    ) -> TranslationResult:
        """Run the full translation pipeline.

        Parameters
        ----------
        classes_rows:          Q1 — classes with annotations.
        methods_rows:          Q2 — methods with details.
        invocations_rows:      Q3 — method invocations (INVOKES edges).
        field_access_rows:     Q4 — field accesses (ACCESSES edges + FieldNode).
        inheritance_rows:      Q5 — EXTENDS / IMPLEMENTS relationships.
        annotation_attr_rows:  Q6 — class-level annotation attribute values.
        method_annotation_attr_rows:
                               Q7 — method-level annotation attribute values
                               (used for @GetMapping path extraction).
                               Defaults to an empty list.
        module_depends_on:
                               Pre-built DEPENDS_ON edges from maven.py
                               (module → module).  Passed through unchanged.
        """
        method_annotation_attr_rows = method_annotation_attr_rows or []
        module_depends_on = module_depends_on or []

        class_ann_attrs = self._build_class_annotation_attrs(annotation_attr_rows)
        method_ann_attrs = self._build_method_annotation_attrs(
            method_annotation_attr_rows
        )

        classes, packages = self._translate_classes(classes_rows, class_ann_attrs)
        methods = self._translate_methods(methods_rows, method_ann_attrs)
        fields = self._translate_fields(field_access_rows)
        edges = self._build_edges(
            classes,
            packages,
            methods,
            fields,
            invocations_rows,
            field_access_rows,
            inheritance_rows,
            module_depends_on=module_depends_on,
        )

        result = TranslationResult(
            packages=list(packages.values()),
            classes=list(classes.values()),
            methods=list(methods.values()),
            fields=list(fields.values()),
            edges=edges,
        )

        logger.info(
            EVENT_SCAN_TRANSLATOR_COMPLETED,
            packages=len(result.packages),
            classes=len(result.classes),
            methods=len(result.methods),
            fields=len(result.fields),
            edges=len(result.edges),
        )
        return result
