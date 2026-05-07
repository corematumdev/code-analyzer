"""SummaryStore — content-addressed storage for synthesis summary objects.

Architecture (Constitution Hard Gate I — Layered Storage):
  Layer 4 of 4.  The structural graph carries only reference hashes; the
  narrative summaries produced by the synthesizer (``ClassSummary``,
  ``PackageSummary``, ``SubsystemSummary``) live here, content-addressed by
  a recursive SHA-256 over their inputs (data-model.md §6.3).

Storage layout (contracts/content-stores.md §3):

  output/summaries/
  ├── class/<full-hash>.json
  ├── package/<full-hash>.json
  └── subsystem/<full-hash>.json

The three sub-namespaces prevent hash collisions between summary kinds.
Unlike SourceStore and SpecStore, no two-character prefix sub-directory is
used here — the contract specifies the flat layout.

Hard Gate IV: ``has_class`` / ``has_package`` / ``has_subsystem`` let the
synthesizer skip re-generation when the inputs haven't changed (same hash).

This module also exports ``rollup_confidence``, the pure modal-with-low-floor
function that combines constituent confidence levels (data-model.md §7).
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from code_analyzer.graph.models import (
    ClassSummary,
    FieldConfidence,
    PackageSummary,
    SubsystemSummary,
)

# ---------------------------------------------------------------------------
# rollup_confidence — data-model.md §7 (modal-with-low-floor)
# ---------------------------------------------------------------------------


def rollup_confidence(inputs: list[FieldConfidence]) -> FieldConfidence:
    """Combine a list of ``FieldConfidence`` values into one (modal-with-low-floor).

    Algorithm (data-model.md §7):

    1. Empty list → ``ValueError``.
    2. Count ``n_low``.  If ``n_low / n_total > 0.20`` → return ``LOW``
       (the "low floor" guard: even a modest fraction of low-confidence inputs
       pulls the whole result down).
    3. Find the mode (most-common value among the inputs).
    4. Clear single mode → return it.
    5. ``HIGH`` and ``MEDIUM`` tied → return ``MEDIUM`` (conservative).

    Note: after the 20 % floor check, a tie involving ``LOW`` is impossible,
    because that would require ``n_low / n_total ≤ 0.20`` while ``n_low`` is
    also the maximum count — only feasible when all three counts are equal,
    which requires ``n_low / n_total ≥ 1/3 > 0.20``, so step 2 would have
    already returned ``LOW``.

    Args:
        inputs: non-empty list of ``FieldConfidence`` values to combine.

    Returns:
        The rolled-up ``FieldConfidence``.

    Raises:
        ValueError: *inputs* is empty.
    """
    if not inputs:
        raise ValueError("cannot roll up empty input list")

    n_total = len(inputs)
    n_high = inputs.count(FieldConfidence.HIGH)
    n_medium = inputs.count(FieldConfidence.MEDIUM)
    n_low = inputs.count(FieldConfidence.LOW)

    # Step 2 — low floor
    if n_low / n_total > 0.20:
        return FieldConfidence.LOW

    # Steps 4–5 — mode (LOW cannot win here after step 2)
    if n_high > n_medium:
        return FieldConfidence.HIGH
    if n_medium > n_high:
        return FieldConfidence.MEDIUM
    # HIGH == MEDIUM tie — conservative tie-break
    return FieldConfidence.MEDIUM


# ---------------------------------------------------------------------------
# SummaryStore Protocol  (contracts/content-stores.md §3)
# ---------------------------------------------------------------------------


class SummaryStore(Protocol):
    """Content-addressed store for synthesis summaries (Layer 4 of 4).

    Three typed namespaces keep class, package, and subsystem summaries
    strictly separated.  All ``put_*`` operations are idempotent.

    The synthesizer calls ``has_*`` before generating a summary; a cache hit
    (same ``inputs_hash``) means the inputs haven't changed → skip LLM call
    (Hard Gate IV).
    """

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def put_class(self, inputs_hash: str, summary: ClassSummary) -> str:
        """Store *summary* in the ``class`` namespace keyed by *inputs_hash*.

        Idempotent.  Returns *inputs_hash*.

        Raises:
            ValueError: *inputs_hash* does not match ``summary.inputs_hash``.
        """
        ...

    def put_package(self, inputs_hash: str, summary: PackageSummary) -> str:
        """Store *summary* in the ``package`` namespace keyed by *inputs_hash*.

        Idempotent.  Returns *inputs_hash*.

        Raises:
            ValueError: *inputs_hash* does not match ``summary.inputs_hash``.
        """
        ...

    def put_subsystem(self, inputs_hash: str, summary: SubsystemSummary) -> str:
        """Store *summary* in the ``subsystem`` namespace keyed by *inputs_hash*.

        Idempotent.  Returns *inputs_hash*.

        Raises:
            ValueError: *inputs_hash* does not match ``summary.inputs_hash``.
        """
        ...

    # ------------------------------------------------------------------
    # Read API
    # ------------------------------------------------------------------

    def get_class(self, inputs_hash: str) -> ClassSummary:
        """Return the ``ClassSummary`` at *inputs_hash*.

        Raises:
            KeyError: hash not in the ``class`` namespace.
            pydantic.ValidationError: stored JSON fails re-validation.
        """
        ...

    def get_package(self, inputs_hash: str) -> PackageSummary:
        """Return the ``PackageSummary`` at *inputs_hash*.

        Raises:
            KeyError: hash not in the ``package`` namespace.
            pydantic.ValidationError: stored JSON fails re-validation.
        """
        ...

    def get_subsystem(self, inputs_hash: str) -> SubsystemSummary:
        """Return the ``SubsystemSummary`` at *inputs_hash*.

        Raises:
            KeyError: hash not in the ``subsystem`` namespace.
            pydantic.ValidationError: stored JSON fails re-validation.
        """
        ...

    # ------------------------------------------------------------------
    # Existence
    # ------------------------------------------------------------------

    def has_class(self, inputs_hash: str) -> bool:
        """Return ``True`` if a ``ClassSummary`` with *inputs_hash* is stored."""
        ...

    def has_package(self, inputs_hash: str) -> bool:
        """Return ``True`` if a ``PackageSummary`` with *inputs_hash* is stored."""
        ...

    def has_subsystem(self, inputs_hash: str) -> bool:
        """Return ``True`` if a ``SubsystemSummary`` with *inputs_hash* is stored."""
        ...


# ---------------------------------------------------------------------------
# FilesystemSummaryStore
# ---------------------------------------------------------------------------

_NS_CLASS = "class"
_NS_PACKAGE = "package"
_NS_SUBSYSTEM = "subsystem"


class FilesystemSummaryStore:
    """Filesystem-backed implementation of ``SummaryStore``.

    Files are stored under::

        <output_root>/summaries/{class,package,subsystem}/<inputs_hash>.json

    Each summary type has its own subdirectory (namespace) so that a class
    summary and a package summary with the same ``inputs_hash`` cannot
    overwrite each other (degenerate case, but guaranteed safe).

    Args:
        output_root: root of the output directory tree.  Defaults to
            ``Path("output")``.
    """

    def __init__(self, output_root: Path = Path("output")) -> None:
        self._root = output_root / "summaries"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _path(self, namespace: str, inputs_hash: str) -> Path:
        return self._root / namespace / f"{inputs_hash}.json"

    def _put(
        self, namespace: str, inputs_hash: str, inputs_hash_on_model: str, json_text: str
    ) -> str:
        if inputs_hash != inputs_hash_on_model:
            raise ValueError(
                f"inputs_hash argument {inputs_hash!r} does not match "
                f"summary.inputs_hash {inputs_hash_on_model!r}. "
                "Always derive inputs_hash from the synthesizer's hash computation."
            )
        dest = self._path(namespace, inputs_hash)
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(json_text, encoding="utf-8")
        return inputs_hash

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def put_class(self, inputs_hash: str, summary: ClassSummary) -> str:
        """Store a ``ClassSummary``.  Idempotent."""
        return self._put(
            _NS_CLASS,
            inputs_hash,
            summary.inputs_hash,
            summary.model_dump_json(indent=2),
        )

    def put_package(self, inputs_hash: str, summary: PackageSummary) -> str:
        """Store a ``PackageSummary``.  Idempotent."""
        return self._put(
            _NS_PACKAGE,
            inputs_hash,
            summary.inputs_hash,
            summary.model_dump_json(indent=2),
        )

    def put_subsystem(self, inputs_hash: str, summary: SubsystemSummary) -> str:
        """Store a ``SubsystemSummary``.  Idempotent."""
        return self._put(
            _NS_SUBSYSTEM,
            inputs_hash,
            summary.inputs_hash,
            summary.model_dump_json(indent=2),
        )

    # ------------------------------------------------------------------
    # Read API
    # ------------------------------------------------------------------

    def get_class(self, inputs_hash: str) -> ClassSummary:
        """Deserialize and return a ``ClassSummary``.

        Raises:
            KeyError: hash not found.
            pydantic.ValidationError: stored JSON fails re-validation.
        """
        path = self._path(_NS_CLASS, inputs_hash)
        if not path.exists():
            raise KeyError(f"No ClassSummary with hash {inputs_hash!r}")
        return ClassSummary.model_validate_json(path.read_text(encoding="utf-8"))

    def get_package(self, inputs_hash: str) -> PackageSummary:
        """Deserialize and return a ``PackageSummary``.

        Raises:
            KeyError: hash not found.
            pydantic.ValidationError: stored JSON fails re-validation.
        """
        path = self._path(_NS_PACKAGE, inputs_hash)
        if not path.exists():
            raise KeyError(f"No PackageSummary with hash {inputs_hash!r}")
        return PackageSummary.model_validate_json(path.read_text(encoding="utf-8"))

    def get_subsystem(self, inputs_hash: str) -> SubsystemSummary:
        """Deserialize and return a ``SubsystemSummary``.

        Raises:
            KeyError: hash not found.
            pydantic.ValidationError: stored JSON fails re-validation.
        """
        path = self._path(_NS_SUBSYSTEM, inputs_hash)
        if not path.exists():
            raise KeyError(f"No SubsystemSummary with hash {inputs_hash!r}")
        return SubsystemSummary.model_validate_json(path.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # Existence
    # ------------------------------------------------------------------

    def has_class(self, inputs_hash: str) -> bool:
        return self._path(_NS_CLASS, inputs_hash).exists()

    def has_package(self, inputs_hash: str) -> bool:
        return self._path(_NS_PACKAGE, inputs_hash).exists()

    def has_subsystem(self, inputs_hash: str) -> bool:
        return self._path(_NS_SUBSYSTEM, inputs_hash).exists()

    # ------------------------------------------------------------------
    # Dunder helpers
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return f"FilesystemSummaryStore(root={self._root!r})"
