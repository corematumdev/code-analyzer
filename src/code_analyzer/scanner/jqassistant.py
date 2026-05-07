"""jQAssistant subprocess integration — single integration point for Constitution Principle VIII.

``JqassistantSession`` owns the full lifecycle of one jQAssistant scan:

1. **On-disk embedded store** — each ``jqassistant scan`` subprocess writes
   facts to a shared ``file:`` URI under a temporary workspace directory
   (jQAssistant 2.9+ cannot reliably open a *remote* Bolt connection from a
   separate ``scan`` JVM to another long-running ``server`` process on the
   same port; the official pattern is ``file:`` accumulation, then Bolt for
   read access).

2. **Per-module scan** — ``subprocess.run`` invokes ``jqassistant scan -f …``
   with ``-Djqassistant.store.uri=file:<workspace>/jqassistant/store`` so all
   modules accumulate into one store.

3. **Query phase** — lazily starts ``jqassistant server`` bound to the same
   ``file:`` store with Bolt enabled, waits until ``bolt://127.0.0.1:<port>``
   accepts connections, then runs Cypher via the ``neo4j`` Python driver.

4. **Shutdown** — terminates the server process (if started), closes the
   driver, and deletes the temporary workspace.

No other module in the analyzer talks to jQAssistant directly.

**jQAssistant 2.x CLI notes**

jQAssistant 2.x uses system-property flags (``-D``) instead of the 1.x CLI
options ``--bolt-port`` / ``--store-uri``.

  Per-module scan (``subprocess.run``, returns quickly)::

      jqassistant.sh scan -f <classes_dir> \\
          -Djqassistant.store.uri=file:<abs-path>/jqassistant/store

  Server start for queries only (``Popen``, kept alive until ``__exit__``).
  Do **not** pass ``-Djqassistant.server.daemon=true``: with daemon mode the
  embedded Bolt connector never reliably listens on the configured port, so
  TCP readiness would time out.  ``stdin=subprocess.PIPE`` avoids accidental
  stdin-EOF when the parent has no TTY (e.g. some IDE / CI runners)::

      jqassistant.sh server \\
          -Djqassistant.store.uri=file:<same-path>/jqassistant/store \\
          -Djqassistant.store.embedded.connector-enabled=true \\
          -Djqassistant.store.embedded.bolt-port=<port>
"""

from __future__ import annotations

import contextlib
import shutil
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import neo4j
import structlog

