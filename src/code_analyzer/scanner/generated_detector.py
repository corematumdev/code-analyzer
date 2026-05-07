"""Generated-method detection — four-signal cascade.

Exposes a single public function :func:`classify_method` that returns
``(is_generated, generated_by)`` for any ``(ClassNode, MethodNode)`` pair.

Cascade priority (highest → lowest):

1. ``@Generated`` annotation — strongest signal.  One of three FQN variants
   on the *method* itself.
2. Lombok signal — class carries a Lombok annotation AND the method name +
   parameter arity matches a known Lombok-generated pattern.
3. JPA static metamodel — class name ends with ``'_'`` AND the class carries
   ``@StaticMetamodel``.
4. Synthetic flag fallback — ``method_node.is_synthetic=True`` and none of
   the above fired.
5. No match — ``(False, None)``.

Bias
----
The detector errs toward **"user-written when uncertain"** (build prompt
appendix).  Misclassifying a generated method as user-written is a small
annoyance (the enricher produces a useless getter spec); misclassifying a
user-written method as generated is a real bug (business logic silently
skipped).  Every pattern check therefore requires an affirmative positive
signal; ambiguous cases always return ``(False, None)``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from code_analyzer.graph.models import Annotation, ClassNode, MethodNode

# ---------------------------------------------------------------------------
# Annotation FQN sets
# ---------------------------------------------------------------------------

#: @Generated annotation FQNs — signal 1.
_GENERATED_FQNS: frozenset[str] = frozenset(
    {
        "javax.annotation.processing.Generated",
        "javax.annotation.Generated",
        "jakarta.annotation.Generated",
    }
)

#: Lombok class-level annotation FQNs — a prerequisite for signal 2.
_LOMBOK_CLASS_FQNS: frozenset[str] = frozenset(
    {
        "lombok.Data",
        "lombok.Value",
        "lombok.Getter",
        "lombok.Setter",
        "lombok.AllArgsConstructor",
        "lombok.NoArgsConstructor",
        "lombok.RequiredArgsConstructor",
        "lombok.Builder",
        "lombok.experimental.SuperBuilder",
    }
)

#: JPA static-metamodel annotation FQNs — signal 3.
_STATIC_METAMODEL_FQNS: frozenset[str] = frozenset(
    {
        "jakarta.persistence.StaticMetamodel",
        "javax.persistence.StaticMetamodel",
    }
)


# ---------------------------------------------------------------------------
# Signal 1 — @Generated annotation on the method
# ---------------------------------------------------------------------------


def _signal1_generated_annotation(
    method_annotations: list[Annotation],
) -> tuple[bool, str | None]:
    for ann in method_annotations:
        if ann.fqn in _GENERATED_FQNS:
            # Use the annotation's 'value' attribute if set, otherwise a fixed label.
            value = ann.attributes.get("value") or "annotated_generated"
            return (True, value)
    return (False, None)


# ---------------------------------------------------------------------------
# Signal 2 — Lombok
# ---------------------------------------------------------------------------


def _signal2_lombok(
    class_node: ClassNode,
    method_node: MethodNode,
) -> tuple[bool, str | None]:
    """Return (True, 'lombok') if the method is a known Lombok-generated pattern.

    Requires:
    - The class has at least one Lombok class-level annotation, OR
    - The class is a Lombok-generated Builder inner class (pattern: ``Outer$OuterBuilder``).
    - The method name + parameter count matches a recognised Lombok pattern.

    Conservative bias: only patterns that map unambiguously to a Lombok
    annotation are matched.  A getter-shaped method on a class without any
    Lombok annotation is left as user-written.
    """
    # --- Lombok Builder inner class fast-path -----------------------------------
    # @Builder generates a static ``Xxx$XxxBuilder`` inner class.  The inner
    # class itself carries no Lombok annotations, so the annotation check below
    # would miss all its methods.  Detect it by the ``$…Builder`` naming pattern;
    # every method on such a class is generated.
    if "$" in class_node.fqn and class_node.simple_name.endswith("Builder"):
        return (True, "lombok")

    class_ann_fqns: frozenset[str] = frozenset(a.fqn for a in class_node.annotations)
    active_lombok = class_ann_fqns & _LOMBOK_CLASS_FQNS
    if not active_lombok:
        return (False, None)

    name = method_node.simple_name
    n_params = len(method_node.parameters)

    has_data = "lombok.Data" in active_lombok
    has_value = "lombok.Value" in active_lombok
    has_getter = "lombok.Getter" in active_lombok
    has_setter = "lombok.Setter" in active_lombok
    has_all_args = "lombok.AllArgsConstructor" in active_lombok
    has_no_args = "lombok.NoArgsConstructor" in active_lombok
    has_req_args = "lombok.RequiredArgsConstructor" in active_lombok
    has_builder = bool(
        {"lombok.Builder", "lombok.experimental.SuperBuilder"} & active_lombok
    )

    # --- Getters: getName() / isActive() with zero parameters ---------------
    if (has_data or has_getter or has_value) and n_params == 0:
        if len(name) > 3 and name.startswith("get") and name[3].isupper():
            return (True, "lombok")
        if len(name) > 2 and name.startswith("is") and name[2].isupper():
            return (True, "lombok")

    # --- Setters: setName(X) with exactly one parameter ---------------------
    # @Value classes are immutable — no setters generated.
    if (
        (has_data or has_setter)
        and not has_value
        and n_params == 1
        and len(name) > 3
        and name.startswith("set")
        and name[3].isupper()
    ):
        return (True, "lombok")

    # --- equals / hashCode / toString / canEqual  (@Data and @Value generate them) --
    if has_data or has_value:
        if name == "toString" and n_params == 0:
            return (True, "lombok")
        if name == "hashCode" and n_params == 0:
            return (True, "lombok")
        if name == "equals" and n_params == 1:
            return (True, "lombok")
        # canEqual(Object) is generated by Lombok as part of the equals contract.
        if name == "canEqual" and n_params == 1:
            return (True, "lombok")

    # --- Constructors --------------------------------------------------------
    if name == "<init>":
        if has_no_args and n_params == 0:
            return (True, "lombok")
        if (has_all_args or has_req_args) and n_params > 0:
            return (True, "lombok")
        # @Data generates an all-args constructor when all fields are non-final;
        # accept any non-zero arity constructor under @Data.
        if has_data and n_params > 0:
            return (True, "lombok")
        # @Value generates an all-args constructor.
        if has_value and n_params > 0:
            return (True, "lombok")

    # --- Builder methods  (@Builder / @SuperBuilder) -------------------------
    if has_builder:
        # Static factory method
        if name == "builder" and n_params == 0:
            return (True, "lombok")
        # Builder terminal method
        if name == "build" and n_params == 0:
            return (True, "lombok")
        # toBuilder() for @Builder(toBuilder=true)
        if name == "toBuilder" and n_params == 0:
            return (True, "lombok")
        # Builder setter-style methods: withXxx(value)
        if len(name) > 4 and name.startswith("with") and name[4].isupper():
            return (True, "lombok")

    return (False, None)


# ---------------------------------------------------------------------------
# Signal 3 — JPA static metamodel
# ---------------------------------------------------------------------------


def _signal3_jpa_metamodel(
    class_node: ClassNode,
) -> tuple[bool, str | None]:
    """Return (True, 'jpa_metamodel') for all methods on a JPA static metamodel class.

    Conditions (both must hold):
    - Class simple name ends with ``'_'`` (JPA metamodel naming convention).
    - Class carries ``@StaticMetamodel`` or ``@javax.persistence.StaticMetamodel``.
    """
    if not class_node.simple_name.endswith("_"):
        return (False, None)
    class_ann_fqns = frozenset(a.fqn for a in class_node.annotations)
    if class_ann_fqns & _STATIC_METAMODEL_FQNS:
        return (True, "jpa_metamodel")
    return (False, None)


# ---------------------------------------------------------------------------
# Signal 4 — Synthetic flag fallback
# ---------------------------------------------------------------------------


def _signal4_synthetic(
    method_node: MethodNode,
) -> tuple[bool, str | None]:
    """Return (True, 'unknown_synthetic') when jQAssistant marks the method synthetic."""
    if method_node.is_synthetic:
        return (True, "unknown_synthetic")
    return (False, None)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def classify_method(
    class_node: ClassNode,
    method_node: MethodNode,
    method_annotations: list[Annotation],
) -> tuple[bool, str | None]:
    """Classify a method as generated or user-written.

    Applies the four-signal cascade in priority order.  Returns
    ``(True, generated_by)`` on the first fired signal, or ``(False, None)``
    when no signal matches.

    Parameters
    ----------
    class_node:
        The class that declares the method.  Its ``annotations`` are used
        for Lombok and JPA metamodel detection.
    method_node:
        The method to classify.  Its ``simple_name``, ``parameters``, and
        ``is_synthetic`` fields are used for pattern matching.
    method_annotations:
        The method-level annotations (may differ from ``method_node.annotations``
        if the caller assembled them separately).  Used for ``@Generated``
        detection.

    Returns
    -------
    tuple[bool, str | None]
        ``(is_generated, generated_by)`` where ``generated_by`` is one of:
        a tool name from the annotation ``value`` attribute,
        ``'annotated_generated'``, ``'lombok'``, ``'jpa_metamodel'``, or
        ``'unknown_synthetic'`` — or ``None`` when not generated.
    """
    # --- Signal 0: Compiler-synthesized default constructor ---
    # A no-arg <init> with no source lines is a Java compiler-generated
    # default constructor.  There is no user code to document; treating it as
    # generated prevents the enricher from spending a LLM call on it and stops
    # the audit from seeing a spec that references class-level context the
    # source snippet cannot confirm.
    if (
        method_node.simple_name == "<init>"
        and len(method_node.parameters) == 0
        and method_node.source_start_line < 1
    ):
        return (True, "compiler_default")

    # --- Signal 1: @Generated annotation ---
    result = _signal1_generated_annotation(method_annotations)
    if result[0]:
        return result

    # --- Signal 2: Lombok ---
    result = _signal2_lombok(class_node, method_node)
    if result[0]:
        return result

    # --- Signal 3: JPA static metamodel ---
    result = _signal3_jpa_metamodel(class_node)
    if result[0]:
        return result

    # --- Signal 4: Synthetic flag ---
    result = _signal4_synthetic(method_node)
    if result[0]:
        return result

    # --- No match: user-written ---
    return (False, None)
