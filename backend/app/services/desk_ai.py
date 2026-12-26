"""AI council for the Autonomous Desk — configurable models with failover.

The desk never bets on a single LLM.  A roster of provider/model candidates is
built from the operator's configured provider keys plus every enabled provider
the user saved under Settings → AI Providers.  The engine can route
automatically (healthiest model first, failing over down the roster) or pin a
manual primary model; in manual mode auto-failover can still be left on so a
dead key, exhausted balance or bad response is replaced without stopping the
desk.

This module only reviews a proposed paper setup.  It cannot change symbol,
side, size, leverage or stops, and it has no access to live order routing.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.desk import DeskAIPreference
from app.models.llm_provider import LLMProvider
from app.models.user import User
from app.services import key_pool
from app.services.llm_client import _PROVIDERS, LLMClient, LLMError
from app.services.llm_providers import private_endpoint_override, row_to_config

logger = logging.getLogger(__name__)
settings = get_settings()

# --------------------------------------------------------------------------- #
# Roster
# --------------------------------------------------------------------------- #
PROVIDER_LABELS: Dict[str, str] = {
    "groq": "Groq",
    "tokenharbor": "Token Harbor",
    "deepseek": "DeepSeek",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google",
    "openrouter": "OpenRouter",
    "cerebras": "Cerebras",
    "together": "Together",
    "mistral": "Mistral",
    "xai": "xAI",
    "ollama": "Ollama",
}

# Curated text models for providers that have an env key.  Order matters: it is
# the default auto chain (fast, reliable models first).  Additional providers
# with keys are appended automatically with their default model, and every
# enabled row in Settings → AI Providers joins the roster as ``user:<id>``.
ENV_MODEL_ROSTER: List[Tuple[str, List[str]]] = [
    ("groq", ["qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"]),
    ("tokenharbor", ["deepseek-v4.1-flash:free", "deepseek-v4-flash:free", "mimo-v2.6-flash:free"]),
    ("deepseek", ["deepseek-chat", "deepseek-reasoner"]),
    ("openai", ["gpt-4o-mini", "gpt-4.1-mini"]),
]

MAX_ATTEMPTS = 4                 # bound latency per decision
PER_CALL_TIMEOUT = 7.5           # seconds, per candidate
REVIEW_DEADLINE = 13.0           # seconds, whole failover chain
TEST_TIMEOUT = 8.0

SYSTEM_PROMPT = (
    "You are the risk council for a PAPER-ONLY trading desk simulation. "
    "You receive a proposed setup as JSON. Judge it ONLY from those numbers; never invent, flip or ignore data. "
    "The deterministic quant gate has ALREADY verified: fresh live quote, liquidity, round-trip cost vs 15m move, "
    "ATR band, 3m/15m/60m trend alignment in the proposed direction, stop, target and >= 2R reward/risk. "
    "Your job is a final coherence check: does the data support the proposed side, or is it a chase / reversal trap? "
    "Rules: (1) Read return signs literally: negative = falling, positive = rising. "
    "(2) For a SHORT, falling 3m/15m/60m returns support the side; for a LONG, rising returns support it. "
    "(3) Session win-rate, drawdown and small equity are context, NOT by themselves grounds to reject a setup that passes the quant gate. "
    "(4) Do not call a short in a falling market 'chasing' unless 1m or 3m shows a sharp bounce against the side. "
    "Approve when the three timeframes agree with the side; REJECT only for a specific factual conflict you can point to in the numbers; "
    "WAIT if genuinely unclear. Reply with ONLY one JSON object and no markdown: "
    '{"verdict":"APPROVE"|"REJECT"|"WAIT","confidence":0-100,"thesis":"one concise sentence citing the numbers",'
    '"risk":"one concise sentence"}.'
)


@dataclass
class AICandidate:
    id: str
    provider: str
    provider_label: str
    model: str
    label: str
    source: str                  # env | user
    available: bool = True
    row_id: Optional[str] = None
    base_url: Optional[str] = None
    order: int = 0
    detail: str = ""

    @property
    def health_key(self) -> str:
        return f"{self.id}|{self.model}|{self.base_url or ''}"


# In-memory health is process-wide and keyed by provider+model+endpoint.
_HEALTH: Dict[str, Dict[str, Any]] = {}
_LAST_REVIEWS: Dict[str, Dict[str, Any]] = {}
_ROSTER_LOCKS: "Dict[int, asyncio.Lock]" = {}


class DeskAIError(ValueError):
    """Invalid AI council preference supplied by the user."""


def _now_iso(ts: Optional[float] = None) -> Optional[str]:
    if not ts:
        return None
    return (
        datetime.fromtimestamp(ts, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _provider_label(provider: str, fallback: Optional[str] = None) -> str:
    if fallback:
        return fallback
    return PROVIDER_LABELS.get(provider, provider.replace("_", " ").title())


def _env_has_key(provider: str) -> bool:
    spec = _PROVIDERS.get(provider)
    if not spec:
        return False
    key_env = spec.get("key")
    if not key_env:
        return False
    try:
        return bool(key_pool.keys_for(key_env))
    except Exception:
        return bool(getattr(settings, key_env, ""))


def _env_candidates() -> List[AICandidate]:
    out: List[AICandidate] = []
    seen_providers = set()
    order = 0
    for provider, models in ENV_MODEL_ROSTER:
        if provider not in _PROVIDERS or not _env_has_key(provider):
            continue
        seen_providers.add(provider)
        plabel = _provider_label(provider)
        for model in models:
            out.append(
                AICandidate(
                    id=f"env:{provider}:{model}",
                    provider=provider,
                    provider_label=plabel,
                    model=model,
                    label=f"{plabel} · {model}",
                    source="env",
                    available=True,
                    order=order,
                )
            )
            order += 1
    # Any other provider the operator adds a key for joins automatically.
    for provider, spec in _PROVIDERS.items():
        if provider in seen_providers or provider == "ollama":
            continue
        if not _env_has_key(provider):
            continue
        model = str(spec.get("model") or "")
        if not model:
            continue
        plabel = _provider_label(provider)
        out.append(
            AICandidate(
                id=f"env:{provider}:{model}",
                provider=provider,
                provider_label=plabel,
                model=model,
                label=f"{plabel} · {model}",
                source="env",
                available=True,
                order=order,
            )
        )
        order += 1
    return out


async def _user_candidates(db: AsyncSession, user_id: str) -> List[AICandidate]:
    rows = (
        await db.execute(
            select(LLMProvider)
            .where(LLMProvider.user_id == user_id, LLMProvider.enabled.is_(True))
            .order_by(LLMProvider.is_default.desc(), LLMProvider.created_at.asc())
        )
    ).scalars().all()
    out: List[AICandidate] = []
    for row in rows:
        label = f"{row.label or row.name} · {row.model}"
        out.append(
            AICandidate(
                id=f"user:{row.id}",
                provider=row.name,
                provider_label=row.label or row.name,
                model=row.model,
                label=label,
                source="user",
                available=bool(row.base_url and row.model),
                row_id=str(row.id),
                base_url=row.base_url,
                detail="custom provider" + (" · default" if row.is_default else ""),
            )
        )
    return out


async def list_candidates(db: AsyncSession, user_id: str) -> List[AICandidate]:
    """Full roster: configured env providers first, then user-saved providers."""
    env = _env_candidates()
    user = await _user_candidates(db, user_id)
    for i, cand in enumerate(user):
        cand.order = len(env) + i
    return [*env, *user]


# --------------------------------------------------------------------------- #
# Health tracking
# --------------------------------------------------------------------------- #
def _health_entry(cand: AICandidate) -> Dict[str, Any]:
    entry = _HEALTH.get(cand.health_key)
    if entry is None:
        entry = {
            "failures": 0,
            "cooldown_until": 0.0,
            "latency_ms": None,
            "last_error": None,
            "last_ok_at": None,
            "last_attempt_at": None,
        }
        _HEALTH[cand.health_key] = entry
    return entry


def _classify_failure(message: str) -> Tuple[bool, str]:
    low = message.lower()
    billing = any(
        token in low
        for token in ("402", "429", "insufficient", "credit", "quota", "rate limit", "billing")
    )
    if billing:
        return True, "quota/balance"
    if "401" in low or "403" in low or "unauthorized" in low or "no api key" in low:
        return False, "auth"
    if "timed out" in low or "timeout" in low:
        return False, "timeout"
    if "invalid" in low and "verdict" in low:
        return False, "bad response"
    if "empty response" in low:
        return False, "empty response"
    return False, "error"


def _mark_ok(cand: AICandidate, latency_ms: float) -> None:
    entry = _health_entry(cand)
    entry.update(
        {
            "failures": 0,
            "cooldown_until": 0.0,
            "latency_ms": round(latency_ms, 1),
            "last_error": None,
            "last_ok_at": time.time(),
            "last_attempt_at": time.time(),
        }
    )


def _mark_fail(cand: AICandidate, message: str) -> None:
    entry = _health_entry(cand)
    now = time.time()
    failures = int(entry.get("failures") or 0) + 1
    billing, _kind = _classify_failure(message)
    base = 120.0 if billing else 15.0
    cooldown = min(600.0, base * (2 ** min(failures - 1, 4)))
    entry.update(
        {
            "failures": failures,
            "cooldown_until": now + cooldown,
            "last_error": (message or "provider failed")[:180],
            "last_attempt_at": now,
        }
    )


def _is_cooling(cand: AICandidate, now: float) -> bool:
    entry = _HEALTH.get(cand.health_key)
    if not entry:
        return False
    return float(entry.get("cooldown_until") or 0.0) > now


def _public_health(cand: AICandidate, now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    entry = _HEALTH.get(cand.health_key) or {}
    failures = int(entry.get("failures") or 0)
    cooldown_until = float(entry.get("cooldown_until") or 0.0)
    cooldown_left = max(0.0, cooldown_until - now)
    if not cand.available:
        status = "unavailable"
    elif cooldown_left > 0:
        status = "cooldown"
    elif failures > 0:
        status = "failed"
    elif entry.get("last_ok_at"):
        status = "ok"
    else:
        status = "unknown"
    _billing, kind = _classify_failure(entry.get("last_error") or "")
    return {
        "status": status,
        "failures": failures,
        "latency_ms": entry.get("latency_ms"),
        "last_error": entry.get("last_error"),
        "error_kind": kind if entry.get("last_error") else None,
        "last_ok_at": _now_iso(entry.get("last_ok_at")),
        "last_attempt_at": _now_iso(entry.get("last_attempt_at")),
        "cooldown_seconds": int(round(cooldown_left)),
    }


def clear_health_for_tests() -> None:
    _HEALTH.clear()
    _LAST_REVIEWS.clear()


def serialize_candidate(cand: AICandidate, pref: DeskAIPreference, now: float) -> Dict[str, Any]:
    return {
        "id": cand.id,
        "provider": cand.provider,
        "provider_label": cand.provider_label,
        "model": cand.model,
        "label": cand.label,
        "source": cand.source,
        "available": cand.available,
        "detail": cand.detail,
        "is_primary": bool(pref.primary_id and pref.primary_id == cand.id),
        **_public_health(cand, now),
    }


# --------------------------------------------------------------------------- #
# Preference persistence
# --------------------------------------------------------------------------- #
async def get_preference(db: AsyncSession, user_id: str) -> DeskAIPreference:
    row = await db.get(DeskAIPreference, user_id)
    if row is not None:
        return row
    # Unsaved default used for read/ordering only (not attached to the session).
    return DeskAIPreference(user_id=user_id, mode="auto", primary_id=None, allow_fallback=True)


async def save_preference(
    db: AsyncSession,
    user_id: str,
    *,
    mode: str,
    primary_id: Optional[str],
    allow_fallback: bool,
) -> DeskAIPreference:
    mode = (mode or "auto").strip().lower()
    if mode not in ("auto", "manual"):
        raise DeskAIError("mode must be 'auto' or 'manual'")
    candidates = await list_candidates(db, user_id)
    by_id = {c.id: c for c in candidates}
    primary_id = (primary_id or "").strip() or None
    if mode == "manual":
        if not primary_id:
            raise DeskAIError("Pick a primary model for manual mode.")
        cand = by_id.get(primary_id)
        if cand is None:
            raise DeskAIError("That model is not in the current AI roster.")
        if not cand.available:
            raise DeskAIError("That model cannot be used (missing endpoint or model).")
    elif primary_id and primary_id not in by_id:
        primary_id = None
    row = await db.get(DeskAIPreference, user_id)
    if row is None:
        row = DeskAIPreference(user_id=user_id)
        db.add(row)
    row.mode = mode
    row.primary_id = primary_id
    row.allow_fallback = bool(allow_fallback)
    row.updated_at = datetime.utcnow()
    await db.flush()
    return row


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #
def _order_chain(
    candidates: List[AICandidate],
    pref: DeskAIPreference,
    now: float,
) -> List[AICandidate]:
    """Return the attempt order for the current preference + health."""
    available = [c for c in candidates if c.available]
    by_id = {c.id: c for c in available}

    def usable(c: AICandidate) -> bool:
        return not _is_cooling(c, now)

    manual_primary: Optional[AICandidate] = None
    if pref.mode == "manual" and pref.primary_id:
        manual_primary = by_id.get(pref.primary_id)
        if manual_primary is not None and not pref.allow_fallback:
            return [manual_primary] if usable(manual_primary) else []

    ranked = sorted(
        available,
        key=lambda c: (
            0
            if (_public_health(c, now)["status"] == "ok")
            else 1
            if _public_health(c, now)["status"] == "unknown"
            else 2,
            c.order,
        ),
    )
    chain: List[AICandidate] = []
    if manual_primary is not None and usable(manual_primary):
        chain.append(manual_primary)
    for cand in ranked:
        if cand.id in {c.id for c in chain}:
            continue
        if usable(cand):
            chain.append(cand)
    return chain


def _truncate(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _sanitize_error(exc: BaseException) -> str:
    from app.utils.security import mask_secret

    message = mask_secret(str(exc) or type(exc).__name__)
    message = re.sub(r"\s+", " ", message).strip()
    return message[:180] or type(exc).__name__


def _parse_verdict(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        raise LLMError("Empty response")
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise LLMError("Invalid AI verdict (no JSON object)")
    try:
        obj = json.loads(raw[start : end + 1])
    except (ValueError, TypeError) as exc:
        raise LLMError("Invalid AI verdict (bad JSON)") from exc
    if not isinstance(obj, dict):
        raise LLMError("Invalid AI verdict (not an object)")
    verdict = str(obj.get("verdict") or "").strip().upper()
    if verdict not in ("APPROVE", "REJECT", "WAIT"):
        raise LLMError("Invalid AI verdict (unknown action)")
    try:
        confidence = float(obj.get("confidence", 50))
    except (TypeError, ValueError):
        confidence = 50.0
    confidence = max(0.0, min(100.0, confidence))
    return {
        "verdict": verdict,
        "confidence": round(confidence, 1),
        "thesis": _truncate(obj.get("thesis"), 240),
        "risk": _truncate(obj.get("risk"), 200),
    }


async def _chat_with_candidate(
    db: AsyncSession,
    user: Optional[User],
    cand: AICandidate,
    messages: List[Dict[str, str]],
    *,
    max_tokens: int,
    temperature: float,
    timeout: float,
) -> Dict[str, Any]:
    if cand.source == "env":
        client = LLMClient(provider=cand.provider, model=cand.model)
    else:
        row = await db.get(LLMProvider, cand.row_id) if cand.row_id else None
        if row is None or not row.enabled:
            raise LLMError("Saved provider is missing or disabled")
        cfg = row_to_config(row, allow_private=private_endpoint_override(user))
        client = LLMClient(config=cfg)
    client.timeout = timeout
    return await asyncio.wait_for(
        client.chat(messages, temperature=temperature, max_tokens=max_tokens),
        timeout=timeout,
    )


def _attempt_record(cand: AICandidate, error: Optional[str], latency_ms: float) -> Dict[str, Any]:
    return {
        "candidate_id": cand.id,
        "label": cand.label,
        "provider": cand.provider,
        "model": cand.model,
        "ok": error is None,
        "error": error,
        "latency_ms": round(latency_ms, 1),
    }


def _trend_word(value: Any) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "unknown"
    if num > 0.01:
        return "rising"
    if num < -0.01:
        return "falling"
    return "flat"


def _momentum_summary(context: Dict[str, Any]) -> str:
    """Plain-language restatement of the return signs so small models cannot flip them."""
    side = str(context.get("side") or "").lower()
    parts: List[str] = []
    for key, label in (("r_1m_pct", "1m"), ("r_3m_pct", "3m"), ("r_15m_pct", "15m"), ("r_60m_pct", "60m")):
        raw = context.get(key)
        try:
            num = float(raw)
            parts.append(f"{label} {num:+.2f}% ({_trend_word(num)})")
        except (TypeError, ValueError):
            parts.append(f"{label} n/a")
    aligned: Optional[bool] = None
    try:
        r3, r15, r60 = float(context["r_3m_pct"]), float(context["r_15m_pct"]), float(context["r_60m_pct"])
        if side == "long":
            aligned = r3 > 0 and r15 > 0 and r60 > 0
        elif side == "short":
            aligned = r3 < 0 and r15 < 0 and r60 < 0
    except (KeyError, TypeError, ValueError):
        aligned = None
    tail = ""
    if aligned is True:
        direction = "UP" if side == "long" else "DOWN"
        tail = f" => 3m/15m/60m all aligned {direction}, supporting the proposed {side.upper()}"
    elif aligned is False:
        tail = f" => not all of 3m/15m/60m agree with the proposed {side.upper()}"
    return ", ".join(parts) + tail


def _review_messages(context: Dict[str, Any]) -> List[Dict[str, str]]:
    facts = {
        "symbol": context.get("symbol"),
        "name": context.get("name"),
        "asset_class": context.get("asset_class"),
        "side": context.get("side"),
        "quant_score_0_100": context.get("score"),
        "price": context.get("price"),
        "return_1m_pct": context.get("r_1m_pct"),
        "return_3m_pct": context.get("r_3m_pct"),
        "return_15m_pct": context.get("r_15m_pct"),
        "return_60m_pct": context.get("r_60m_pct"),
        "momentum_summary": _momentum_summary(context),
        "quant_gate_passed": True,
        "atr_pct": context.get("atr_pct"),
        "liquidity_usd_24h": context.get("quote_volume"),
        "round_trip_cost_pct": context.get("round_trip_cost_pct"),
        "proposed_stop_pct": context.get("stop_pct"),
        "proposed_target_pct": context.get("take_profit_pct"),
        "reward_risk": context.get("rr"),
        "leverage_cap": context.get("leverage"),
        "session": {
            "trades_closed": context.get("trades_count"),
            "wins": context.get("wins"),
            "losses": context.get("losses"),
            "equity": context.get("equity"),
            "starting_capital": context.get("starting_capital"),
            "target_equity": context.get("target_equity"),
            "note": "context only — not a reason by itself to reject a gate-cleared setup",
        },
        "paper_only": True,
    }
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "Proposed paper setup (JSON):\n" + json.dumps(facts, separators=(",", ":"), default=str),
        },
    ]


def _quant_fallback(
    context: Dict[str, Any],
    attempts: List[Dict[str, Any]],
    t0: float,
    reason: str,
    threshold: float,
) -> Dict[str, Any]:
    score = float(context.get("score") or 0.0)
    approve = score >= threshold
    return {
        "verdict": "APPROVE" if approve else "WAIT",
        "confidence": round(max(0.0, min(100.0, score)), 1),
        "thesis": (
            "AI council unavailable; deterministic multi-timeframe rules cleared this setup."
            if approve
            else "AI council unavailable and the quant score is below the fallback bar; wait."
        ),
        "risk": "No model second opinion was available. Engine risk limits still apply.",
        "provider": "quant-fallback",
        "provider_label": "Deterministic quant rules",
        "model": "quant-fallback",
        "label": "Quant rules fallback",
        "candidate_id": None,
        "fallback": True,
        "fallback_reason": reason,
        "attempts": attempts,
        "latency_ms": round((time.time() - t0) * 1000.0, 1),
        "used_at": _now_iso(),
    }


async def review_candidate(
    db: AsyncSession,
    user_id: str,
    context: Dict[str, Any],
    *,
    fallback_threshold: float = 68.0,
) -> Dict[str, Any]:
    """Ask the configured AI council to review a proposed PAPER entry.

    Tries healthy candidates in the user's preferred order, records each
    failure, and falls back to the deterministic quant rules only when no
    model can give a valid verdict.  Never raises.
    """
    t0 = time.time()
    attempts: List[Dict[str, Any]] = []
    pref = await get_preference(db, user_id)
    try:
        candidates = await list_candidates(db, user_id)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("desk AI roster failed: %s", type(exc).__name__)
        candidates = []
        pref = DeskAIPreference(user_id=user_id, mode="auto", allow_fallback=True)

    chain = _order_chain(candidates, pref, t0)[:MAX_ATTEMPTS]
    if not chain:
        reason = (
            "no AI provider is configured"
            if not candidates
            else "every AI provider is cooling down after failures"
        )
        result = _quant_fallback(context, attempts, t0, reason, fallback_threshold)
        _LAST_REVIEWS[str(user_id)] = result
        return result

    user = await db.get(User, user_id)
    messages = _review_messages(context)
    deadline = t0 + REVIEW_DEADLINE
    for index, cand in enumerate(chain):
        remaining = deadline - time.time()
        if remaining < 1.0:
            attempts.append(_attempt_record(cand, "skipped: review deadline reached", 0.0))
            break
        started = time.time()
        timeout = min(PER_CALL_TIMEOUT, remaining)
        try:
            out = await _chat_with_candidate(
                db,
                user,
                cand,
                messages,
                max_tokens=480,
                temperature=0.1,
                timeout=timeout,
            )
            parsed = _parse_verdict(str(out.get("text") or ""))
            latency_ms = (time.time() - started) * 1000.0
            _mark_ok(cand, latency_ms)
            attempts.append(_attempt_record(cand, None, latency_ms))
            result = {
                **parsed,
                "provider": cand.provider,
                "provider_label": cand.provider_label,
                "model": cand.model,
                "label": cand.label,
                "candidate_id": cand.id,
                "fallback": index > 0,
                "fallback_reason": (
                    f"primary {chain[0].label} failed; replaced automatically" if index > 0 else None
                ),
                "attempts": attempts,
                "latency_ms": round((time.time() - t0) * 1000.0, 1),
                "used_at": _now_iso(),
            }
            _LAST_REVIEWS[str(user_id)] = result
            return result
        except Exception as exc:
            latency_ms = (time.time() - started) * 1000.0
            err = _sanitize_error(exc)
            _mark_fail(cand, err)
            attempts.append(_attempt_record(cand, err, latency_ms))
            logger.info("desk AI candidate %s failed: %s", cand.id, err)

    reason = (
        "all AI providers failed or returned unusable answers"
        if attempts
        else "no usable AI provider was available"
    )
    result = _quant_fallback(context, attempts, t0, reason, fallback_threshold)
    _LAST_REVIEWS[str(user_id)] = result
    return result


async def test_candidates(
    db: AsyncSession,
    user_id: str,
    candidate_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Probe one candidate or the whole roster with a tiny completion.

    Updates health (so failing models cool down and are skipped in routing)
    and returns the refreshed AI state.  Never raises for provider failures.
    """
    pref = await get_preference(db, user_id)
    candidates = await list_candidates(db, user_id)
    if candidate_id:
        targets = [c for c in candidates if c.id == candidate_id]
        if not targets:
            raise DeskAIError("That model is not in the current AI roster.")
    else:
        targets = [c for c in candidates if c.available]
    user = await db.get(User, user_id)
    messages = [{"role": "user", "content": "Reply with exactly: OK"}]
    sem = asyncio.Semaphore(4)
    results: List[Dict[str, Any]] = []

    async def _one(cand: AICandidate) -> None:
        async with sem:
            started = time.time()
            try:
                out = await _chat_with_candidate(
                    db,
                    user,
                    cand,
                    messages,
                    max_tokens=64,
                    temperature=0.0,
                    timeout=TEST_TIMEOUT,
                )
                text = str(out.get("text") or "").strip()
                if not text:
                    raise LLMError("Empty response")
                latency_ms = (time.time() - started) * 1000.0
                _mark_ok(cand, latency_ms)
                results.append(_attempt_record(cand, None, latency_ms))
            except Exception as exc:
                latency_ms = (time.time() - started) * 1000.0
                err = _sanitize_error(exc)
                _mark_fail(cand, err)
                results.append(_attempt_record(cand, err, latency_ms))

    await asyncio.gather(*(_one(c) for c in targets))
    order = {c.id: i for i, c in enumerate(targets)}
    results.sort(key=lambda r: order.get(r["candidate_id"], 999))
    state = await get_ai_state(db, user_id)
    state["test_results"] = results
    return state


async def get_ai_state(db: AsyncSession, user_id: str) -> Dict[str, Any]:
    pref = await get_preference(db, user_id)
    candidates = await list_candidates(db, user_id)
    now = time.time()
    chain = _order_chain(candidates, pref, now)
    return {
        "mode": pref.mode if pref.mode in ("auto", "manual") else "auto",
        "primary_id": pref.primary_id,
        "allow_fallback": bool(pref.allow_fallback) if pref.allow_fallback is not None else True,
        "candidates": [serialize_candidate(c, pref, now) for c in candidates],
        "active_chain": [c.id for c in chain],
        "last_review": _LAST_REVIEWS.get(str(user_id)),
        "review_deadline_seconds": REVIEW_DEADLINE,
        "per_call_timeout_seconds": PER_CALL_TIMEOUT,
    }
