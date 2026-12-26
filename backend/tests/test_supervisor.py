"""Regression tests for the always-on API supervisor health watchdog."""
from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

from scripts import supervisor


class FakeResponse:
    def __init__(self, status: int, body: bytes):
        self.status = status
        self._body = body

    def read(self, limit: int = -1) -> bytes:
        return self._body


class FakeConnection:
    response = (200, b'{"status":"ok"}')
    error = None
    calls: list = []

    def __init__(self, host, port, timeout):  # noqa: D401 - test double
        self.host = host
        self.port = port
        self.timeout = timeout
        FakeConnection.calls.append((host, port, timeout))

    def request(self, method, path, headers=None):
        if FakeConnection.error:
            raise FakeConnection.error
        self.request_args = (method, path, headers)

    def getresponse(self):
        return FakeResponse(*FakeConnection.response)

    def close(self):
        pass


@pytest.fixture()
def fake_http(monkeypatch):
    FakeConnection.calls = []
    FakeConnection.error = None
    FakeConnection.response = (200, b'{"status":"ok"}')
    monkeypatch.setattr(supervisor.http.client, "HTTPConnection", FakeConnection)
    return FakeConnection


def test_check_health_accepts_ok_and_ready(fake_http):
    assert supervisor.check_health("http://127.0.0.1:8000/api/health", 2.0) is True
    fake_http.response = (200, json.dumps({"status": "ready"}).encode())
    assert supervisor.check_health("http://127.0.0.1:8000/api/ready", 2.0) is True
    assert fake_http.calls[0][:2] == ("127.0.0.1", 8000)


def test_check_health_rejects_bad_status_or_body(fake_http):
    fake_http.response = (200, b'{"status":"degraded"}')
    assert supervisor.check_health("http://127.0.0.1:8000/api/ready", 2.0) is False
    fake_http.response = (503, b'{"status":"ok"}')
    assert supervisor.check_health("http://127.0.0.1:8000/api/health", 2.0) is False
    fake_http.response = (200, b"not json")
    assert supervisor.check_health("http://127.0.0.1:8000/api/health", 2.0) is False


def test_check_health_handles_connection_error(fake_http):
    fake_http.error = ConnectionRefusedError("refused")
    assert supervisor.check_health("http://127.0.0.1:8000/api/health", 2.0) is False
    ok, detail = supervisor.probe_health("http://127.0.0.1:8000/api/health", 2.0)
    assert ok is False
    assert "ConnectionRefusedError" in detail


def test_append_log_and_rotation(tmp_path):
    log = tmp_path / "logs" / "api.log"
    supervisor.append_log(log, "hello")
    text = log.read_text(encoding="utf-8")
    assert text.startswith("=== supervisor ")
    assert "hello" in text
    assert text.endswith("===\n")

    log.write_text("x" * 200, encoding="utf-8")
    supervisor.rotate_log(log, max_bytes=100)
    rotated = log.with_name("api.log.1")
    assert not log.exists()
    assert rotated.exists() and rotated.stat().st_size == 200
    # Under the threshold the file is left alone.
    supervisor.rotate_log(rotated, max_bytes=1000)
    assert rotated.exists()


def test_pump_output_relays_child_lines_to_log(tmp_path):
    log = tmp_path / "logs" / "api.log"
    supervisor._pump_output(io.BytesIO(b"INFO: started\nGET /api/health 200\n"), log)
    assert log.read_text(encoding="utf-8") == "INFO: started\nGET /api/health 200\n"


def test_uvicorn_command_shape():
    cmd = supervisor.uvicorn_command("C:/venv/python.exe", "127.0.0.1", 8000)
    assert cmd == [
        "C:/venv/python.exe",
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
        "--no-access-log",
    ]


