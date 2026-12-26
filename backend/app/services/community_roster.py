"""Deterministic AI Community roster, quant-lens votes and consensus math.

The community combines two honestly separated layers:

* 400 deterministic quant-lens personas across 10 guilds.  Each persona reads
  the same real market brief (ensemble, high-conviction checks, RSI/ADX/ATR,
  higher-timeframe trend, momentum, volume, historical hit rate, macro tape,
  headlines and economic calendar) through its own transparent formula.
* Live LLM delegates (handled in ``ai_community``) that make real provider
  calls.  Those delegates are folded into the final consensus with a bounded
  weight so they genuinely matter without drowning out the roster.

Nothing here invents prices, accuracy numbers or news.  A lens whose data is
unavailable abstains (HOLD with low confidence) rather than guessing.
"""
from __future__ import annotations

import hashlib
import math
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

MIN_AGENTS = 100
MAX_AGENTS = 500
DEFAULT_AGENTS = 400
CONSENSUS_THRESHOLD = 0.20
# Each successful LLM delegate gets 8% of the quant roster's total weight
# (before confidence scaling).  Four healthy delegates therefore carry roughly
# a quarter of the vote - enough to shift a divided room, never enough to erase
# a decisive 400-agent lean on their own.
LLM_WEIGHT_PER_DELEGATE = 0.08
MAX_RATIONALES = 240

GUILDS: Tuple[Dict[str, Any], ...] = (
    {
        "id": "system",
        "name": "System Agents",
        "short": "SYS",
        "description": "The 12 named OmniTrader agents plus 28 ensemble / risk / data-quality auditors.",
        "callsigns": ("Orion", "Vega", "Atlas", "Nova", "Helix", "Titan", "Lyra", "Echo", "Apex", "Zenith"),
        "roles": (
            "Ensemble Analyst", "Cross-Asset Auditor", "Risk Overlay", "Factor Rotator",
            "Microstructure Monitor", "Volatility Watcher", "Liquidity Scout", "Regime Classifier",
            "Signal Arbiter", "Execution Simulator", "Drawdown Guard", "Momentum Auditor",
            "Mean-Reversion Auditor", "Macro Overlay", "Headline Parser", "Event Sentinel",
            "Data Quality Guard", "Consensus Tracker", "Dissent Monitor", "Position Sizer",
            "Scenario Planner", "Backtest Referee", "Feature Engineer", "Model Validator",
            "Trend Auditor", "Volume Profiler", "Sentiment Reader", "Devil's Advocate",
        ),
    },
    {
        "id": "trend",
        "name": "Trend & Structure",
        "short": "TRD",
        "description": "Higher-timeframe alignment, ADX trend strength and 1-5 bar structure.",
        "callsigns": ("Ridge", "Slope", "Summit", "Aegis", "Lancer", "Strider", "Meridian", "Vanguard", "Kestrel", "Compass"),
        "roles": ("HTF Alignment", "ADX Trend Scout", "Structure Tracker", "Breakout Watcher", "MA Stack Analyst", "Swing Cartographer"),
    },
    {
        "id": "momentum",
        "name": "Momentum & Oscillators",
        "short": "MOM",
        "description": "RSI continuation zones, short-term rate of change and trend thrust.",
        "callsigns": ("Pulse", "Surge", "Ember", "Blaze", "Kinetic", "Rush", "Volt", "Flicker", "Tempo", "Drift"),
        "roles": ("RSI Zone", "Rate-of-Change", "Impulse Scout", "Oscillator Reader", "Thrust Analyst", "Tape Runner"),
    },
    {
        "id": "reversion",
        "name": "Mean Reversion & Volatility",
        "short": "REV",
        "description": "Fades stretched moves using ATR, range position and oscillator exhaustion.",
        "callsigns": ("Anchor", "Spring", "Rebound", "Pendulum", "Balance", "Tether", "Elastic", "Mirror", "Compass", "Gravity"),
        "roles": ("ATR Stretch", "Range Fade", "Exhaustion Scout", "Volatility Regime", "Z-Score Analyst", "Snapback Watcher"),
    },
    {
        "id": "volume",
        "name": "Volume & Liquidity",
        "short": "VOL",
        "description": "Participation trend: recent volume versus its prior baseline and price follow-through.",
        "callsigns": ("Current", "Tide", "Flow", "Riptide", "Eddy", "Stream", "Surge", "Basin", "Delta", "Shoal"),
        "roles": ("Volume Trend", "Participation Scout", "Follow-Through", "Liquidity Reader", "Flow Analyst", "Turnover Watcher"),
    },
    {
        "id": "risk",
        "name": "Risk & Capital Preservation",
        "short": "RSK",
        "description": "Conservative checks: ATR budget, high-conviction confluence, event risk and drawdown caution.",
        "callsigns": ("Bastion", "Shield", "Harbor", "Sentinel", "Anchor", "Bulwark", "Citadel", "Keeper", "Compass", "Watch"),
        "roles": ("Capital Guard", "Event-Risk Officer", "Volatility Budgeter", "Confluence Auditor", "Drawdown Sentinel", "Exposure Skeptic"),
    },
    {
        "id": "macro",
        "name": "Macro & Rates",
        "short": "MAC",
        "description": "Cross-asset tape: yields, dollar, volatility, commodities and equities (when available).",
        "callsigns": ("Treasury", "Dollar", "Yield", "Curve", "Mercator", "Tidewater", "Meridian", "Sterling", "Compass", "Atlas"),
        "roles": ("Rates Watcher", "USD Strategist", "Cross-Asset Reader", "Risk Regime Analyst", "Commodity Lens", "Macro Overlay"),
    },
    {
        "id": "news",
        "name": "News & Sentiment",
        "short": "NWS",
        "description": "Recent headline tone from the live news brief when available; abstains when it is not.",
        "callsigns": ("Herald", "Cipher", "Quill", "Beacon", "Scribe", "Radar", "Signal", "Ledger", "Echo", "Prism"),
        "roles": ("Headline Reader", "Tone Analyst", "Narrative Tracker", "Catalyst Scout", "Sentiment Skeptic", "Media Monitor"),
    },
    {
        "id": "event",
        "name": "Event & Calendar",
        "short": "EVT",
        "description": "Economic calendar risk: stands aside around imminent high-impact releases.",
        "callsigns": ("Almanac", "Clockwork", "Calendar", "Watchtower", "Hourglass", "Gauge", "Sentinel", "Marker", "Beacon", "Compass"),
        "roles": ("Calendar Watcher", "Release Sentinel", "Pre-Event Guard", "Macro Scheduler", "Volatility Event Scout", "Timing Analyst"),
    },
    {
        "id": "contrarian",
        "name": "Contrarian & Skeptic",
        "short": "CTR",
        "description": "Stress-tests the room: fades crowded signals, momentum extremes and over-confident consensus.",
        "callsigns": ("Skeptic", "Mirror", "Dissent", "Question", "Raven", "Friction", "Outlier", "Counter", "Rebel", "Prism"),
        "roles": ("Crowded-Trade Fade", "Narrative Skeptic", "Extremes Hunter", "Consensus Stress-Tester", "Devil's Advocate", "Fade Scout"),
    },
)

