"""Rotating pool of API keys per credential environment variable.

The primary key keeps its historical env var (``TWELVEDATA_API_KEY``); extra
keys live beside it as numbered variables (``TWELVEDATA_API_KEY_2``,
``TWELVEDATA_API_KEY_3``, ...) in the same local ``.env`` file.  Keeping the
primary variable unchanged means every existing single-key install and every
caller that reads ``settings.TWELVEDATA_API_KEY`` keeps working.

This module is intentionally secret-safe:

* raw keys are never logged or returned by status helpers,
* cooldowns are keyed by a SHA-256 fingerprint scoped to the base variable,
* callers rotate on throttling/quota/auth failures and only skip a provider
  when *every* configured key is cooling down,
* adding/removing keys hot-reloads immediately; persisted pools survive a
  process restart because they are read back from ``.env``.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.config import BACKEND_DIR, get_settings

# Extra slot names: BASE_2, BASE_3, ... BASE_10.  ``BASE`` itself is slot 1.
_POOL_SUFFIX_RE = re.compile(r"^([A-Z][A-Z0-9_]*?)_([2-9]|[1-9][0-9]+)$")
_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*)$")

_LOCK = threading.RLock()
_COOLDOWNS: Dict[Tuple[str, str], Tuple[float, str]] = {}
_NEXT_INDEX: Dict[str, int] = {}

_ENV_CACHE_KEY: Optional[Tuple[str, int, int]] = None
_ENV_CACHE_VALUES: Dict[str, str] = {}

RATE_LIMIT_BACKOFF_SECONDS = 60.0
AUTH_BACKOFF_SECONDS = 900.0

_DAILY_TOKENS = (
    "for the day", "daily", "today", "per day", "24 hour", "24-hour",
    "quota exceeded", "insufficient_quota", "exceeded your current quota",
    "credit balance", "billing hard limit",
)
# Short-window throttles must be checked before the daily-quota tokens: vendors
# reuse the same "credits" vocabulary for per-minute limits. Twelve Data, for
# example, answers "You have run out of API credits for the current minute.
# 9 API credits were used, with the current limit being 8. Wait for the next
# minute..." — that is a 60-second cooldown, not a lockout until UTC midnight.
_MINUTE_TOKENS = (
    "current minute", "next minute", "this minute", "per minute",
    "minute limit", "requests per minute", "per-minute", "minutely",
)
_RATE_TOKENS = (
    "rate limit", "too many requests", "api limit", "limit reached",
    "call frequency", "credits", "throttl",
)
_AUTH_TOKENS = (
    "invalid api key", "invalid key", "unauthorized", "forbidden",
    "not authorized", "authentication failed", "bad key",
)


def pool_index(env: str) -> Optional[int]:
    """Return the slot number for an extra key env var, or ``None``."""
    match = _POOL_SUFFIX_RE.match(str(env or ""))
    if not match:
        return None
    try:
        return int(match.group(2))
    except ValueError:  # pragma: no cover - regex guarantees digits
        return None


def pool_base_env(env: str) -> Optional[str]:
    """Return the primary env var name for a numbered extra key var."""
    match = _POOL_SUFFIX_RE.match(str(env or ""))
    return match.group(1) if match else None


def env_for_slot(base: str, number: int) -> str:
    """Env var name for 1-based slot ``number`` (slot 1 is the primary)."""
    return base if int(number) <= 1 else f"{base}_{int(number)}"


def _active_env_file() -> Path:
    try:
        from app.services.connections import env_file_path

        return env_file_path()
    except Exception:  # pragma: no cover - defensive
        cwd_env = Path.cwd() / ".env"
        return cwd_env if cwd_env.exists() else BACKEND_DIR / ".env"


def _can_read_env_file(path: Path) -> bool:
    """Never let the test suite inherit the operator's production key pool."""
    try:
        env_name = str(getattr(get_settings(), "ENVIRONMENT", "") or "").lower()
    except Exception:  # pragma: no cover - defensive
        env_name = ""
    if env_name != "test":
        return True
    try:
        return path.resolve() != (BACKEND_DIR / ".env").resolve()
    except OSError:  # pragma: no cover - defensive
        return False


