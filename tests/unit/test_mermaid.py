"""Unit tests for src/code_analyzer/synthesis/mermaid.py.

Contract: contracts/mermaid-validator.md (T084)

Coverage:
- Check 1: diagram-type declaration — positive and negative cases.
- Check 2: bracket balance — all three bracket kinds, string-literal escaping.
- Check 3: arrow syntax — flowchart, classDiagram, sequenceDiagram.
- Check 4: node-identifier characters — dots-as-FQNs, label exemption.
- Edge cases: empty block, comment-only, single-line, very long block.
- extract_mermaid_blocks: zero / one / many / nested other code fences.
- replace_block_with_fallback: single block, multiple blocks (only indexed
  one replaced), surrounding Markdown preserved.
- Curated corpus of ~10 real-world LLM-generated Mermaid samples (valid and
  invalid).
"""

from __future__ import annotations

import textwrap

import pytest

from code_analyzer.synthesis.mermaid import (
    MermaidValidationResult,
    extract_mermaid_blocks,
    replace_block_with_fallback,
    validate_markdown,
    validate_mermaid_block,
)

# ===========================================================================
# Helpers
# ===========================================================================


def _valid(block: str) -> MermaidValidationResult:
    result = validate_mermaid_block(textwrap.dedent(block).strip())
    return result


def _errors(block: str) -> list[str]:
    return _valid(block).errors


def _is_valid(block: str) -> bool:
    return _valid(block).is_valid


# ===========================================================================
# Check 1: Diagram-type declaration
# ===========================================================================


class TestDiagramTypeDeclaration:
    """The first non-blank, non-comment line must start with a known type."""

    def test_graph_td_is_valid(self) -> None:
        assert _is_valid("graph TD\nA --> B")

    def test_graph_lr_is_valid(self) -> None:
        assert _is_valid("graph LR\nA --> B")

    def test_graph_no_direction_is_valid(self) -> None:
        assert _is_valid("graph\nA --> B")

    def test_flowchart_td_is_valid(self) -> None:
        assert _is_valid("flowchart TD\nA --> B")

    def test_classDiagram_is_valid(self) -> None:
        assert _is_valid("classDiagram\n  Animal <|-- Dog")

    def test_sequenceDiagram_is_valid(self) -> None:
        assert _is_valid("sequenceDiagram\n  Alice ->> Bob: Hello")

    def test_erDiagram_is_valid(self) -> None:
        assert _is_valid("erDiagram\n  CUSTOMER ||--o{ ORDER : places")

    def test_stateDiagram_is_valid(self) -> None:
        assert _is_valid("stateDiagram\n  [*] --> Idle")

    def test_stateDiagram_v2_is_valid(self) -> None:
        assert _is_valid("stateDiagram-v2\n  [*] --> Idle")

    def test_gantt_is_valid(self) -> None:
        assert _is_valid("gantt\n  title A Gantt Diagram")

    def test_pie_is_valid(self) -> None:
        assert _is_valid("pie\n  title Pie\n  \"A\" : 40")

    def test_journey_is_valid(self) -> None:
        assert _is_valid("journey\n  title My journey")

    def test_gitGraph_is_valid(self) -> None:
        assert _is_valid("gitGraph\n  commit")

    def test_missing_diagram_type_returns_error(self) -> None:
        errs = _errors("A --> B")
        assert any("diagram-type" in e for e in errs)

    def test_misspelled_type_returns_error(self) -> None:
        errs = _errors("Graph TD\nA --> B")  # wrong capitalisation
        assert any("diagram-type" in e for e in errs)

    def test_wrong_type_name_returns_error(self) -> None:
        errs = _errors("mermaid\nA --> B")
        assert any("diagram-type" in e for e in errs)

    def test_blank_lines_before_type_are_skipped(self) -> None:
        block = "\n\ngraph TD\nA --> B"
        assert _is_valid(block)

    def test_comment_lines_before_type_are_skipped(self) -> None:
        block = "%% a comment\ngraph TD\nA --> B"
        assert _is_valid(block)

    def test_diagram_type_stored_in_result(self) -> None:
        result = validate_mermaid_block("graph TD\nA --> B")
        assert result.diagram_type == "graph"

    def test_diagram_type_none_on_invalid(self) -> None:
        result = validate_mermaid_block("not a diagram")
        assert result.diagram_type is None


