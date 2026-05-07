"""Unit tests for scanner/trivial_detector.py.

Table-driven with ~50 shape-specific cases (5 positive + 5 negative per shape)
plus guard and edge-case tests.

Shapes tested:
  a  Empty body
  b  Single-statement field accessor (getter and setter)
  c  Single-statement delegate (forwards args unchanged)
  d  Single-statement return-of-constant
  e  Trivial constructor (field assignments + optional super)

Edge cases (per tasks.md obligations):
  • Getter-shaped method whose source returns a *different* field name → non-trivial.
  • Single-line return that calls a method → non-trivial (shape c excluded for 0 params;
    shape d excluded because it is not a literal).

Contract obligations (contracts/scanner.md test obligations):
  ~50 examples: 5 positive + 5 negative per shape, plus guards and edge cases.
"""

from __future__ import annotations

import hashlib
from typing import Any
from unittest.mock import MagicMock

from code_analyzer.graph.models import (
    Annotation,
    ClassNode,
    MethodNode,
    Parameter,
)
from code_analyzer.scanner.trivial_detector import classify_method

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_PLACEHOLDER_HASH: str = "0" * 64
_REAL_HASH: str = hashlib.sha256(b"source-file-content").hexdigest()

# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------


def _ann(fqn: str) -> Annotation:
    return Annotation(fqn=fqn)


def _param(name: str, type_: str = "java.lang.String") -> Parameter:
    return Parameter(name=name, type=type_)


def _class(
    fqn: str = "com.example.Foo",
    source_hash: str = _REAL_HASH,
) -> ClassNode:
    simple_name = fqn.rsplit(".", 1)[-1]
    package = fqn.rsplit(".", 1)[0] if "." in fqn else "com.example"
    return ClassNode(
        id=fqn,
        fqn=fqn,
        simple_name=simple_name,
        package=package,
        artifact="com.example:app:1.0",
        source_file="src/main/java/com/example/Foo.java",
        source_hash=source_hash,
    )


def _method(
    name: str,
    params: list[Parameter] | None = None,
    return_type: str = "java.lang.String",
    start: int = 1,
    end: int = 3,
    is_generated: bool = False,
) -> MethodNode:
    param_list = params or []
    sig = f"({','.join(p.type for p in param_list)}){return_type}"
    return MethodNode(
        id=f"com.example.Foo.{name}{sig}",
        fqn=f"com.example.Foo.{name}",
        simple_name=name,
        class_fqn="com.example.Foo",
        artifact="com.example:app:1.0",
        visibility="public",
        parameters=tuple(param_list),
        return_type=return_type,
        source_start_line=start,
        source_end_line=end,
        is_generated=is_generated,
    )


def _store(source: str, source_hash: str = _REAL_HASH) -> Any:
    """Return a mock SourceStore whose get_method_source always returns *source*."""
    store = MagicMock()
    store.get_method_source.return_value = source
    return store


def _store_raise(exc: Exception) -> Any:
    """Return a mock SourceStore whose get_method_source always raises *exc*."""
    store = MagicMock()
    store.get_method_source.side_effect = exc
    return store


# ---------------------------------------------------------------------------
# Helper: run classify and return (is_trivial, reason)
# ---------------------------------------------------------------------------


def _classify(
    source: str,
    method_node: MethodNode,
    class_node: ClassNode | None = None,
) -> tuple[bool, str | None]:
    cn = class_node if class_node is not None else _class()
    store = _store(source, cn.source_hash)
    return classify_method(cn, method_node, store)


# ===========================================================================
# SHAPE A — EMPTY BODY
# ===========================================================================