def test_kill_process_tree_uses_taskkill_on_windows(monkeypatch):
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return None

    monkeypatch.setattr(supervisor.subprocess, "run", fake_run)
    supervisor.kill_process_tree(4321, platform="nt")
    assert calls[0][0] == ["taskkill", "/F", "/T", "/PID", "4321"]
    assert calls[0][1]["check"] is False


def test_kill_process_tree_posix_uses_kill(monkeypatch):
    calls = []
    monkeypatch.setattr(supervisor.os, "kill", lambda pid, sig: calls.append((pid, sig)))
    supervisor.kill_process_tree(4321, platform="posix")
    assert len(calls) == 1
    assert calls[0][0] == 4321


class FakeProc:
    def __init__(self, pid: int = 1234, polls=None):
        self.pid = pid
        self.returncode = None
        self.polls = list(polls or [])
        self.killed = False
        self.waited = None

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        if self.polls:
            code = self.polls.pop(0)
            if code is not None:
                # Mirror subprocess.Popen: an observed exit code is sticky.
                self.returncode = code
            return code
        return None


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def _config(**overrides) -> supervisor.SupervisorConfig:
    base = dict(
        backend_dir=Path("."),
        log_file=Path("test-api.log"),
        startup_timeout=10.0,
        check_interval=5.0,
        unhealthy_threshold=3,
        restart_delay=5.0,
    )
    base.update(overrides)
    return supervisor.SupervisorConfig(**base)


def test_monitor_kills_zombie_process_after_health_failures():
    proc = FakeProc()
    results = iter([True, False, False, False])
    terminated = []
    logs = []
    clock = FakeClock()

    def terminate(p):
        terminated.append(p.pid)
        p.returncode = -9

    sup = supervisor.ApiSupervisor(
        _config(),
        health_check=lambda: next(results),
        terminate=terminate,
        clock=clock.now,
        sleep=clock.sleep,
        log=logs.append,
    )
    reason = sup.monitor(proc)
    assert reason == "unhealthy"
    assert terminated == [1234]
    assert any("API healthy" in line for line in logs)
    assert sum("health check failed" in line for line in logs) == 3
    assert any("killing pid 1234 and restarting" in line for line in logs)


def test_monitor_requires_consecutive_failures_to_kill():
    proc = FakeProc()
    results = iter([True, False, False, True, False, False, True])
    terminated = []
    logs = []

    def health():
        try:
            return next(results)
        except StopIteration:
            return True

    sup = supervisor.ApiSupervisor(
        _config(unhealthy_threshold=3),
        health_check=health,
        terminate=lambda p: terminated.append(p.pid),
        clock=lambda: 0.0,
        sleep=lambda s: None,
        log=logs.append,
        stop_requested=lambda: sum(
            ("API healthy" in line or "API recovered" in line) for line in logs
        ) >= 3,
    )
    assert sup.monitor(proc) == "stop requested"
    assert terminated == []
    assert any("API recovered after 2 failed health check(s)" in line for line in logs)


def test_monitor_kills_process_stuck_in_startup():
    proc = FakeProc()
    terminated = []
    logs = []
    clock = FakeClock()

    def terminate(p):
        terminated.append(p.pid)
        p.returncode = -9

    sup = supervisor.ApiSupervisor(
        _config(startup_timeout=10.0, check_interval=5.0),
        health_check=lambda: False,
        terminate=terminate,
        clock=clock.now,
        sleep=clock.sleep,
        log=logs.append,
    )
    reason = sup.monitor(proc)
    assert reason == "startup timeout"
    assert terminated == [1234]
    assert any("did not become healthy within 10s" in line for line in logs)


def test_monitor_reports_process_exit():
    proc = FakeProc(polls=[None, 7])
    logs = []
    sup = supervisor.ApiSupervisor(
        _config(),
        health_check=lambda: True,
        terminate=lambda p: None,
        clock=lambda: 0.0,
        sleep=lambda s: None,
        log=logs.append,
    )
    assert sup.monitor(proc) == "exited code=7"


