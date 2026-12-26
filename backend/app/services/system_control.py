"""Supervisor-aware system controls (UAC-free API self-restart).

When the API runs as a child of ``backend/scripts/supervisor.py`` it receives
``OMNITRADER_SUPERVISED=1`` and ``OMNITRADER_SUPERVISOR_PID``.  Exiting the API
process makes the always-on supervisor respawn it a few seconds later, so an
authenticated superuser can request a restart through the API without stopping
the SYSTEM-owned scheduled task (which is what previously required UAC).

Safety properties:

* only works when the supervisor marker is present (refuses otherwise so an
  unsupervised/dev process never kills itself unexpectedly),
* superuser-only HTTP route + explicit ``confirm: true`` body,
* single in-flight restart and a >= 15 s rate limit between requests,
* logs audit metadata (user id / pid) but never secrets.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

RESTART_RATE_LIMIT_SECONDS = 15.0
RESTART_DELAY_SECONDS = 0.75

_LOCK = threading.Lock()
_last_restart_at: Optional[float] = None
_last_restart_requested_at: Optional[str] = None
_restart_in_flight = False


class NotSupervised(RuntimeError):
    """Raised when the API is not running under the supervisor."""


class RestartRateLimited(RuntimeError):
    """Raised when a restart is requested too soon after the previous one."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__(
            f"Restart already in progress or rate-limited; retry in {self.retry_after_seconds}s"
        )


def is_supervised() -> bool:
    flag = (os.environ.get("OMNITRADER_SUPERVISED") or "").strip().lower()
    return flag in ("1", "true", "yes", "on")


def supervisor_pid() -> Optional[int]:
    raw = (os.environ.get("OMNITRADER_SUPERVISOR_PID") or "").strip()
    if not raw:
        return None
    try:
        pid = int(raw)
    except ValueError:
        return None
    return pid if pid > 0 else None


def _rate_limit_remaining() -> int:
    if _last_restart_at is None:
        return 0
    elapsed = time.monotonic() - _last_restart_at
    remaining = RESTART_RATE_LIMIT_SECONDS - elapsed
    return 0 if remaining <= 0 else int(math.ceil(remaining))


def system_status() -> Dict[str, Any]:
    """Non-secret system info for the Settings -> System panel."""
    from app.config import get_settings

    settings = get_settings()
    supervised = is_supervised()
    with _LOCK:
        in_flight = _restart_in_flight
        remaining = _rate_limit_remaining()
        last_at = _last_restart_requested_at
    return {
        "supervised": supervised,
        "api_pid": os.getpid(),
        "supervisor_pid": supervisor_pid(),
        "self_restart_available": supervised,
        "restart_in_flight": in_flight,
        "restart_rate_limit_seconds": int(RESTART_RATE_LIMIT_SECONDS),
        "restart_retry_after_seconds": remaining,
        "last_restart_requested_at": last_at,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "paper_only": {
            "broker": settings.BROKER,
            "paper_only": settings.PAPER_ONLY,
            "live_trading_enabled": settings.LIVE_TRADING_ENABLED,
            "execution_dry_run": settings.EXECUTION_DRY_RUN,
            "require_live_confirm": settings.REQUIRE_LIVE_CONFIRM,
            "live_trading_ack_blank": not bool((settings.LIVE_TRADING_ACK or "").strip()),
        },
        "restart_delay_seconds": RESTART_DELAY_SECONDS,
    }


def _restart_worker(delay: float) -> None:
    time.sleep(max(0.0, delay))
    logger.warning("Self-restart: exiting API pid=%s for supervisor respawn", os.getpid())
    os._exit(0)


def schedule_self_restart(delay: float = RESTART_DELAY_SECONDS) -> Dict[str, Any]:
    """Schedule an ``os._exit(0)`` so the supervisor respawns the API.

    Raises :class:`NotSupervised` outside the supervisor and
    :class:`RestartRateLimited` when a restart is already pending or happened
    within the last ``RESTART_RATE_LIMIT_SECONDS``.
    """
    global _last_restart_at, _last_restart_requested_at, _restart_in_flight

    if not is_supervised():
        raise NotSupervised(
            "API is not running under the OmniTrader supervisor; self-restart is unavailable"
        )
    with _LOCK:
        if _restart_in_flight:
            raise RestartRateLimited(RESTART_RATE_LIMIT_SECONDS)
        remaining = _rate_limit_remaining()
        if remaining > 0:
            raise RestartRateLimited(remaining)
        _restart_in_flight = True
        _last_restart_at = time.monotonic()
        _last_restart_requested_at = datetime.now(timezone.utc).isoformat()
        pid = os.getpid()
        sup_pid = supervisor_pid()
        logger.info(
            "Self-restart scheduled: api_pid=%s supervisor_pid=%s delay=%.2fs",
            pid,
            sup_pid,
            delay,
        )
        thread = threading.Thread(
            target=_restart_worker,
            args=(delay,),
            name="omnitrader-self-restart",
            daemon=True,
        )
        thread.start()
    return {
        "scheduled": True,
        "pid": pid,
        "supervisor_pid": sup_pid,
        "exit_in_seconds": delay,
    }


def reset_for_tests() -> None:
    """Clear restart rate-limit state (tests only)."""
    global _last_restart_at, _last_restart_requested_at, _restart_in_flight
    with _LOCK:
        _last_restart_at = None
        _last_restart_requested_at = None
        _restart_in_flight = False