# ===========================================================================
# Check 2: Bracket balance
# ===========================================================================


class TestBracketBalance:
    """Bracket pairs must be balanced; string literals are ignored."""

    def test_balanced_square_brackets(self) -> None:
        assert _is_valid("graph TD\nA[Box A] --> B[Box B]")

    def test_balanced_curly_braces(self) -> None:
        assert _is_valid("graph TD\nA{Decision} --> B")

    def test_balanced_parens(self) -> None:
        assert _is_valid("graph TD\nA(Round) --> B")

    def test_unbalanced_open_square_bracket(self) -> None:
        errs = _errors("graph TD\nA[Unclosed --> B")
        assert any("[" in e or "]" in e for e in errs)

    def test_unbalanced_close_square_bracket(self) -> None:
        errs = _errors("graph TD\nA --> B]extra")
        assert any("[" in e or "]" in e for e in errs)

    def test_unbalanced_open_curly_brace(self) -> None:
        errs = _errors("graph TD\nA{Unclosed --> B")
        assert any("{" in e or "}" in e for e in errs)

    def test_unbalanced_close_paren(self) -> None:
        errs = _errors("graph TD\nA --> B) extra")
        assert any("(" in e or ")" in e for e in errs)

    def test_brackets_inside_double_quotes_ignored(self) -> None:
        # The label contains unmatched brackets but they're inside quotes.
        assert _is_valid('graph TD\nA["[unmatched"] --> B')

    def test_brackets_inside_single_quotes_ignored(self) -> None:
        assert _is_valid("graph TD\nA['(unmatched'] --> B")

    def test_deeply_nested_balanced(self) -> None:
        assert _is_valid("graph TD\nA[(Inner)] --> B{Out}")

    def test_mismatched_pairs_detected(self) -> None:
        errs = _errors("graph TD\nA[Mis) --> B")
        assert len(errs) > 0


# ===========================================================================
# Check 3: Arrow syntax
# ===========================================================================


class TestFlowchartArrowSyntax:
    """Recognised flowchart/graph arrows pass; unrecognised ones fail."""

    def test_double_dash_arrow_valid(self) -> None:
        assert _is_valid("graph TD\nA --> B")

    def test_triple_dash_no_arrow_valid(self) -> None:
        assert _is_valid("graph TD\nA --- B")

    def test_dotted_arrow_valid(self) -> None:
        assert _is_valid("graph TD\nA -.-> B")

    def test_thick_arrow_valid(self) -> None:
        assert _is_valid("graph TD\nA ==> B")

    def test_bidirectional_arrow_valid(self) -> None:
        assert _is_valid("graph TD\nA <--> B")

    def test_circle_end_valid(self) -> None:
        assert _is_valid("graph TD\nA --o B")

    def test_cross_end_valid(self) -> None:
        assert _is_valid("graph TD\nA --x B")

    def test_thin_dotted_valid(self) -> None:
        assert _is_valid("graph TD\nA ..> B")

    def test_single_dash_arrow_invalid_in_flowchart(self) -> None:
        errs = _errors("flowchart TD\nA -> B")
        assert any("arrow" in e.lower() or "->" in e for e in errs)

    def test_double_arrowhead_invalid(self) -> None:
        errs = _errors("flowchart TD\nA ->> B")
        assert any("arrow" in e.lower() or "->>" in e for e in errs)

    def test_pipe_label_arrow_valid(self) -> None:
        # |label| is a valid edge label syntax; the arrow itself is -->
        assert _is_valid("graph TD\nA -->|label| B")

    def test_text_label_arrow_valid(self) -> None:
        assert _is_valid("graph TD\nA -- label --> B")

    def test_arrow_in_comment_line_ignored(self) -> None:
        block = "graph TD\n%% A -> B invalid but in comment\nA --> B"
        assert _is_valid(block)


