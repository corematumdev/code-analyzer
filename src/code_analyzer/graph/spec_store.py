"""SpecStore — content-addressed storage for MethodSpec objects.

Architecture (Constitution Hard Gate I — Layered Storage):
  Layer 3 of 4.  The structural graph carries only ``MethodNode.spec_hash``;
  the ``MethodSpec`` object produced by the enricher lives here, keyed by
  SHA-256 of the method's source bytes.

Storage layout (contracts/content-stores.md §2):

  output/specs/<first-2-hex-chars>/<full-sha256-hash>.json

``MethodSpec`` instances are serialized via ``model_dump_json(indent=2)``
(human-readable, deterministic Pydantic JSON) and deserialized via
``model_validate_json``.

Hard Gate IV: re-running the enricher on unchanged source checks
``has(spec_hash)`` and skips the LLM call when the cache is warm.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from code_analyzer.graph.models import MethodSpec

if TYPE_CHECKING:
    from collections.abc import Iterator


# ---------------------------------------------------------------------------
# SpecStore Protocol  (contracts/content-stores.md §2)
# ---------------------------------------------------------------------------


class SpecStore(Protocol):
    """Content-addressed store for ``MethodSpec`` objects.

    All writes are idempotent — the same spec stored twice produces one
    JSON file.  This is the cache layer that makes Hard Gate IV work:
    re-running enrichment on unchanged source bytes hits ``has(spec_hash)``
    and never calls the LLM.

    ``spec_hash`` is SHA-256 of the method's source bytes (in lowercase hex,
    64 characters), computed from ``SourceStore.get_method_source`` before
    calling ``put``.
    """

    def put(self, spec_hash: str, spec: MethodSpec) -> str:
        """Store *spec* keyed by *spec_hash*.  Idempotent.

        Returns *spec_hash* for convenience (allows chaining with
        ``update_node``).

        Raises:
            ValueError: *spec_hash* does not equal ``spec.spec_hash``.
                This consistency check prevents mis-keyed cache entries.
        """
        ...

    def get(self, spec_hash: str) -> MethodSpec:
        """Retrieve the ``MethodSpec`` stored at *spec_hash*.

        Raises:
            KeyError: no spec with *spec_hash* is stored.
            pydantic.ValidationError: the stored JSON fails Pydantic
                re-validation (indicates a corrupt or tampered file).
        """
        ...

    def has(self, spec_hash: str) -> bool:
        """Return ``True`` if a spec with *spec_hash* is stored."""
        ...

    def all_hashes(self) -> Iterator[str]:
        """Iterate over every stored spec_hash.

        Used by the standalone audit command and by the verification report
        to enumerate all cached specs without loading them.  Order is
        unspecified.
        """
        ...


# ---------------------------------------------------------------------------
# FilesystemSpecStore
# ---------------------------------------------------------------------------


class FilesystemSpecStore:
    """Filesystem-backed implementation of ``SpecStore``.

    Files are stored under::

        <output_root>/specs/<first-2-hex-chars>/<full-hash>.json

    The two-character prefix distributes files across sub-directories so
    that large projects (with tens of thousands of methods) don't exhaust
    directory entry limits.

    Args:
        output_root: root of the output directory tree.  Defaults to
            ``Path("output")`` relative to the working directory.  The
            ``specs/`` sub-directory is created on demand.
    """

    def __init__(self, output_root: Path = Path("output")) -> None:
        self._root = output_root / "specs"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _hash_to_path(self, spec_hash: str) -> Path:
        """Return the canonical path for *spec_hash*."""
        return self._root / spec_hash[:2] / f"{spec_hash}.json"

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def put(self, spec_hash: str, spec: MethodSpec) -> str:
        """Serialize and store *spec*.  Idempotent.

        Validates that *spec_hash* matches ``spec.spec_hash`` so that the
        cache key is always the cryptographic hash of the method source
        bytes — never an arbitrary caller-supplied string.

        Raises:
            ValueError: *spec_hash* does not match ``spec.spec_hash``.
        """
        if spec_hash != spec.spec_hash:
            raise ValueError(
                f"spec_hash argument {spec_hash!r} does not match "
                f"spec.spec_hash {spec.spec_hash!r}. "
                "Derive spec_hash from SourceStore.get_method_source."
            )
        dest = self._hash_to_path(spec_hash)
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(spec.model_dump_json(indent=2), encoding="utf-8")
        return spec_hash

    # ------------------------------------------------------------------
    # Read API
    # ------------------------------------------------------------------

    def get(self, spec_hash: str) -> MethodSpec:
        """Deserialize and return the stored ``MethodSpec``.

        Raises:
            KeyError: *spec_hash* not in store.
            pydantic.ValidationError: stored JSON fails re-validation.
        """
        path = self._hash_to_path(spec_hash)
        if not path.exists():
            raise KeyError(f"No MethodSpec with hash {spec_hash!r}")
        return MethodSpec.model_validate_json(path.read_text(encoding="utf-8"))

    def has(self, spec_hash: str) -> bool:
        """Return ``True`` if *spec_hash* is present in storage."""
        return self._hash_to_path(spec_hash).exists()

    def all_hashes(self) -> Iterator[str]:
        """Yield every spec_hash present in storage.

        Scans the two-level directory tree; yields the stem (hash) of each
        ``.json`` file found.  Returns immediately if the root does not yet
        exist (empty store).
        """
        if not self._root.exists():
            return
        for prefix_dir in sorted(self._root.iterdir()):
            if prefix_dir.is_dir():
                for json_file in sorted(prefix_dir.glob("*.json")):
                    yield json_file.stem

    # ------------------------------------------------------------------
    # Dunder helpers
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return f"FilesystemSpecStore(root={self._root!r})"
