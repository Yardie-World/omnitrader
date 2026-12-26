"""Desktop / standalone launcher for OmniTrader AI.

Used both by the PyInstaller executable (``OmniTrader.exe``) and directly:

    python desktop_entry.py [--host 127.0.0.1] [--port 8000] [--no-browser]

It runs the FastAPI app (API + WebSocket + bundled web UI) in-process with
uvicorn, then opens the dashboard in the default browser once ``/api/health``
answers. If an OmniTrader instance is already listening on the port it simply
opens the browser to it instead of failing.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _probe_health(conn_host: str, port: int, timeout: float = 1.5) -> str | None:
    """Return the service name when an OmniTrader health endpoint answers."""
    url = f"http://{conn_host}:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read(4096).decode("utf-8", "replace"))
            if isinstance(payload, dict) and payload.get("status") == "ok":
                return str(payload.get("service") or "")
    except Exception:
        return None
    return None


def _port_in_use(host: str, port: int) -> bool:
    probe = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.6)
        return sock.connect_ex((probe, port)) == 0


def _open_browser_when_ready(url: str, probe_host: str, port: int, timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _probe_health(probe_host, port, timeout=1.0):
            try:
                webbrowser.open(url)
            except Exception:
                pass
            return
        time.sleep(0.5)


def _pause_if_interactive() -> None:
    try:
        if sys.stdin is not None and sys.stdin.isatty() and os.name == "nt":
            input("Press Enter to close...")
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass

    default_port = int(os.getenv("OMNITRADER_PORT", "8000") or 8000)
    default_host = os.getenv("OMNITRADER_HOST", "127.0.0.1") or "127.0.0.1"
    default_no_browser = os.getenv("OMNITRADER_NO_BROWSER", "").strip().lower() in ("1", "true", "yes")
    parser = argparse.ArgumentParser(description="OmniTrader AI desktop launcher")
    parser.add_argument("--host", default=default_host, help="Bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=default_port, help="Port (default 8000)")
    parser.add_argument("--no-browser", action="store_true", default=default_no_browser,
                        help="Do not open the dashboard in the default browser")
    parser.add_argument("--no-pause", action="store_true", help="Never wait for Enter on fatal errors")
    args = parser.parse_args(argv)

    os.chdir(_base_dir())
    host = args.host
    port = int(args.port)
    probe_host = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
    url = f"http://{probe_host}:{port}/"

    # Already running (for example the always-on task): just open the UI.
    if _port_in_use(host, port):
        if _probe_health(probe_host, port):
            print(f"OmniTrader AI is already running at {url}")
            if not args.no_browser:
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
            return 0
        print(f"ERROR: port {port} is already in use by another program. "
              f"Stop it or choose another port with --port <number>.")
        if not args.no_pause:
            _pause_if_interactive()
        return 1

    print("Starting OmniTrader AI ...")
    print(f"  Dashboard : {url}")
    print(f"  Data dir  : {_base_dir() / 'data'}")
    print("  Press Ctrl+C to stop.")

    if not args.no_browser:
        threading.Thread(
            target=_open_browser_when_ready, args=(url, probe_host, port), daemon=True, name="open-browser"
        ).start()

    try:
        import uvicorn

        from app.main import app

        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level="info",
            access_log=False,
            loop="asyncio",
            http="h11",
            ws="websockets",
        )
        uvicorn.Server(config).run()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f"ERROR: OmniTrader failed to start: {type(exc).__name__}: {exc}")
        if not args.no_pause:
            _pause_if_interactive()
        return 1
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