class TestClassDiagramArrowSyntax:
    """classDiagram relationship arrows."""

    def test_extension_arrow_valid(self) -> None:
        assert _is_valid("classDiagram\n  Animal <|-- Dog")

    def test_implementation_arrow_valid(self) -> None:
        assert _is_valid("classDiagram\n  Shape <|.. Circle")

    def test_composition_valid(self) -> None:
        assert _is_valid("classDiagram\n  Car *-- Wheel")

    def test_aggregation_valid(self) -> None:
        assert _is_valid("classDiagram\n  Pond o-- Duck")

    def test_association_valid(self) -> None:
        assert _is_valid("classDiagram\n  ClassA --> ClassB")

    def test_dependency_valid(self) -> None:
        assert _is_valid("classDiagram\n  ClassA ..> ClassB")


class TestSequenceDiagramArrowSyntax:
    """sequenceDiagram arrows."""

    def test_solid_open_arrow_valid(self) -> None:
        assert _is_valid("sequenceDiagram\n  Alice -> Bob: Hi")

    def test_solid_filled_arrow_valid(self) -> None:
        assert _is_valid("sequenceDiagram\n  Alice ->> Bob: Hi")

    def test_dotted_open_arrow_valid(self) -> None:
        assert _is_valid("sequenceDiagram\n  Alice --> Bob: Hi")

    def test_dotted_filled_arrow_valid(self) -> None:
        assert _is_valid("sequenceDiagram\n  Alice -->> Bob: Hi")

    def test_async_dotted_valid(self) -> None:
        assert _is_valid("sequenceDiagram\n  Alice --) Bob: Hi")

    def test_sequence_single_arrow_not_flagged(self) -> None:
        # -> is VALID in sequenceDiagram (unlike flowchart)
        result = validate_mermaid_block("sequenceDiagram\n  Alice -> Bob: Hi")
        # Arrow check should not flag -> in a sequenceDiagram context
        arrow_errors = [e for e in result.errors if "arrow" in e.lower()]
        assert len(arrow_errors) == 0


# ===========================================================================
# Check 4: Node identifier characters
# ===========================================================================


class TestNodeIdentifiers:
    """Node IDs must contain only [A-Za-z0-9_]; dots are disallowed."""

    def test_alphanumeric_id_valid(self) -> None:
        assert _is_valid("graph TD\nOrderService --> PaymentService")

    def test_underscore_id_valid(self) -> None:
        assert _is_valid("graph TD\norder_service --> payment_service")

    def test_numeric_suffix_valid(self) -> None:
        assert _is_valid("graph TD\nStep1 --> Step2")

    def test_fqn_node_id_invalid(self) -> None:
        errs = _errors("graph TD\ncom.example.OrderService --> com.example.PaymentService")
        dot_errors = [e for e in errs if "dots not allowed" in e]
        assert len(dot_errors) > 0

    def test_fqn_reported_once_per_identifier(self) -> None:
        # Same FQN used multiple times → reported only once.
        errs = _errors(
            "graph TD\ncom.example.Foo --> A\ncom.example.Foo --> B"
        )
        dot_errs = [e for e in errs if "com.example.Foo" in e]
        assert len(dot_errs) == 1

    def test_fqn_in_label_is_valid(self) -> None:
        # FQN inside a quoted label must NOT be flagged.
        assert _is_valid('graph TD\nA["com.example.Foo"] --> B')

    def test_fqn_in_bracket_label_is_valid(self) -> None:
        # Label declared with [text] syntax — FQN is the label, not the ID.
        block = "graph TD\nOrderSvc[com.example.OrderService] --> A"
        result = validate_mermaid_block(block)
        # The node ID is "OrderSvc" (no dot); the bracket content is stripped.
        dot_errors = [e for e in result.errors if "dots not allowed" in e]
        assert len(dot_errors) == 0

    def test_node_identifier_check_only_for_flowchart(self) -> None:
        # classDiagram uses FQN-like names legitimately; check is skipped.
        block = "classDiagram\n  com.example.Animal <|-- com.example.Dog"
        result = validate_mermaid_block(block)
        dot_errors = [e for e in result.errors if "dots not allowed" in e]
        assert len(dot_errors) == 0

    def test_error_message_format(self) -> None:
        errs = _errors("graph TD\ncom.example.Foo --> B")
        assert any("com.example.Foo" in e for e in errs)
        assert any("dots not allowed" in e for e in errs)


# ===========================================================================
# Edge cases
# ===========================================================================


