"""Filesystem output helpers for the synthesis stage (T093).

All functions that write Markdown documents from synthesis to disk live here.
They are collected into a single module to:

- Centralise the safe-coordinate encoding rule (``:`→``--``).
- Enforce atomic writes so a crash mid-write never leaves a truncated file on
  disk.  Atomic writes are implemented via the write-to-temp-then-rename
  pattern: ``Path.write_text`` on a ``.tmp`` sibling, then ``os.replace`` which
  is atomic on POSIX and near-atomic on Windows.
- Provide a single ``write_markdown_with_hash`` helper that writes a Markdown
  document and its ``.hash`` sidecar in one call (used by module docs and the
  system overview).

Contract reference: ``contracts/synthesizer.md`` §Writer sub-module.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def safe_coordinate(module_id: str) -> str:
    """Return a filesystem-safe encoding of *module_id*.

    Maven coordinates contain ``:`` characters (e.g.
    ``com.example:my-module``) which are not valid on some filesystems and
    make paths harder to handle in shell scripts.  This function replaces
    every ``:`` with ``--`` so the coordinate can be used as a directory name.

    Examples::

        safe_coordinate("com.example:my-module")
        # → "com.example--my-module"

        safe_coordinate("com.example:parent:1.0")
        # → "com.example--parent--1.0"

    Args:
        module_id: Maven / Gradle coordinate string.

    Returns:
        A string safe for use as a directory or file-name component.
    """
    return module_id.replace(":", "--")


def ensure_dir(path: Path) -> None:
    """Create *path* and all intermediate parents if they do not exist.

    Equivalent to ``mkdir -p``.  This is a thin wrapper around
    ``Path.mkdir`` kept here so callers don't need to remember the
    ``parents=True, exist_ok=True`` flags.

    Args:
        path: directory to create.
    """
    path.mkdir(parents=True, exist_ok=True)


def write_markdown_atomic(path: Path, content: str) -> None:
    """Write *content* to *path* atomically (write-then-rename).

    Writes to ``<path>.tmp`` first, then calls ``os.replace`` to rename it
    to ``path``.  ``os.replace`` is atomic on POSIX: readers see either the
    old file or the new file, never a partially-written version.

    The parent directory must already exist (call :func:`ensure_dir` first).

    Args:
        path: destination file path (e.g. ``output/docs/modules/…/architecture.md``).
        content: UTF-8 text to write.
    """
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        # Best-effort cleanup on error; ignore if the tmp file doesn't exist.
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


def write_markdown_with_hash(
    doc_path: Path,
    hash_path: Path,
    content: str,
    hash_value: str,
) -> None:
    """Write a Markdown document and its ``.hash`` sidecar atomically.

    Both files are written atomically (see :func:`write_markdown_atomic`).
    The sidecar is written *after* the main document so that a crash between
    the two writes leaves the sidecar absent — which is interpreted as a cache
    miss on the next run, triggering a safe regeneration.

    Args:
        doc_path: path for the Markdown document
            (e.g. ``output/docs/modules/…/architecture.md``).
        hash_path: path for the hash sidecar
            (e.g. ``output/docs/modules/…/architecture.md.hash``).
        content: UTF-8 Markdown text.
        hash_value: hex SHA-256 ``inputs_hash`` string.
    """
    write_markdown_atomic(doc_path, content)
    write_markdown_atomic(hash_path, hash_value)
