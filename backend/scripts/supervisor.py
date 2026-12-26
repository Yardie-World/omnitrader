"""Always-on supervisor for the OmniTrader API.

The scheduled task runs ``scripts/start_api.ps1`` which delegates here.  The
supervisor:

* launches ``uvicorn app.main:app`` as a direct child process;
* appends uvicorn's output to ``logs/api.log`` (rotating at 5 MB);
* restarts the process ~5 s after it exits; **and**
* actively probes ``/api/health`` and kills/restarts the process when it stops
  answering, even if the process is still alive.

The health watchdog exists because uvicorn can survive a failure of its socket
accept loop (seen in production on Windows as ``OSError: [WinError 64] The
specified network name is no longer available``) while the process itself
keeps running.  An exit-only supervisor would never notice that zombie state.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Protocol
from urllib.parse import urlsplit

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
DEFAULT_LOG_FILE = REPO_ROOT / "logs" / "api.log"


@dataclass(frozen=True)
class SupervisorConfig:
    backend_dir: Path = BACKEND_DIR
    log_file: Path = DEFAULT_LOG_FILE
    bind_host: str = "127.0.0.1"
    port: int = 8000
    health_path: str = "/api/health"
    startup_timeout: float = 90.0
    check_interval: float = 5.0
    check_timeout: float = 3.0
    unhealthy_threshold: int = 3
    restart_delay: float = 5.0
    log_max_bytes: int = 5 * 1024 * 1024

    @property
    def probe_host(self) -> str:
        """A connectable host for health probes when bound to a wildcard."""
        if self.bind_host in ("", "0.0.0.0", "::"):
            return "127.0.0.1"
        return self.bind_host

    @property
    def health_url(self) -> str:
        return f"http://{self.probe_host}:{self.port}{self.health_path}"


class ManagedProcess(Protocol):
    pid: int

    def poll(self) -> Optional[int]: ...


HealthFn = Callable[[], bool]
LogFn = Callable[[str], None]


# --------------------------------------------------------------------------- #
# Logging / health helpers (module-level so they are easy to unit test)
# --------------------------------------------------------------------------- #
# Single-process serialization for supervisor events and relayed child output.
# The child's stdout is pumped through this lock rather than inheriting the log
# file handle directly: on Windows, two processes writing the same file via
# separate handles can overwrite each other's lines (append is not atomic).
_LOG_LOCK = threading.Lock()


def append_raw(path: Path, text: str) -> None:
    if not text:
        return
    try:
        with _LOG_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", errors="replace", newline="") as fh:
                fh.write(text)
    except OSError:
        # Logging must never take the supervisor down.
        pass


def append_log(path: Path, message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    append_raw(path, f"=== supervisor {stamp} {message} ===\n")


def rotate_log(path: Path, max_bytes: int) -> None:
    try:
        with _LOG_LOCK:
            if path.exists() and path.stat().st_size > max_bytes:
                os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


def _pump_output(stream, log_file: Path) -> None:
    """Relay a child process's stdout/stderr into the log file line by line."""
    try:
        while True:
            line = stream.readline()
            if not line:
                break
            if isinstance(line, bytes):
                line = line.decode("utf-8", "replace")
            append_raw(log_file, line)
    except Exception:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def probe_health(url: str, timeout: float) -> tuple[bool, str]:
    """Probe a health URL and return ``(ok, detail)``.

    ``ok`` is True only for a 200 JSON response with an ok/ready status.
    ``detail`` explains failures for supervisor logs.
    """
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.request("GET", path, headers={"Connection": "close"})
        resp = conn.getresponse()
        body = resp.read(4096)
        if resp.status != 200:
            return False, f"HTTP {resp.status}"
        try:
            payload = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return False, "invalid JSON response"
        if isinstance(payload, dict) and payload.get("status") in ("ok", "ready", "healthy"):
            return True, "ok"
        return False, "unexpected health status"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def check_health(url: str, timeout: float) -> bool:
    return probe_health(url, timeout)[0]