class TestEdgeCases:
    """Empty blocks, comment-only, single-line, very long blocks."""

    def test_empty_string(self) -> None:
        result = validate_mermaid_block("")
        assert result.is_valid is False
        assert "empty" in result.errors[0].lower()

    def test_whitespace_only(self) -> None:
        result = validate_mermaid_block("   \n\t  \n")
        assert result.is_valid is False
        assert "empty" in result.errors[0].lower()

    def test_comment_only_block(self) -> None:
        result = validate_mermaid_block("%% just a comment\n%% another comment")
        assert result.is_valid is False
        assert any("diagram-type" in e for e in result.errors)

    def test_single_line_only_diagram_type(self) -> None:
        # A block with only the diagram type declaration and nothing else.
        result = validate_mermaid_block("graph TD")
        assert result.is_valid is True

    def test_very_long_block(self) -> None:
        # 1000 valid nodes should not crash or time out.
        nodes = "\n".join(f"Node{i} --> Node{i + 1}" for i in range(1000))
        block = f"graph TD\n{nodes}"
        result = validate_mermaid_block(block)
        assert result.is_valid is True


# ===========================================================================
# extract_mermaid_blocks
# ===========================================================================


class TestExtractMermaidBlocks:
    """Test offset extraction and error handling."""

    def test_zero_blocks(self) -> None:
        md = "# Heading\n\nSome paragraph text.\n"
        assert extract_mermaid_blocks(md) == []

    def test_one_block(self) -> None:
        md = "Before\n```mermaid\ngraph TD\nA --> B\n```\nAfter"
        blocks = extract_mermaid_blocks(md)
        assert len(blocks) == 1
        start, end, content = blocks[0]
        assert "graph TD" in content
        assert "A --> B" in content
        # The offsets correctly bracket the fence.
        assert md[start:].startswith("```mermaid")
        assert md[:end].endswith("```")

    def test_multiple_blocks(self) -> None:
        md = (
            "Text\n"
            "```mermaid\ngraph TD\nA --> B\n```\n"
            "Middle\n"
            "```mermaid\nsequenceDiagram\nAlice ->> Bob: Hi\n```\n"
            "End"
        )
        blocks = extract_mermaid_blocks(md)
        assert len(blocks) == 2
        assert "graph TD" in blocks[0][2]
        assert "sequenceDiagram" in blocks[1][2]

    def test_other_code_fences_in_markdown(self) -> None:
        # Python code fence should not interfere with Mermaid block detection.
        md = (
            "```python\nprint('hello')\n```\n"
            "```mermaid\ngraph TD\nA --> B\n```\n"
            "```bash\necho hello\n```\n"
        )
        blocks = extract_mermaid_blocks(md)
        assert len(blocks) == 1
        assert "graph TD" in blocks[0][2]

    def test_mermaid_block_with_surrounding_code_fences(self) -> None:
        # The closing fence of a mermaid block should be the first ``` after
        # the opening ```mermaid.
        md = "```mermaid\ngraph TD\nA --> B\n```"
        blocks = extract_mermaid_blocks(md)
        assert len(blocks) == 1
        assert "graph TD" in blocks[0][2]

    def test_unclosed_fence_raises_value_error(self) -> None:
        md = "```mermaid\ngraph TD\nA --> B\n"
        with pytest.raises(ValueError, match="Unclosed"):
            extract_mermaid_blocks(md)

    def test_block_content_excludes_fence_lines(self) -> None:
        md = "```mermaid\ngraph TD\nA --> B\n```"
        _, _, content = extract_mermaid_blocks(md)[0]
        assert "```mermaid" not in content
        assert "```" not in content

    def test_start_end_offsets_allow_reconstruction(self) -> None:
        md = "Before\n```mermaid\ngraph LR\nX --> Y\n```\nAfter"
        blocks = extract_mermaid_blocks(md)
        start, end, _ = blocks[0]
        reconstructed = md[:start] + "[BLOCK]" + md[end:]
        assert "Before" in reconstructed
        assert "After" in reconstructed
        assert "```mermaid" not in reconstructed

    def test_two_consecutive_blocks_second_starts_after_first_ends(self) -> None:
        md = "```mermaid\ngraph TD\nA-->B\n```\n```mermaid\ngraph LR\nX-->Y\n```"
        blocks = extract_mermaid_blocks(md)
        assert len(blocks) == 2
        _s1, e1, _ = blocks[0]
        s2, _e2, _ = blocks[1]
        assert s2 >= e1  # second block starts at or after first block ends