class TestShapeA:
    """Five positive + five negative cases for the empty-body shape."""

    # --- Positive (trivial) -------------------------------------------------

    def test_a_pos_completely_empty(self) -> None:
        """Bare braces with no content."""
        is_trivial, reason = _classify("public void doNothing() {}", _method("doNothing"))
        assert is_trivial is True
        assert reason == "a"

    def test_a_pos_whitespace_only(self) -> None:
        """Body contains only spaces."""
        is_trivial, reason = _classify("public void doNothing() {   }", _method("doNothing"))
        assert is_trivial is True
        assert reason == "a"

    def test_a_pos_newlines_only(self) -> None:
        """Body contains only newlines."""
        is_trivial, reason = _classify("public void doNothing() {\n\n}", _method("doNothing"))
        assert is_trivial is True
        assert reason == "a"

    def test_a_pos_comment_only(self) -> None:
        """Body contains only a line comment — comments are stripped, so body is empty."""
        is_trivial, reason = _classify(
            "public void doNothing() { // no-op\n}", _method("doNothing")
        )
        assert is_trivial is True
        assert reason == "a"

    def test_a_pos_block_comment_only(self) -> None:
        """Body contains only a block comment."""
        is_trivial, reason = _classify(
            "public void doNothing() { /* intentionally empty */ }", _method("doNothing")
        )
        assert is_trivial is True
        assert reason == "a"

    # --- Negative (non-trivial) ---------------------------------------------

    def test_a_neg_throw_statement(self) -> None:
        """Throw statement is not an empty body."""
        is_trivial, _ = _classify(
            "public void doNothing() { throw new UnsupportedOperationException(); }",
            _method("doNothing"),
        )
        assert is_trivial is False

    def test_a_neg_method_call(self) -> None:
        """A single method call is not an empty body."""
        is_trivial, _ = _classify(
            "public void log() { logger.info(\"called\"); }",
            _method("log"),
        )
        assert is_trivial is False

    def test_a_neg_field_increment(self) -> None:
        """Post-increment is not an empty body."""
        is_trivial, _ = _classify(
            "public void bump() { counter++; }",
            _method("bump"),
        )
        assert is_trivial is False

    def test_a_neg_conditional(self) -> None:
        """An if-statement is not an empty body."""
        is_trivial, _ = _classify(
            "public void maybeRun() { if (flag) { doWork(); } }",
            _method("maybeRun"),
        )
        assert is_trivial is False

    def test_a_neg_return_void(self) -> None:
        """A bare 'return;' is a statement, not an empty body."""
        is_trivial, _ = _classify(
            "public void earlyReturn() { return; }",
            _method("earlyReturn"),
        )
        assert is_trivial is False


# ===========================================================================
# SHAPE B — SINGLE-STATEMENT FIELD ACCESSOR
# ===========================================================================


class TestShapeB:
    """Five positive + five negative cases for the field-accessor shape."""

    # --- Positive (trivial) -------------------------------------------------

    def test_b_pos_getter_without_this(self) -> None:
        """Getter returning a bare field identifier."""
        is_trivial, reason = _classify(
            "public String getName() { return name; }",
            _method("getName", return_type="java.lang.String"),
        )
        assert is_trivial is True
        assert reason == "b"

    def test_b_pos_getter_with_this(self) -> None:
        """Getter returning this.field."""
        is_trivial, reason = _classify(
            "public String getName() { return this.name; }",
            _method("getName", return_type="java.lang.String"),
        )
        assert is_trivial is True
        assert reason == "b"

    def test_b_pos_boolean_getter(self) -> None:
        """Boolean is-prefixed getter."""
        is_trivial, reason = _classify(
            "public boolean isActive() { return active; }",
            _method("isActive", return_type="boolean"),
        )
        assert is_trivial is True
        assert reason == "b"

    def test_b_pos_setter_with_this(self) -> None:
        """Setter assigning this.field = param."""
        is_trivial, reason = _classify(
            "public void setName(String name) { this.name = name; }",
            _method("setName", params=[_param("name")], return_type="void"),
        )
        assert is_trivial is True
        assert reason == "b"

    def test_b_pos_setter_without_this(self) -> None:
        """Setter assigning field = param (no this prefix)."""
        is_trivial, reason = _classify(
            "public void setCount(int count) { count = count; }",
            _method("setCount", params=[_param("count", "int")], return_type="void"),
        )
        assert is_trivial is True
        assert reason == "b"

    # --- Negative (non-trivial) ---------------------------------------------

    def test_b_neg_getter_returns_different_field(self) -> None:
        """getName() returning 'label' — derived field 'name' does not match 'label'.

        This is the canonical 'getter-shaped method on a class without the named
        field' edge case from tasks.md.
        """
        is_trivial, _ = _classify(
            "public String getName() { return label; }",
            _method("getName", return_type="java.lang.String"),
        )
        assert is_trivial is False

    def test_b_neg_getter_with_different_this_field(self) -> None:
        """getName() returning this.label — not the derived field 'name'."""
        is_trivial, _ = _classify(
            "public String getName() { return this.label; }",
            _method("getName", return_type="java.lang.String"),
        )
        assert is_trivial is False

    def test_b_neg_getter_returns_method_call(self) -> None:
        """getName() computing a value via a method call — not a direct field read."""
        is_trivial, _ = _classify(
            "public String getName() { return computeName(); }",
            _method("getName", return_type="java.lang.String"),
        )
        assert is_trivial is False

    def test_b_neg_getter_arithmetic(self) -> None:
        """getCount() returning count + 1 — arithmetic, not a bare field."""
        is_trivial, _ = _classify(
            "public int getCount() { return count + 1; }",
            _method("getCount", return_type="int"),
        )
        assert is_trivial is False

    def test_b_neg_setter_assigns_expression(self) -> None:
        """setCount assigning a non-identifier RHS — arithmetic expression."""
        is_trivial, _ = _classify(
            "public void setCount(int x) { this.count = x * 2; }",
            _method("setCount", params=[_param("x", "int")], return_type="void"),
        )
        assert is_trivial is False