def test_run_restarts_after_exit_and_stops_cleanly():
    proc1 = FakeProc(pid=111, polls=[None, 5])
    proc2 = FakeProc(pid=222)
    spawned = []
    terminated = []
    logs = []
    state = {"checks": 0, "stop": False}

    def spawn():
        proc = proc1 if not spawned else proc2
        spawned.append(proc.pid)
        return proc

    def health():
        state["checks"] += 1
        if len(spawned) >= 2:
            state["stop"] = True
        return True

    def terminate(p):
        terminated.append(p.pid)
        p.returncode = -9

    sup = supervisor.ApiSupervisor(
        _config(restart_delay=1.0),
        spawn=spawn,
        health_check=health,
        terminate=terminate,
        clock=lambda: 0.0,
        sleep=lambda s: None,
        log=logs.append,
        stop_requested=lambda: state["stop"],
    )
    assert sup.run() == 0
    assert spawned == [111, 222]
    assert terminated == [222]
    assert any("uvicorn exited code=5" in line for line in logs)
    assert any("restarting in 1s" in line for line in logs)
    assert any("stop requested" in line for line in logs)


def test_run_logs_spawn_failure_and_retries():
    logs = []
    attempts = {"n": 0}
    state = {"stop": False}

    def spawn():
        attempts["n"] += 1
        raise OSError("python missing")

    def sleep(seconds):
        state["stop"] = True

    sup = supervisor.ApiSupervisor(
        _config(restart_delay=5.0),
        spawn=spawn,
        health_check=lambda: True,
        terminate=lambda p: None,
        clock=lambda: 0.0,
        sleep=sleep,
        log=logs.append,
        stop_requested=lambda: state["stop"],
    )
    assert sup.run() == 0
    assert attempts["n"] == 1
    assert any("failed to start uvicorn: OSError: python missing" in line for line in logs)


def test_spawn_uvicorn_exports_supervisor_markers(monkeypatch, tmp_path):
    captured = {}

    class FakePopen:
        def __init__(self, cmd, **kwargs):
            self.cmd = cmd
            self.kwargs = kwargs
            self.stdout = None
            self.pid = 1234

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return FakePopen(cmd, **kwargs)

    monkeypatch.setattr(supervisor.subprocess, "Popen", fake_popen)
    monkeypatch.setenv("PYTHONPATH", "C:\\existing-path")
    sup = supervisor.ApiSupervisor(
        _config(backend_dir=tmp_path, log_file=tmp_path / "logs" / "api.log")
    )
    proc = sup._spawn_uvicorn()

    assert proc.pid == 1234
    assert captured["cmd"] == supervisor.uvicorn_command(sys.executable, "127.0.0.1", 8000)
    kwargs = captured["kwargs"]
    env = kwargs["env"]
    assert env["OMNITRADER_SUPERVISED"] == "1"
    assert env["OMNITRADER_SUPERVISOR_PID"] == str(os.getpid())
    assert env["PYTHONPATH"] == str(tmp_path) + os.pathsep + "C:\\existing-path"
    assert kwargs["cwd"] == str(tmp_path)
    assert kwargs["stdin"] == supervisor.subprocess.DEVNULL
    assert kwargs["stdout"] == supervisor.subprocess.PIPE
    assert kwargs["stderr"] == supervisor.subprocess.STDOUT
    assert (tmp_path / "logs").is_dir()

    # Without an existing PYTHONPATH the backend dir is used alone, and the
    # supervisor markers are still present.
    captured.clear()
    monkeypatch.delenv("PYTHONPATH", raising=False)
    sup._spawn_uvicorn()
    assert captured["kwargs"]["env"]["PYTHONPATH"] == str(tmp_path)
    assert captured["kwargs"]["env"]["OMNITRADER_SUPERVISED"] == "1"
    assert captured["kwargs"]["env"]["OMNITRADER_SUPERVISOR_PID"] == str(os.getpid())