# ===========================================================================
# validate_markdown
# ===========================================================================


class TestValidateMarkdown:
    """validate_markdown returns per-block results with 0-based indices."""

    def test_no_mermaid_blocks(self) -> None:
        md = "# Title\nSome text without any diagrams."
        assert validate_markdown(md) == []

    def test_single_valid_block(self) -> None:
        md = "```mermaid\ngraph TD\nA --> B\n```"
        results = validate_markdown(md)
        assert len(results) == 1
        idx, result = results[0]
        assert idx == 0
        assert result.is_valid is True

    def test_single_invalid_block(self) -> None:
        md = "```mermaid\nNot a valid diagram\n```"
        results = validate_markdown(md)
        assert len(results) == 1
        idx, result = results[0]
        assert idx == 0
        assert result.is_valid is False

    def test_multiple_blocks_correct_indices(self) -> None:
        md = (
            "```mermaid\ngraph TD\nA --> B\n```\n"
            "Some text in between.\n"
            "```mermaid\nNot valid\n```"
        )
        results = validate_markdown(md)
        assert len(results) == 2
        assert results[0][0] == 0
        assert results[0][1].is_valid is True
        assert results[1][0] == 1
        assert results[1][1].is_valid is False

    def test_all_blocks_valid(self) -> None:
        md = (
            "```mermaid\ngraph TD\nA --> B\n```\n"
            "```mermaid\nsequenceDiagram\nAlice ->> Bob: Hi\n```"
        )
        results = validate_markdown(md)
        assert all(r.is_valid for _, r in results)


# ===========================================================================
# replace_block_with_fallback
# ===========================================================================

_FALLBACK_SNIPPET = "A diagram was attempted here"


class TestReplaceBlockWithFallback:
    """Replace only the targeted block; preserve the rest."""

    def test_single_block_replaced(self) -> None:
        md = "Before\n```mermaid\ngraph TD\nA --> B\n```\nAfter"
        result = replace_block_with_fallback(md, 0, ["some error"])
        assert _FALLBACK_SNIPPET in result
        assert "Before" in result
        assert "After" in result
        assert "```mermaid" not in result

    def test_multiple_blocks_only_indexed_one_replaced(self) -> None:
        md = (
            "```mermaid\ngraph TD\nA --> B\n```\n"
            "Middle\n"
            "```mermaid\nsequenceDiagram\nAlice ->> Bob: Hi\n```"
        )
        result = replace_block_with_fallback(md, 0, [])
        # First block replaced.
        assert _FALLBACK_SNIPPET in result
        # Second block preserved.
        assert "sequenceDiagram" in result

    def test_second_block_replaced_first_preserved(self) -> None:
        md = (
            "```mermaid\ngraph TD\nA --> B\n```\n"
            "Middle\n"
            "```mermaid\nsequenceDiagram\nAlice ->> Bob: Hi\n```"
        )
        result = replace_block_with_fallback(md, 1, [])
        # Second block replaced.
        assert _FALLBACK_SNIPPET in result
        # First block preserved.
        assert "graph TD" in result

    def test_surrounding_markdown_preserved(self) -> None:
        md = (
            "# Title\n\n"
            "Some intro.\n\n"
            "```mermaid\ngraph TD\nA --> B\n```\n\n"
            "Some outro.\n"
        )
        result = replace_block_with_fallback(md, 0, [])
        assert "# Title" in result
        assert "Some intro." in result
        assert "Some outro." in result

    def test_out_of_range_index_raises(self) -> None:
        md = "```mermaid\ngraph TD\nA --> B\n```"
        with pytest.raises(IndexError):
            replace_block_with_fallback(md, 1, [])

    def test_negative_index_raises(self) -> None:
        md = "```mermaid\ngraph TD\nA --> B\n```"
        with pytest.raises(IndexError):
            replace_block_with_fallback(md, -1, [])

    def test_fallback_text_matches_contract(self) -> None:
        """The fallback note must match the §11.6 standard verbatim."""
        md = "```mermaid\ngraph TD\nA --> B\n```"
        result = replace_block_with_fallback(md, 0, [])
        assert result == (
            "*A diagram was attempted here but generated invalid Mermaid syntax; "
            "see logs for details.*"
        )


