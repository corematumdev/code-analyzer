"""Trivial-method detection — five structural shapes.

Exposes a single public function :func:`classify_method` that returns
``(is_trivial, trivial_reason)`` for any ``(ClassNode, MethodNode, SourceStore)``
triple.

The five shapes (research.md §6 / contracts/scanner.md FR-036):

  a  Empty body — method body contains no statements.
  b  Single-statement field accessor — getter or setter that directly reads
     or writes a field derived from the method's own name convention.
  c  Single-statement delegate — method forwards all arguments unchanged to
     another callable.
  d  Single-statement return-of-constant — method returns a numeric, string,
     char, boolean, or null literal.
  e  Trivial constructor — all statements are ``this.field = param``
     assignments and/or a leading ``super(...)`` call.

Bias
----
The detector errs toward **"non-trivial when uncertain"** (research.md §6,
mirrors the generated-detector's discipline).  Any source-fetch failure,
unknown line numbers, or unparseable body returns ``(False, None)`` without
further classification.  Falsely calling a trivial method non-trivial produces
a mildly wasteful spec; falsely calling a non-trivial method trivial silently
drops business logic.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from code_analyzer.graph.models import ClassNode, MethodNode
    from code_analyzer.graph.source_store import SourceStore

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Placeholder written by the translator when source files are not yet loaded.
_PLACEHOLDER_HASH: str = "0" * 64

#: Regex fragment that matches any Java identifier (including $).
_IDENT: str = r"[a-zA-Z_$][a-zA-Z0-9_$]*"

# ---------------------------------------------------------------------------
# Source extraction helpers
# ---------------------------------------------------------------------------


def _extract_body(source: str) -> str | None:
    """Return the text between the outermost ``{`` and ``}``, tracking depth.

    Returns ``None`` when no matching brace pair is found.
    """
    open_idx = source.find("{")
    if open_idx == -1:
        return None
    depth = 0
    for i, ch in enumerate(source[open_idx:], start=open_idx):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[open_idx + 1 : i]
    return None


def _normalize_body(body: str) -> str:
    """Strip ``//`` and ``/* */`` comments then collapse all whitespace."""
    # Remove block comments first (may contain //).
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.DOTALL)
    # Remove line comments.
    body = re.sub(r"//[^\n]*", "", body)
    return " ".join(body.split())


# ---------------------------------------------------------------------------
# Shape a — empty body
# ---------------------------------------------------------------------------


def _is_empty_body(body_norm: str) -> bool:
    """True when the method body contains no statements after normalization."""
    return body_norm == ""


# ---------------------------------------------------------------------------
# Shape b — single-statement field accessor (getter or setter)
# ---------------------------------------------------------------------------

# Getter: return (this.)?<field>;
_GETTER_BODY_RE: re.Pattern[str] = re.compile(
    r"^return\s+(?:this\.)?" r"(?P<field>" + _IDENT + r")\s*;$"
)

# Setter: (this.)?<field> = <value>;  where value is a single identifier.
_SETTER_BODY_RE: re.Pattern[str] = re.compile(
    r"^(?:this\.)?"
    r"(?P<field>" + _IDENT + r")"
    r"\s*=\s*"
    r"(?:" + _IDENT + r")\s*;$"
)


def _field_from_getter_name(method_name: str) -> str | None:
    """Return the expected field name for a conventional Java getter/is-prefixed method."""
    if len(method_name) > 3 and method_name.startswith("get") and method_name[3].isupper():
        return method_name[3].lower() + method_name[4:]
    if len(method_name) > 2 and method_name.startswith("is") and method_name[2].isupper():
        return method_name[2].lower() + method_name[3:]
    return None


def _is_field_accessor(body_norm: str, method_node: MethodNode) -> bool:
    """True when the body is a direct getter or setter for the field implied by the name.

    The field name is *derived* from the method name (``getName`` → ``name``).
    The actual identifier in the source body must equal the derived name — this
    guards against methods that look like getters but return a different field or
    an expression, which must be treated as non-trivial.
    """
    name = method_node.simple_name
    n_params = len(method_node.parameters)

    if n_params == 0:
        expected = _field_from_getter_name(name)
        if expected:
            m = _GETTER_BODY_RE.match(body_norm)
            if m and m.group("field") == expected:
                return True

    elif n_params == 1:
        # Setter: setName → expected field "name"
        if len(name) > 3 and name.startswith("set") and name[3].isupper():
            expected = name[3].lower() + name[4:]
            m = _SETTER_BODY_RE.match(body_norm)
            if m and m.group("field") == expected:
                return True

    return False


# ---------------------------------------------------------------------------
# Shape c — single-statement delegate
# ---------------------------------------------------------------------------

# Optional "return "; then a dotted path, open paren, args, close paren, semicolon.
_DELEGATE_RE: re.Pattern[str] = re.compile(
    r"^(?:return\s+)?"
    r"[a-zA-Z_$][a-zA-Z0-9_$.]*\s*"
    r"\(\s*(?P<args>[^)]*)\s*\)\s*;$"
)


