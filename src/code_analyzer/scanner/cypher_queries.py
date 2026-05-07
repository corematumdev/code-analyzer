"""Cypher query constants for jQAssistant-to-analyzer data extraction.

Six queries are dispatched once against the accumulated jQAssistant embedded
Neo4j store after all Maven modules have been scanned with
:class:`~code_analyzer.scanner.jqassistant.JqassistantSession`.  Their
results are consumed by ``scanner/translator.py`` to produce the typed
Pydantic node and edge objects that populate the ``GraphStore``.

Query numbering follows build prompt §8.4 and ``contracts/jqassistant.md``
§Cypher query dispatch.

Column-name conventions
-----------------------
Every ``RETURN`` clause uses explicit aliases with underscore-separated names
so the translator can reference columns by string key without guessing the
jQAssistant default property name.  ``collect(...)`` columns always use the
plural form (``annotations``, ``parameters``).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Q1 — Classes with annotations
#
# Returns one row per (Type, Annotation-type) pair so the translator can
# build the per-class annotation list.  Annotations are collected per type
# to avoid a cross-product explosion with the other OPTIONAL MATCHes.
# ---------------------------------------------------------------------------

QUERY_CLASSES_WITH_ANNOTATIONS: str = """\
MATCH (t:Type)
OPTIONAL MATCH (t)-[:ANNOTATED_BY]->(a:Annotation)-[:OF_TYPE]->(at:Type)
RETURN
    t.fqn                           AS fqn,
    t.name                          AS name,
    t.abstract                      AS abstract,
    t.visibility                    AS visibility,
    t.sourceFileName                AS source_file_name,
    collect({
        annotation_fqn : at.fqn,
        annotation_name: at.name
    })                              AS annotations
ORDER BY t.fqn
"""

# ---------------------------------------------------------------------------
# Q2 — Methods with line ranges, annotations, parameters
#
# Returns one row per method.  The (:Type)-[:DECLARES]->(:Method) pattern
# anchors the declaring class; both annotation and parameter sets are
# collected to avoid multiplying rows.
# ---------------------------------------------------------------------------

QUERY_METHODS_WITH_DETAILS: str = """\
MATCH (t:Type)-[:DECLARES]->(m:Method)
OPTIONAL MATCH (m)-[:ANNOTATED_BY]->(a:Annotation)-[:OF_TYPE]->(at:Type)
OPTIONAL MATCH (m)-[:HAS_PARAMETER]->(p:Parameter)
RETURN
    t.fqn                           AS declaring_type_fqn,
    m.name                          AS name,
    m.signature                     AS signature,
    m.visibility                    AS visibility,
    m.static                        AS is_static,
    m.abstract                      AS is_abstract,
    m.synthetic                     AS is_synthetic,
    m.firstLineNumber               AS first_line,
    m.lastLineNumber                AS last_line,
    collect(DISTINCT {
        annotation_fqn : at.fqn,
        annotation_name: at.name
    })                              AS annotations,
    collect(DISTINCT {
        index: p.index,
        name : p.name,
        type : p.type
    })                              AS parameters
ORDER BY t.fqn, m.name, m.signature
"""

# ---------------------------------------------------------------------------
# Q3 — Method invocations (INVOKES edges)
#
# Returns one row per invocation edge.  Both caller and callee are qualified
# with their declaring type so the translator can form full FQNs.
# ---------------------------------------------------------------------------

QUERY_METHOD_INVOCATIONS: str = """\
MATCH (callerType:Type)-[:DECLARES]->(caller:Method)
      -[:INVOKES]->
      (callee:Method)<-[:DECLARES]-(calleeType:Type)
RETURN
    callerType.fqn                  AS caller_type_fqn,
    caller.name                     AS caller_name,
    caller.signature                AS caller_signature,
    calleeType.fqn                  AS callee_type_fqn,
    callee.name                     AS callee_name,
    callee.signature                AS callee_signature
"""

# ---------------------------------------------------------------------------
# Q4 — Field accesses (READS / WRITES edges)
#
# Returns one row per access.  ``type(r)`` produces the relationship kind
# as a string ("READS" or "WRITES").
# ---------------------------------------------------------------------------

QUERY_FIELD_ACCESSES: str = """\
MATCH (methodType:Type)-[:DECLARES]->(m:Method)
      -[r:READS|WRITES]->
      (f:Field)<-[:DECLARES]-(fieldType:Type)
