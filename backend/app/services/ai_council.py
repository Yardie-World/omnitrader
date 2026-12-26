"""AI Council — every configured LLM plus the local quant engine debate a trade.

Flow for one symbol/timeframe:

1. Build a compact, honest market brief (AI Edge checks, historical hit rates,
   indicators, macro tape, Forex Factory calendar, news sentiment, recent bars).
2. Round 1: every available participant (all enabled saved LLM providers, all
   env-keyed LLM providers, and the local quant engine) votes independently:
   BUY / SELL / HOLD + confidence + rationale + risks + invalidation.
3. Round 2 (debate): participants see each other's round-1 arguments and may
   keep or revise their vote with a rebuttal.
4. Consensus: confidence- and reputation-weighted vote produces the final
   action, confidence, summary and dissent list.

Accountability: after ``horizon_bars`` bars each directional vote is graded.
Correct calls raise the agent's reputation weight; wrong calls lower it (and
therefore its influence in future councils). This is performance-based
accountability — not threats or harm. HOLD calls are not graded.

No accuracy level (including 80%) is guaranteed: the council reports model
confidence and measured outcomes only.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.council import AgentReputation, CouncilSession
from app.models.llm_provider import LLMProvider
from app.services import chart_data, edge_engine, llm_client, llm_providers
from app.services.edge_tracking import _bar_dt, _bar_index
from app.services.llm_client import LLMClient, _parse_json
from app.services.llm_providers import row_to_config, safe_error
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)
settings = get_settings()

MAX_PARTICIPANTS = 8
LLM_TIMEOUT_SECONDS = 35.0
CONSENSUS_THRESHOLD = 0.20
STALE_VOID_DAYS = 30
MAX_VOTE_RISKS = 4
PROMPT_CONTEXT_CHARS = 7000

COUNCIL_SYSTEM = (
    "You are one member of an AI trading council. Analyze ONLY the supplied market data; "
    "never invent prices, news or events. Historical hit rates are context, not a guarantee: "
    "no method is 80% or 98% certain, so be conservative and choose HOLD when evidence is mixed. "
    "Return STRICT JSON only (no markdown) with keys: action (BUY|SELL|HOLD), confidence (0-1), "
    "rationale (1-2 sentences), key_risks (array of up to 4 short strings), "
    "invalidation (one sentence describing what would prove the call wrong)."
)


# --------------------------------------------------------------------------- #
# Participants
# --------------------------------------------------------------------------- #
def _rep_public(rep: Optional[AgentReputation]) -> Dict[str, Any]:
    if rep is None:
        return {"weight": 1.0, "correct": 0, "wrong": 0, "total": 0, "accuracy": None}
    total = int(rep.total or 0)
    correct = int(rep.correct or 0)
    return {
        "weight": round(float(rep.weight or 1.0), 4),
        "correct": correct,
        "wrong": int(rep.wrong or 0),
        "total": total,
        "accuracy": round(correct / total, 4) if total else None,
    }


async def reputation_map(db: AsyncSession, user_id: str) -> Dict[Tuple[str, str], AgentReputation]:
    rows = (
        await db.execute(select(AgentReputation).where(AgentReputation.user_id == str(user_id)))
    ).scalars().all()
    return {(str(r.provider), str(r.model)): r for r in rows}


async def list_participants(
    db: AsyncSession,
    user_id: str,
    *,
    allow_private: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """All available council members: saved LLM providers + env-keyed LLMs + local engine."""
    participants: List[Dict[str, Any]] = []
    seen: set = set()

    rows = (
        await db.execute(
            select(LLMProvider)
            .where(LLMProvider.user_id == str(user_id), LLMProvider.enabled.is_(True))
            .order_by(LLMProvider.is_default.desc(), LLMProvider.label)
        )
    ).scalars().all()
    for row in rows:
        try:
            client = LLMClient(config=row_to_config(row, allow_private=allow_private))
        except Exception:
            continue
        if not client.available:
            continue
        key = (client.provider, client.model, client.base_url)
        if key in seen:
            continue
        seen.add(key)
        participants.append({
            "provider": client.provider,
            "model": client.model,
            "label": row.label or row.name,
            "source": "saved",
            "client": client,
        })

    detected = llm_client.detect_provider()
    for pid, cfg in llm_client._PROVIDERS.items():
        try:
            model = (
                settings.LLM_MODEL
                if (pid == detected and settings.LLM_MODEL)
                else cfg.get("model", "")
            )
            client = LLMClient(provider=pid, model=model)
        except Exception:
            continue
        # Only env providers with an actual configured key; local keyless
        # servers are added explicitly as saved providers when running.
        if not client.api_key or not client.available:
            continue
        key = (client.provider, client.model, client.base_url)
        if key in seen:
            continue
        seen.add(key)
        participants.append({
            "provider": client.provider,
            "model": client.model,
            "label": f"{pid} ({client.model})",
            "source": "env",
            "client": client,
        })

    participants.append({
        "provider": "local",
        "model": "quant-ensemble",
        "label": "Local Quant Engine",
        "source": "local",
        "client": None,
    })
    return participants[:MAX_PARTICIPANTS]


def public_participant(
    participant: Dict[str, Any], reps: Dict[Tuple[str, str], AgentReputation]
) -> Dict[str, Any]:
    rep = reps.get((participant["provider"], participant["model"]))
    return {
        "provider": participant["provider"],
        "model": participant["model"],
        "label": participant["label"],
        "source": participant["source"],
        "reputation": _rep_public(rep),
    }


# --------------------------------------------------------------------------- #
# Market brief
# --------------------------------------------------------------------------- #
async def _build_context(
    symbol: str, interval: str, horizon: int
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    edge = await edge_engine.analyze(symbol, interval, horizon=horizon)
    payload = await chart_data.get_chart_ohlcv(symbol, interval, 20)
    recent: List[Dict[str, Any]] = []
    for bar in (payload.get("bars") or [])[-12:]:
        try:
            recent.append({
                "time": str(bar.get("time")),
                "open": round(float(bar["open"]), 4),
                "high": round(float(bar["high"]), 4),
                "low": round(float(bar["low"]), 4),
                "close": round(float(bar["close"]), 4),
            })
        except (KeyError, TypeError, ValueError):
            continue
    hist = edge.get("historical") or {}
    hc = edge.get("high_conviction") or {}
    context = {
        "symbol": edge.get("symbol") or symbol.upper(),
        "interval": interval,
        "horizon_bars": horizon,
        "price": edge.get("price"),
        "source": edge.get("source"),
        "live": edge.get("live"),
        "delayed": edge.get("delayed"),
        "as_of": edge.get("as_of"),
        "raw_ensemble": edge.get("raw"),
        "high_conviction": {
            "action": hc.get("action"),
            "passed": hc.get("passed"),
            "checks_passed": hc.get("checks_passed"),
            "checks_total": hc.get("checks_total"),
            "checks": hc.get("checks") or [],
        },
        "historical_hit_rate": {
            "bars_tested": hist.get("bars_tested"),
            "evaluated_bars": hist.get("evaluated_bars"),
            "baseline_up_rate": hist.get("baseline_up_rate"),
            "raw": hist.get("raw"),
            "high_conviction": hist.get("high_conviction"),
            "buckets": hist.get("buckets"),
        },
        "indicators": edge.get("indicators"),
        "macro": (edge.get("context") or {}).get("macro"),
        "forex_factory": (edge.get("context") or {}).get("forex_factory"),
        "news": (edge.get("context") or {}).get("news"),
        "recent_bars": recent,
        "notes": (edge.get("notes") or [])[:5],
    }
    return edge, context


def _compact_context(context: Dict[str, Any]) -> str:
    text = json.dumps(context, default=str)
    if len(text) <= PROMPT_CONTEXT_CHARS:
        return text
    return text[: PROMPT_CONTEXT_CHARS - 30] + '..."(truncated)"}'


# --------------------------------------------------------------------------- #
# Votes
# --------------------------------------------------------------------------- #
def _local_vote(edge: Dict[str, Any]) -> Dict[str, Any]:
    hc = edge.get("high_conviction") or {}
    raw = edge.get("raw") or {}
    raw_action = str(raw.get("action") or "HOLD").upper()
    conf = float(raw.get("confidence") or 0.0)
    hist = ((edge.get("historical") or {}).get("high_conviction") or {})
    if hc.get("passed") and str(hc.get("action") or "") in ("BUY", "SELL"):
        action = str(hc["action"])
        conf = max(conf, 0.5)
        rationale = f"All {hc.get('checks_total')} high-conviction confluence checks aligned."
    elif raw_action in ("BUY", "SELL") and conf >= 0.35:
        action = raw_action
        failed = [str(c.get("label")) for c in (hc.get("checks") or []) if not c.get("passed")]
        rationale = (
            f"Raw ensemble {raw_action} (confidence {conf:.0%}); high-conviction checks not all met"
            + (": " + "; ".join(failed[:3]) if failed else ".")
        )
    else:
        action = "HOLD"
        rationale = f"Raw ensemble {raw_action} (confidence {conf:.0%}) is below the actionable threshold."
    risks: List[str] = []
    if hist.get("hit_rate") is not None:
        risks.append(
            f"Filtered historical hit rate on this window: {hist['hit_rate'] * 100:.0f}% "
            f"({hist.get('hits')}/{hist.get('signals')})."
        )
    for note in (edge.get("notes") or [])[:3]:
        risks.append(str(note)[:200])
    return {
        "action": action,
        "confidence": round(min(max(conf, 0.0), 0.95), 4),
        "rationale": rationale[:500],
        "key_risks": risks[:MAX_VOTE_RISKS],
        "invalidation": "High-conviction setup invalid if checks flip or price crosses the opposite side of the range.",
    }


def _normalize_vote(parsed: Any) -> Dict[str, Any]:
    if not isinstance(parsed, dict):
        return {
            "action": "HOLD", "confidence": 0.0,
            "rationale": "Response was not valid JSON.", "key_risks": [], "invalidation": "",
        }
    action = str(parsed.get("action") or parsed.get("decision") or "HOLD").strip().upper()
    if action not in ("BUY", "SELL", "HOLD"):
        action = "HOLD"
    try:
        conf = float(parsed.get("confidence"))
    except (TypeError, ValueError):
        conf = 0.0
    if not math.isfinite(conf):
        conf = 0.0
    if 1.0 < conf <= 100.0:
        conf /= 100.0
    conf = min(max(conf, 0.0), 1.0)
    rationale = str(parsed.get("rationale") or parsed.get("reason") or "").strip()[:500]
    raw_risks = parsed.get("key_risks") or parsed.get("risks") or []
    risks: List[str] = []
    if isinstance(raw_risks, list):
        risks = [str(r).strip()[:200] for r in raw_risks if str(r).strip()][:MAX_VOTE_RISKS]
    return {
        "action": action,
        "confidence": round(conf, 4),
        "rationale": rationale,
        "key_risks": risks,
        "invalidation": str(parsed.get("invalidation") or "").strip()[:240],
    }


async def _ask(client: LLMClient, messages: List[Dict[str, str]]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        res = await asyncio.wait_for(
            client.chat(messages, temperature=0.2, max_tokens=650),
            timeout=LLM_TIMEOUT_SECONDS,
        )
        text = res.get("text") if isinstance(res, dict) else str(res)
        return _normalize_vote(_parse_json(str(text or ""))), None
    except asyncio.TimeoutError:
        return None, "timeout"
    except Exception as exc:
        return None, safe_error(exc, getattr(client, "api_key", None))[:240]


def _round1_prompt(symbol: str, interval: str, horizon: int, context_json: str) -> str:
    return (
        f"Round 1 — independent analysis.\n"
        f"Symbol: {symbol} · {interval} · horizon: next {horizon} bars\n"
        f"Market data JSON:\n{context_json}\n\n"
        "Give your independent BUY/SELL/HOLD call now as strict JSON."
    )


def _round2_prompt(
    symbol: str, interval: str, horizon: int, context_json: str, entries: List[Dict[str, Any]]
) -> str:
    lines = []
    for e in entries:
        r1 = e.get("round1")
        if not r1 or e.get("error"):
            continue
        lines.append(
            f"- {e['label']} [{e['provider']}/{e['model']}, weight {e['weight']:.2f}x]: "
            f"{r1['action']} (confidence {r1['confidence']:.2f}) — {r1['rationale']} "
            f"Risks: {'; '.join(r1.get('key_risks', [])[:2])}"
        )
    return (
        f"Round 2 — council debate. Symbol: {symbol} · {interval} · horizon: next {horizon} bars.\n"
        "Round-1 views from the other council members:\n" + "\n".join(lines) + "\n\n"
        f"Market data JSON (same brief):\n{context_json}\n\n"
        "Critically review the other members' arguments. Keep your vote if your evidence is stronger, "
        "or revise it if theirs is. Return STRICT JSON with the same keys plus: "
        "changed (boolean), rebuttal (1-2 sentences responding to the strongest opposing point)."
    )


# --------------------------------------------------------------------------- #
# Convene
# --------------------------------------------------------------------------- #
def _weighted_consensus(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    active = [e for e in entries if isinstance(e.get("final"), dict)]
    if not active:
        return {
            "action": "HOLD", "confidence": 0.0, "net_score": 0.0, "agreement": 0.0,
            "counts": {"BUY": 0, "SELL": 0, "HOLD": 0}, "dissent": [], "key_risks": [],
            "summary": "No council member returned a usable vote.",
        }
    weighted: List[Tuple[Dict[str, Any], float, float]] = []
    for e in active:
        vote = e["final"]
        conf = float(vote.get("confidence") or 0.0)
        weight = float(e.get("weight") or 1.0) * (0.4 + 0.6 * conf)
        weighted.append((e, max(weight, 1e-6), conf))
    total_w = sum(w for _e, w, _c in weighted) or 1.0
    net = sum(
        (1.0 if e["final"]["action"] == "BUY" else -1.0 if e["final"]["action"] == "SELL" else 0.0) * w
        for e, w, _c in weighted
    ) / total_w
    avg_conf = sum(c * w for _e, w, c in weighted) / total_w
    if net >= CONSENSUS_THRESHOLD:
        action = "BUY"
    elif net <= -CONSENSUS_THRESHOLD:
        action = "SELL"
    else:
        action = "HOLD"
    confidence = round(min(0.95, max(0.0, 0.5 * abs(net) + 0.5 * avg_conf)), 4)
    counts = {"BUY": 0, "SELL": 0, "HOLD": 0}
    for e in active:
        counts[str(e["final"]["action"])] = counts.get(str(e["final"]["action"]), 0) + 1
    agree_w = sum(w for e, w, _c in weighted if e["final"]["action"] == action)
    agreement = round(agree_w / total_w, 4)
    dissent = [
        {
            "provider": e["provider"], "model": e["model"], "label": e["label"],
            "action": e["final"]["action"], "confidence": e["final"]["confidence"],
            "rationale": e["final"]["rationale"],
        }
        for e in active if e["final"]["action"] != action
    ]
    risks: List[str] = []
    for e in active:
        if e["final"]["action"] == action or action == "HOLD":
            for risk in e["final"].get("key_risks") or []:
                text = str(risk).strip()
                if text and text not in risks:
                    risks.append(text[:200])
                if len(risks) >= 6:
                    break
        if len(risks) >= 6:
            break
    changed = sum(1 for e in active if e.get("changed"))
    summary = (
        f"Council {action} ({confidence:.0%} model confidence): "
        f"{counts.get('BUY', 0)} BUY / {counts.get('SELL', 0)} SELL / {counts.get('HOLD', 0)} HOLD; "
        f"weighted net {net:+.2f}; {changed} agent(s) changed after debate; "
        f"{len(dissent)} dissenting view(s)."
    )
    return {
        "action": action,
        "confidence": confidence,
        "net_score": round(net, 4),
        "agreement": agreement,
        "counts": counts,
        "dissent": dissent,
        "key_risks": risks[:6],
        "summary": summary,
    }


async def convene(
    db: AsyncSession,
    user_id: str,
    symbol: str,
    interval: str,
    *,
    horizon: int = 5,
    rounds: int = 2,
    allow_private: Optional[bool] = None,
) -> Dict[str, Any]:
    """Run one full council session (round 1 + debate + consensus) and persist it."""
    symbol = str(symbol or "").strip().upper()
    horizon = max(1, int(horizon))
    rounds = max(1, min(2, int(rounds)))
    edge, context = await _build_context(symbol, interval, horizon)
    participants = await list_participants(db, user_id, allow_private=allow_private)
    reps = await reputation_map(db, user_id)
    context_json = _compact_context(context)
    sem = asyncio.Semaphore(6)

    entries: List[Dict[str, Any]] = []
    for p in participants:
        rep = reps.get((p["provider"], p["model"]))
        entries.append({
            "provider": p["provider"],
            "model": p["model"],
            "label": p["label"],
            "source": p["source"],
            "weight": round(float(rep.weight if rep is not None else 1.0), 4),
            "reputation": _rep_public(rep),
            "round1": None,
            "round2": None,
            "final": None,
            "changed": False,
            "error": None,
        })

    async def _run_round1(index: int) -> None:
        p = participants[index]
        entry = entries[index]
        if p["client"] is None:
            entry["round1"] = _local_vote(edge)
            entry["final"] = dict(entry["round1"])
            return
        messages = [
            {"role": "system", "content": COUNCIL_SYSTEM},
            {"role": "user", "content": _round1_prompt(symbol, interval, horizon, context_json)},
        ]
        async with sem:
            vote, err = await _ask(p["client"], messages)
        if vote is None:
            entry["error"] = err or "request failed"
            return
        entry["round1"] = vote
        entry["final"] = dict(vote)

    await asyncio.gather(*(_run_round1(i) for i in range(len(participants))))

    successful = [e for e in entries if e.get("round1") is not None]
    if rounds >= 2 and len(successful) >= 2:
        prompt = _round2_prompt(symbol, interval, horizon, context_json, entries)

        async def _run_round2(index: int) -> None:
            p = participants[index]
            entry = entries[index]
            if p["client"] is None or entry.get("round1") is None:
                return
            messages = [
                {"role": "system", "content": COUNCIL_SYSTEM},
                {"role": "user", "content": prompt},
            ]
            async with sem:
                vote, err = await _ask(p["client"], messages)
            if vote is None:
                entry["round2_error"] = err or "debate request failed"
                return
            entry["round2"] = vote
            r1 = entry["round1"]
            entry["changed"] = bool(
                vote["action"] != r1["action"]
                or abs(float(vote["confidence"]) - float(r1["confidence"])) >= 0.10
            )
            entry["final"] = dict(vote)

        await asyncio.gather(*(_run_round2(i) for i in range(len(participants))))

    consensus = _weighted_consensus(entries)
    price = float(edge.get("price") or 0.0)
    bar_time = None
    as_of = edge.get("as_of")
    if as_of:
        try:
            dt = datetime.fromisoformat(str(as_of).replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            bar_time = dt
        except (TypeError, ValueError):
            bar_time = None

    session = CouncilSession(
        user_id=str(user_id),
        symbol=symbol,
        interval=interval,
        horizon_bars=horizon,
        final_action=consensus["action"],
        confidence=float(consensus["confidence"]),
        net_score=float(consensus["net_score"]),
        price=price,
        bar_time=bar_time,
        status="open",
        summary=consensus["summary"],
        votes=entries,
        context=context,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return serialize_session(session, include_votes=True)


# --------------------------------------------------------------------------- #
# Grading + reputation
# --------------------------------------------------------------------------- #
def serialize_session(session: CouncilSession, *, include_votes: bool = False) -> Dict[str, Any]:
    out = {
        "id": session.id,
        "symbol": session.symbol,
        "interval": session.interval,
        "horizon_bars": session.horizon_bars,
        "final_action": session.final_action,
        "confidence": session.confidence,
        "net_score": session.net_score,
        "price": session.price,
        "bar_time": session.bar_time.isoformat() if session.bar_time else None,
        "status": session.status,
        "outcome_price": session.outcome_price,
        "outcome_pct": round(session.outcome_pct, 4) if session.outcome_pct is not None else None,
        "summary": session.summary,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "evaluated_at": session.evaluated_at.isoformat() if session.evaluated_at else None,
    }
    votes = session.votes if isinstance(session.votes, list) else []
    out["participant_count"] = len(votes)
    out["participants"] = [
        {
            "provider": v.get("provider"), "model": v.get("model"), "label": v.get("label"),
            "weight": v.get("weight"), "final_action": (v.get("final") or {}).get("action"),
            "final_confidence": (v.get("final") or {}).get("confidence"),
            "changed": bool(v.get("changed")), "error": v.get("error"),
        }
        for v in votes if isinstance(v, dict)
    ]
    if include_votes:
        out["votes"] = votes
        out["context"] = session.context or {}
    return out


async def evaluate_open_sessions(
    db: AsyncSession,
    user_id: str,
    *,
    symbol: Optional[str] = None,
    interval: Optional[str] = None,
) -> int:
    """Grade sessions whose horizon elapsed and update agent reputation weights."""
    stmt = select(CouncilSession).where(
        CouncilSession.user_id == str(user_id), CouncilSession.status == "open"
    )
    if symbol:
        stmt = stmt.where(CouncilSession.symbol == str(symbol).upper())
    if interval:
        stmt = stmt.where(CouncilSession.interval == str(interval))
    sessions = list(
        (await db.execute(stmt.order_by(CouncilSession.created_at.desc()).limit(200))).scalars().all()
    )
    if not sessions:
        return 0
    reps = await reputation_map(db, user_id)
    groups: Dict[Tuple[str, str], List[CouncilSession]] = {}
    for s in sessions:
        groups.setdefault((s.symbol, s.interval), []).append(s)
    changed = 0
    now = datetime.utcnow()
    for (sym, iv), items in groups.items():
        try:
            payload = await chart_data.get_chart_ohlcv(sym, iv, 2000)
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("council grading skipped for %s/%s: %s", sym, iv, mask_secret(str(exc)))
            continue
        bars = payload.get("bars") or []
        index = _bar_index(bars)
        for session in items:
            horizon = max(1, int(session.horizon_bars or 5))
            idx = index.get(session.bar_time) if session.bar_time is not None else None
            if idx is None:
                if session.created_at is not None and session.created_at < now - timedelta(days=STALE_VOID_DAYS):
                    session.status = "void"
                    session.evaluated_at = now
                    changed += 1
                continue
            if idx + horizon >= len(bars):
                continue
            entry = float(session.price or 0.0)
            if entry <= 0:
                entry = float(bars[idx].get("close") or 0.0)
            try:
                outcome_price = float(bars[idx + horizon].get("close") or 0.0)
            except (TypeError, ValueError, IndexError):
                continue
            if entry <= 0 or not math.isfinite(outcome_price) or outcome_price <= 0:
                continue
            raw_pct = ((outcome_price / entry) - 1.0) * 100.0
            final_action = str(session.final_action or "HOLD").upper()
            if final_action == "BUY":
                session.status = "hit" if raw_pct > 0 else "miss"
                session.outcome_pct = raw_pct
            elif final_action == "SELL":
                session.status = "hit" if raw_pct < 0 else "miss"
                session.outcome_pct = -raw_pct
            else:
                session.status = "no_call"
                session.outcome_pct = None
            session.outcome_price = outcome_price
            session.evaluated_at = now

            updated_votes: List[Dict[str, Any]] = []
            for vote in session.votes if isinstance(session.votes, list) else []:
                if not isinstance(vote, dict):
                    continue
                v = dict(vote)
                final = v.get("final") if isinstance(v.get("final"), dict) else {}
                action = str(final.get("action") or "HOLD").upper()
                if action in ("BUY", "SELL"):
                    correct = (raw_pct > 0) if action == "BUY" else (raw_pct < 0)
                    v["outcome"] = "hit" if correct else "miss"
                    provider = str(v.get("provider") or "")
                    model = str(v.get("model") or "")
                    rep = reps.get((provider, model))
                    if rep is None:
                        rep = AgentReputation(
                            user_id=str(user_id), provider=provider, model=model,
                            label=str(v.get("label") or ""), weight=1.0,
                            correct=0, wrong=0, total=0,
                        )
                        db.add(rep)
                        reps[(provider, model)] = rep
                    rep.correct = int(rep.correct or 0) + (1 if correct else 0)
                    rep.wrong = int(rep.wrong or 0) + (0 if correct else 1)
                    rep.total = int(rep.total or 0) + 1
                    rep.weight = round(
                        min(1.5, max(0.5, 0.5 + (rep.correct + 1) / (rep.total + 2))), 4
                    )
                    rep.label = str(v.get("label") or rep.label or "")
                    rep.last_action = action
                    rep.updated_at = now
                else:
                    v["outcome"] = "no_call"
                updated_votes.append(v)
            session.votes = updated_votes
            changed += 1
    if changed:
        try:
            await db.commit()
        except Exception as exc:  # pragma: no cover
            await db.rollback()
            logger.debug("council grading commit failed: %s", mask_secret(str(exc)))
            return 0
    return changed


# --------------------------------------------------------------------------- #
# Track record
# --------------------------------------------------------------------------- #
async def track_record_summary(
    db: AsyncSession,
    user_id: str,
    *,
    symbol: Optional[str] = None,
    interval: Optional[str] = None,
) -> Dict[str, Any]:
    stmt = select(CouncilSession).where(CouncilSession.user_id == str(user_id))
    if symbol:
        stmt = stmt.where(CouncilSession.symbol == str(symbol).upper())
    if interval:
        stmt = stmt.where(CouncilSession.interval == str(interval))
    rows = list(
        (await db.execute(stmt.order_by(CouncilSession.created_at.desc()).limit(500))).scalars().all()
    )
    hits = sum(1 for r in rows if r.status == "hit")
    misses = sum(1 for r in rows if r.status == "miss")
    evaluated = hits + misses
    evaluated_rows = [r for r in rows if r.status in ("hit", "miss") and r.outcome_pct is not None]
    by_action: Dict[str, Any] = {}
    for action in ("BUY", "SELL"):
        subset = [r for r in rows if str(r.final_action).upper() == action]
        h = sum(1 for r in subset if r.status == "hit")
        m = sum(1 for r in subset if r.status == "miss")
        by_action[action] = {
            "sessions": len(subset), "evaluated": h + m, "hits": h, "misses": m,
            "hit_rate": round(h / (h + m), 4) if (h + m) else None,
        }
    reps = (
        await db.execute(
            select(AgentReputation)
            .where(AgentReputation.user_id == str(user_id))
            .order_by(AgentReputation.weight.desc(), AgentReputation.label)
        )
    ).scalars().all()
    return {
        "symbol": symbol.upper() if symbol else None,
        "interval": interval,
        "overall": {
            "sessions": len(rows),
            "evaluated": evaluated,
            "hits": hits,
            "misses": misses,
            "no_call": sum(1 for r in rows if r.status == "no_call"),
            "open": sum(1 for r in rows if r.status == "open"),
            "void": sum(1 for r in rows if r.status == "void"),
            "hit_rate": round(hits / evaluated, 4) if evaluated else None,
        },
        "avg_outcome_pct": (
            round(sum(r.outcome_pct for r in evaluated_rows) / len(evaluated_rows), 4)
            if evaluated_rows else None
        ),
        "by_action": by_action,
        "reputations": [
            {
                "provider": r.provider, "model": r.model, "label": r.label or r.provider,
                "weight": round(float(r.weight or 1.0), 4),
                "correct": int(r.correct or 0), "wrong": int(r.wrong or 0),
                "total": int(r.total or 0),
                "accuracy": round(r.correct / r.total, 4) if r.total else None,
                "last_action": r.last_action,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in reps
        ],
        "recent": [serialize_session(r) for r in rows[:15]],
        "as_of": datetime.now(timezone.utc).isoformat(),
        "note": (
            "Live record of AI Council sessions. Wrong directional calls lower an agent's "
            "reputation weight in future councils. Past results do not guarantee future outcomes."
        ),
    }
