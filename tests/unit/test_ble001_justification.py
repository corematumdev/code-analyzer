"""Linting test: every ``# noqa: BLE001`` must have an inline justification.

Constitution Principle X — Error Transparency: ``BLE001`` (blind except) is
banned by the ruff BLE rule.  The only way to legitimately suppress it is to
write:

    except Exception as exc:  # noqa: BLE001 -- <reason>

The ``-- <reason>`` part is mandatory.  This test AST-scans every ``*.py``
file under ``src/`` and fails if any ``# noqa: BLE001`` line is missing the
justification text.

Obligations (tasks.md T111):
  - BLE rule already enabled in pyproject.toml ``[tool.ruff.lint] select``.
  - This test enforces the justification-comment convention programmatically.
  - New suppressions without a reason string will be caught by this test
    immediately, without needing to run ruff in CI.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_SRC_ROOT = Path(__file__).parent.parent.parent / "src"

# Pattern that matches a BLE001 suppression WITH a justification comment.
# Accepted forms:
#   # noqa: BLE001 -- reason text
#   # noqa: BLE001  --  reason text   (extra spaces OK)
#   # noqa: BLE001, XXXX -- reason text  (combined noqa with justification)
_JUSTIFIED_RE = re.compile(r"#\s*noqa:[^#]*BLE001[^#]*--\s*\S")

# Pattern that matches ANY BLE001 suppression (with or without justification).
_ANY_BLE001_RE = re.compile(r"#\s*noqa:[^#]*BLE001")


def _collect_violations() -> list[tuple[Path, int, str]]:
    """Return (file, line_number, line_content) for every unjustified BLE001."""
    violations: list[tuple[Path, int, str]] = []
    for py_file in sorted(_SRC_ROOT.rglob("*.py")):
        for lineno, line in enumerate(
            py_file.read_text(encoding="utf-8", errors="replace").splitlines(),
            start=1,
        ):
            if _ANY_BLE001_RE.search(line) and not _JUSTIFIED_RE.search(line):
                violations.append((py_file, lineno, line.rstrip()))
    return violations


def test_ble001_suppressions_have_justification() -> None:
    """Every ``# noqa: BLE001`` in src/ must include a ``-- reason`` string.

    If this test fails, add an inline justification after the noqa tag:

        except Exception as exc:  # noqa: BLE001 -- CLI top-level handler; exits gracefully
    """
    violations = _collect_violations()
    if not violations:
        return

    msg_lines = [
        f"Found {len(violations)} BLE001 suppression(s) without inline justification.",
        "",
        "Fix: add '-- <reason>' after '# noqa: BLE001', e.g.:",
        "    except Exception as exc:  # noqa: BLE001 -- CLI handler; converts to exit(1)",
        "",
    ]
    for path, lineno, line in violations:
        rel = path.relative_to(_SRC_ROOT)
        msg_lines.append(f"  {rel}:{lineno}  {line}")

    pytest.fail("\n".join(msg_lines))