def _parse_env_value(raw: str) -> str:
    value = str(raw or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        quote = value[0]
        value = value[1:-1]
        if quote == '"':
            value = value.replace('\\"', '"').replace("\\\\", "\\")
    return value.strip()


def _read_env_file(path: Path) -> Dict[str, str]:
    global _ENV_CACHE_KEY, _ENV_CACHE_VALUES
    try:
        stat = path.stat()
    except OSError:
        return {}
    cache_key = (str(path), int(stat.st_mtime_ns), int(stat.st_size))
    if _ENV_CACHE_KEY == cache_key:
        return dict(_ENV_CACHE_VALUES)
    try:
        text = path.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return {}
    values: Dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ENV_LINE_RE.match(line)
        if not match:
            continue
        values[match.group(1)] = _parse_env_value(match.group(2))
    _ENV_CACHE_KEY = cache_key
    _ENV_CACHE_VALUES = dict(values)
    return values


def invalidate_cache() -> None:
    global _ENV_CACHE_KEY, _ENV_CACHE_VALUES
    with _LOCK:
        _ENV_CACHE_KEY = None
        _ENV_CACHE_VALUES = {}


def _extras_for(base: str) -> Dict[str, str]:
    """Non-empty numbered extras for ``base`` from env overrides and .env."""
    out: Dict[str, str] = {}
    path = _active_env_file()
    if _can_read_env_file(path):
        for env, raw in _read_env_file(path).items():
            if pool_base_env(env) != base:
                continue
            value = str(raw or "").strip()
            if value:
                out[env] = value
    for env, raw in os.environ.items():
        if pool_base_env(env) != base:
            continue
        value = str(raw or "").strip()
        if value:
            out[env] = value
    return out


def _primary_for(base: str) -> str:
    return str(getattr(get_settings(), base, "") or "").strip()


def pool_entries(base: str) -> List[Dict[str, Any]]:
    """Ordered, non-empty key slots for ``base`` (raw keys stay server-side)."""
    entries: List[Dict[str, Any]] = []
    primary = _primary_for(base)
    if primary:
        entries.append({"env": base, "key": primary, "index": 1, "primary": True})
    extras = _extras_for(base)
    ordered = sorted(extras.items(), key=lambda item: pool_index(item[0]) or 10 ** 9)
    for env, key in ordered:
        index = pool_index(env)
        if index is None:
            continue
        entries.append({"env": env, "key": key, "index": index, "primary": False})
    return entries


def keys_for(base: str) -> List[str]:
    """All configured raw keys for ``base``, deduplicated in slot order."""
    seen = set()
    out: List[str] = []
    for entry in pool_entries(base):
        key = entry["key"]
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def has_keys(base: str) -> bool:
    return bool(keys_for(base))


def _fingerprint(base: str, key: str) -> Tuple[str, str]:
    digest = hashlib.sha256(f"{base}:{key}".encode("utf-8")).hexdigest()[:32]
    return base, digest


def _remaining(base: str, key: str, now: Optional[float] = None) -> Tuple[float, Optional[str]]:
    now_m = time.monotonic() if now is None else now
    deadline, reason = _COOLDOWNS.get(_fingerprint(base, key), (0.0, ""))
    rem = deadline - now_m
    if rem <= 0:
        return 0.0, None
    return rem, reason or None


def cooldown_state(base: str, key: str) -> Dict[str, Any]:
    rem, reason = _remaining(base, key)
    return {
        "cooldown_seconds": int(math.ceil(rem)) if rem > 0 else 0,
        "cooldown_reason": reason,
    }


def attempt_keys(base: str) -> List[str]:
    """Available keys in round-robin order, starting at the next healthy key.

    The rotation pointer advances once per top-level provider call so load is
    spread across keys (useful for per-minute limits) while failover within a
    single call walks the remaining healthy keys.
    """
    with _LOCK:
        all_keys = keys_for(base)
        if not all_keys:
            return []
        now = time.monotonic()
        available = [key for key in all_keys if _remaining(base, key, now)[0] <= 0]
        if not available:
            return []
        start = _NEXT_INDEX.get(base, 0) % len(available)
        _NEXT_INDEX[base] = (start + 1) % len(available)
        return available[start:] + available[:start]


def next_key(base: str) -> Optional[str]:
    keys = attempt_keys(base)
    return keys[0] if keys else None


def available_count(base: str) -> int:
    now = time.monotonic()
    return sum(1 for key in keys_for(base) if _remaining(base, key, now)[0] <= 0)


def _parse_retry_after(raw: Any, *, maximum: float) -> Optional[float]:
    if raw is None:
        return None
    try:
        parsed = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed <= 0:
        return None
    return min(max(parsed, 5.0), maximum)


def seconds_until_utc_midnight(now: Optional[datetime] = None) -> float:
    now_dt = now or datetime.now(timezone.utc)
    next_day = (now_dt + timedelta(days=1)).date()
    midnight = datetime(next_day.year, next_day.month, next_day.day, tzinfo=timezone.utc)
    return max(60.0, min(86400.0, (midnight - now_dt).total_seconds() + 5.0))


def _classify_reason(status_code: Optional[int], reason: Optional[str], text: str) -> str:
    lower = (text or "").lower()
    if status_code in (401, 403):
        return "auth"
    if reason == "auth" or any(token in lower for token in _AUTH_TOKENS):
        return "auth"
    # A minute-scoped throttle always wins over daily wording in the same body.
    if any(token in lower for token in _MINUTE_TOKENS):
        return "rate_limit"
    if reason == "quota" or any(token in lower for token in _DAILY_TOKENS):
        return "quota"
    if reason == "rate_limit" or status_code == 429:
        return "rate_limit"
    if any(token in lower for token in _RATE_TOKENS):
        return "rate_limit"
    return "rate_limit"


def note_failure(
    base: str,
    key: str,
    *,
    status_code: Optional[int] = None,
    retry_after: Any = None,
    reason: Optional[str] = None,
    text: str = "",
) -> float:
    """Cool down one key after throttling/quota/auth failure; returns delay."""
    if not base or not key:
        return 0.0
    kind = _classify_reason(status_code, reason, text)
    if kind == "auth":
        delay = AUTH_BACKOFF_SECONDS
    elif kind == "quota":
        parsed = _parse_retry_after(retry_after, maximum=86400.0)
        delay = parsed if parsed is not None else seconds_until_utc_midnight()
    else:
        parsed = _parse_retry_after(retry_after, maximum=3600.0)
        delay = parsed if parsed is not None else RATE_LIMIT_BACKOFF_SECONDS
    with _LOCK:
        fp = _fingerprint(base, key)
        now = time.monotonic()
        deadline = now + delay
        previous, _old_reason = _COOLDOWNS.get(fp, (0.0, ""))
        deadline = max(deadline, previous)
        _COOLDOWNS[fp] = (deadline, kind)
    return delay


def provider_cooldown_remaining(base: str) -> float:
    """Seconds until *any* key is healthy again (0 if one is ready now)."""
    keys = keys_for(base)
    if not keys:
        return 0.0
    now = time.monotonic()
    remaining = [_remaining(base, key, now)[0] for key in keys]
    if any(rem <= 0 for rem in remaining):
        return 0.0
    return min(remaining)


def clear_cooldowns(base: Optional[str] = None) -> None:
    """Forget cooldowns (and rotation position) for one base or all bases."""
    with _LOCK:
        if base is None:
            _COOLDOWNS.clear()
            _NEXT_INDEX.clear()
            return
        for fp in [fp for fp in _COOLDOWNS if fp[0] == base]:
            _COOLDOWNS.pop(fp, None)
        _NEXT_INDEX.pop(base, None)


def reset_base(base: str) -> None:
    """Credential change: clear cooldowns/rotation and file cache for ``base``."""
    invalidate_cache()
    clear_cooldowns(base)


def reset() -> None:
    """Test/emergency helper: forget all cooldowns, rotation and env cache."""
    with _LOCK:
        _COOLDOWNS.clear()
        _NEXT_INDEX.clear()
    invalidate_cache()


def masked_entries(base: str) -> List[Dict[str, Any]]:
    """Secret-free status rows for UI/API (masking is applied by caller)."""
    out: List[Dict[str, Any]] = []
    for entry in pool_entries(base):
        state = cooldown_state(base, entry["key"])
        out.append(
            {
                "env": entry["env"],
                "index": entry["index"],
                "primary": entry["primary"],
                "key": entry["key"],  # caller must mask before exposing
                **state,
            }
        )
    return out