# ===========================================================================
# Curated real-world corpus (~10 samples, mix of valid and invalid)
# ===========================================================================


class TestRealWorldCorpus:
    """Hand-crafted samples representative of LLM-generated Mermaid output."""

    def test_valid_class_hierarchy(self) -> None:
        block = textwrap.dedent("""\
            classDiagram
              Animal <|-- Dog
              Animal <|-- Cat
              Animal : +String name
              Animal : +int age
              Animal: +move()
              Dog: +String breed
              Cat: +bool indoor
        """)
        assert _is_valid(block)

    def test_valid_sequence_with_alt(self) -> None:
        block = textwrap.dedent("""\
            sequenceDiagram
              Alice ->> Bob: Request
              alt Successful
                Bob -->> Alice: 200 OK
              else Failed
                Bob -->> Alice: 500 Error
              end
        """)
        assert _is_valid(block)

    def test_valid_flowchart_with_labels(self) -> None:
        block = textwrap.dedent("""\
            flowchart TD
              A[Start] --> B{Is it?}
              B -->|Yes| C[OK]
              B -->|No| D[Not OK]
              C --> E[End]
              D --> E
        """)
        assert _is_valid(block)

    def test_invalid_fqn_node_ids_java_codebase(self) -> None:
        # Common LLM mistake: using Java FQNs directly as node IDs.
        block = textwrap.dedent("""\
            graph TD
              com.example.service.OrderService --> com.example.repo.OrderRepository
              com.example.service.OrderService --> com.example.model.Order
        """)
        result = validate_mermaid_block(block)
        dot_errors = [e for e in result.errors if "dots not allowed" in e]
        assert len(dot_errors) > 0

    def test_valid_flowchart_node_ids_with_labels(self) -> None:
        # Correct approach: short IDs with FQN as label.
        block = textwrap.dedent("""\
            graph TD
              OrderSvc["com.example.service.OrderService"]
              OrderRepo["com.example.repo.OrderRepository"]
              OrderModel["com.example.model.Order"]
              OrderSvc --> OrderRepo
              OrderSvc --> OrderModel
        """)
        assert _is_valid(block)

    def test_invalid_missing_diagram_type(self) -> None:
        # LLM omitted the type declaration entirely.
        block = textwrap.dedent("""\
              A --> B
              B --> C
        """)
        result = validate_mermaid_block(block)
        assert result.is_valid is False

    def test_invalid_unbalanced_brackets_in_node(self) -> None:
        block = textwrap.dedent("""\
            graph TD
              A[Unclosed --> B
              B --> C
        """)
        result = validate_mermaid_block(block)
        assert result.is_valid is False

    def test_valid_er_diagram(self) -> None:
        block = textwrap.dedent("""\
            erDiagram
              CUSTOMER ||--o{ ORDER : places
              ORDER ||--|{ LINE-ITEM : contains
              CUSTOMER }|..|{ DELIVERY-ADDRESS : uses
        """)
        assert _is_valid(block)

    def test_valid_gantt(self) -> None:
        block = textwrap.dedent("""\
            gantt
              title A Gantt Diagram
              dateFormat  YYYY-MM-DD
              section Section
              A task           :a1, 2014-01-01, 30d
              Another task     :after a1, 20d
        """)
        assert _is_valid(block)

    def test_valid_state_diagram(self) -> None:
        block = textwrap.dedent("""\
            stateDiagram-v2
              [*] --> Idle
              Idle --> Processing : start
              Processing --> Done : finish
              Done --> [*]
        """)
        assert _is_valid(block)

    def test_llm_graph_with_dotted_arrow(self) -> None:
        # -.-> is a recognised dotted arrow in flowchart context.
        block = textwrap.dedent("""\
            graph LR
              A -.-> B
              B -.-> C
        """)
        assert _is_valid(block)

    def test_llm_classDiagram_with_wrong_arrow(self) -> None:
        # LLM writes --> instead of <|--.
        # --> is actually in the valid classDiagram set (association), so this
        # shouldn't produce errors.
        block = textwrap.dedent("""\
            classDiagram
              Animal --> Dog
        """)
        result = validate_mermaid_block(block)
        arrow_errors = [e for e in result.errors if "arrow" in e.lower()]
        assert len(arrow_errors) == 0
