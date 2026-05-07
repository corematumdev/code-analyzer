"""Unit tests for rollup_confidence — T032.

Verifies every worked example from data-model.md §7 (7 cases) plus boundary
conditions (empty list raises ValueError, single-element list returns that
element for all three confidence values).

data-model.md §7 table:
  | Input distribution     | LOW % | Mode          | Result | Reason                    |
  | 7 H, 2 M, 1 L (10)    | 10 %  | HIGH          | HIGH   | Mode                      |
  | 5 H, 2 M, 3 L (10)    | 30 %  | HIGH          | LOW    | Low floor short-circuits  |
  | 3 H, 3 M, 0 L (6)     | 0 %   | HIGH/MED tie  | MEDIUM | Conservative tie-break    |
  | 1 H, 0 M, 0 L (1)     | 0 %   | HIGH          | HIGH   | Single input              |
  | 4 H, 4 M, 2 L (10)    | 20 %  | HIGH/MED tie  | MEDIUM | 20 % not above → tie-break|
  | 0 H, 5 M, 1 L (6)     | 17 %  | MEDIUM        | MEDIUM | Mode                      |
  | 0 H, 0 M, 3 L (3)     | 100 % | LOW           | LOW    | Low floor (also mode)     |
"""

from __future__ import annotations

import pytest

from code_analyzer.graph.models import FieldConfidence
from code_analyzer.graph.summary_store import rollup_confidence

H = FieldConfidence.HIGH
M = FieldConfidence.MEDIUM
L = FieldConfidence.LOW


# ---------------------------------------------------------------------------
# TestWorkedExamples — all 7 examples from data-model.md §7
# ---------------------------------------------------------------------------


class TestWorkedExamples:
    def test_example_1_7h_2m_1l_returns_high(self) -> None:
        """7 H, 2 M, 1 L (10 total) → 10 % low → mode HIGH → HIGH."""
        inputs = [H] * 7 + [M] * 2 + [L] * 1
        assert rollup_confidence(inputs) == H

    def test_example_2_5h_2m_3l_returns_low(self) -> None:
        """5 H, 2 M, 3 L (10 total) → 30 % low → LOW floor."""
        inputs = [H] * 5 + [M] * 2 + [L] * 3
        assert rollup_confidence(inputs) == L

    def test_example_3_3h_3m_0l_returns_medium(self) -> None:
        """3 H, 3 M, 0 L (6 total) → 0 % low → HIGH/MEDIUM tie → MEDIUM (conservative)."""
        inputs = [H] * 3 + [M] * 3
        assert rollup_confidence(inputs) == M

    def test_example_4_1h_0m_0l_returns_high(self) -> None:
        """1 H, 0 M, 0 L (1 total) → single input → HIGH."""
        assert rollup_confidence([H]) == H

    def test_example_5_4h_4m_2l_returns_medium(self) -> None:
        """4 H, 4 M, 2 L (10 total) → LOW = exactly 20 % (not above) → tie-break MEDIUM."""
        inputs = [H] * 4 + [M] * 4 + [L] * 2
        assert rollup_confidence(inputs) == M

    def test_example_6_0h_5m_1l_returns_medium(self) -> None:
        """0 H, 5 M, 1 L (6 total) → 17 % low → mode MEDIUM → MEDIUM."""
        inputs = [M] * 5 + [L] * 1
        assert rollup_confidence(inputs) == M

    def test_example_7_0h_0m_3l_returns_low(self) -> None:
        """0 H, 0 M, 3 L (3 total) → 100 % low → LOW (floor, also mode)."""
        inputs = [L] * 3
        assert rollup_confidence(inputs) == L


# ---------------------------------------------------------------------------
# TestBoundaryConditions
# ---------------------------------------------------------------------------


class TestBoundaryConditions:
    def test_empty_list_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            rollup_confidence([])

    def test_single_high_returns_high(self) -> None:
        assert rollup_confidence([H]) == H

    def test_single_medium_returns_medium(self) -> None:
        assert rollup_confidence([M]) == M

    def test_single_low_returns_low(self) -> None:
        assert rollup_confidence([L]) == L


# ---------------------------------------------------------------------------
# TestLowFloorBoundary — exact 20 % boundary
# ---------------------------------------------------------------------------


class TestLowFloorBoundary:
    def test_low_exactly_20_percent_does_not_trigger_floor(self) -> None:
        """n_low/n_total == 0.20 is NOT > 0.20 → floor not triggered."""
        # 4 H, 4 M, 2 L → 20 % exactly → no floor → HIGH/MED tie → MEDIUM
        inputs = [H] * 4 + [M] * 4 + [L] * 2
        assert rollup_confidence(inputs) == M  # not LOW

    def test_low_just_above_20_percent_triggers_floor(self) -> None:
        """n_low/n_total > 0.20 → floor triggered."""
        # 4 H, 4 M, 3 L (11 total) → 3/11 ≈ 27 % > 20 % → LOW
        inputs = [H] * 4 + [M] * 4 + [L] * 3
        assert rollup_confidence(inputs) == L

    def test_low_one_of_five_is_20_percent_no_floor(self) -> None:
        """1/5 = 20 % exactly → no floor → HIGH wins mode."""
        inputs = [H] * 4 + [L] * 1
        assert rollup_confidence(inputs) == H  # not LOW


# ---------------------------------------------------------------------------
# TestModeLogic — additional mode disambiguation
# ---------------------------------------------------------------------------


class TestModeLogic:
    def test_high_majority_returns_high(self) -> None:
        inputs = [H] * 10 + [M] * 3
        assert rollup_confidence(inputs) == H

    def test_medium_majority_returns_medium(self) -> None:
        inputs = [M] * 10 + [H] * 3
        assert rollup_confidence(inputs) == M

    def test_all_high_returns_high(self) -> None:
        assert rollup_confidence([H] * 100) == H

    def test_all_medium_returns_medium(self) -> None:
        assert rollup_confidence([M] * 50) == M
