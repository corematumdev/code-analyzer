"""Structured logging configuration for code-analyzer.

Call :func:`configure_logging` exactly once at process start (in the CLI layer).
After that, every module obtains a bound logger via::

    import structlog
    logger = structlog.get_logger(__name__)

and emits events using the closed event-key namespace in
:mod:`code_analyzer.logging_events`.

Two outputs are produced simultaneously:
  * **JSON file** — ``output/logs/run-<ISO>.log.jsonl``, one JSON object per line.
    This file is the source of truth for the ``cost`` command and any downstream log
    analysis.
  * **Rich console** — human-readable coloured output to stderr.  Colours are
    disabled automatically when stderr is not a TTY (CI, pipe).

Run-scoped context (run_id, project path, active stage) is stored via
``structlog.contextvars`` so every log line in a run carries these fields without
callers having to pass them explicitly.  Set them with::

    from structlog.contextvars import bind_contextvars, clear_contextvars
    bind_contextvars(run_id="abc123", project="/path/to/project")
    # ... pipeline work ...
    clear_contextvars()
"""

from __future__ import annotations

import logging
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import structlog
from structlog.stdlib import ProcessorFormatter

# ---------------------------------------------------------------------------
# Shared processor chain
# ---------------------------------------------------------------------------
# These processors run on EVERY log record — both structlog-native events and
# records emitted by third-party libraries that use the stdlib logging module.
_SHARED_PROCESSORS: list[structlog.types.Processor] = [
    # Inject any run-scoped contextvars (run_id, project, stage) into the event dict.
    structlog.contextvars.merge_contextvars,
    # Add the log level string ("info", "warning", …).
    structlog.stdlib.add_log_level,
    # Add the logger name (module path) as the "logger" key.
    structlog.stdlib.add_logger_name,
    # ISO-8601 UTC timestamp on every event.
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    # Render exception info as a structured dict rather than a formatted string.
    structlog.processors.format_exc_info,
    # Render stack info when present.
    structlog.processors.StackInfoRenderer(),
]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def configure_logging(
    level: str = "INFO",
    output_dir: Path = Path("output"),
) -> Path:
    """Set up structlog with a JSON file sink and a Rich console sink.

    Must be called exactly once before any logger is used.  Subsequent calls
    are idempotent (they replace existing handlers but do not duplicate them).

    Args:
        level: Log level name — ``"DEBUG"``, ``"INFO"``, ``"WARNING"``, etc.
            Passed verbatim to :func:`logging.getLevelName`.
        output_dir: Root output directory.  The log file is written to
            ``<output_dir>/logs/run-<UTC-ISO>.log.jsonl``.

    Returns:
        The absolute path to the log file created for this run.
    """
    log_dir = output_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    log_file = (log_dir / f"run-{run_ts}.log.jsonl").resolve()

    numeric_level = logging.getLevelName(level.upper())
    if not isinstance(numeric_level, int):
        numeric_level = logging.INFO

    # Remove all existing handlers from the root logger so repeated calls
    # during tests don't accumulate duplicate handlers.
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(numeric_level)

    # File handler — JSON, one object per line.
    file_handler = logging.FileHandler(str(log_file), encoding="utf-8")
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(
        ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(),
            foreign_pre_chain=_SHARED_PROCESSORS,
        )
    )
    root.addHandler(file_handler)

    # Console handler — Rich human-readable output to stderr.
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(
        ProcessorFormatter(
            processor=structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty()),
            foreign_pre_chain=_SHARED_PROCESSORS,
        )
    )
    root.addHandler(console_handler)

    # Configure structlog to route through stdlib so both sinks receive all events.
    structlog.configure(
        processors=_SHARED_PROCESSORS
        + [
            # Wrap the event dict so it can be handed off to ProcessorFormatter above.
            ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    return log_file


def new_run_id() -> str:
    """Return a fresh short UUID string suitable for use as a run identifier.

    Usage::

        from structlog.contextvars import bind_contextvars
        bind_contextvars(run_id=new_run_id(), project=str(project_path))
    """
    return uuid.uuid4().hex[:12]