# ===========================================================================
# SHAPE C — SINGLE-STATEMENT DELEGATE
# ===========================================================================


class TestShapeC:
    """Five positive + five negative cases for the delegate shape."""

    # --- Positive (trivial) -------------------------------------------------

    def test_c_pos_single_param(self) -> None:
        """Single-parameter forwarding to an injected delegate."""
        is_trivial, reason = _classify(
            "public String process(String s) { return impl.process(s); }",
            _method("process", params=[_param("s")], return_type="java.lang.String"),
        )
        assert is_trivial is True
        assert reason == "c"

    def test_c_pos_two_params(self) -> None:
        """Two-parameter forwarding with 'return'."""
        is_trivial, reason = _classify(
            "public int compute(int a, int b) { return helper.compute(a, b); }",
            _method("compute", params=[_param("a", "int"), _param("b", "int")], return_type="int"),
        )
        assert is_trivial is True
        assert reason == "c"

    def test_c_pos_void_no_return(self) -> None:
        """Void delegate without 'return'."""
        is_trivial, reason = _classify(
            "public void execute(Command cmd) { delegate.execute(cmd); }",
            _method("execute", params=[_param("cmd", "Command")], return_type="void"),
        )
        assert is_trivial is True
        assert reason == "c"

    def test_c_pos_dotted_chain(self) -> None:
        """Forwarding via a dotted accessor chain."""
        is_trivial, reason = _classify(
            "public boolean validate(Object obj) { return this.validator.validate(obj); }",
            _method("validate", params=[_param("obj", "java.lang.Object")], return_type="boolean"),
        )
        assert is_trivial is True
        assert reason == "c"

    def test_c_pos_three_params(self) -> None:
        """Three-parameter forwarding."""
        is_trivial, reason = _classify(
            "public void format(String t, List a, int n) { formatter.format(t, a, n); }",
            _method(
                "format",
                params=[
                    _param("t", "java.lang.String"),
                    _param("a", "java.util.List"),
                    _param("n", "int"),
                ],
                return_type="void",
            ),
        )
        assert is_trivial is True
        assert reason == "c"

    # --- Negative (non-trivial) ---------------------------------------------

    def test_c_neg_zero_params_excluded(self) -> None:
        """Zero-parameter methods are excluded to prevent false positives.

        This is the 'single-line return that calls a method with side effects'
        edge case from tasks.md: repository.findAll() should not be trivial.
        """
        is_trivial, _ = _classify(
            "public List<String> getItems() { return repository.findAll(); }",
            _method("getItems", return_type="java.util.List"),
        )
        assert is_trivial is False

    def test_c_neg_args_reordered(self) -> None:
        """Args in a different order — not a verbatim forward."""
        is_trivial, _ = _classify(
            "public int compute(int a, int b) { return helper.compute(b, a); }",
            _method("compute", params=[_param("a", "int"), _param("b", "int")], return_type="int"),
        )
        assert is_trivial is False

    def test_c_neg_args_modified(self) -> None:
        """Arg is transformed before forwarding — not verbatim."""
        is_trivial, _ = _classify(
            "public String process(String s) { return impl.process(s.trim()); }",
            _method("process", params=[_param("s")], return_type="java.lang.String"),
        )
        assert is_trivial is False

    def test_c_neg_only_some_args_forwarded(self) -> None:
        """Only one of two params forwarded — not all args."""
        is_trivial, _ = _classify(
            "public void execute(Command cmd, Context ctx) { delegate.execute(cmd); }",
            _method(
                "execute",
                params=[_param("cmd", "Command"), _param("ctx", "Context")],
                return_type="void",
            ),
        )
        assert is_trivial is False

    def test_c_neg_not_a_call(self) -> None:
        """Body is arithmetic, not a method call."""
        is_trivial, _ = _classify(
            "public int compute(int a, int b) { return a + b; }",
            _method("compute", params=[_param("a", "int"), _param("b", "int")], return_type="int"),
        )
        assert is_trivial is False


