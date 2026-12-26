"""Kronos forecast sidecar.

Local HTTP service wrapping the upstream Kronos K-line foundation model
(NeoQuasar/Kronos-small + Kronos-Tokenizer-base, CPU).  It is optional: if weights
cannot be loaded, /health reports the error and OmniTrader continues without it.

Endpoints:
  GET  /health
  POST /forecast  {"bars":[{"timestamp": <unix s>, "open":..,"high":..,"low":..,"close":..,"volume":..}, ...],
                   "pred_len": 12, "freq": "1min", "sample_count": 1}
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KRONOS_DIR = os.path.join(ROOT, "upstream", "Kronos")
if KRONOS_DIR not in sys.path:
    sys.path.insert(0, KRONOS_DIR)

MODEL_ID = os.getenv("KRONOS_MODEL", "NeoQuasar/Kronos-small")
TOKENIZER_ID = os.getenv("KRONOS_TOKENIZER", "NeoQuasar/Kronos-Tokenizer-base")
PORT = int(os.getenv("KRONOS_PORT", "6910"))
MAX_CONTEXT = int(os.getenv("KRONOS_MAX_CONTEXT", "512"))

_lock = threading.Lock()
_predictor = None
_load_error = None
_model_loaded_at = None
_torch_device = None


def _load():
    global _predictor, _load_error, _model_loaded_at, _torch_device
    if _predictor is not None or _load_error is not None:
        return _predictor
    try:
        import torch  # noqa: F401
        from model import Kronos, KronosTokenizer, KronosPredictor

        tokenizer = KronosTokenizer.from_pretrained(TOKENIZER_ID)
        model = Kronos.from_pretrained(MODEL_ID)
        model.eval()
        _torch_device = "cuda" if torch.cuda.is_available() else "cpu"
        _predictor = KronosPredictor(model, tokenizer, device=_torch_device, max_context=MAX_CONTEXT)
        _model_loaded_at = time.time()
        _load_error = None
    except Exception as exc:  # pragma: no cover - depends on HF/network
        _load_error = f"{type(exc).__name__}: {str(exc)[:300]}"
    return _predictor


def _forecast(body: dict) -> dict:
    import pandas as pd

    bars = body.get("bars") or []
    if not isinstance(bars, list) or len(bars) < 32:
        return {"error": "need at least 32 bars"}
    pred_len = int(body.get("pred_len") or 12)
    pred_len = max(1, min(60, pred_len))
    freq = str(body.get("freq") or "1min")
    sample_count = max(1, min(3, int(body.get("sample_count") or 1)))
    rows = []
    for b in bars[-MAX_CONTEXT:]:
        try:
            ts = b.get("timestamp")
            if ts is None:
                continue
            rows.append({
                "timestamp": pd.to_datetime(float(ts), unit="s", utc=True),
                "open": float(b["open"]), "high": float(b["high"]), "low": float(b["low"]),
                "close": float(b["close"]), "volume": float(b.get("volume") or 0.0),
            })
        except Exception:
            continue
    if len(rows) < 32:
        return {"error": "not enough valid bars"}
    df = pd.DataFrame(rows)
    # Keep the most recent MAX_CONTEXT bars; Kronos-small expects <= 512.
    if len(df) > MAX_CONTEXT:
        df = df.iloc[-MAX_CONTEXT:].reset_index(drop=True)
    step = pd.Timedelta(freq) if not freq.isdigit() else pd.Timedelta(minutes=int(freq))
    x_timestamp = df["timestamp"]
    y_timestamp = pd.Series(pd.date_range(start=x_timestamp.iloc[-1] + step, periods=pred_len, freq=step))
    x_df = df[["open", "high", "low", "close", "volume"]].copy()
    with _lock:
        predictor = _load()
        if predictor is None:
            return {"error": f"model not loaded: {_load_error}"}
        pred = predictor.predict(
            df=x_df, x_timestamp=x_timestamp, y_timestamp=y_timestamp,
            pred_len=pred_len, T=1.0, top_p=0.9, sample_count=sample_count, verbose=False,
        )
    last_close = float(df["close"].iloc[-1])
    out = []
    for ts, row in pred.iterrows():
        out.append({
            "timestamp": int(pd.Timestamp(ts).timestamp()),
            "open": round(float(row["open"]), 6), "high": round(float(row["high"]), 6),
            "low": round(float(row["low"]), 6), "close": round(float(row["close"]), 6),
            "volume": round(float(row.get("volume", 0.0)), 4),
        })
    final_close = out[-1]["close"] if out else last_close
    return {
        "model": MODEL_ID, "tokenizer": TOKENIZER_ID, "device": _torch_device,
        "last_close": last_close, "pred_len": pred_len, "freq": freq,
        "expected_return_pct": round((final_close / last_close - 1.0) * 100.0, 4) if last_close > 0 else None,
        "direction": "up" if final_close > last_close else ("down" if final_close < last_close else "flat"),
        "forecast": out, "generated_at": datetime.now(timezone.utc).isoformat(),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "OmniKronos/1.0"

    def _send(self, code: int, payload: dict):
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.rstrip("/") in ("", "/health"):
            self._send(200, {
                "status": "ok", "service": "kronos", "model": MODEL_ID, "tokenizer": TOKENIZER_ID,
                "loaded": _predictor is not None, "load_error": _load_error,
                "model_loaded_at": _model_loaded_at, "device": _torch_device,
                "upstream": KRONOS_DIR, "timestamp": time.time(),
            })
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path.rstrip("/") != "/forecast":
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            result = _forecast(body)
            self._send(400 if "error" in result else 200, result)
        except Exception as exc:  # pragma: no cover
            self._send(500, {"error": f"{type(exc).__name__}: {str(exc)[:200]}", "trace": traceback.format_exc()[-600:]})

    def log_message(self, fmt, *args):  # keep stdout/stderr quiet
        return


def _warm():
    # Load weights in the background so /health can report readiness and the
    # first user request does not pay the cold-start cost.
    with _lock:
        _load()


if __name__ == "__main__":
    import threading

    threading.Thread(target=_warm, name="kronos-warm", daemon=True).start()
    print(f"[kronos] listening on 127.0.0.1:{PORT} model={MODEL_ID} upstream={KRONOS_DIR}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
