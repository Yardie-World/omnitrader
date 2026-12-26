"""Tiny HTTP health sidecar for an installed upstream engine.

Runs with the engine's own venv python (Windows sidecars) or inside WSL Ubuntu
for Linux-only engines:  python engine_sidecar.py --engine qlib --port 6930

Endpoints:
  GET /health  -> engine version, install/configuration flags and notes
  GET /         -> same payload
It never prints secret values; it only reports whether keys are present.
"""
from __future__ import annotations

import argparse
import importlib.metadata as md
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict


def _pkg_version(*names: str) -> str | None:
    for n in names:
        try:
            return md.version(n)
        except Exception:
            continue
    return None


def _has_any_env(*names: str) -> bool:
    return any(bool(os.getenv(n, "").strip()) for n in names)


LLM_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "XAI_API_KEY", "GROQ_API_KEY", "TOKEN_HARBOR_API_KEY")


def _info(engine: str) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "status": "ok", "service": engine, "timestamp": time.time(),
        "platform": sys.platform, "python": sys.version.split()[0],
    }
    try:
        if engine == "qlib":
            import qlib  # noqa: F401

            data_dir = os.getenv("QLIB_PROVIDER_URI") or os.path.expanduser("~/.qlib/qlib_data/cn_data")
            data_ready = Path(data_dir).exists()
            base.update(
                installed=True, version=_pkg_version("pyqlib"), engine_version=getattr(qlib, "__version__", None),
                data_ready=data_ready, configured=data_ready,
                notes="Qlib provider data ready." if data_ready else "pyqlib installed; prepare a Qlib dataset (e.g. ~/.qlib/qlib_data/cn_data) to train/backtest models.",
                capabilities=["factor models", "walk-forward backtests", "alpha discovery"],
            )
        elif engine == "freqtrade":
            import freqtrade  # noqa: F401

            base.update(
                installed=True, version=_pkg_version("freqtrade"), configured=True,
                notes="Freqtrade CLI installed; ready for backtesting/hyperopt with local exchange data. Live trading needs exchange keys.",
                capabilities=["backtesting", "hyperopt", "FreqAI", "dry-run"],
            )
        elif engine == "ai-hedge-fund":
            version = _pkg_version("aihf")
            fd_key = _has_any_env("FINANCIAL_DATASETS_API_KEY", "X402_WALLET_PRIVATE_KEY")
            llm_key = _has_any_env(*LLM_KEYS)
            configured = bool(fd_key and llm_key)
            base.update(
                installed=bool(version), version=version, configured=configured, key_required=True,
                keys_present={"financial_datasets": fd_key, "llm": llm_key},
                notes="Ready." if configured else "aihf CLI installed; Financial Datasets API key (or x402 wallet) and an LLM key are required to run paper/backtest sessions.",
                capabilities=["paper funds", "backtesting", "investor personas"],
            )
        elif engine == "tradingagents":
            cli = Path.home() / ".local" / "node" / "bin" / "tradingagents"
            node = Path.home() / ".local" / "node" / "bin" / "node"
            version = None
            if cli.exists():
                try:
                    env = dict(os.environ)
                    env["PATH"] = f"{node.parent}:{env.get('PATH', '')}"
                    cmd = [str(node), str(cli), "--version"] if node.exists() else [str(cli), "--version"]
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=env, cwd=str(cli.parent))
                    version = (r.stdout or r.stderr or "").strip().splitlines()[-1][:60] or None
                except Exception:
                    version = None
            llm_key = _has_any_env(*LLM_KEYS, "TAURIC_API_KEY")
            base.update(
                installed=cli.exists(), version=version, configured=False, key_required=True,
                notes="TradingAgents CLI installed in WSL (Linux-only npm package). Add a Tauric API key and/or model provider key via `tradingagents /login` before running research.",
                capabilities=["equity research", "macro", "quant", "risk review", "cited reports"],
            )
        elif engine == "rdagent":
            version = _pkg_version("rdagent")
            docker_ok = Path("/var/run/docker.sock").exists() or bool(shutil.which("docker"))
            llm_key = _has_any_env(*LLM_KEYS) or _has_any_env("CHAT_MODEL", "EMBEDDING_MODEL")
            base.update(
                installed=bool(version), version=version, configured=bool(docker_ok and llm_key), key_required=True,
                docker_available=docker_ok, keys_present={"llm": llm_key},
                notes="rdagent installed in WSL. Loops need Docker running and chat + embedding LLM keys configured.",
                capabilities=["quant factor R&D", "model optimisation", "report-driven factor mining"],
            )
        elif engine == "nautilus-trader":
            import nautilus_trader

            base.update(
                installed=True, version=getattr(nautilus_trader, "__version__", _pkg_version("nautilus_trader")), configured=True,
                notes="NautilusTrader installed in WSL Python 3.14 venv; deterministic backtest/live engine available for sidecar jobs.",
                capabilities=["event-driven backtest", "live execution", "multi-venue adapters"],
            )
        elif engine == "hummingbot":
            import hummingbot  # noqa: F401

            base.update(
                installed=True, version=_pkg_version("hummingbot"), configured=True,
                notes="Hummingbot installed in WSL Python 3.12 venv. Paper trading needs no exchange keys; live market making/arbitrage needs exchange keys.",
                capabilities=["market making", "arbitrage", "TWAP/grid/DCA", "paper trading"],
            )
        else:
            base.update(installed=False, configured=False, notes=f"Unknown engine '{engine}'.")
    except Exception as exc:  # pragma: no cover - depends on env
        base.update(status="error", installed=False, configured=False, error=f"{type(exc).__name__}: {str(exc)[:240]}")
    base["checked_at"] = datetime.now(timezone.utc).isoformat()
    return base


_CACHE: Dict[str, Dict[str, Any]] = {}


class Handler(BaseHTTPRequestHandler):
    server_version = "OmniEngineSidecar/1.0"

    def do_GET(self):
        if self.path.rstrip("/") in ("", "/health", "/status"):
            engine = self.server.engine  # type: ignore[attr-defined]
            data = _CACHE.get(engine) or _info(engine)
            raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def log_message(self, fmt, *args):
        return


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    # Warm the info cache before binding the port so /health answers instantly
    # (qlib's first import can take several seconds).
    _CACHE[args.engine] = _info(args.engine)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.engine = args.engine  # type: ignore[attr-defined]
    print(f"[{args.engine}] sidecar listening on {args.host}:{args.port} version={_CACHE[args.engine].get('version')}", flush=True)
    srv.serve_forever()