def _is_delegate(body_norm: str, method_node: MethodNode) -> bool:
    """True when the body forwards *all* parameters unchanged to another callable.

    Zero-parameter methods are excluded: a body of ``{ return super.x(); }``
    on a zero-param method is too ambiguous (could be a non-trivial service call).
    """
    if len(method_node.parameters) == 0:
        return False

    m = _DELEGATE_RE.match(body_norm)
    if not m:
        return False

    args_raw = m.group("args").strip()
    if not args_raw:
        return False

    args = [a.strip() for a in args_raw.split(",")]
    param_names = [p.name for p in method_node.parameters]
    return args == param_names


# ---------------------------------------------------------------------------
# Shape d — single-statement return-of-constant
# ---------------------------------------------------------------------------

_CONSTANT_RE: re.Pattern[str] = re.compile(
    r"^return\s+"
    r"(?:"
    r'"(?:[^"\\]|\\.)*"'               # String literal "..."
    r"|'(?:[^'\\]|\\.)*'"              # Char literal  '.'
    r"|true|false"                     # Boolean literals
    r"|null"                           # null
    r"|-?[0-9]+(?:\.[0-9]+)?[fFdDlL]?"  # Numeric (int / long / float / double)
    r")"
    r"\s*;$"
)


def _is_return_constant(body_norm: str) -> bool:
    """True when the body returns a single compile-time literal."""
    return bool(_CONSTANT_RE.match(body_norm))


# ---------------------------------------------------------------------------
# Shape e — trivial constructor (field assignments + optional super call)
# ---------------------------------------------------------------------------

# this.field = identifier;  or  field = identifier;  (RHS must be a bare identifier)
_FIELD_ASSIGN_RE: re.Pattern[str] = re.compile(
    r"^(?:this\.)?" + _IDENT + r"\s*=\s*" + _IDENT + r"\s*$"
)

# super(anything);
_SUPER_CALL_RE: re.Pattern[str] = re.compile(r"^super\s*\(.*\)\s*$")


def _is_trivial_constructor(body_norm: str, method_node: MethodNode) -> bool:
    """True when every statement in the constructor body is a field assignment or super()."""
    if method_node.simple_name != "<init>":
        return False

    # Empty body is handled as shape a; accept here too for constructor-specific callers.
    if not body_norm:
        return True

    statements = [s.strip() for s in body_norm.split(";") if s.strip()]
    if not statements:
        return True

    for stmt in statements:
        if _FIELD_ASSIGN_RE.match(stmt) or _SUPER_CALL_RE.match(stmt):
            continue
        return False  # Non-trivial statement found.

    return True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def classify_method(
    class_node: ClassNode,
    method_node: MethodNode,
    source_store: SourceStore,
) -> tuple[bool, str | None]:
    """Classify a method as trivial or non-trivial using five structural shapes.

    Returns ``(True, shape_letter)`` on the first matching shape, or
    ``(False, None)`` when no shape matches or the source cannot be retrieved.

    Shape letters: ``"a"`` (empty body), ``"b"`` (field accessor),
    ``"c"`` (delegate), ``"d"`` (return constant), ``"e"`` (trivial
    constructor).

    Parameters
    ----------
    class_node:
        Provides ``source_hash`` to locate the source file in the store.
    method_node:
        The method to classify.  If ``is_generated`` is already True the
        method is skipped — the generated cascade takes priority per
        contracts/scanner.md.
    source_store:
        Content-addressed store supplying raw Java source text.

    Returns
    -------
    tuple[bool, str | None]
        ``(is_trivial, trivial_reason)`` — ``trivial_reason`` is ``None``
        when ``is_trivial`` is ``False``.
    """
    # --- Skip already-generated methods (generated cascade has priority) ---
    if method_node.is_generated:
        return (False, None)

    # --- Guard: source must be available and line numbers must be valid ---
    if class_node.source_hash == _PLACEHOLDER_HASH:
        return (False, None)
    if (
        method_node.source_start_line < 1
        or method_node.source_end_line < method_node.source_start_line
    ):
        return (False, None)

    # --- Fetch source text; any store error is bias-toward-non-trivial ---
    try:
        raw_source = source_store.get_method_source(
            class_node.source_hash,
            method_node.source_start_line,
            method_node.source_end_line,
        )
    except (KeyError, ValueError):
        return (False, None)

    # --- Extract and normalise the method body (text between outer braces) ---
    body = _extract_body(raw_source)
    if body is None:
        return (False, None)
    body_norm = _normalize_body(body)

    # --- Shape a: empty body ---
    if _is_empty_body(body_norm):
        return (True, "a")

    # --- Shape b: single-statement field accessor ---
    if _is_field_accessor(body_norm, method_node):
        return (True, "b")

    # --- Shape c: single-statement delegate ---
    if _is_delegate(body_norm, method_node):
        return (True, "c")

    # --- Shape d: single-statement return-of-constant ---
    if _is_return_constant(body_norm):
        return (True, "d")

    # --- Shape e: trivial constructor ---
    if _is_trivial_constructor(body_norm, method_node):
        return (True, "e")

    return (False, None)