from code_analyzer.logging_events import (
    EVENT_ERROR_SCAN_CYPHER_QUERY,
    EVENT_ERROR_SCAN_JQASSISTANT,
    EVENT_SCAN_MODULE_JQASSISTANT_FINISHED,
    EVENT_SCAN_MODULE_JQASSISTANT_STARTED,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from code_analyzer.config import JqassistantConfig
    from code_analyzer.graph.models import ModuleNode

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class JqassistantBinaryNotFoundError(RuntimeError):
    """Raised when the jQAssistant CLI binary cannot be located."""


class JqassistantServerError(RuntimeError):
    """Raised when the embedded jQAssistant Neo4j server fails to start or stop."""


class JqassistantQueryError(RuntimeError):
    """Raised when a Cypher query fails with a syntax or runtime error."""


# ---------------------------------------------------------------------------
# Value objects
# ---------------------------------------------------------------------------


@dataclass
class ScanResult:
    """Outcome of scanning one Maven module with jQAssistant."""

    module_id: str
    classes_scanned: int
    methods_discovered: int
    duration_ms: int
    succeeded: bool
    error: str | None  # populated when succeeded == False


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


class JqassistantSession:
    """Manages a single jQAssistant scan session with a shared on-disk store.

    Used as a context manager.  ``__enter__`` allocates a temporary workspace
    and a ``file:`` store URI; ``scan_module`` runs ``jqassistant scan`` with
    that URI so facts accumulate across modules.  The Bolt server is started
    lazily on the first ``query()`` call, bound to the same store, then torn
    down in ``__exit__``.

    Args:
        config: jQAssistant settings (binary name, timeouts, database).
        _driver_factory: Optional injectable factory for the Neo4j driver,
            used in unit tests to supply a mock without a real Bolt server.
    """

    def __init__(
        self,
        config: JqassistantConfig,
        *,
        _driver_factory: Callable[[str], neo4j.Driver] | None = None,
    ) -> None:
        self._config = config
        self._driver_factory: Callable[[str], neo4j.Driver] = (
            _driver_factory if _driver_factory is not None else neo4j.GraphDatabase.driver
        )
        self._workdir: tempfile.TemporaryDirectory[str] | None = None
        self._store_path: Path | None = None
        self._store_uri: str | None = None
        self._port: int | None = None
        self._bolt_uri: str | None = None
        self._driver: neo4j.Driver | None = None
        self._server_process: subprocess.Popen[bytes] | None = None

    # ------------------------------------------------------------------
    # Context-manager lifecycle
    # ------------------------------------------------------------------

    def __enter__(self) -> JqassistantSession:
        """Create a temp workspace and shared ``file:`` store path (no server yet)."""
        self._workdir = tempfile.TemporaryDirectory(prefix="code-analyzer-jqa-")
        root = Path(self._workdir.name)
        self._store_path = root / "jqassistant" / "store"
        self._store_path.mkdir(parents=True, exist_ok=True)
        self._store_uri = f"file:{self._store_path.resolve()}"

        logger.info(
            EVENT_SCAN_MODULE_JQASSISTANT_STARTED,
            store_uri=self._store_uri,
            binary=self._config.binary_name,
        )
        return self

    def __exit__(self, *args: object) -> None:
        """Stop the embedded server (if started) and remove the workspace."""
        self._close_driver_and_stop_server()

        if self._workdir is not None:
            with contextlib.suppress(Exception):  # noqa: BLE001 -- tempdir cleanup is best-effort; failure is non-fatal
                self._workdir.cleanup()
            self._workdir = None
        self._store_path = None
        self._store_uri = None

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    def scan_module(self, module: ModuleNode, classes_dir: Path) -> ScanResult:
        """Invoke ``jqassistant scan`` against *classes_dir*.

        The scan directs its output to the shared on-disk ``file:`` store held
        by this session, so facts accumulate across module calls without resetting.

        Returns a :class:`ScanResult` with ``succeeded=False`` on failure
        instead of raising — the caller decides whether to abort or continue.
        """
        if self._store_uri is None:
            msg = "JqassistantSession must be used as a context manager (__enter__ not called)"
            raise RuntimeError(msg)

        start = time.monotonic()

        # Pre-check: report a clean failure if the classes directory is absent.
        if not classes_dir.exists():
            duration_ms = int((time.monotonic() - start) * 1000)
            logger.warning(
                EVENT_ERROR_SCAN_JQASSISTANT,
                module_id=module.id,
                error=f"classes_dir does not exist: {classes_dir}",
            )
            return ScanResult(
                module_id=module.id,
                classes_scanned=0,
                methods_discovered=0,
                duration_ms=duration_ms,
                succeeded=False,
                error=f"classes_dir does not exist: {classes_dir}",
            )

        logger.info(
            EVENT_SCAN_MODULE_JQASSISTANT_STARTED,
            module_id=module.id,
            classes_dir=str(classes_dir),
        )

        # jQAssistant 2.x: accumulate into the shared on-disk store (see module docstring).
        # The "java:classpath::" scope prefix is required so the Java plugin parses the
        # .class files as bytecode and creates :Type/:Method nodes instead of plain
        # :File/:Directory filesystem nodes.
        try:
            result = subprocess.run(  # noqa: S603
                [
                    self._config.binary_name,
                    "scan",
                    "-f",
                    f"java:classpath::{classes_dir}",
                    f"-Djqassistant.store.uri={self._store_uri}",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=self._config.scan_timeout_seconds,
            )
        except FileNotFoundError as exc:
            duration_ms = int((time.monotonic() - start) * 1000)
            return ScanResult(
                module_id=module.id,
                classes_scanned=0,
                methods_discovered=0,
                duration_ms=duration_ms,
                succeeded=False,
                error=str(exc),
            )
        except subprocess.TimeoutExpired:
            duration_ms = int((time.monotonic() - start) * 1000)
            return ScanResult(
                module_id=module.id,
                classes_scanned=0,
                methods_discovered=0,
                duration_ms=duration_ms,
                succeeded=False,
                error=f"Scan timed out after {self._config.scan_timeout_seconds}s",
            )

        duration_ms = int((time.monotonic() - start) * 1000)

        if result.returncode != 0:
            error_msg = (result.stderr or result.stdout or "Unknown scan failure").strip()
            logger.warning(
                EVENT_ERROR_SCAN_JQASSISTANT,
                module_id=module.id,
                returncode=result.returncode,
                error=error_msg,
            )
            return ScanResult(
                module_id=module.id,
                classes_scanned=0,
                methods_discovered=0,
                duration_ms=duration_ms,
                succeeded=False,
                error=error_msg,
            )

        logger.info(
            EVENT_SCAN_MODULE_JQASSISTANT_FINISHED,
            module_id=module.id,
            duration_ms=duration_ms,
        )
        # classes_scanned / methods_discovered are populated by the translator
        # after the query phase — we cannot reliably extract them from
        # jQAssistant stdout without parsing proprietary log lines.
        return ScanResult(
            module_id=module.id,
            classes_scanned=0,
            methods_discovered=0,
            duration_ms=duration_ms,
            succeeded=True,
            error=None,
        )

    def query(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        """Run a Cypher query against the accumulated embedded store.

        Args:
            cypher: The Cypher query string.
            **params: Named parameters interpolated into the query.

        Returns:
            A list of record dicts mapping column name → value.

        Raises:
            JqassistantQueryError: On Cypher syntax error or runtime error.
        """
        self._ensure_query_server()
        assert self._driver is not None  # noqa: S101

        with self._driver.session(database=self._config.database) as session:
            try:
                result = session.run(cypher, **params)
                return [dict(record) for record in result]
            except neo4j.exceptions.CypherSyntaxError as exc:
                raise JqassistantQueryError(
                    f"Cypher syntax error: {exc}"
                ) from exc
            except neo4j.exceptions.ClientError as exc:
                raise JqassistantQueryError(
                    f"Cypher query failed: {exc}"
                ) from exc
            except Exception as exc:  # noqa: BLE001 -- unknown Neo4j driver errors are re-raised as JqassistantQueryError
                logger.error(
                    EVENT_ERROR_SCAN_CYPHER_QUERY,
                    error=str(exc),
                    cypher=cypher[:200],
                )
                raise JqassistantQueryError(f"Query failed: {exc}") from exc

    def reset_store(self) -> None:
        """Remove accumulated facts from the on-disk store (filesystem reset).

        Called when the user passes ``--reset`` before any module scans.
        If a query server was already running, it is stopped first so the store
        files are not locked.
        """
        if self._store_uri is None:
            msg = "JqassistantSession must be used as a context manager (__enter__ not called)"
            raise RuntimeError(msg)

        self._close_driver_and_stop_server()

        assert self._store_path is not None  # noqa: S101
        jq_root = self._store_path.parent
        if jq_root.exists():
            shutil.rmtree(jq_root)
        jq_root.mkdir(parents=True, exist_ok=True)
        self._store_path.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _close_driver_and_stop_server(self) -> None:
        """Release Bolt driver and stop the jQAssistant server process if any."""
        if self._driver is not None:
            with contextlib.suppress(Exception):  # noqa: BLE001 -- driver close is best-effort during teardown
                self._driver.close()
            self._driver = None

        if self._server_process is not None:
            proc = self._server_process
            self._server_process = None
            if proc.stdin is not None:
                with contextlib.suppress(Exception):  # noqa: BLE001 -- stdin close is best-effort during process teardown
                    proc.stdin.close()
            try:
                proc.terminate()
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                logger.warning(
                    EVENT_ERROR_SCAN_JQASSISTANT,
                    warning="jQAssistant server did not stop within 15s; sending SIGKILL",
                )
                proc.kill()
                with contextlib.suppress(Exception):  # noqa: BLE001 -- post-SIGKILL wait is best-effort; process may already be gone
                    proc.wait(timeout=5)
            except Exception as exc:  # noqa: BLE001 -- terminate/wait can raise OS-level errors; logged and swallowed during teardown
                logger.warning(
                    EVENT_ERROR_SCAN_JQASSISTANT,
                    warning="Error terminating jQAssistant server process",
                    error=str(exc),
                )

        self._port = None
        self._bolt_uri = None

    def _ensure_query_server(self) -> None:
        """Start the embedded Bolt server on the file store if not already running."""
        if self._driver is not None:
            return
        if self._store_uri is None:
            msg = "JqassistantSession must be used as a context manager (__enter__ not called)"
            raise RuntimeError(msg)

        self._port = _allocate_free_port()
        self._bolt_uri = f"bolt://127.0.0.1:{self._port}"

        # Launch server bound to the accumulated file store; Bolt for Python driver only.
        try:
            self._server_process = subprocess.Popen(  # noqa: S603
                [
                    self._config.binary_name,
                    "server",
                    f"-Djqassistant.store.uri={self._store_uri}",
                    "-Djqassistant.store.embedded.connector-enabled=true",
                    f"-Djqassistant.store.embedded.bolt-port={self._port}",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            msg = (
                f"jQAssistant binary '{self._config.binary_name}' not found on PATH. "
                "Install jQAssistant (e.g. at ~/tools/jqassistant) and ensure "
                "the bin/ directory is on your PATH."
            )
            raise JqassistantBinaryNotFoundError(msg) from None

        deadline = time.monotonic() + self._config.server_start_timeout_seconds

        time.sleep(0.3)
        if self._server_process.poll() is not None:
            rc = self._server_process.returncode
            self._server_process = None
            self._port = None
            self._bolt_uri = None
            raise JqassistantServerError(
                f"jQAssistant embedded server exited immediately (exit {rc}). "
                "Server logs are discarded (stdout/stderr to DEVNULL); re-run "
                "with `jqassistant server` manually for diagnostics."
            )

        self._wait_for_tcp_ready(deadline)
        assert self._bolt_uri is not None  # noqa: S101
        self._driver = self._driver_factory(self._bolt_uri)
        self._wait_for_bolt_ready(self._driver, deadline)

    def _wait_for_tcp_ready(self, deadline: float) -> None:
        """Poll until the Bolt TCP port accepts connections (not yet Bolt-ready)."""
        assert self._port is not None  # noqa: S101
        while time.monotonic() < deadline:
            if self._server_process is not None and self._server_process.poll() is not None:
                rc = self._server_process.returncode
                raise JqassistantServerError(
                    f"jQAssistant server exited during startup (exit {rc}). "
                    "Server logs are discarded (stdout/stderr to DEVNULL); re-run "
                    "with `jqassistant server` manually for diagnostics."
                )
            try:
                with socket.create_connection(("127.0.0.1", self._port), timeout=1.0):
                    pass  # Listener is up; Neo4j may still be booting Bolt.
            except OSError:
                time.sleep(0.5)
                continue
            return
        raise JqassistantServerError(
            f"jQAssistant embedded server TCP port {self._port} did not open within "
            f"{self._config.server_start_timeout_seconds}s"
        )

    def _wait_for_bolt_ready(self, driver: neo4j.Driver, deadline: float) -> None:
        """Wait until Bolt handshakes and a trivial query succeed.

        jQAssistant's embedded Neo4j often accepts TCP before the Bolt layer is
        fully ready; the first real query then fails with ``Connection reset by
        peer``.  We poll ``verify_connectivity`` plus ``RETURN 1`` until both
        succeed or *deadline* passes.
        """
        assert self._port is not None  # noqa: S101
        last_err: str | None = None
        while time.monotonic() < deadline:
            if self._server_process is not None and self._server_process.poll() is not None:
                rc = self._server_process.returncode
                raise JqassistantServerError(
                    f"jQAssistant server exited during Bolt warmup (exit {rc}). "
                    "Server logs are discarded (stdout/stderr to DEVNULL); re-run "
                    "with `jqassistant server` manually for diagnostics."
                )
            try:
                driver.verify_connectivity()
                with driver.session(database=self._config.database) as session:
                    session.run("RETURN 1").consume()
                return
            except Exception as exc:  # noqa: BLE001 -- connectivity probe retries on any driver error; raises after max_attempts
                last_err = str(exc)
                time.sleep(0.3)
        raise JqassistantServerError(
            f"jQAssistant Bolt endpoint on port {self._port} did not become queryable "
            f"within {self._config.server_start_timeout_seconds}s"
            + (f": {last_err}" if last_err else "")
        )


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def _allocate_free_port() -> int:
    """Bind a socket to an OS-assigned port and return that port number.

    The socket is immediately closed after binding so the port is free for
    the jQAssistant server.  There is a small TOCTOU window, but it is
    acceptable for a single-machine dev tool.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