RETURN
    methodType.fqn                  AS method_type_fqn,
    m.name                          AS method_name,
    m.signature                     AS method_signature,
    fieldType.fqn                   AS field_type_fqn,
    f.name                          AS field_name,
    f.type                          AS field_declared_type,
    type(r)                         AS access_kind
"""

# ---------------------------------------------------------------------------
# Q5 — Inheritance and interface implementations
#
# Single query using UNION ALL so the translator receives both EXTENDS and
# IMPLEMENTS edges in one pass.  The ``kind`` column distinguishes them.
# UNION ALL (rather than UNION) avoids the deduplication cost since each
# sub-query naturally produces disjoint rows.
# ---------------------------------------------------------------------------

QUERY_INHERITANCE_AND_INTERFACES: str = """\
MATCH (sub:Type)-[:EXTENDS]->(super:Type)
RETURN
    sub.fqn                         AS from_fqn,
    super.fqn                       AS to_fqn,
    'EXTENDS'                       AS kind
UNION ALL
MATCH (impl:Type)-[:IMPLEMENTS]->(intf:Type)
RETURN
    impl.fqn                        AS from_fqn,
    intf.fqn                        AS to_fqn,
    'IMPLEMENTS'                    AS kind
"""

# ---------------------------------------------------------------------------
# Q6 — Annotation attribute values
#
# Provides the attribute name/value pairs for annotations already discovered
# by Q1.  The translator joins this back to the annotation type FQN to
# resolve e.g. ``@RequestMapping(value="/api/users")`` → ``request_mapping``.
# ---------------------------------------------------------------------------

QUERY_ANNOTATION_ATTRIBUTE_VALUES: str = """\
MATCH (t:Type)-[:ANNOTATED_BY]->(a:Annotation)-[:OF_TYPE]->(at:Type)
OPTIONAL MATCH (a)-[:HAS_VALUE]->(v:Value)
RETURN
    t.fqn                           AS annotated_type_fqn,
    at.fqn                          AS annotation_type_fqn,
    v.name                          AS attribute_name,
    v.value                         AS attribute_value
ORDER BY t.fqn, at.fqn, v.name
"""

# ---------------------------------------------------------------------------
# Q7 — Method annotation attribute values
#
# Provides the attribute name/value pairs for annotations on methods,
# analogous to Q6 which covers class-level annotations.  The translator
# uses this to extract the URL path from @GetMapping("/path") etc.
# ---------------------------------------------------------------------------

QUERY_METHOD_ANNOTATION_ATTRIBUTES: str = """\
MATCH (t:Type)-[:DECLARES]->(m:Method)
      -[:ANNOTATED_BY]->(a:Annotation)-[:OF_TYPE]->(at:Type)
OPTIONAL MATCH (a)-[:HAS_VALUE]->(v:Value)
RETURN
    t.fqn                           AS declaring_type_fqn,
    m.name                          AS method_name,
    m.signature                     AS method_signature,
    at.fqn                          AS annotation_type_fqn,
    v.name                          AS attribute_name,
    v.value                         AS attribute_value
ORDER BY t.fqn, m.name, m.signature, at.fqn, v.name
"""

# ---------------------------------------------------------------------------
# Ordered execution sequence — all seven queries in the order they should be
# dispatched after all modules have been scanned.
# ---------------------------------------------------------------------------

ALL_QUERIES: tuple[str, ...] = (
    QUERY_CLASSES_WITH_ANNOTATIONS,
    QUERY_METHODS_WITH_DETAILS,
    QUERY_METHOD_INVOCATIONS,
    QUERY_FIELD_ACCESSES,
    QUERY_INHERITANCE_AND_INTERFACES,
    QUERY_ANNOTATION_ATTRIBUTE_VALUES,
    QUERY_METHOD_ANNOTATION_ATTRIBUTES,
)
"""All seven queries in dispatch order.  ``JqassistantSession.query()`` runs
each of these once after the full module scan is complete."""

# Human-readable names aligned to ALL_QUERIES for logging / error messages.
QUERY_NAMES: tuple[str, ...] = (
    "classes_with_annotations",
    "methods_with_details",
    "method_invocations",
    "field_accesses",
    "inheritance_and_interfaces",
    "annotation_attribute_values",
    "method_annotation_attribute_values",
)
