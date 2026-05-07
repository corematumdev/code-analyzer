"""Unit tests for scanner/jqassistant.py.

All tests use monkeypatch / MagicMock to avoid any real subprocess or network
calls.  Contract obligations from contracts/jqassistant.md are tested here.

**Mocking strategy**:
  - ``subprocess.Popen`` → Bolt server lifecycle (lazy, on first ``query()``)
  - ``subprocess.run``   → per-module ``scan``
  - ``socket.create_connection`` → Bolt readiness polling
  - ``_driver_factory`` parameter → neo4j driver injection
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from code_analyzer.config import JqassistantConfig
from code_analyzer.graph.models import ModuleNode
from code_analyzer.scanner.jqassistant import (
    JqassistantBinaryNotFoundError,
    JqassistantQueryError,
    JqassistantServerError,
    JqassistantSession,
    ScanResult,
    _allocate_free_port,
)

if TYPE_CHECKING:
    from pathlib import Path


# ---------------------------------------------------------------------------
# Helpers / factories
# ---------------------------------------------------------------------------


def _make_config(**overrides: object) -> JqassistantConfig:
    base: dict[str, object] = {
        "binary_name": "jqassistant.sh",
        "server_start_timeout_seconds": 5,
        "scan_timeout_seconds": 30,
        "database": "neo4j",
    }
    base.update(overrides)
    return JqassistantConfig(**base)  # type: ignore[arg-type]


def _make_module(module_id: str = "com.example:app:1.0") -> ModuleNode:
    return ModuleNode(
        id=module_id,
        group_id="com.example",
        artifact_id="app",
        version="1.0",
        packaging="jar",
        relative_path="app",
        artifact=module_id,
    )


def _make_mock_popen(poll_return: int | None = None) -> MagicMock:
    """Return a mock Popen process whose poll() returns *poll_return*.

    ``poll_return=None`` means the process is still running (the normal case).
    A non-None integer simulates an early exit.
    """
    proc = MagicMock()
    proc.returncode = poll_return
    proc.poll = MagicMock(return_value=poll_return)
    proc.communicate = MagicMock(return_value=("", "server error output"))
    proc.terminate = MagicMock()
    proc.kill = MagicMock()
    proc.wait = MagicMock(return_value=0)
    return proc


def _make_success_run(**_kw: object) -> MagicMock:
    m = MagicMock()
    m.returncode = 0
    m.stdout = ""
    m.stderr = ""
    return m


def _make_failure_run(returncode: int = 1, stderr: str = "scan error") -> MagicMock:
    m = MagicMock()
    m.returncode = returncode
    m.stdout = ""
    m.stderr = stderr
    return m


def _make_mock_driver(records: list[dict] | None = None) -> MagicMock:
    """Return a mock neo4j driver whose session().run() yields *records*."""
    mock_result = MagicMock()
    mock_result.__iter__ = MagicMock(return_value=iter(records or []))
    mock_result.consume = MagicMock()
    mock_session = MagicMock()
    mock_session.__enter__ = MagicMock(return_value=mock_session)
    mock_session.__exit__ = MagicMock(return_value=False)
    mock_session.run = MagicMock(return_value=mock_result)
    mock_driver = MagicMock()
    mock_driver.session = MagicMock(return_value=mock_session)
    mock_driver.verify_connectivity = MagicMock()
    mock_driver.close = MagicMock()
    return mock_driver


def _patch_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    *,
    popen_proc: MagicMock | None = None,
    popen_raises: type[Exception] | None = None,
    scan_returncode: int = 0,
    scan_stderr: str = "",
    mock_driver: MagicMock | None = None,
) -> MagicMock:
    """Patch subprocess.Popen, subprocess.run and socket.create_connection.

    Returns the mock driver used.
    """
    if mock_driver is None:
        mock_driver = _make_mock_driver()

    # --- Popen (server process) ---
    if popen_raises is not None:
        monkeypatch.setattr(
            "subprocess.Popen",
            lambda *_a, **_kw: (_ for _ in ()).throw(popen_raises()),  # type: ignore[return-value]
        )
    else:
        proc = popen_proc if popen_proc is not None else _make_mock_popen()
        monkeypatch.setattr("subprocess.Popen", lambda *_a, **_kw: proc)

    # --- subprocess.run (scan calls) ---
    def _fake_run(cmd: list[str], **_kw: object) -> MagicMock:
        if "scan" in cmd:
            return _make_failure_run(scan_returncode, scan_stderr)
        return _make_success_run()

    monkeypatch.setattr("subprocess.run", _fake_run)

    # --- socket readiness polling ---
    mock_sock = MagicMock()
    mock_sock.__enter__ = MagicMock(return_value=mock_sock)
    mock_sock.__exit__ = MagicMock(return_value=False)
    monkeypatch.setattr(
        "code_analyzer.scanner.jqassistant.socket.create_connection",
        lambda *_a, **_kw: mock_sock,
    )

    # --- time.sleep stub (speed up tests) ---
    monkeypatch.setattr("code_analyzer.scanner.jqassistant.time.sleep", lambda _: None)

    return mock_driver


# ---------------------------------------------------------------------------
# _allocate_free_port
# ---------------------------------------------------------------------------


class TestAllocateFreePort:
    def test_returns_valid_port_number(self) -> None:
        port = _allocate_free_port()
        assert isinstance(port, int)
        assert 1024 <= port <= 65535

    def test_two_calls_may_return_different_ports(self) -> None:
        p1 = _allocate_free_port()
        p2 = _allocate_free_port()
        assert isinstance(p1, int)
        assert isinstance(p2, int)


# ---------------------------------------------------------------------------
# Lifecycle — __enter__ and __exit__
# ---------------------------------------------------------------------------


class TestLifecycle:
    def test_enter_sets_store_uri(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_lifecycle(monkeypatch)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: _make_mock_driver())
        with session:
            assert session._store_uri is not None
            assert session._store_uri.startswith("file:")
            assert session._store_path is not None
            assert session._store_path.exists()

    def test_enter_does_not_allocate_bolt_until_query(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_lifecycle(monkeypatch)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: _make_mock_driver())
        with session:
            assert session._port is None
            assert session._bolt_uri is None
            assert session._driver is None
            assert session._server_process is None

    def test_first_query_allocates_port_and_driver(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_drv = _make_mock_driver()
        _patch_lifecycle(monkeypatch, mock_driver=mock_drv)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: mock_drv)
        with session:
            session.query("RETURN 1")
            assert session._port is not None
            assert 1024 <= session._port <= 65535
            assert session._bolt_uri is not None
            assert session._bolt_uri.startswith("bolt://127.0.0.1:")
            assert session._driver is mock_drv

    def test_exit_closes_driver(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_drv = _make_mock_driver()
        _patch_lifecycle(monkeypatch, mock_driver=mock_drv)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: mock_drv)
        with session:
            session.query("RETURN 1")
        mock_drv.close.assert_called_once()

    def test_exit_clears_driver_reference(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_lifecycle(monkeypatch)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: _make_mock_driver())
        with session:
            session.query("RETURN 1")
        assert session._driver is None

    def test_exit_terminates_server_process(self, monkeypatch: pytest.MonkeyPatch) -> None:
        proc = _make_mock_popen()
        _patch_lifecycle(monkeypatch, popen_proc=proc)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: _make_mock_driver())
        with session:
            session.query("RETURN 1")
        proc.terminate.assert_called_once()

    def test_exit_clears_server_process_reference(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_lifecycle(monkeypatch)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: _make_mock_driver())
        with session:
            session.query("RETURN 1")
        assert session._server_process is None


# ---------------------------------------------------------------------------
# Binary not found
# ---------------------------------------------------------------------------


class TestBinaryNotFound:
    def test_binary_not_found_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """subprocess.Popen raises FileNotFoundError → JqassistantBinaryNotFoundError."""
        _patch_lifecycle(monkeypatch, popen_raises=FileNotFoundError)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: _make_mock_driver())
        with session, pytest.raises(JqassistantBinaryNotFoundError, match="not found on PATH"):
            session.query("RETURN 1")

    def test_error_message_mentions_binary_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_lifecycle(monkeypatch, popen_raises=FileNotFoundError)
        session = JqassistantSession(
            _make_config(binary_name="my-jqa.sh"),
            _driver_factory=lambda _: _make_mock_driver(),
        )
        with session, pytest.raises(JqassistantBinaryNotFoundError, match="my-jqa.sh"):
            session.query("RETURN 1")


# ---------------------------------------------------------------------------
# Server start failure
# ---------------------------------------------------------------------------


class TestServerStartFailure:
    def test_immediate_process_exit_raises_server_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Popen process exits immediately → JqassistantServerError on first query."""
        proc = _make_mock_popen(poll_return=1)
        _patch_lifecycle(monkeypatch, popen_proc=proc)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: _make_mock_driver())
        with session, pytest.raises(JqassistantServerError, match="exited immediately"):
            session.query("RETURN 1")

    def test_readiness_timeout_raises_server_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Bolt port never accepting connections → JqassistantServerError after timeout."""
        # Still-running process (poll returns None) but port never ready.
        proc = _make_mock_popen(poll_return=None)
        _patch_lifecycle(monkeypatch, popen_proc=proc)

        def _refuse(*_a: object, **_kw: object) -> None:
            raise OSError("Connection refused")

        monkeypatch.setattr(
            "code_analyzer.scanner.jqassistant.socket.create_connection",
            _refuse,
        )

        session = JqassistantSession(
            _make_config(server_start_timeout_seconds=1),
            _driver_factory=lambda _: _make_mock_driver(),
        )
        with session, pytest.raises(JqassistantServerError, match="did not open"):
            session.query("RETURN 1")


# ---------------------------------------------------------------------------
# scan_module
# ---------------------------------------------------------------------------


class TestScanModule:
    def _open_session(
        self,
        monkeypatch: pytest.MonkeyPatch,
        scan_returncode: int = 0,
        scan_stderr: str = "",
        mock_driver: MagicMock | None = None,
    ) -> JqassistantSession:
        drv = mock_driver or _make_mock_driver()
        _patch_lifecycle(
            monkeypatch,
            scan_returncode=scan_returncode,
            scan_stderr=scan_stderr,
            mock_driver=drv,
        )
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: drv)
        session.__enter__()
        return session

    def test_happy_path_returns_scan_result(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        classes_dir = tmp_path / "target" / "classes"
        classes_dir.mkdir(parents=True)
        session = self._open_session(monkeypatch, scan_returncode=0)
        try:
            result = session.scan_module(_make_module(), classes_dir)
        finally:
            session.__exit__(None, None, None)

        assert isinstance(result, ScanResult)
        assert result.succeeded is True
        assert result.error is None
        assert result.module_id == "com.example:app:1.0"
        assert result.duration_ms >= 0

    def test_happy_path_returns_zero_counts(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """classes_scanned / methods_discovered are 0 (set by translator later)."""
        classes_dir = tmp_path / "target" / "classes"
        classes_dir.mkdir(parents=True)
        session = self._open_session(monkeypatch)
        try:
            result = session.scan_module(_make_module(), classes_dir)
        finally:
            session.__exit__(None, None, None)
        assert result.classes_scanned == 0
        assert result.methods_discovered == 0

    def test_nonexistent_classes_dir_returns_failure(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        classes_dir = tmp_path / "does" / "not" / "exist"
        session = self._open_session(monkeypatch)
        try:
            result = session.scan_module(_make_module(), classes_dir)
        finally:
            session.__exit__(None, None, None)

        assert result.succeeded is False
        assert result.error is not None
        assert "does not exist" in result.error

    def test_subprocess_failure_returns_failure(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        classes_dir = tmp_path / "target" / "classes"
        classes_dir.mkdir(parents=True)
        session = self._open_session(
            monkeypatch,
            scan_returncode=1,
            scan_stderr="jQAssistant scan failed",
        )
        try:
            result = session.scan_module(_make_module(), classes_dir)
        finally:
            session.__exit__(None, None, None)

        assert result.succeeded is False
        assert result.error is not None
        assert "jQAssistant scan failed" in result.error

    def test_timeout_returns_failure(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        classes_dir = tmp_path / "target" / "classes"
        classes_dir.mkdir(parents=True)

        # Patch Popen/socket first, then override subprocess.run to raise for scan.
        _patch_lifecycle(monkeypatch)

        def _timeout_run(cmd: list[str], **_kw: object) -> MagicMock:
            if "scan" in cmd:
                raise subprocess.TimeoutExpired(cmd, 30)
            return _make_success_run()

        monkeypatch.setattr("subprocess.run", _timeout_run)

        session = JqassistantSession(_make_config(), _driver_factory=lambda _: _make_mock_driver())
        session.__enter__()
        try:
            result = session.scan_module(_make_module(), classes_dir)
        finally:
            session.__exit__(None, None, None)

        assert result.succeeded is False
        assert result.error is not None
        assert "timed out" in result.error.lower()

    def test_module_id_preserved_in_result(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        classes_dir = tmp_path / "target" / "classes"
        classes_dir.mkdir(parents=True)
        module = _make_module("org.myorg:service:2.3.4")
        session = self._open_session(monkeypatch)
        try:
            result = session.scan_module(module, classes_dir)
        finally:
            session.__exit__(None, None, None)
        assert result.module_id == "org.myorg:service:2.3.4"


# ---------------------------------------------------------------------------
# query()
# ---------------------------------------------------------------------------


class TestQuery:
    def _session_with_records(
        self,
        monkeypatch: pytest.MonkeyPatch,
        records: list[dict],
    ) -> JqassistantSession:
        mock_drv = _make_mock_driver(records)
        _patch_lifecycle(monkeypatch, mock_driver=mock_drv)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: mock_drv)
        session.__enter__()
        return session

    def test_returns_list_of_dicts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        records = [{"fqn": "com.example.Foo", "name": "Foo"}]
        session = self._session_with_records(monkeypatch, records)
        try:
            results = session.query("MATCH (t:Type) RETURN t.fqn AS fqn, t.name AS name")
        finally:
            session.__exit__(None, None, None)
        assert isinstance(results, list)
        assert results == records

    def test_empty_result_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = self._session_with_records(monkeypatch, [])
        try:
            results = session.query("MATCH (t:Type) RETURN t.fqn")
        finally:
            session.__exit__(None, None, None)
        assert results == []

    def test_cypher_syntax_error_raises_query_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import neo4j.exceptions

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)

        def _run(query: str, **_kwargs: object) -> MagicMock:
            if "INVALID" in query:
                raise neo4j.exceptions.CypherSyntaxError("Invalid Cypher syntax")
            warm = MagicMock()
            warm.consume = MagicMock()
            warm.__iter__ = MagicMock(return_value=iter([]))
            return warm

        mock_session.run = MagicMock(side_effect=_run)
        mock_drv = MagicMock()
        mock_drv.session = MagicMock(return_value=mock_session)
        mock_drv.close = MagicMock()
        mock_drv.verify_connectivity = MagicMock()

        _patch_lifecycle(monkeypatch, mock_driver=mock_drv)
        session = JqassistantSession(_make_config(), _driver_factory=lambda _: mock_drv)
        session.__enter__()
        try:
            with pytest.raises(JqassistantQueryError, match="Cypher syntax error"):
                session.query("INVALID CYPHER !!!")
        finally:
            session.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# reset_store
# ---------------------------------------------------------------------------


class TestResetStore:
    def test_reset_store_removes_store_contents(self) -> None:
        session = JqassistantSession(
            _make_config(), _driver_factory=lambda _: _make_mock_driver()
        )
        with session:
            assert session._store_path is not None
            marker = session._store_path / "marker.txt"
            marker.write_text("x", encoding="utf-8")
            session.reset_store()
            assert not marker.exists()
            assert session._store_path.is_dir()


# ---------------------------------------------------------------------------
# Guard: operations without __enter__ raise RuntimeError
# ---------------------------------------------------------------------------


class TestNotEntered:
    def test_scan_module_without_enter_raises(self, tmp_path: Path) -> None:
        session = JqassistantSession(_make_config())
        with pytest.raises(RuntimeError, match="context manager"):
            session.scan_module(_make_module(), tmp_path)

    def test_query_without_enter_raises(self) -> None:
        session = JqassistantSession(_make_config())
        with pytest.raises(RuntimeError, match="context manager"):
            session.query("MATCH (n) RETURN n")

    def test_reset_store_without_enter_raises(self) -> None:
        session = JqassistantSession(_make_config())
        with pytest.raises(RuntimeError, match="context manager"):
            session.reset_store()