# ===========================================================================
# SHAPE D — SINGLE-STATEMENT RETURN-OF-CONSTANT
# ===========================================================================


class TestShapeD:
    """Five positive + five negative cases for the return-of-constant shape."""

    # --- Positive (trivial) -------------------------------------------------

    def test_d_pos_string_literal(self) -> None:
        """Return a hard-coded string."""
        is_trivial, reason = _classify(
            "public String getType() { return \"GREETING\"; }",
            _method("getType", return_type="java.lang.String"),
        )
        assert is_trivial is True
        assert reason == "d"

    def test_d_pos_integer_literal(self) -> None:
        """Return an integer literal."""
        is_trivial, reason = _classify(
            "public int getStatus() { return 200; }",
            _method("getStatus", return_type="int"),
        )
        assert is_trivial is True
        assert reason == "d"

    def test_d_pos_boolean_true(self) -> None:
        """Return boolean true."""
        is_trivial, reason = _classify(
            "public boolean isAlwaysTrue() { return true; }",
            _method("isAlwaysTrue", return_type="boolean"),
        )
        assert is_trivial is True
        assert reason == "d"

    def test_d_pos_null_literal(self) -> None:
        """Return null."""
        is_trivial, reason = _classify(
            "public Object getNone() { return null; }",
            _method("getNone", return_type="java.lang.Object"),
        )
        assert is_trivial is True
        assert reason == "d"

    def test_d_pos_negative_number(self) -> None:
        """Return a negative numeric literal."""
        is_trivial, reason = _classify(
            "public int getMinusOne() { return -1; }",
            _method("getMinusOne", return_type="int"),
        )
        assert is_trivial is True
        assert reason == "d"

    # --- Negative (non-trivial) ---------------------------------------------

    def test_d_neg_method_call(self) -> None:
        """Returning a method call result is not a constant."""
        is_trivial, _ = _classify(
            "public int getSize() { return items.size(); }",
            _method("getSize", return_type="int"),
        )
        assert is_trivial is False

    def test_d_neg_string_concatenation(self) -> None:
        """String concatenation is not a literal."""
        is_trivial, _ = _classify(
            "public String getMessage() { return prefix + \" world\"; }",
            _method("getMessage", return_type="java.lang.String"),
        )
        assert is_trivial is False

    def test_d_neg_field_reference(self) -> None:
        """Field reference is not a compile-time literal."""
        is_trivial, _ = _classify(
            "public int getCount() { return count; }",
            _method("getCount", return_type="int"),
        )
        # Might match shape b if count == field from getCount → "count"
        # but regardless, it must NOT match shape d.
        # (it actually matches shape b: getCount → field "count")
        # We verify the body is classified as non-d by checking reason:
        _, reason = _classify(
            "public int getCount() { return count; }",
            _method("getCount", return_type="int"),
        )
        assert reason != "d"

    def test_d_neg_named_constant_field(self) -> None:
        """Returning a named constant (final static field) is not a literal."""
        is_trivial, _ = _classify(
            "public String getDefault() { return DEFAULT_VALUE; }",
            _method("getDefault", return_type="java.lang.String"),
        )
        assert is_trivial is False

    def test_d_neg_ternary_expression(self) -> None:
        """A ternary is not a literal."""
        is_trivial, _ = _classify(
            "public String getLabel() { return flag ? \"yes\" : \"no\"; }",
            _method("getLabel", return_type="java.lang.String"),
        )
        assert is_trivial is False


# ===========================================================================
# SHAPE E — TRIVIAL CONSTRUCTOR
# ===========================================================================