GUILD_BY_ID = {g["id"]: g for g in GUILDS}

SYSTEM_NAMED: Tuple[Tuple[str, str, str], ...] = (
    ("Ensemble Core", "Core quant ensemble", "Blend of raw ensemble, higher-timeframe trend, momentum and ADX."),
    ("TradingAgents Desk", "Multi-timeframe debate", "Weighs ensemble, higher-timeframe alignment and macro/news context."),
    ("AI Hedge Fund", "Risk-adjusted portfolio view", "Ensemble edge tempered by macro, history and volatility."),
    ("Vibe Trading", "Momentum & tape", "Short-term momentum, volume confirmation and ensemble lean."),
    ("FinRobot", "Macro & catalyst lens", "Macro tape and headline tone blended with the ensemble."),
    ("FreqAI", "Historical evidence", "Historical hit-rate edge aligned with the raw signal, when sample size allows."),
    ("Qlib", "Factor blend", "Ensemble, momentum, higher-timeframe trend and range position."),
    ("FinRL", "Risk-aware policy", "Directional edge damped by volatility and event risk."),
    ("Nautilus", "Systematic trend", "Ensemble direction with stronger weight on higher-timeframe alignment."),
    ("Hummingbot", "Liquidity & participation", "Volume confirmation combined with momentum; abstains without volume history."),
    ("OctoBot", "Oscillator continuation", "RSI continuation zone with momentum and ensemble confirmation."),
    ("Jesse", "Systematic trend", "Higher-timeframe trend, ensemble and ADX thrust."),
)


def _clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    if not math.isfinite(value):
        return 0.0
    return max(lo, min(hi, value))


