"""SourceStore — content-addressed storage for Java source files.

Architecture (Constitution Hard Gate I — Layered Storage):
  Layer 2 of 4.  The structural graph carries only ``ClassNode.source_hash``;
  the raw Java text lives here, keyed by SHA-256 of the file's byte content.

Storage layout (contracts/content-stores.md §1):

  output/source/<first-2-hex-chars>/<full-sha256-hash>.java

Files are stored as UTF-8 text.  Non-UTF-8 files are rejected immediately
with ``EncodingError`` (Constitution Principle X — errors are raised, never
silently swallowed).

Both the ``SourceStore`` Protocol and the ``FilesystemSourceStore``
implementation live in this module.  Pipeline code must reference only the
Protocol.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

# ---------------------------------------------------------------------------
# Exception hierarchy
# ---------------------------------------------------------------------------


class SourceStoreError(Exception):
    """Base class for all SourceStore-specific errors."""


class EncodingError(SourceStoreError):
    """Raised when a source file cannot be decoded as UTF-8.

    Java sources must be UTF-8 compliant.  Files that fail decoding are
    rejected with a clear error per Constitution Principle X rather than
    stored with garbage bytes or silently ignored.
    """


# ---------------------------------------------------------------------------
# SourceStore Protocol  (contracts/content-stores.md §1)
# ---------------------------------------------------------------------------


class SourceStore(Protocol):
    """Content-addressed store for Java source files.

    All writes are idempotent — the same file written twice produces one
    stored entry, not two.  Re-running the scanner on unchanged source
    therefore generates zero file-system writes (Hard Gate IV).

    ``source_hash`` is SHA-256 of the raw file bytes in lowercase hex,
    64 characters.  It matches ``ClassNode.source_hash`` in the graph.
    """

    def put_file(self, path: Path) -> str:
        """Read the file at *path*, compute SHA-256 of its bytes, persist
        it in the store, and return the hash.

        Idempotent: if a file with the same hash already exists, nothing
        is written and the existing hash is returned.

        Raises:
            FileNotFoundError: *path* does not exist or is not a file.
            EncodingError: the file is not valid UTF-8.
        """
        ...

    def get_file(self, source_hash: str) -> str:
        """Return the full UTF-8 content of the stored file.

        Raises:
            KeyError: no file with *source_hash* is stored.
        """
        ...

    def get_method_source(
        self,
        source_hash: str,
        start_line: int,
        end_line: int,
    ) -> str:
        """Return the 1-indexed inclusive line slice from the stored file.

        The returned text (with preserved line endings) is the input to
        SHA-256 when computing ``spec_hash`` (data-model.md §3.4 Property A).

        Raises:
            KeyError: no file with *source_hash* is stored.
            ValueError: ``start_line < 1``, ``start_line > end_line``, or
                ``end_line > line_count``.
        """
        ...

    def has(self, source_hash: str) -> bool:
        """Return ``True`` if a file with *source_hash* is stored."""
        ...


# ---------------------------------------------------------------------------
# FilesystemSourceStore
# ---------------------------------------------------------------------------


class FilesystemSourceStore:
    """Filesystem-backed implementation of ``SourceStore``.

    Files are stored under::

        <output_root>/source/<first-2-hex-chars>/<full-hash>.java

    The two-character prefix sub-directory distributes load so that large
    projects don't create a single directory with 100 k entries.

    Args:
        output_root: root of the output directory tree.  Defaults to
            ``Path("output")`` relative to the working directory.  The
            ``source/`` sub-directory is created on demand.
    """

    def __init__(self, output_root: Path = Path("output")) -> None:
        self._root = output_root / "source"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _hash_to_path(self, source_hash: str) -> Path:
        """Return the canonical filesystem path for *source_hash*."""
        return self._root / source_hash[:2] / f"{source_hash}.java"

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def put_file(self, path: Path) -> str:
        """Read, validate, hash, and store *path*.  Idempotent.

        Raises:
            FileNotFoundError: *path* does not exist.
            EncodingError: *path* is not valid UTF-8.
        """
        if not path.exists():
            raise FileNotFoundError(f"Source file not found: {path}")

        raw_bytes = path.read_bytes()

        # Validate UTF-8 eagerly so that malformed files never enter the store.
        try:
            content = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EncodingError(
                f"Source file {path} is not valid UTF-8: {exc}"
            ) from exc

        source_hash = hashlib.sha256(raw_bytes).hexdigest()
        dest = self._hash_to_path(source_hash)

        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

        return source_hash

    # ------------------------------------------------------------------
    # Read API
    # ------------------------------------------------------------------

    def get_file(self, source_hash: str) -> str:
        """Return the full UTF-8 content of the stored file.

        Raises:
            KeyError: no file with *source_hash* exists.
        """
        path = self._hash_to_path(source_hash)
        if not path.exists():
            raise KeyError(f"No source file with hash {source_hash!r}")
        return path.read_text(encoding="utf-8")

    def get_method_source(
        self,
        source_hash: str,
        start_line: int,
        end_line: int,
    ) -> str:
        """Return the 1-indexed inclusive line slice from the stored file.

        Line endings are preserved so the returned text is byte-faithful —
        suitable as direct input to ``hashlib.sha256`` for ``spec_hash``
        computation (data-model.md §3.4 Property A).

        Raises:
            KeyError: *source_hash* not in store (propagated from get_file).
            ValueError: line range out of bounds.
        """
        content = self.get_file(source_hash)  # raises KeyError if absent

        lines = content.splitlines(keepends=True)
        line_count = len(lines)

        if start_line < 1:
            raise ValueError(
                f"start_line must be >= 1; got {start_line}"
            )
        if start_line > end_line:
            raise ValueError(
                f"start_line ({start_line}) must be <= end_line ({end_line})"
            )
        if end_line > line_count:
            raise ValueError(
                f"end_line ({end_line}) exceeds file line_count ({line_count})"
            )

        return "".join(lines[start_line - 1 : end_line])

    def has(self, source_hash: str) -> bool:
        """Return ``True`` if *source_hash* is present in storage."""
        return self._hash_to_path(source_hash).exists()

    # ------------------------------------------------------------------
    # Dunder helpers
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return f"FilesystemSourceStore(root={self._root!r})"