class TestShapeE:
    """Five positive + five negative cases for the trivial-constructor shape."""

    # --- Positive (trivial) -------------------------------------------------

    def test_e_pos_single_field_assignment(self) -> None:
        """Constructor assigns one field."""
        is_trivial, reason = _classify(
            "public Foo(String name) { this.name = name; }",
            _method("<init>", params=[_param("name")], return_type="void"),
        )
        assert is_trivial is True
        assert reason == "e"

    def test_e_pos_two_field_assignments(self) -> None:
        """Constructor assigns two fields."""
        is_trivial, reason = _classify(
            "public Foo(String name, int count) { this.name = name; this.count = count; }",
            _method(
                "<init>",
                params=[_param("name"), _param("count", "int")],
                return_type="void",
            ),
        )
        assert is_trivial is True
        assert reason == "e"

    def test_e_pos_super_and_field(self) -> None:
        """Constructor calls super then assigns a field."""
        is_trivial, reason = _classify(
            "public Bar(String name) { super(name); this.value = name; }",
            _method("<init>", params=[_param("name")], return_type="void"),
        )
        assert is_trivial is True
        assert reason == "e"

    def test_e_pos_super_only(self) -> None:
        """Constructor delegates entirely to super."""
        is_trivial, reason = _classify(
            "public Bar(Parent parent, String id) { super(parent); this.id = id; }",
            _method(
                "<init>",
                params=[_param("parent", "Parent"), _param("id")],
                return_type="void",
            ),
        )
        assert is_trivial is True
        assert reason == "e"

    def test_e_pos_no_this_prefix(self) -> None:
        """Constructor assigns without this. prefix."""
        is_trivial, reason = _classify(
            "public Foo(String id) { id = id; }",
            _method("<init>", params=[_param("id")], return_type="void"),
        )
        assert is_trivial is True
        assert reason == "e"

    # --- Negative (non-trivial) ---------------------------------------------

    def test_e_neg_assignment_with_method_call(self) -> None:
        """Constructor assigns a value via a method call — not a bare identifier."""
        is_trivial, _ = _classify(
            "public Foo(String name) { this.name = name.trim(); }",
            _method("<init>", params=[_param("name")], return_type="void"),
        )
        assert is_trivial is False

    def test_e_neg_extra_method_call(self) -> None:
        """Constructor calls a method after field assignments."""
        is_trivial, _ = _classify(
            "public Foo(int n) { this.count = n; validate(); }",
            _method("<init>", params=[_param("n", "int")], return_type="void"),
        )
        assert is_trivial is False

    def test_e_neg_log_call(self) -> None:
        """Constructor logs — not just field assignments."""
        is_trivial, _ = _classify(
            "public Foo(String name) { this.name = name; log.info(\"Created\"); }",
            _method("<init>", params=[_param("name")], return_type="void"),
        )
        assert is_trivial is False

    def test_e_neg_new_expression(self) -> None:
        """Constructor assigns a 'new' expression — RHS is not a bare identifier."""
        is_trivial, _ = _classify(
            "public Foo(List<String> items) { this.items = new ArrayList<>(items); }",
            _method("<init>", params=[_param("items", "java.util.List")], return_type="void"),
        )
        assert is_trivial is False

    def test_e_neg_non_constructor_name(self) -> None:
        """A regular method with the same body pattern is NOT classified as shape e.

        Only methods named '<init>' are considered.
        """
        is_trivial, _ = _classify(
            "public void setValues(String x) { this.x = x; }",
            _method("setValues", params=[_param("x")], return_type="void"),
        )
        # Could match shape b (setValues → field "values"), but NOT shape e.
        _, reason = _classify(
            "public void setValues(String x) { this.x = x; }",
            _method("setValues", params=[_param("x")], return_type="void"),
        )
        assert reason != "e"


# ===========================================================================
# GUARD TESTS — source unavailability, is_generated, bad line numbers
# ===========================================================================


