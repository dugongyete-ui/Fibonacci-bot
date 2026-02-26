"""
Flask web server — Telegram Mini App
Serves real-time XAU/USD chart with Fibonacci + multi-timeframe trend overlay.
"""

import os
import threading
import time
import logging
from flask import Flask, jsonify, send_from_directory

logger = logging.getLogger("WebApp")

app = Flask(__name__, static_folder="static")
app.logger.disabled = True

# ── Shared state (thread-safe) ────────────────────────────────
_lock  = threading.Lock()
_state = {
    "signal":             None,
    "fib_analysis":       None,
    "htf_trend":          None,
    "candles":            [],
    "is_active":          False,
    "last_update":        0,
    "stats":              {"win": 0, "lose": 0, "total": 0},
    "trend_change":       None,   # {"from": "up", "to": "down", "at": timestamp}
    "trend_change_seq":   0,      # increments on every trend change (for frontend detection)
}

_server_ready = threading.Event()


def update_data(signal: dict | None,
                candles_df,
                is_active: bool,
                stats: dict | None = None,
                fib_analysis: dict | None = None,
                htf_trend: dict | None = None):
    """
    Called from the asyncio bot thread to update shared state.
    Converts DataFrame candles to a serialisable list of dicts.
    """
    rows = []
    if candles_df is not None and not candles_df.empty:
        for _, row in candles_df.tail(200).iterrows():
            try:
                ts = int(row["time"].timestamp())
            except Exception:
                ts = int(row["time"])
            rows.append({
                "time":  ts,
                "open":  round(float(row["open"]),  5),
                "high":  round(float(row["high"]),  5),
                "low":   round(float(row["low"]),   5),
                "close": round(float(row["close"]), 5),
            })

    sig_copy = None
    if signal:
        sig_copy = {k: v for k, v in signal.items() if k != "fib_levels"}
        if "fib_levels" in signal:
            sig_copy["fib_levels"] = {
                k: float(v) for k, v in signal["fib_levels"].items()
            }

    fib_copy = None
    if fib_analysis:
        fib_copy = {k: v for k, v in fib_analysis.items() if k != "fib_levels"}
        if "fib_levels" in fib_analysis:
            fib_copy["fib_levels"] = {
                k: float(v) for k, v in fib_analysis["fib_levels"].items()
            }

    htf_copy = dict(htf_trend) if htf_trend else None

    with _lock:
        _state["signal"]       = sig_copy
        _state["fib_analysis"] = fib_copy
        # Only update htf_trend if a value is provided — let update_htf() be the
        # primary setter so its trend-change detection is always authoritative.
        if htf_copy is not None:
            _state["htf_trend"] = htf_copy
        _state["candles"]      = rows
        _state["is_active"]    = is_active
        _state["last_update"]  = time.time()
        if stats:
            _state["stats"] = dict(stats)


def update_htf(htf_trend: dict):
    """Lightweight update — refresh HTF trend and detect direction changes."""
    with _lock:
        prev = _state.get("htf_trend")
        new  = dict(htf_trend) if htf_trend else None
        _state["htf_trend"] = new

        # Record trend change event for frontend
        if (new and prev
                and prev.get("trend") in ("up", "down")
                and new.get("trend") in ("up", "down")
                and prev.get("trend") != new.get("trend")):
            _state["trend_change"]     = {"from": prev["trend"], "to": new["trend"], "at": time.time()}
            _state["trend_change_seq"] = _state.get("trend_change_seq", 0) + 1


# ── Routes ────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/api/data")
def api_data():
    with _lock:
        return jsonify({
            "signal":           _state["signal"],
            "fib_analysis":     _state["fib_analysis"],
            "htf_trend":        _state["htf_trend"],
            "candles":          _state["candles"],
            "is_active":        _state["is_active"],
            "last_update":      _state["last_update"],
            "stats":            _state["stats"],
            "trend_change":     _state.get("trend_change"),
            "trend_change_seq": _state.get("trend_change_seq", 0),
        })


@app.route("/health")
def health():
    return jsonify({"status": "ok", "timestamp": time.time()})


@app.route("/ping")
def ping():
    return "pong", 200


# ── Server runner ─────────────────────────────────────────────

def run(port: int = None):
    if port is None:
        port = int(os.environ.get("PORT", 5000))
    import logging as _logging
    _logging.getLogger("werkzeug").setLevel(_logging.ERROR)
    logger.info(f"🌐 Web App running on port {port}")
    _server_ready.set()
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True)


def start_in_thread(port: int = None):
    if port is None:
        port = int(os.environ.get("PORT", 5000))
    t = threading.Thread(target=run, args=(port,), daemon=True)
    t.start()
    _server_ready.wait(timeout=5)
    # Give Flask extra time to actually bind to the socket before returning
    # This prevents health check race conditions during deployment startup
    import socket as _socket
    for _ in range(20):
        try:
            s = _socket.create_connection(("127.0.0.1", port), timeout=0.5)
            s.close()
            break
        except OSError:
            time.sleep(0.3)
    return t
