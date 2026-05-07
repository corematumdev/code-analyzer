"""Pure-Python structural validator for Mermaid diagram blocks.

Contract: contracts/mermaid-validator.md
FRs: FR-015 (Mermaid diagrams), SC-008 (Mermaid validity)

Validates four structural properties of LLM-generated Mermaid blocks:
    1. Diagram-type declaration on the first non-blank line.
    2. Bracket balance ({}, [], ()) outside string literals.
    3. Arrow-syntax tokens match the recognised set for the diagram type.
    4. Node identifiers contain only [A-Za-z0-9_] (no Java-FQN dots).

No Node.js subprocess is required; this is intentionally a structural
heuristic that catches the majority of LLM-generated errors without 100%
Mermaid-spec coverage (research.md §5).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class MermaidValidationResult:
    """Result of structural validation of a single Mermaid block."""

    is_valid: bool
    errors: list[str] = field(default_factory=list)
    diagram_type: str | None = None


# ---------------------------------------------------------------------------
# Constants — diagram types and arrow sets
# ---------------------------------------------------------------------------

_KNOWN_DIAGRAM_TYPES: frozenset[str] = frozenset({
    "graph",
    "flowchart",
    "classDiagram",
    "sequenceDiagram",
    "erDiagram",
    "stateDiagram",
    "stateDiagram-v2",
    "gantt",
    "pie",
    "journey",
    "gitGraph",
})

# Regex matching the start of a known diagram-type declaration.
_DIAGRAM_TYPE_RE = re.compile(
    r"^(graph|flowchart|classDiagram|sequenceDiagram|erDiagram"
    r"|stateDiagram(?:-v2)?|gantt|pie|journey|gitGraph)\b"
)

# Recognised arrow tokens per diagram category.
# Contract §Check 3 — non-exhaustive but covers 95%+ of real-world usage.
_FLOWCHART_VALID_ARROWS: frozenset[str] = frozenset({
    "-->",   # solid, open arrowhead
    "---",   # solid, no arrowhead
    "--",    # partial shaft (appears in text-label edges: A -- label --> B)
    "-.->",  # dotted, open arrowhead
    "==>",   # thick, open arrowhead
    "<-->",  # bidirectional
    "--o",   # circle arrowhead
    "--x",   # cross arrowhead
    "..>",   # thin dotted
})

_CLASS_VALID_ARROWS: frozenset[str] = frozenset({
    "<|--",  # extension / inheritance
    "<|..",  # implementation
    "*--",   # composition
    "o--",   # aggregation
    "-->",   # association
    "..>",   # dependency
    "--",    # link (solid)
    "..",    # link (dotted)
})

_SEQUENCE_VALID_ARROWS: frozenset[str] = frozenset({
    "->",    # solid, open arrowhead
    "->>",   # solid, filled arrowhead
    "-->",   # dotted, open arrowhead
    "-->>",  # dotted, filled arrowhead
    "-)",    # async solid
    "--)",   # async dotted
})

# Diagram types where [], (), {} are used for *node shapes* and bracket
# balance checking is meaningful.  Other types (erDiagram, sequenceDiagram,
# gantt, …) use these characters with different semantics and must be skipped
# to avoid false positives.
_BRACKET_CHECK_DIAGRAM_TYPES: frozenset[str] = frozenset({
    "graph",
    "flowchart",
    "classDiagram",
    "stateDiagram",
    "stateDiagram-v2",
})

# Fallback note per build prompt §11.6.
_FALLBACK_NOTE = (
    "*A diagram was attempted here but generated invalid Mermaid syntax; "
    "see logs for details.*"
)

# Regex for a ```mermaid opening fence (line-anchored, MULTILINE).
_OPEN_FENCE_RE = re.compile(r"(?m)^[ \t]*```mermaid[ \t]*$")
# Regex for a closing fence.
_CLOSE_FENCE_RE = re.compile(r"(?m)^[ \t]*```[ \t]*$")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def extract_mermaid_blocks(markdown: str) -> list[tuple[int, int, str]]:
    """Extract Mermaid code-fence blocks from Markdown text.

    Returns ``[(start_offset, end_offset, block_content)]`` for each block,
    where *start_offset* is the index of the opening `` ```mermaid `` line
    and *end_offset* is the index of the character immediately after the
    closing `` ``` `` line (exclusive).  *block_content* is the text between
    the fences, with the leading/trailing fence-delimiter newlines stripped.

    Raises:
        ValueError: An opening `` ```mermaid `` fence has no matching closing
            `` ``` `` fence.
    """
    results: list[tuple[int, int, str]] = []
    search_from = 0

    while True:
        open_m = _OPEN_FENCE_RE.search(markdown, search_from)
        if open_m is None:
            break

        open_start = open_m.start()
        # Content begins on the next line (after the newline that ends the
        # opening fence line).
        content_start = open_m.end()
        if content_start < len(markdown) and markdown[content_start] == "\n":
            content_start += 1

        close_m = _CLOSE_FENCE_RE.search(markdown, open_m.end())
        if close_m is None:
            raise ValueError(
                f"Unclosed ```mermaid fence at offset {open_start}; "
                "no matching closing ``` found."
            )

        # Content ends at the start of the closing fence line.
        content_end = close_m.start()
        # Trim one trailing newline from the content (the newline that
        # precedes the closing fence) if present.
        if content_end > content_start and markdown[content_end - 1] == "\n":
            content_end -= 1

        block_content = markdown[content_start:content_end]
        close_end = close_m.end()
        results.append((open_start, close_end, block_content))
        search_from = close_end

    return results


def validate_mermaid_block(block: str) -> MermaidValidationResult:
    """Run structural validation on a single Mermaid block.

    *block* is the content between the code-fence delimiters — i.e. it must
    NOT include the `` ```mermaid `` / `` ``` `` lines themselves.

    Returns a :class:`MermaidValidationResult` with ``is_valid=False`` and
    populated ``errors`` on any failure.  Never raises.
    """
    if not block or not block.strip():
        return MermaidValidationResult(
            is_valid=False,
            errors=["empty diagram"],
            diagram_type=None,
        )

    errors: list[str] = []

    # Check 1 — diagram type declaration
    diagram_type = _detect_diagram_type(block)
    if diagram_type is None:
        errors.append("missing or invalid diagram-type declaration on first line")
        return MermaidValidationResult(is_valid=False, errors=errors, diagram_type=None)

    # Check 2 — bracket balance
    # Only meaningful for diagram types where [], (), {} are *shape* syntax.
    # erDiagram uses { } for cardinality; sequenceDiagram uses ) in arrow tokens.
    # Both produce unavoidable false positives if checked here.
    if diagram_type in _BRACKET_CHECK_DIAGRAM_TYPES:
        errors.extend(_check_brackets_balanced(block))

    # Check 3 — arrow syntax
    errors.extend(_check_arrow_syntax(block, diagram_type))

    # Check 4 — node identifier characters
    errors.extend(_check_node_identifiers(block, diagram_type))

    return MermaidValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        diagram_type=diagram_type,
    )


def validate_markdown(markdown: str) -> list[tuple[int, MermaidValidationResult]]:
    """Validate every Mermaid block in a Markdown document.

    Returns ``[(block_index, result), ...]`` for each block found.
    *block_index* is 0-based.
    """
    blocks = extract_mermaid_blocks(markdown)
    return [(i, validate_mermaid_block(content)) for i, (_s, _e, content) in enumerate(blocks)]


def replace_block_with_fallback(
    markdown: str,
    block_index: int,
    errors: list[str],  # noqa: ARG001 — kept for future logging hooks
) -> str:
    """Replace the Mermaid fence at *block_index* with the fallback note.

    The fallback note is the §11.6 standard text:

        *A diagram was attempted here but generated invalid Mermaid syntax;
        see logs for details.*

    All other Markdown content (including other Mermaid blocks) is
    preserved verbatim.

    Raises:
        IndexError: *block_index* is out of range.
    """
    blocks = extract_mermaid_blocks(markdown)
    if block_index >= len(blocks) or block_index < 0:
        raise IndexError(
            f"block_index {block_index} out of range; "
            f"found {len(blocks)} Mermaid block(s)."
        )
    start, end, _ = blocks[block_index]
    return markdown[:start] + _FALLBACK_NOTE + markdown[end:]


# ---------------------------------------------------------------------------
# Private helpers — Check 1: diagram type
# ---------------------------------------------------------------------------


def _detect_diagram_type(block: str) -> str | None:
    """Return the diagram type string or ``None`` if the first content line
    does not start with a recognised type declaration."""
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue  # skip blank lines and comments
        m = _DIAGRAM_TYPE_RE.match(stripped)
        return m.group(1) if m else None
    return None


# ---------------------------------------------------------------------------
# Private helpers — Check 2: bracket balance
# ---------------------------------------------------------------------------


def _check_brackets_balanced(block: str) -> list[str]:
    """Return a list of error strings for any unbalanced bracket pairs.

    String literals (``"..."`` and ``'...'``) are ignored so that labels and
    quoted node text don't generate false positives.
    """
    errors: list[str] = []
    # Stack of (opener_char, offset) for open brackets not yet closed.
    stack: list[tuple[str, int]] = []
    _closer_to_opener = {")": "(", "]": "[", "}": "{"}
    _opener_to_closer = {"(": ")", "[": "]", "{": "}"}
    in_string: str | None = None

    for i, ch in enumerate(block):
        if in_string:
            if ch == in_string and (i == 0 or block[i - 1] != "\\"):
                in_string = None
            continue

        if ch in ('"', "'"):
            in_string = ch
            continue

        if ch in _opener_to_closer:
            stack.append((ch, i))
        elif ch in _closer_to_opener:
            expected_opener = _closer_to_opener[ch]
            if not stack or stack[-1][0] != expected_opener:
                errors.append(
                    f"unbalanced {expected_opener}{ch} at offset {i}"
                )
            else:
                stack.pop()

    for opener, offset in stack:
        closer = _opener_to_closer[opener]
        errors.append(f"unbalanced {opener}{closer} at offset {offset}")

    return errors


# ---------------------------------------------------------------------------
# Private helpers — Check 3: arrow syntax
# ---------------------------------------------------------------------------

# Regex finding sequences that look like flowchart arrow tokens.
# Handles:
#   - Bidirectional / reversed: <--, <-->, etc.
#   - Forward with head: ->, ->>, -->, ==>   (1+ shaft chars + 1-2 head chars)
#   - No-head lines: ---, ===                 (2+ shaft chars, no head)
_FLOWCHART_ARROW_RE = re.compile(
    r"<[-=.]{1,4}[>ox]?"      # bidirectional / reversed: <--, <-->
    r"|[-=.]{1,4}[>ox]{1,2}"  # forward arrow with head: ->, ->>, -->, ==>
    r"|[-=.]{2,4}"             # no-head line: ---, ===
)

# Regex for classDiagram relationship arrows.
_CLASS_ARROW_RE = re.compile(r"[<*o]?[-|.]{2,}[>|*o]?")

# Regex for sequenceDiagram arrows.
_SEQ_ARROW_RE = re.compile(r"-{1,2}[->)]")


def _strip_strings_and_labels(line: str) -> str:
    """Remove quoted strings and pipe-delimited labels from a line."""
    line = re.sub(r'"[^"]*"', "", line)
    line = re.sub(r"'[^']*'", "", line)
    line = re.sub(r"\|[^|]+\|", "", line)
    return line


def _check_arrow_syntax(block: str, diagram_type: str) -> list[str]:
    """Return error strings for unrecognised arrow tokens."""
    errors: list[str] = []

    if diagram_type in ("graph", "flowchart"):
        for lineno, raw_line in enumerate(block.splitlines(), 1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("%%"):
                continue
            clean = _strip_strings_and_labels(stripped)
            # Remove text-style edge labels: "-- some text -->"
            clean = re.sub(r"--\s+\S.*?-->", "-->", clean)
            for m in _FLOWCHART_ARROW_RE.finditer(clean):
                token = m.group()
                if token not in _FLOWCHART_VALID_ARROWS:
                    # Allow extended dashes (----, ---->) as stylistic variants
                    # of --- and --> by normalising runs of >2 dashes.
                    normalised = re.sub(r"-{3,}", "--", token)
                    normalised = re.sub(r"={3,}", "==", normalised)
                    if normalised not in _FLOWCHART_VALID_ARROWS:
                        errors.append(
                            f"unrecognized arrow token {token!r} on line {lineno}; "
                            "expected one of: " + ", ".join(sorted(_FLOWCHART_VALID_ARROWS))
                        )

    elif diagram_type == "classDiagram":
        for lineno, raw_line in enumerate(block.splitlines(), 1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("%%"):
                continue
            clean = _strip_strings_and_labels(stripped)
            for m in _CLASS_ARROW_RE.finditer(clean):
                token = m.group()
                if len(token) < 2:
                    continue
                # Only report tokens that clearly don't match any valid prefix.
                if token not in _CLASS_VALID_ARROWS and not any(
                    valid.startswith(token) or token.startswith(valid[:2])
                    for valid in _CLASS_VALID_ARROWS
                ):
                    errors.append(
                        f"unrecognized classDiagram arrow {token!r} on line {lineno}"
                    )

    elif diagram_type == "sequenceDiagram":
        for lineno, raw_line in enumerate(block.splitlines(), 1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("%%"):
                continue
            clean = _strip_strings_and_labels(stripped)
            for m in _SEQ_ARROW_RE.finditer(clean):
                token = m.group()
                if token not in _SEQUENCE_VALID_ARROWS:
                    errors.append(
                        f"unrecognized sequenceDiagram arrow {token!r} on line {lineno}"
                    )

    return errors


# ---------------------------------------------------------------------------
# Private helpers — Check 4: node identifiers
# ---------------------------------------------------------------------------

# Matches a word-boundary-anchored identifier followed optionally by a
# shape declaration or at the end of a token.  We strip shape content first
# so this regex only sees the raw ID.
_IDENTIFIER_RE = re.compile(r"\b([A-Za-z0-9_.]+)\b")


def _check_node_identifiers(block: str, diagram_type: str) -> list[str]:
    """Return error strings for node IDs that contain disallowed characters.

    Only applied to ``graph`` / ``flowchart`` diagrams.  For other diagram
    types the node-naming rules differ and this check is skipped.

    The key LLM mistake for Java codebases is using fully-qualified class
    names (e.g. ``com.example.Foo``) directly as Mermaid node IDs.  Mermaid
    rejects dots in node IDs; they must be placed inside a label.
    """
    if diagram_type not in ("graph", "flowchart"):
        return []

    errors: list[str] = []
    reported: set[str] = set()

    for raw_line in block.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("%%"):
            continue

        # Remove string literals so quoted labels don't false-positive.
        clean = re.sub(r'"[^"]*"', "", stripped)
        clean = re.sub(r"'[^']*'", "", clean)

        # Remove shape-declaration content (the label inside brackets/parens/braces).
        # We do this iteratively so nested labels are also stripped.
        clean = re.sub(r"\[[^\]]*\]", "[]", clean)
        clean = re.sub(r"\([^)]*\)", "()", clean)
        clean = re.sub(r"\{[^}]*\}", "{}", clean)

        # Remove pipe labels.
        clean = re.sub(r"\|[^|]+\|", "||", clean)

        # Remove recognised arrow tokens so their chars don't contribute.
        clean = re.sub(r"<[-=.]{1,4}[>ox]?|[-=.]{2,4}[>ox]?", " ", clean)
        clean = re.sub(r"--[ox]", " ", clean)

        for m in _IDENTIFIER_RE.finditer(clean):
            ident = m.group(1)
            if "." in ident and ident not in reported:
                reported.add(ident)
                errors.append(
                    f"invalid node identifier {ident!r} — dots not allowed in node IDs "
                    "(use a label or replace with underscore)"
                )

    return errors