class TestGuards:
    """All guard conditions must return (False, None) per bias-toward-non-trivial."""

    def test_guard_is_generated_skipped(self) -> None:
        """Methods already marked is_generated are skipped unconditionally."""
        m = _method("getName", is_generated=True)
        store = _store("public String getName() { return name; }")
        is_trivial, reason = classify_method(_class(), m, store)
        assert is_trivial is False
        assert reason is None
        store.get_method_source.assert_not_called()

    def test_guard_placeholder_hash(self) -> None:
        """Placeholder hash (source not yet loaded) → (False, None)."""
        cn = _class(source_hash=_PLACEHOLDER_HASH)
        m = _method("getName")
        store = _store("public String getName() { return name; }")
        is_trivial, reason = classify_method(cn, m, store)
        assert is_trivial is False
        assert reason is None
        store.get_method_source.assert_not_called()

    def test_guard_start_line_zero(self) -> None:
        """source_start_line = 0 → (False, None)."""
        m = _method("getName", start=0, end=3)
        store = _store("public String getName() { return name; }")
        is_trivial, reason = classify_method(_class(), m, store)
        assert is_trivial is False
        assert reason is None

    def test_guard_start_line_negative(self) -> None:
        """source_start_line = -1 → (False, None)."""
        m = _method("getName", start=-1, end=3)
        store = _store("public String getName() { return name; }")
        is_trivial, reason = classify_method(_class(), m, store)
        assert is_trivial is False
        assert reason is None

    def test_guard_end_before_start(self) -> None:
        """end < start → (False, None)."""
        m = _method("getName", start=5, end=3)
        store = _store("public String getName() { return name; }")
        is_trivial, reason = classify_method(_class(), m, store)
        assert is_trivial is False
        assert reason is None

    def test_guard_store_key_error(self) -> None:
        """KeyError from store → (False, None)."""
        m = _method("getName")
        store = _store_raise(KeyError("not found"))
        is_trivial, reason = classify_method(_class(), m, store)
        assert is_trivial is False
        assert reason is None

    def test_guard_store_value_error(self) -> None:
        """ValueError from store (invalid line range) → (False, None)."""
        m = _method("getName")
        store = _store_raise(ValueError("line out of range"))
        is_trivial, reason = classify_method(_class(), m, store)
        assert is_trivial is False
        assert reason is None

    def test_guard_no_opening_brace(self) -> None:
        """Source text with no braces → body extraction returns None → (False, None)."""
        m = _method("getName")
        store = _store("// annotation-only or abstract method signature")
        is_trivial, reason = classify_method(_class(), m, store)
        assert is_trivial is False
        assert reason is None


# ===========================================================================
# EDGE CASES (from tasks.md explicit obligations)
# ===========================================================================


class TestEdgeCases:
    """Specific edge cases called out in tasks.md."""

    def test_edge_getter_shaped_without_matching_field(self) -> None:
        """getName() returning 'label' is non-trivial.

        The derived field name from 'getName' is 'name'.  Since the source says
        'return label;' (a different identifier), shape b must not fire.
        This tests the 'getter-shaped method on a class without the named field'
        obligation in tasks.md.
        """
        is_trivial, reason = _classify(
            "public String getName() { return label; }",
            _method("getName", return_type="java.lang.String"),
        )
        assert is_trivial is False
        assert reason is None

    def test_edge_single_line_return_with_side_effects(self) -> None:
        """getItems() returning repository.findAll() must be non-trivial.

        The method has zero parameters, so shape c (delegate) is excluded by
        design.  The expression 'repository.findAll()' is not a literal, so
        shape d does not fire either.  The result must be (False, None).
        This tests the 'single-line return that calls a method with side effects'
        obligation in tasks.md.
        """
        is_trivial, reason = _classify(
            "public List<Item> getItems() { return repository.findAll(); }",
            _method("getItems", return_type="java.util.List"),
        )
        assert is_trivial is False
        assert reason is None

    def test_edge_multiline_trivial_getter(self) -> None:
        """Shape b also fires for multi-line method source."""
        source = (
            "    public String getName() {\n"
            "        return this.name;\n"
            "    }"
        )
        is_trivial, reason = _classify(
            source, _method("getName", return_type="java.lang.String")
        )
        assert is_trivial is True
        assert reason == "b"

    def test_edge_multiline_trivial_constructor(self) -> None:
        """Shape e also fires for multi-line constructor source."""
        source = (
            "    public Foo(String name, int count) {\n"
            "        this.name = name;\n"
            "        this.count = count;\n"
            "    }"
        )
        is_trivial, reason = _classify(
            source,
            _method("<init>", params=[_param("name"), _param("count", "int")], return_type="void"),
        )
        assert is_trivial is True
        assert reason == "e"

    def test_edge_shape_a_has_priority_over_e(self) -> None:
        """An empty constructor body is shape a (checked first), not shape e."""
        is_trivial, reason = _classify(
            "public Foo() {}",
            _method("<init>", return_type="void"),
        )
        assert is_trivial is True
        assert reason == "a"

    def test_edge_float_literal(self) -> None:
        """A float literal qualifies as shape d."""
        is_trivial, reason = _classify(
            "public float getRate() { return 0.5f; }",
            _method("getRate", return_type="float"),
        )
        assert is_trivial is True
        assert reason == "d"

    def test_edge_char_literal(self) -> None:
        """A char literal qualifies as shape d."""
        is_trivial, reason = _classify(
            "public char getSeparator() { return ','; }",
            _method("getSeparator", return_type="char"),
        )
        assert is_trivial is True
        assert reason == "d"
