"""Maven compile orchestration for the scanner stage.

``compile_modules`` invokes ``mvn compile`` per non-aggregator module and
returns a :class:`CompileResult` for each.  Failures are recorded on the
result, not raised — the scanner continues with other modules per
Constitution Principle X (surface failures loudly; do not abort the run).

Aggregator modules (``packaging="pom"``) are skipped silently — Maven
aggregators have no source code to compile.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from code_analyzer.logging_events import (
    EVENT_SCAN_MODULE_COMPILE_FAILED,
    EVENT_SCAN_MODULE_COMPILE_FINISHED,
    EVENT_SCAN_MODULE_COMPILE_STARTED,
)
from code_analyzer.scanner.maven import MavenBinaryNotFoundError

if TYPE_CHECKING:
    from code_analyzer.graph.models import ModuleNode

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Value objects
# ---------------------------------------------------------------------------


@dataclass
class CompileResult:
    """Outcome of compiling one Maven module.

    Attributes
    ----------
    module:
        The :class:`~code_analyzer.graph.models.ModuleNode` that was
        (attempted to be) compiled.
    succeeded:
        ``True`` if ``mvn compile`` exited with code 0.
    output:
        Combined stdout + stderr from ``mvn compile`` (trimmed).
        Contains the full Maven build log which is useful for the
        verification report's "Compile failures" section.
    duration_ms:
        Wall-clock time for the compile invocation, in milliseconds.
    """

    module: ModuleNode
    succeeded: bool
    output: str
    duration_ms: int


# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------


def _compile_one(
    module: ModuleNode,
    project_path: Path,
    timeout_seconds: int,
) -> CompileResult:
    """Compile a single non-aggregator module.

    Invokes::

        mvn compile -pl <relative_path> --also-make -q

    from *project_path*.  ``--also-make`` ensures upstream sibling
    dependencies are built first if needed.

    Raises
    ------
    MavenBinaryNotFoundError
        If ``mvn`` is not on PATH (propagated to the caller).
    """
    start = time.monotonic()

    logger.info(
        EVENT_SCAN_MODULE_COMPILE_STARTED,
        module_id=module.id,
        relative_path=module.relative_path,
    )

    try:
        result = subprocess.run(  # noqa: S603
            [
                "mvn",
                "compile",
                "-pl",
                module.relative_path,
                "--also-make",
            ],
            capture_output=True,
            text=True,
            cwd=project_path,
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError:
        raise MavenBinaryNotFoundError(
            "Maven binary 'mvn' not found on PATH. "
            "Install Maven (e.g. 'brew install maven' on macOS) and re-run."
        ) from None
    except subprocess.TimeoutExpired:
        duration_ms = int((time.monotonic() - start) * 1000)
        error_msg = (
            f"mvn compile timed out after {timeout_seconds}s "
            f"for module {module.id}"
        )
        logger.warning(
            EVENT_SCAN_MODULE_COMPILE_FAILED,
            module_id=module.id,
            reason="timeout",
            timeout_seconds=timeout_seconds,
        )
        return CompileResult(
            module=module,
            succeeded=False,
            output=error_msg,
            duration_ms=duration_ms,
        )

    duration_ms = int((time.monotonic() - start) * 1000)
    combined_output = (result.stdout + result.stderr).strip()

    if result.returncode == 0:
        logger.info(
            EVENT_SCAN_MODULE_COMPILE_FINISHED,
            module_id=module.id,
            duration_ms=duration_ms,
        )
    else:
        logger.warning(
            EVENT_SCAN_MODULE_COMPILE_FAILED,
            module_id=module.id,
            returncode=result.returncode,
            duration_ms=duration_ms,
            output_tail=combined_output[-400:],
        )

    return CompileResult(
        module=module,
        succeeded=result.returncode == 0,
        output=combined_output,
        duration_ms=duration_ms,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def compile_modules(
    modules: list[ModuleNode],
    project_path: Path,
    *,
    timeout_seconds: int = 60,
) -> list[CompileResult]:
    """Invoke ``mvn compile`` for each non-aggregator module in *modules*.

    Aggregator modules (``packaging="pom"``) are skipped silently — they
    contain no source code to compile per FR-018.

    Compile failures are captured in the returned :class:`CompileResult`
    objects (``succeeded=False``, ``output`` contains the Maven log) rather
    than raised as exceptions.  The caller (the scanner orchestrator) decides
    whether to abort or continue based on the results.

    Args:
        modules: List of :class:`~code_analyzer.graph.models.ModuleNode`
            instances, typically from :func:`~code_analyzer.scanner.maven.discover_reactor`.
        project_path: Absolute path to the Maven project root (the directory
            containing the root ``pom.xml``).
        timeout_seconds: Per-module compile timeout in seconds.

    Returns:
        A list of :class:`CompileResult` instances, one per non-aggregator
        module.  Aggregator modules (``packaging="pom"``) are not included.

    Raises:
        MavenBinaryNotFoundError:
            If ``mvn`` is not on PATH.  This is a setup error that prevents
            any compilation; the caller should abort the scan.
    """
    results: list[CompileResult] = []
    for module in modules:
        if module.packaging == "pom":
            # Aggregator modules have no source to compile.
            continue
        results.append(_compile_one(module, project_path, timeout_seconds))
    return results