def _num(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _round(value: Optional[float], digits: int = 4) -> Optional[float]:
    return round(value, digits) if value is not None and math.isfinite(value) else None


def _action_dir(action: Any) -> int:
    text = str(action or "").strip().upper()
    if text == "BUY":
        return 1
    if text == "SELL":
        return -1
    return 0


@lru_cache(maxsize=8)
def _cached_roster(count: int) -> Tuple[Dict[str, str], ...]:
    count = max(MIN_AGENTS, min(MAX_AGENTS, int(count)))
    guild_count = len(GUILDS)
    base, remainder = divmod(count, guild_count)
    roster: List[Dict[str, str]] = []
    for g_index, guild in enumerate(GUILDS):
        size = base + (1 if g_index < remainder else 0)
        callsigns = guild["callsigns"]
        roles = guild["roles"]
        gid = guild["id"]
        for i in range(size):
            if gid == "system" and i < len(SYSTEM_NAMED):
                name, role, lens = SYSTEM_NAMED[i]
            elif gid == "system":
                role = roles[(i - len(SYSTEM_NAMED)) % len(roles)]
                call = callsigns[((i - len(SYSTEM_NAMED)) + (i - len(SYSTEM_NAMED)) // len(callsigns)) % len(callsigns)]
                name = f"{call} {guild['short']}-{i + 1:02d}"
                lens = f"{role} lens on the live ensemble, trend and risk inputs."
            else:
                role = roles[i % len(roles)]
                call = callsigns[(i * 3 + i // len(roles)) % len(callsigns)]
                name = f"{call} {guild['short']}-{i + 1:02d}"
                lens = f"{role} lens on the current market brief."
            roster.append({
                "id": f"{gid}-{i + 1:02d}",
                "name": name[:64],
                "guild": gid,
                "guild_name": guild["name"],
                "role": role[:64],
                "lens": lens[:180],
            })
    return tuple(roster)


def build_roster(count: int = DEFAULT_AGENTS) -> List[Dict[str, str]]:
    """Return a fresh copy of the deterministic roster for ``count`` agents."""
    return [dict(agent) for agent in _cached_roster(count)]


def guild_summaries(count: int = DEFAULT_AGENTS) -> List[Dict[str, Any]]:
    roster = build_roster(count)
    counts: Dict[str, int] = {}
    for agent in roster:
        counts[agent["guild"]] = counts.get(agent["guild"], 0) + 1
    return [
        {
            "id": g["id"],
            "name": g["name"],
            "short": g["short"],
            "description": g["description"],
            "count": counts.get(g["id"], 0),
        }
        for g in GUILDS
    ]


def clamp_agent_count(value: Any) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = DEFAULT_AGENTS
    return max(MIN_AGENTS, min(MAX_AGENTS, count))


# --------------------------------------------------------------------------- #
# Feature extraction (real market brief -> typed features)
# --------------------------------------------------------------------------- #
def _pct_change(closes: Sequence[float], steps: int) -> Optional[float]:
    if steps <= 0 or len(closes) <= steps:
        return None
    base = closes[-1 - steps]
    if base <= 0:
        return None
    return (closes[-1] / base - 1.0) * 100.0


def _bar_rows(bars: Any) -> List[Dict[str, float]]:
    rows: List[Dict[str, float]] = []
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        close = _num(bar.get("close"))
        if close is None or close <= 0:
            continue
        high = _num(bar.get("high"), close)
        low = _num(bar.get("low"), close)
        volume = _num(bar.get("volume"), 0.0) or 0.0
        rows.append({"close": close, "high": max(high or close, close), "low": min(low or close, close), "volume": max(volume, 0.0)})
    return rows


def extract_features(
    edge: Dict[str, Any],
    context: Dict[str, Any],
    bars: Any = None,
) -> Dict[str, Any]:
    """Build numeric lens features from the real edge/context brief."""
    edge = edge if isinstance(edge, dict) else {}
    context = context if isinstance(context, dict) else {}
    raw = edge.get("raw") if isinstance(edge.get("raw"), dict) else {}
    hc = edge.get("high_conviction") if isinstance(edge.get("high_conviction"), dict) else {}
    ind = edge.get("indicators") if isinstance(edge.get("indicators"), dict) else {}
    hist = edge.get("historical") if isinstance(edge.get("historical"), dict) else {}
    strict = hist.get("high_conviction") if isinstance(hist.get("high_conviction"), dict) else {}

    raw_action = str(raw.get("action") or "HOLD").strip().upper()
    if raw_action not in ("BUY", "SELL", "HOLD"):
        raw_action = "HOLD"
    raw_dir = _action_dir(raw_action)
    raw_conf = _clamp(_num(raw.get("confidence"), 0.0) or 0.0, 0.0, 1.0)
    raw_score = _clamp(_num(raw.get("score"), 0.0) or 0.0)
    checks = hc.get("checks") if isinstance(hc.get("checks"), list) else []
    checks_total = int(_num(hc.get("checks_total"), len(checks)) or len(checks) or 0)
    checks_passed = int(_num(hc.get("checks_passed"), sum(1 for c in checks if isinstance(c, dict) and c.get("passed"))) or 0)
    checks_passed = max(0, min(checks_total, checks_passed)) if checks_total else max(0, checks_passed)
    checks_ratio = (checks_passed / checks_total) if checks_total else 0.0
    hc_passed = bool(hc.get("passed"))
    hc_action = str(hc.get("action") or "HOLD").strip().upper()
    if hc_action not in ("BUY", "SELL", "HOLD"):
        hc_action = "HOLD"

    rsi = _num(ind.get("rsi"))
    adx = _num(ind.get("adx"))
    atr_pct = _num(ind.get("atr_pct"))
    if atr_pct is not None and atr_pct < 0:
        atr_pct = abs(atr_pct)

    htf_rows = ind.get("higher_timeframes") if isinstance(ind.get("higher_timeframes"), list) else []
    htf_values: List[int] = []
    htf_parts: List[str] = []
    for row in htf_rows[:3]:
        if not isinstance(row, dict):
            continue
        direction = str(row.get("direction") or "NEUTRAL").upper()
        htf_values.append(1 if direction == "UP" else -1 if direction == "DOWN" else 0)
        htf_parts.append(f"{str(row.get('interval') or '?')[:4]} {direction}")
    htf_bias = (sum(htf_values) / len(htf_values)) if htf_values else 0.0
    htf_label = " / ".join(htf_parts) if htf_parts else "HTF unavailable"

    rows = _bar_rows(bars)
    if len(rows) < 2:
        rows = _bar_rows(context.get("recent_bars"))
    closes = [r["close"] for r in rows]
    ret_1 = _pct_change(closes, 1)
    ret_3 = _pct_change(closes, 3)
    ret_5 = _pct_change(closes, 5)
    ret_main = ret_5 if ret_5 is not None else ret_3 if ret_3 is not None else ret_1
    atr_denom = max(atr_pct or 0.0, 0.25)
    momentum_score = _clamp((ret_main or 0.0) / (atr_denom * 1.5)) if ret_main is not None else 0.0

    window = rows[-20:] if rows else []
    if window:
        hi = max(r["high"] for r in window)
        lo = min(r["low"] for r in window)
        close_last = window[-1]["close"]
        range_pos = _clamp((close_last - lo) / (hi - lo), 0.0, 1.0) if hi > lo else 0.5
    else:
        range_pos = 0.5

    if len(closes) >= 3:
        recent = closes[-(min(10, len(closes) - 1)):]
        prev = closes[-(len(recent) + 1):-1]
        ups = sum(1 for a, b in zip(prev, recent) if b > a)
        up_ratio = _clamp((ups / len(recent)) * 2.0 - 1.0)
    else:
        up_ratio = 0.0

    volumes = [r["volume"] for r in rows if r["volume"] > 0]
    vol_ratio: Optional[float] = None
    if len(volumes) >= 15:
        last_avg = sum(volumes[-5:]) / 5.0
        prior = volumes[-15:-5]
        prior_avg = sum(prior) / len(prior)
        if prior_avg > 0 and last_avg > 0:
            vol_ratio = last_avg / prior_avg
    vol_available = vol_ratio is not None
    if vol_available:
        move = ret_3 if ret_3 is not None else ret_1
        vol_dir = 1.0 if (move or 0.0) > 0 else -1.0 if (move or 0.0) < 0 else 0.0
        vol_strength = _clamp((float(vol_ratio) - 0.8) / 0.8, -0.5, 1.0)
        volume_signal = _clamp(vol_dir * vol_strength)
    else:
        volume_signal = 0.0

    hist_hit = _num(strict.get("hit_rate"))
    hist_signals = int(_num(strict.get("signals"), 0) or 0)
    hist_hits = int(_num(strict.get("hits"), 0) or 0)
    hist_available = bool(hist_hit is not None and hist_signals >= 10)
    if hist_available:
        shrink = hist_signals / (hist_signals + 20.0)
        hist_edge = raw_dir * _clamp((float(hist_hit) - 0.5) * 2.0) * shrink
    else:
        hist_edge = 0.0
    baseline_up = _num(hist.get("baseline_up_rate"))

    macro = context.get("macro") if isinstance(context.get("macro"), dict) else {}
    news = context.get("news") if isinstance(context.get("news"), dict) else {}
    ff = context.get("forex_factory") if isinstance(context.get("forex_factory"), dict) else {}

    macro_available = bool(macro.get("available"))
    macro_score = _clamp(_num(macro.get("score"), 0.0) or 0.0) if macro_available else 0.0
    macro_stance = str(macro.get("stance") or "neutral")[:16]
    macro_drivers = [str(d)[:90] for d in (macro.get("drivers") or [])[:3] if str(d).strip()]

    news_available = bool(news.get("available"))
    news_score = _clamp(_num(news.get("score"), 0.0) or 0.0) if news_available else 0.0
    news_sentiment = str(news.get("sentiment") or "neutral")[:16]
    news_count = int(_num(news.get("count"), len(news.get("headlines") or [])) or 0)
    news_count = max(0, min(50, news_count))

    ff_available = bool(ff.get("available"))
    ff_minutes = _num(ff.get("high_impact_within_minutes"))
    ff_risk = bool(ff_available and ff_minutes is not None and -5 <= ff_minutes <= 60)
    next_high = ff.get("next_high_impact")
    if isinstance(next_high, dict):
        ff_next_label = f"{str(next_high.get('currency') or '')} {str(next_high.get('title') or '')}".strip()[:80]
    elif isinstance(next_high, str):
        ff_next_label = next_high[:80]
    else:
        ff_next_label = ""
    ff_risk_note = str(ff.get("risk_note") or "")[:180]

    trend_strength = _clamp(((adx if adx is not None else 0.0) - 15.0) / 25.0, 0.0, 1.0)
    vol_damp = _clamp(1.25 - (atr_pct or 0.0) / 6.0, 0.35, 1.0)
    live = bool(edge.get("live"))
    delayed = bool(edge.get("delayed"))
    quality = 1.0 if live else 0.8 if delayed else 0.65

    return {
        "symbol": str(edge.get("symbol") or context.get("symbol") or "").upper()[:24],
        "interval": str(edge.get("interval") or context.get("interval") or "")[:8],
        "price": _num(edge.get("price")),
        "source": str(edge.get("source") or "unknown")[:32],
        "live": live,
        "delayed": delayed,
        "quality": quality,
        "raw_action": raw_action,
        "raw_dir": raw_dir,
        "raw_conf": raw_conf,
        "raw_score": raw_score,
        "hc_action": hc_action,
        "hc_passed": hc_passed,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "checks_ratio": checks_ratio,
        "rsi": rsi,
        "adx": adx,
        "atr_pct": atr_pct,
        "trend_strength": trend_strength,
        "htf_bias": htf_bias,
        "htf_label": htf_label,
        "ret_1_pct": ret_1,
        "ret_3_pct": ret_3,
        "ret_5_pct": ret_5,
        "momentum_score": momentum_score,
        "range_pos": range_pos,
        "up_ratio": up_ratio,
        "vol_ratio": vol_ratio,
        "vol_available": vol_available,
        "volume_signal": volume_signal,
        "hist_available": hist_available,
        "hist_hit_rate": hist_hit if hist_available else None,
        "hist_signals": hist_signals,
        "hist_hits": hist_hits,
        "hist_edge": hist_edge,
        "baseline_up_rate": baseline_up,
        "macro_available": macro_available,
        "macro_score": macro_score,
        "macro_stance": macro_stance,
        "macro_drivers": macro_drivers,
        "news_available": news_available,
        "news_score": news_score,
        "news_sentiment": news_sentiment,
        "news_count": news_count,
        "ff_available": ff_available,
        "ff_risk": ff_risk,
        "ff_minutes": ff_minutes,
        "ff_next_label": ff_next_label,
        "ff_risk_note": ff_risk_note,
        "vol_damp": vol_damp,
    }


# --------------------------------------------------------------------------- #
# Quant-lens personas
# --------------------------------------------------------------------------- #
def _d(guild_index: int, agent_index: int, salt: int) -> float:
    """Deterministic persona variation in [-1, 1] (stable across processes)."""
    digest = hashlib.blake2b(f"{guild_index}:{agent_index}:{salt}".encode("ascii"), digest_size=4).digest()
    return int.from_bytes(digest, "big") / 2147483647.5 - 1.0


def _wavg(parts: Iterable[Tuple[float, float]]) -> float:
    total_w = 0.0
    total = 0.0
    for weight, value in parts:
        w = max(0.0, float(weight))
        total_w += w
        total += w * float(value)
    return _clamp(total / total_w) if total_w > 0 else 0.0


def _fmt_num(value: Optional[float], suffix: str = "", digits: int = 2, missing: str = "n/a") -> str:
    if value is None or not math.isfinite(value):
        return missing
    return f"{value:+.{digits}f}{suffix}" if suffix == "%" else f"{value:.{digits}f}{suffix}"


def _finish_vote(
    score: float,
    threshold: float,
    conf_base: float,
    rationale: str,
    f: Dict[str, Any],
) -> Dict[str, Any]:
    score = _clamp(score)
    if score >= threshold:
        action = "BUY"
    elif score <= -threshold:
        action = "SELL"
    else:
        action = "HOLD"
    base = _clamp(conf_base, 0.0, 1.0)
    if action == "HOLD":
        closeness = min(1.0, abs(score) / max(threshold, 1e-6))
        conf = _clamp(0.20 + 0.22 * closeness + 0.13 * base, 0.15, 0.58)
    else:
        conf = 0.30 + 0.48 * abs(score) + 0.18 * base
        if f["ff_risk"]:
            conf *= 0.90
        conf = _clamp(conf, 0.25, 0.95)
    return {
        "action": action,
        "confidence": round(conf, 4),
        "score": round(score, 4),
        "rationale": str(rationale).strip()[:MAX_RATIONALES],
    }


def _lens_score(
    guild_id: str,
    i: int,
    f: Dict[str, Any],
) -> Tuple[float, float, str]:
    """Return (raw score, threshold, rationale) for one persona."""
    gi = next((n for n, g in enumerate(GUILDS) if g["id"] == guild_id), 0)
    d1, d2, d3, d4 = (_d(gi, i, s) for s in (1, 2, 3, 4))
    ens = f["raw_dir"] * f["raw_conf"]
    htf = f["htf_bias"]
    mom = f["momentum_score"]
    adx_dir = f["raw_dir"] * f["trend_strength"]
    rsi = f["rsi"]
    rsi_raw = _clamp((rsi - 50.0) / 20.0) if rsi is not None else 0.0
    rsi_extreme = rsi is not None and (rsi >= 75.0 or rsi <= 25.0)
    rsi_dir = rsi_raw * (0.35 if rsi_extreme else 1.0)
    rev_rsi = -rsi_raw * (0.9 if (rsi is not None and (rsi >= 70.0 or rsi <= 30.0)) else 0.45)
    hist_contrib = f["hist_edge"] if f["hist_available"] else 0.0
    macro_c = f["macro_score"] if f["macro_available"] else 0.0
    news_c = f["news_score"] if f["news_available"] else 0.0
    context_bias = (macro_c + news_c) / 2.0
    range_fade = -(f["range_pos"] * 2.0 - 1.0)
    raw_txt = f"{f['raw_action']} {f['raw_conf']:.0%}"
    rsi_txt = _fmt_num(rsi, "", 1)
    adx_txt = _fmt_num(f["adx"], "", 1)
    atr_txt = _fmt_num(f["atr_pct"], "%", 2)
    ret5 = _fmt_num(f["ret_5_pct"], "%", 2)
    ret3 = _fmt_num(f["ret_3_pct"], "%", 2)
    hist_txt = (
        f"historical setup hit rate {f['hist_hit_rate'] * 100:.0f}% ({f['hist_hits']}/{f['hist_signals']})"
        if f["hist_available"]
        else "historical sample too small"
    )
    vol_damp = f["vol_damp"]
    event_damp = 0.45 if f["ff_risk"] else 1.0
    threshold = 0.14 + 0.06 * ((d1 + 1.0) / 2.0)

    if guild_id == "system":
        if i == 0:  # Ensemble Core
            score = _wavg([(0.50, ens), (0.18, htf), (0.17, mom), (0.15, adx_dir)])
            return score, 0.15, f"Raw ensemble {raw_txt}; HTF {f['htf_label']}; momentum {mom:+.2f}; ADX {adx_txt}."
        if i == 1:  # TradingAgents Desk
            score = _wavg([(0.40, ens), (0.30, htf), (0.15, adx_dir), (0.15, context_bias)])
            return score, 0.16, f"Desk debate: ensemble {raw_txt}, HTF {f['htf_label']}, macro/news context {context_bias:+.2f}."
        if i == 2:  # AI Hedge Fund
            score = _wavg([(0.40, ens), (0.20, htf), (0.20, macro_c), (0.20, hist_contrib)]) * vol_damp
            return score, 0.17, f"Risk-adjusted view: ensemble {raw_txt}, macro {macro_c:+.2f}, {hist_txt}; ATR {atr_txt}."
        if i == 3:  # Vibe Trading
            score = _wavg([(0.35, ens), (0.35, mom), (0.15, f["volume_signal"]), (0.15, news_c)])
            return score, 0.16, f"Tape lean: momentum {mom:+.2f} ({ret5} over 5 bars), volume signal {f['volume_signal']:+.2f}, raw {raw_txt}."
        if i == 4:  # FinRobot
            score = _wavg([(0.45, macro_c), (0.30, ens), (0.25, news_c)])
            return score, 0.17, (
                f"Macro/news lens: macro {macro_c:+.2f} ({f['macro_stance']}) from "
                f"{'available' if f['macro_available'] else 'unavailable'} tape; news {news_c:+.2f}; raw {raw_txt}."
            )
        if i == 5:  # FreqAI
            if f["hist_available"]:
                score = _wavg([(0.50, hist_contrib), (0.30, ens), (0.20, mom)])
                return score, 0.16, f"Evidence lens: {hist_txt} aligned with {raw_txt}; momentum {mom:+.2f}."
            score = _wavg([(0.25, ens), (0.25, htf)])
            return score, 0.28, f"Insufficient historical sample on this window; only raw ensemble {raw_txt} and HTF {f['htf_label']}."
        if i == 6:  # Qlib
            score = _wavg([(0.35, ens), (0.25, mom), (0.20, htf), (0.20, range_fade * 0.5)])
            return score, 0.16, f"Factor blend: ensemble {raw_txt}, momentum {mom:+.2f}, HTF {f['htf_label']}, range fade {range_fade:+.2f}."
        if i == 7:  # FinRL
            score = _wavg([(0.40, ens), (0.25, htf), (0.15, adx_dir), (0.20, macro_c)]) * vol_damp * event_damp
            return score, 0.18, f"Policy lean damped by ATR {atr_txt} and event risk {'elevated' if f['ff_risk'] else 'normal'}; raw {raw_txt}, HTF {f['htf_label']}."
        if i == 8:  # Nautilus
            score = _wavg([(0.45, ens), (0.30, htf), (0.25, adx_dir)])
            return score, 0.16, f"Systematic trend: ensemble {raw_txt}, HTF {f['htf_label']}, ADX thrust {adx_dir:+.2f}."
        if i == 9:  # Hummingbot
            if not f["vol_available"]:
                return 0.15 * ens, 0.30, f"Volume history unavailable; liquidity lens abstains despite raw {raw_txt}."
            score = _wavg([(0.40, f["volume_signal"]), (0.30, mom), (0.30, ens)])
            return score, 0.17, f"Flow view: 5-bar volume {f['vol_ratio']:.2f}x prior 10-bar, 3-bar move {ret3}, raw {raw_txt}."
        if i == 10:  # OctoBot
            score = _wavg([(0.45, rsi_dir), (0.25, mom), (0.30, ens)])
            return score, 0.16, f"Oscillator view: RSI {rsi_txt} ({'exhaustion damped' if rsi_extreme else 'continuation'}), momentum {mom:+.2f}, raw {raw_txt}."
        if i == 11:  # Jesse
            score = _wavg([(0.35, ens), (0.35, htf), (0.20, adx_dir), (0.10, mom)])
            return score, 0.16, f"Systematic trend: ensemble {raw_txt}, HTF {f['htf_label']}, ADX {adx_txt}, momentum {mom:+.2f}."
        # Remaining 28 system auditors: varied blends of the same real inputs.
        ht_scale = 0.6 + 0.4 * ((d3 + 1.0) / 2.0)
        score = _wavg([
            (0.38 + 0.08 * d1, ens),
            (0.20 + 0.05 * d2, htf),
            (0.17, mom * ht_scale),
            (0.15, hist_contrib if f["hist_available"] else macro_c * 0.5),
            (0.10, context_bias),
        ])
        return score, threshold, f"System audit blend: ensemble {raw_txt}, HTF {f['htf_label']}, momentum {mom:+.2f}, macro/news {context_bias:+.2f}."

    if guild_id == "trend":
        score = _wavg([
            (0.26 + 0.06 * d1, ens),
            (0.30 + 0.06 * d2, htf),
            (0.16 + 0.04 * d3, adx_dir),
            (0.28 + 0.06 * d4, mom),
        ])
        return score, threshold, f"Structure lens: raw {raw_txt}; HTF {f['htf_label']}; ADX {adx_txt}; 5-bar move {ret5} vs ATR {atr_txt}."

    if guild_id == "momentum":
        score = _wavg([
            (0.24 + 0.05 * d1, ens),
            (0.28 + 0.06 * d2, rsi_dir),
            (0.20 + 0.04 * d3, adx_dir),
            (0.28 + 0.06 * d4, mom),
        ])
        return score, threshold, f"Momentum lens: RSI {rsi_txt} ({'extreme, damped' if rsi_extreme else 'continuation zone'}); ADX {adx_txt}; 5-bar {ret5}; raw {raw_txt}."

    if guild_id == "reversion":
        score = _wavg([
            (0.30 + 0.07 * d1, -mom * 0.9),
            (0.28 + 0.06 * d2, rev_rsi),
            (0.20 + 0.05 * d3, range_fade),
            (0.22 + 0.05 * d4, -ens * 0.3),
        ]) * (1.0 - 0.25 * f["trend_strength"])
        return score, 0.16 + 0.05 * ((d1 + 1.0) / 2.0), f"Reversion lens: 5-bar {ret5} vs ATR {atr_txt}, RSI {rsi_txt}, range position {f['range_pos']:.0%}; fading extension."

    if guild_id == "volume":
        if not f["vol_available"]:
            return 0.15 * ens, 0.30, f"Volume history unavailable; participation lens abstains (raw {raw_txt})."
        score = _wavg([
            (0.42 + 0.08 * d1, f["volume_signal"]),
            (0.30 + 0.05 * d2, mom),
            (0.28 + 0.05 * d3, ens),
        ])
        return score, threshold, f"Flow lens: 5-bar volume {f['vol_ratio']:.2f}x prior 10-bar; 3-bar move {ret3}; raw {raw_txt}."

    if guild_id == "risk":
        score = _wavg([
            (0.40, ens),
            (0.20, htf),
            (0.20, hist_contrib),
            (0.20, macro_c * 0.5),
        ]) * vol_damp * (1.0 if f["hc_passed"] else 0.72) * event_damp
        risk_txt = "elevated" if f["ff_risk"] else "normal"
        return score, 0.30 + 0.06 * ((d1 + 1.0) / 2.0), (
            f"Capital-preservation lens: ATR {atr_txt}; HC checks {f['checks_passed']}/{f['checks_total']}; "
            f"event risk {risk_txt}; raw {raw_txt}."
        )

    if guild_id == "macro":
        if not f["macro_available"]:
            return 0.18 * ens, 0.30, f"Macro tape unavailable; cross-asset lens abstains (raw {raw_txt})."
        score = _wavg([
            (0.55 + 0.06 * d1, macro_c),
            (0.25 + 0.05 * d2, ens),
            (0.20 + 0.05 * d3, htf),
        ])
        drivers = ", ".join(f["macro_drivers"][:2])
        driver_txt = f" ({drivers})" if drivers else ""
        return score, threshold, f"Macro tape {f['macro_stance']} {macro_c:+.2f}{driver_txt}; raw {raw_txt}; HTF {f['htf_label']}."

    if guild_id == "news":
        if not f["news_available"]:
            return 0.15 * ens, 0.30, f"No fresh headlines available; news lens abstains (raw {raw_txt})."
        score = _wavg([
            (0.55 + 0.06 * d1, news_c),
            (0.28 + 0.05 * d2, ens),
            (0.17 + 0.04 * d3, mom),
        ])
        return score, threshold, f"Headlines {f['news_sentiment']} {news_c:+.2f} across {f['news_count']} item(s); raw {raw_txt}; momentum {mom:+.2f}."

    if guild_id == "event":
        if not f["ff_available"]:
            return 0.12 * ens, 0.32, f"Economic calendar unavailable; event lens abstains (raw {raw_txt})."
        if f["ff_risk"]:
            label = f["ff_next_label"] or "high-impact release"
            return 0.08 * ens, 0.32, (
                f"High-impact event within {f['ff_minutes']:.0f}m ({label}); event lens stands aside around the release."
            )
        nxt = f["ff_next_label"] or "none scheduled"
        score = _wavg([
            (0.40, ens),
            (0.25, macro_c if f["macro_available"] else 0.0),
            (0.20, htf),
            (0.15, mom),
        ]) * 0.70
        return score, 0.22 + 0.05 * ((d1 + 1.0) / 2.0), f"No high-impact release within 60m; next: {nxt[:60]}; raw {raw_txt}."

    # contrarian
    score = _wavg([
        (0.45 + 0.06 * d1, -ens),
        (0.30 + 0.05 * d2, -mom),
        (0.25 + 0.05 * d3, -rsi_raw),
    ])
    return score, threshold, (
        f"Skeptic lens: crowded-trade fade check on raw {raw_txt}; RSI {rsi_txt}; 5-bar {ret5}; "
        f"HC {f['checks_passed']}/{f['checks_total']}; range {f['range_pos']:.0%}."
    )


def analyze_roster(roster: Sequence[Dict[str, Any]], features: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Run every roster persona against the real feature set (deterministic)."""
    out: List[Dict[str, Any]] = []
    for agent in roster:
        gid = str(agent.get("guild") or "system")
        try:
            idx = int(str(agent.get("id", "")).rsplit("-", 1)[-1]) - 1
        except (TypeError, ValueError):
            idx = 0
        raw_score, threshold, rationale = _lens_score(gid, max(0, idx), features)
        conf_base = 0.5 * features["raw_conf"] + 0.3 * features["checks_ratio"] + 0.2 * features["quality"]
        vote = _finish_vote(raw_score, threshold, conf_base, rationale, features)
        out.append({
            "id": agent["id"],
            "name": agent["name"],
            "guild": gid,
            "guild_name": agent.get("guild_name") or GUILD_BY_ID.get(gid, {}).get("name", gid),
            "role": agent.get("role") or "",
            "action": vote["action"],
            "confidence": vote["confidence"],
            "score": vote["score"],
            "rationale": vote["rationale"],
        })
    return out


# --------------------------------------------------------------------------- #
# Consensus math
# --------------------------------------------------------------------------- #
def _action_from_net(net: float, threshold: float = CONSENSUS_THRESHOLD) -> str:
    if net >= threshold:
        return "BUY"
    if net <= -threshold:
        return "SELL"
    return "HOLD"


def _counts(actions: Iterable[str]) -> Dict[str, int]:
    counts = {"BUY": 0, "SELL": 0, "HOLD": 0}
    for action in actions:
        key = str(action or "HOLD").upper()
        if key not in counts:
            key = "HOLD"
        counts[key] += 1
    return counts


def _tally_quant(agents: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    guilds: Dict[str, Dict[str, Any]] = {}
    for agent in agents:
        gid = str(agent.get("guild") or "other")
        conf = _clamp(_num(agent.get("confidence"), 0.0) or 0.0, 0.0, 1.0)
        weight = 0.4 + 0.6 * conf
        action = str(agent.get("action") or "HOLD").upper()
        if action not in ("BUY", "SELL", "HOLD"):
            action = "HOLD"
        entry = guilds.setdefault(gid, {
            "id": gid,
            "name": str(agent.get("guild_name") or GUILD_BY_ID.get(gid, {}).get("name", gid)),
            "short": str(GUILD_BY_ID.get(gid, {}).get("short", gid[:3].upper())),
            "count": 0,
            "counts": {"BUY": 0, "SELL": 0, "HOLD": 0},
            "weight": 0.0,
            "net_weighted": 0.0,
            "confidence_weighted": 0.0,
        })
        entry["count"] += 1
        entry["counts"][action] += 1
        entry["weight"] += weight
        entry["net_weighted"] += (1.0 if action == "BUY" else -1.0 if action == "SELL" else 0.0) * weight
        entry["confidence_weighted"] += conf * weight
    out: List[Dict[str, Any]] = []
    for gid, _g in GUILD_BY_ID.items():
        if gid not in guilds:
            continue
        entry = guilds[gid]
        w = entry["weight"] or 1.0
        net = entry["net_weighted"] / w
        lean = _action_from_net(net)
        agree_w = entry["counts"].get(lean, 0)
        out.append({
            "id": entry["id"],
            "name": entry["name"],
            "short": entry["short"],
            "count": entry["count"],
            "counts": entry["counts"],
            "net_score": round(net, 4),
            "avg_confidence": round(entry["confidence_weighted"] / w, 4),
            "lean": lean,
            "agreement": round(agree_w / entry["count"], 4) if entry["count"] else 0.0,
        })
    return out


def aggregate_consensus(
    quant_agents: Sequence[Dict[str, Any]],
    delegate_votes: Sequence[Dict[str, Any]],
    *,
    extra_risks: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Blend quant-lens roster votes with healthy LLM delegate votes.

    ``quant_agents``: roster outputs (action, confidence, guild, ...).
    ``delegate_votes``: only successful delegates (action, confidence, label, ...).
    """
    quant_rows: List[Dict[str, Any]] = []
    for agent in quant_agents:
        action = str(agent.get("action") or "HOLD").upper()
        if action not in ("BUY", "SELL", "HOLD"):
            action = "HOLD"
        conf = _clamp(_num(agent.get("confidence"), 0.0) or 0.0, 0.0, 1.0)
        quant_rows.append({"action": action, "confidence": conf, "weight": 0.4 + 0.6 * conf})

    quant_total_w = sum(r["weight"] for r in quant_rows)
    delegate_rows: List[Dict[str, Any]] = []
    if quant_total_w > 0:
        delegate_base = quant_total_w * LLM_WEIGHT_PER_DELEGATE
    else:
        delegate_base = 1.0
    for vote in delegate_votes:
        action = str(vote.get("action") or "HOLD").upper()
        if action not in ("BUY", "SELL", "HOLD"):
            action = "HOLD"
        conf = _clamp(_num(vote.get("confidence"), 0.0) or 0.0, 0.0, 1.0)
        delegate_rows.append({"action": action, "confidence": conf, "weight": delegate_base * (0.4 + 0.6 * conf)})

    def _block(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        total_w = sum(r["weight"] for r in rows)
        if not rows or total_w <= 0:
            return {
                "count": 0, "counts": {"BUY": 0, "SELL": 0, "HOLD": 0},
                "net_score": 0.0, "avg_confidence": 0.0, "action": "HOLD", "agreement": 0.0,
            }
        net = sum(
            (1.0 if r["action"] == "BUY" else -1.0 if r["action"] == "SELL" else 0.0) * r["weight"]
            for r in rows
        ) / total_w
        avg_conf = sum(r["confidence"] * r["weight"] for r in rows) / total_w
        action = _action_from_net(net)
        agree_w = sum(r["weight"] for r in rows if r["action"] == action)
        return {
            "count": len(rows),
            "counts": _counts(r["action"] for r in rows),
            "net_score": round(net, 4),
            "avg_confidence": round(avg_conf, 4),
            "action": action,
            "agreement": round(agree_w / total_w, 4),
        }

    quant_block = _block(quant_rows)
    llm_block = _block(delegate_rows)
    combined_rows = quant_rows + delegate_rows
    combined = _block(combined_rows)
    guilds = _tally_quant(quant_agents)

    total_w = sum(r["weight"] for r in combined_rows)
    confidence = round(min(0.95, max(0.0, 0.5 * abs(combined["net_score"]) + 0.5 * combined["avg_confidence"])), 4)
    if not combined_rows:
        action, confidence = "HOLD", 0.0
    else:
        action = combined["action"]

    counts = combined["counts"]
    quant_summary = {
        "count": quant_block["count"],
        "counts": quant_block["counts"],
        "net_score": quant_block["net_score"],
        "avg_confidence": quant_block["avg_confidence"],
        "action": quant_block["action"],
        "agreement": quant_block["agreement"],
        "weight": round(quant_total_w, 2),
    }
    llm_summary = {
        "count": llm_block["count"],
        "counts": llm_block["counts"],
        "net_score": llm_block["net_score"],
        "avg_confidence": llm_block["avg_confidence"],
        "action": llm_block["action"],
        "agreement": llm_block["agreement"],
        "weight": round(sum(r["weight"] for r in delegate_rows), 2),
        "weight_per_delegate": round(delegate_base, 2),
    }

    risks: List[str] = []
    for vote in delegate_votes:
        for risk in vote.get("key_risks") or []:
            text = str(risk).strip()[:180]
            if text and text not in risks:
                risks.append(text)
            if len(risks) >= 4:
                break
        if len(risks) >= 4:
            break
    for risk in extra_risks or []:
        text = str(risk).strip()[:180]
        if text and text not in risks:
            risks.append(text)
        if len(risks) >= 6:
            break

    dissent_guilds = [
        {"id": g["id"], "name": g["name"], "lean": g["lean"], "net_score": g["net_score"], "count": g["count"]}
        for g in guilds
        if g["lean"] != action
    ]
    dissent_guilds.sort(key=lambda g: abs(float(g["net_score"])), reverse=True)
    dissent_delegates = [
        {
            "label": str(v.get("label") or v.get("provider") or "LLM")[:64],
            "provider": str(v.get("provider") or "")[:32],
            "model": str(v.get("model") or "")[:80],
            "action": str(v.get("action") or "HOLD").upper(),
            "confidence": round(_clamp(_num(v.get("confidence"), 0.0) or 0.0, 0.0, 1.0), 4),
            "rationale": str(v.get("rationale") or "")[:240],
        }
        for v in delegate_votes
        if str(v.get("action") or "HOLD").upper() != action
    ][:5]

    if not combined_rows:
        summary = "No community member returned a usable view."
    else:
        agree_pct = round((sum(r["weight"] for r in combined_rows if r["action"] == action) / total_w) * 100) if total_w else 0
        summary = (
            f"Community {action} ({confidence:.0%} model confidence): "
            f"{counts['BUY']} BUY / {counts['SELL']} SELL / {counts['HOLD']} HOLD across "
            f"{quant_block['count']} quant-lens agents + {llm_block['count']} live LLM delegate(s); "
            f"weighted net {combined['net_score']:+.2f}; {agree_pct}% weight agreement. "
            f"Quant lean {quant_block['action']} ({quant_block['net_score']:+.2f}); "
            f"LLM lean {llm_block['action'] if llm_block['count'] else 'n/a'} ({llm_block['net_score']:+.2f})."
        )

    return {
        "action": action,
        "confidence": confidence,
        "net_score": combined["net_score"],
        "agreement": combined["agreement"],
        "counts": counts,
        "avg_confidence": combined["avg_confidence"],
        "total_voters": len(combined_rows),
        "quant": quant_summary,
        "llm": llm_summary,
        "guilds": guilds,
        "dissent_guilds": dissent_guilds[:5],
        "dissent_delegates": dissent_delegates,
        "key_risks": risks[:6],
        "summary": summary,
        "note": (
            "Model confidence and weighted agreement, not accuracy. Quant-lens agents are deterministic "
            "formulas on the live market brief; LLM delegates are real provider calls. Research only - "
            "the community never places or modifies orders."
        ),
    }