def uvicorn_command(python_exe: str, host: str, port: int) -> list[str]:
    return [
        python_exe,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        host,
        "--port",
        str(port),
        # Requests are logged by app.middleware; suppress uvicorn's duplicate
        # access line (and health-probe noise).
        "--no-access-log",
    ]


def kill_process_tree(pid: int, *, platform: str = os.name) -> None:
    """Forcefully terminate a process and any children it spawned."""
    if platform == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
    else:
        try:
            os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        except ProcessLookupError:
            pass
        except Exception:
            pass


def stop_process(proc: ManagedProcess, timeout: float = 10.0) -> None:
    if proc.poll() is not None:
        return
    pid = getattr(proc, "pid", None)
    if isinstance(pid, int) and pid > 0:
        kill_process_tree(pid)
    else:
        try:
            proc.kill()  # type: ignore[attr-defined]
        except Exception:
            pass
    wait = getattr(proc, "wait", None)
    if callable(wait):
        try:
            wait(timeout=timeout)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# Supervisor
# --------------------------------------------------------------------------- #
class ApiSupervisor:
    def __init__(
        self,
        config: Optional[SupervisorConfig] = None,
        *,
        spawn: Optional[Callable[[], ManagedProcess]] = None,
        health_check: Optional[HealthFn] = None,
        terminate: Optional[Callable[[ManagedProcess], None]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        log: Optional[LogFn] = None,
        stop_requested: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.cfg = config or SupervisorConfig()
        self._spawn_fn = spawn or self._spawn_uvicorn
        self._custom_health_check = health_check
        self._terminate = terminate or stop_process
        self._clock = clock
        self._sleep = sleep
        self._log = log or (lambda msg: append_log(self.cfg.log_file, msg))
        self._stop_requested = stop_requested or (lambda: False)

    # -- process management ------------------------------------------------- #
    def _spawn_uvicorn(self) -> ManagedProcess:
        rotate_log(self.cfg.log_file, self.cfg.log_max_bytes)
        self.cfg.log_file.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        # Mark the child as supervisor-managed so the API can self-restart
        # (os._exit -> supervisor respawns it) without a scheduled-task stop /
        # UAC elevation. Also record the supervisor PID for status display.
        env["OMNITRADER_SUPERVISED"] = "1"
        env["OMNITRADER_SUPERVISOR_PID"] = str(os.getpid())
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            str(self.cfg.backend_dir) + (os.pathsep + existing_pp if existing_pp else "")
        )
        cmd = uvicorn_command(sys.executable, self.cfg.bind_host, self.cfg.port)
        # Relay child output through a pipe + one pump thread so every line is
        # written by this process under _LOG_LOCK. Letting the child inherit the
        # log handle can corrupt/overwrite concurrent supervisor event lines on
        # Windows (handles keep their own file pointer).
        proc = subprocess.Popen(
            cmd,
            cwd=str(self.cfg.backend_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if proc.stdout is not None:
            threading.Thread(
                target=_pump_output,
                args=(proc.stdout, self.cfg.log_file),
                name="api-log-pump",
                daemon=True,
            ).start()
        return proc

    def _ensure_stopped(self, proc: ManagedProcess) -> None:
        if proc.poll() is None:
            self._terminate(proc)

    # -- monitoring --------------------------------------------------------- #
    def _probe(self) -> tuple[bool, str]:
        if self._custom_health_check is not None:
            return bool(self._custom_health_check()), ""
        return probe_health(self.cfg.health_url, self.cfg.check_timeout)

    def monitor(self, proc: ManagedProcess) -> str:
        """Watch one process until it exits, hangs, or shutdown is requested."""
        started = self._clock()
        healthy_once = False
        failures = 0
        last_detail = ""
        while not self._stop_requested():
            code = proc.poll()
            if code is not None:
                return f"exited code={code}"
            elapsed = self._clock() - started
            healthy, detail = self._probe()
            if healthy:
                if not healthy_once:
                    self._log(
                        f"API healthy at {self.cfg.health_url} after {elapsed:.1f}s (pid {proc.pid})"
                    )
                    healthy_once = True
                elif failures:
                    self._log(
                        f"API recovered after {failures} failed health check(s) (pid {proc.pid})"
                    )
                failures = 0
                last_detail = ""
            elif not healthy_once:
                last_detail = detail
                if elapsed >= self.cfg.startup_timeout:
                    reason = f" [{detail}]" if detail else ""
                    self._log(
                        f"API did not become healthy within {self.cfg.startup_timeout:.0f}s "
                        f"(pid {proc.pid}){reason}; killing and restarting"
                    )
                    self._terminate(proc)
                    return "startup timeout"
            else:
                failures += 1
                last_detail = detail
                reason = f" [{detail}]" if detail else ""
                self._log(
                    f"health check failed ({failures}/{self.cfg.unhealthy_threshold}) "
                    f"for pid {proc.pid}{reason}"
                )
                if failures >= self.cfg.unhealthy_threshold:
                    self._log(
                        f"API unhealthy after {failures} consecutive failed checks; "
                        f"killing pid {proc.pid} and restarting"
                    )
                    self._terminate(proc)
                    return "unhealthy"
            self._sleep(self.cfg.check_interval)
        return "stop requested"

    def run(self) -> int:
        self._log(
            f"started (bind={self.cfg.bind_host}:{self.cfg.port}, "
            f"health={self.cfg.health_path}, interval={self.cfg.check_interval:g}s, "
            f"threshold={self.cfg.unhealthy_threshold}, "
            f"startup_timeout={self.cfg.startup_timeout:g}s)"
        )
        while not self._stop_requested():
            try:
                proc = self._spawn_fn()
            except Exception as exc:  # pragma: no cover - depends on host state
                self._log(
                    f"failed to start uvicorn: {type(exc).__name__}: {exc}; "
                    f"retrying in {self.cfg.restart_delay:g}s"
                )
                self._sleep(self.cfg.restart_delay)
                continue
            started = self._clock()
            reason = self.monitor(proc)
            if self._stop_requested():
                self._ensure_stopped(proc)
                self._log(f"stop requested ({reason}); uvicorn stopped")
                break
            self._ensure_stopped(proc)
            ran = self._clock() - started
            self._log(
                f"uvicorn {reason} after {ran:.1f}s; "
                f"restarting in {self.cfg.restart_delay:g}s"
            )
            self._sleep(self.cfg.restart_delay)
        return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Supervise the OmniTrader API process")
    parser.add_argument("--bind-host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--health-path", default="/api/health")
    parser.add_argument("--startup-timeout", type=float, default=90.0)
    parser.add_argument("--check-interval", type=float, default=5.0)
    parser.add_argument("--check-timeout", type=float, default=3.0)
    parser.add_argument("--unhealthy-threshold", type=int, default=3)
    parser.add_argument("--restart-delay", type=float, default=5.0)
    parser.add_argument("--log-file", default=str(DEFAULT_LOG_FILE))
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = SupervisorConfig(
        bind_host=args.bind_host,
        port=args.port,
        health_path=args.health_path,
        startup_timeout=args.startup_timeout,
        check_interval=max(0.5, args.check_interval),
        check_timeout=max(0.2, args.check_timeout),
        unhealthy_threshold=max(1, args.unhealthy_threshold),
        restart_delay=max(0.5, args.restart_delay),
        log_file=Path(args.log_file),
    )
    stop = {"flag": False}

    def _request_stop(signum, frame):  # pragma: no cover - signal path
        stop["flag"] = True

    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if sig is None:
            continue
        try:
            signal.signal(sig, _request_stop)
        except (ValueError, OSError):  # pragma: no cover - non-main thread
            pass

    supervisor = ApiSupervisor(cfg, stop_requested=lambda: stop["flag"])
    return supervisor.run()


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
