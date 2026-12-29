"""Demo vs Real trading-account modes for the execution layer.

* ``demo`` always routes orders to the built-in paper broker (virtual cash, no
  real money, no deposits).
* ``real`` routes orders to the live broker configured in ``settings.BROKER``
  and is usable only when every live-trading lock in :mod:`app.services.safety`
  is satisfied (non-paper broker, live endpoint, live credentials, PAPER_ONLY
  off, LIVE_TRADING_ENABLED on, exact ACK phrase, dry-run off, allowlist set).

OmniTrader never holds funds and cannot accept deposits. Funding and KYC happen
at the broker/exchange itself (Alpaca, OANDA, Binance, Deriv).

The per-user selection is stored in ``system_state`` under
``exec_mode:<user_id>``. When no explicit selection exists the legacy
``settings.BROKER`` routing is preserved for backward compatibility.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.system_state import SystemState
from app.services import safety

settings = get_settings()

ACCOUNT_MODES = ("demo", "real")
DEFAULT_MODE = "demo"
DEMO_BROKER = "paper"
_MODE_PREFIX = "exec_mode:"
_ACK_PHRASE = safety.ACK_PHRASE

_PLATFORMS: List[Dict[str, Any]] = [
    {
        "id": "alpaca",
        "label": "Alpaca",
        "recommended": True,
        "link_label": "Open Alpaca",
        "docs": "https://alpaca.markets/",
        "assets": "US-listed stocks, ETFs and USD crypto pairs (e.g. AAPL, SPY, BTC/USD).",
        "deposit": (
            "Open and verify a live Alpaca brokerage account, then fund it from the Alpaca dashboard "
            "(bank transfer/ACH or wire where available). Create live API keys there and use them as "
            "ALPACA_API_KEY / ALPACA_SECRET with ALPACA_BASE_URL=https://api.alpaca.markets."
        ),
        "availability": "Available to US residents and eligible international users, subject to Alpaca's KYC and country rules.",
    },
    {
        "id": "oanda",
        "label": "OANDA",
        "recommended": False,
        "link_label": "Open OANDA",
        "docs": "https://www.oanda.com/",
        "assets": "Forex pairs, metals, indices and commodity CFDs.",
        "deposit": (
            "Open and verify a live OANDA account, fund it in OANDA's client portal (card/bank transfer "
            "where available), then generate a live personal token and account ID for "
            "OANDA_API_TOKEN / OANDA_ACCOUNT_ID with OANDA_ENV=live."
        ),
        "availability": "Depends on OANDA's country eligibility and KYC. CFDs are leveraged and high risk.",
    },
    {
        "id": "binance",
        "label": "Binance",
        "recommended": False,
        "link_label": "Open Binance",
        "docs": "https://www.binance.com/",
        "assets": "Crypto spot markets (e.g. BTC/USDT, ETH/USDT, memecoins).",
        "deposit": (
            "Deposit crypto or supported fiat into your Binance wallet from the Binance dashboard. "
            "Create an API key with spot-trade permission and withdrawals disabled, then set "
            "BINANCE_API_KEY / BINANCE_SECRET and BROKER=ccxt."
        ),
        "availability": "Not available to US persons on Binance.com; regional restrictions apply. Binance.US is not wired by default.",
    },
    {
        "id": "deriv",
        "label": "Deriv",
        "recommended": False,
        "link_label": "Open Deriv",
        "docs": "https://www.deriv.com/",
        "assets": "Synthetic indices, forex and commodity contracts (CFDs).",
        "deposit": (
            "Fund a real Deriv account from the Deriv cashier, create a real-account API token, then set "
            "DERIV_APP_ID / DERIV_API_TOKEN with DERIV_ACCOUNT_TYPE=real and BROKER=deriv."
        ),
        "availability": "Depends on Deriv's country eligibility and KYC. Synthetic contracts are high risk.",
    },
]


def _active_broker() -> str:
    return (settings.BROKER or "paper").strip().lower()


def broker_configured(name: str) -> bool:
    """Whether credentials for ``name`` are present in settings."""
    n = (name or "").strip().lower()
    if n == "paper":
        return True
    if n == "alpaca":
        return bool(settings.ALPACA_API_KEY and settings.ALPACA_SECRET)
    if n == "ccxt":
        return bool(settings.BINANCE_API_KEY and settings.BINANCE_SECRET)
    if n == "oanda":
        return bool(settings.OANDA_API_TOKEN and settings.OANDA_ACCOUNT_ID)
    if n == "deriv":
        return bool(settings.DERIV_APP_ID and settings.DERIV_API_TOKEN)
    return False


def _broker_label(name: str) -> str:
    n = (name or "paper").strip().lower()
    if n == "paper":
        return "Not connected — choose Alpaca Live (recommended)"
    if n == "alpaca":
        live = safety.is_live_broker("alpaca")
        return "Alpaca Live" if live else "Alpaca (paper endpoint)"
    if n == "ccxt":
        return "Binance Spot"
    if n == "oanda":
        return "OANDA Live" if settings.OANDA_ENV.strip().lower() == "live" else "OANDA Practice"
    if n == "deriv":
        return "Deriv Real" if settings.DERIV_ACCOUNT_TYPE.strip().lower() == "real" else "Deriv Demo"
    return n


def _credential_step(name: str) -> Dict[str, Any]:
    n = (name or "paper").strip().lower()
    if n == "alpaca":
        return {
            "id": "credentials",
            "label": "Add live Alpaca API keys",
            "done": broker_configured("alpaca"),
            "detail": (
                "ALPACA_API_KEY and ALPACA_SECRET must be keys from your funded live Alpaca account — "
                "paper keys are rejected by the live endpoint."
            ),
        }
    if n == "ccxt":
        return {
            "id": "credentials",
            "label": "Add Binance API keys",
            "done": broker_configured("ccxt"),
            "detail": "BINANCE_API_KEY and BINANCE_SECRET — enable spot trading only and disable withdrawals.",
        }
    if n == "oanda":
        return {
            "id": "credentials",
            "label": "Add live OANDA credentials",
            "done": broker_configured("oanda"),
            "detail": "OANDA_API_TOKEN and OANDA_ACCOUNT_ID for your live OANDA account.",
        }
    if n == "deriv":
        return {
            "id": "credentials",
            "label": "Add real Deriv credentials",
            "done": broker_configured("deriv"),
            "detail": "DERIV_APP_ID and DERIV_API_TOKEN for your real Deriv account.",
        }
    return {
        "id": "credentials",
        "label": "Add live broker API keys",
        "done": False,
        "detail": (
            "Once a live broker is selected, add its live-account API keys. For Alpaca (recommended: US stocks, "
            "ETFs and USD crypto) open and fund a live account, then set ALPACA_API_KEY / ALPACA_SECRET to those "
            "live keys. Alternatives: BINANCE_API_KEY / BINANCE_SECRET (ccxt), OANDA_API_TOKEN / OANDA_ACCOUNT_ID, "
            "DERIV_APP_ID / DERIV_API_TOKEN."
        ),
    }


def _endpoint_step(name: str, live_endpoint: bool) -> Dict[str, Any]:
    n = (name or "paper").strip().lower()
    if n == "alpaca":
        detail = "Set ALPACA_BASE_URL=https://api.alpaca.markets in backend/.env (paper-api is simulated)."
    elif n == "oanda":
        detail = "Set OANDA_ENV=live in backend/.env (practice is simulated)."
    elif n == "deriv":
        detail = "Set DERIV_ACCOUNT_TYPE=real in backend/.env (demo is simulated)."
    elif n == "ccxt":
        detail = "Binance spot uses live endpoints once BINANCE_API_KEY / BINANCE_SECRET are set."
    else:
        detail = "Select a live broker (BROKER=alpaca is recommended) so the system can point at a live endpoint."
    return {
        "id": "live_endpoint",
        "label": "Use the broker's live endpoint",
        "done": bool(live_endpoint),
        "detail": detail,
    }


def activation_checklist() -> List[Dict[str, Any]]:
    """Ordered server-side steps required before real-money orders are allowed."""
    broker = _active_broker()
    in_paper = broker in safety.PAPER_BROKERS
    live_endpoint = (not in_paper) and safety.is_live_broker(broker)
    ack_ok = settings.LIVE_TRADING_ACK.strip().upper() == _ACK_PHRASE
    secret_ok = not (settings.ENVIRONMENT == "production" and len(settings.SECRET_KEY) < 32)

    steps: List[Dict[str, Any]] = [
        {
            "id": "broker",
            "label": "Select a live broker",
            "done": not in_paper,
            "detail": (
                "Set BROKER=alpaca in backend/.env (recommended). Alternatives: ccxt (Binance spot), "
                "oanda (forex/CFDs), deriv."
                if in_paper
                else f"BROKER is set to {broker}."
            ),
        },
        _credential_step(broker),
        _endpoint_step(broker, live_endpoint),
        {
            "id": "paper_only",
            "label": "Release the master PAPER_ONLY lock",
            "done": not settings.PAPER_ONLY,
            "detail": "Set PAPER_ONLY=false in backend/.env.",
        },
        {
            "id": "live_enabled",
            "label": "Enable the live trading switch",
            "done": bool(settings.LIVE_TRADING_ENABLED),
            "detail": "Set LIVE_TRADING_ENABLED=true in backend/.env.",
        },
        {
            "id": "ack",
            "label": "Sign the server-side risk acknowledgement",
            "done": ack_ok,
            "detail": f"Set LIVE_TRADING_ACK in backend/.env to the exact phrase: {_ACK_PHRASE}",
        },
        {
            "id": "dry_run",
            "label": "Turn off execution dry-run",
            "done": not settings.EXECUTION_DRY_RUN,
            "detail": "Set EXECUTION_DRY_RUN=false in backend/.env.",
        },
        {
            "id": "allowlist",
            "label": "Allowlist at least one live symbol",
            "done": len(safety.allowlist()) > 0,
            "detail": "Set TRADING_ALLOWLIST in backend/.env, e.g. TRADING_ALLOWLIST=AAPL,MSFT,SPY (empty blocks every live symbol).",
        },
        {
            "id": "secret",
            "label": "Use a production-grade SECRET_KEY",
            "done": secret_ok,
            "detail": "Set a 32+ character SECRET_KEY in backend/.env (required when ENVIRONMENT=production).",
        },
    ]
    return steps


def real_summary() -> Dict[str, Any]:
    """Server-enforced readiness for real-money trading."""
    broker = _active_broker()
    in_paper = broker in safety.PAPER_BROKERS
    steps = activation_checklist()
    armed, arm_reason = safety.live_trading_armed()
    live_endpoint = (not in_paper) and safety.is_live_broker(broker)
    configured = (not in_paper) and broker_configured(broker)
    ready = bool(all(step["done"] for step in steps) and armed)
    blockers = [step["label"] for step in steps if not step["done"]]
    if not armed and not blockers:
        blockers.append(f"Live trading not armed ({arm_reason})")
    return {
        "ready": ready,
        "armed": armed,
        "arm_reason": "armed" if armed else arm_reason,
        "broker": broker,
        "broker_label": _broker_label(broker),
        "live_endpoint": bool(live_endpoint),
        "configured": bool(configured),
        "dry_run": bool(settings.EXECUTION_DRY_RUN),
        "order_confirmation_required": bool(settings.REQUIRE_LIVE_CONFIRM),
        "checklist": steps,
        "blockers": blockers,
    }


def demo_summary() -> Dict[str, Any]:
    return {
        "ready": True,
        "broker": DEMO_BROKER,
        "broker_label": "Built-in paper simulator",
        "simulated": True,
        "starting_cash": float(settings.DEFAULT_ACCOUNT_SIZE),
        "description": (
            "Built-in paper broker with virtual cash. No real money, no deposits; fills use public quotes "
            "with modeled slippage and commission. Per-user Demo cash, positions and resting orders are "
            "saved in a local JSON file so they survive API restarts (still simulated only — never real money)."
        ),
    }


def platforms() -> List[Dict[str, Any]]:
    broker = _active_broker()
    connected = real_summary()["ready"]
    out: List[Dict[str, Any]] = []
    for p in _PLATFORMS:
        item = dict(p)
        selected = p["id"] == broker or (p["id"] == "binance" and broker == "ccxt")
        item["selected"] = bool(selected)
        item["live_connected"] = bool(selected and connected)
        out.append(item)
    return out


def overview(mode: str, saved_mode: Optional[str]) -> Dict[str, Any]:
    """Payload for GET/PUT /api/execution/accounts."""
    real = real_summary()
    return {
        "mode": mode,
        "saved_mode": saved_mode,
        "modes": [
            {
                "id": "demo",
                "label": "Demo account",
                "short": "No real money. Built-in paper simulator with virtual cash.",
                "ready": True,
            },
            {
                "id": "real",
                "label": "Real account",
                "short": "Live brokerage account with real money, routed to your funded broker.",
                "ready": real["ready"],
            },
        ],
        "demo": demo_summary(),
        "real": real,
        "platforms": platforms(),
        "notice": (
            "OmniTrader never holds customer funds and cannot accept deposits or withdrawals. Fund a live "
            "account directly with a regulated broker or exchange (recommended: Alpaca for US stocks, ETFs "
            "and USD crypto). Real-money trading stays locked until every checklist item is complete, and "
            "every live order still needs explicit confirmation. Trading involves risk of loss."
        ),
        "restart_required_note": "Changes to backend/.env require an API restart before they take effect.",
    }


# --------------------------------------------------------------------------- #
# Per-user persistence (system_state key/value; no schema change required)
# --------------------------------------------------------------------------- #
def _pref_key(user_id: Any) -> str:
    return f"{_MODE_PREFIX}{user_id}"[:64]


async def get_saved_mode(db: AsyncSession, user_id: Any) -> Optional[str]:
    """Explicit mode chosen by the user, or None when they never chose one."""
    row = await db.get(SystemState, _pref_key(user_id))
    if row is None or not isinstance(row.value, dict):
        return None
    mode = row.value.get("mode")
    return mode if mode in ACCOUNT_MODES else None


async def set_saved_mode(db: AsyncSession, user_id: Any, mode: str) -> str:
    if mode not in ACCOUNT_MODES:
        raise ValueError("mode must be 'demo' or 'real'")
    key = _pref_key(user_id)
    row = await db.get(SystemState, key)
    if row is None:
        db.add(SystemState(key=key, value={"mode": mode}))
    else:
        row.value = {"mode": mode}
    await db.commit()
    return mode


async def mode_context(db: AsyncSession, user_id: Any) -> Tuple[str, Optional[str], bool, List[str]]:
    """Resolve ``(display_mode, saved_mode, locked, lock_reasons)`` for a user.

    * explicit ``demo``  -> display demo, broker routing forced to the paper broker.
    * explicit ``real``  -> display real; locked unless :func:`real_summary` is ready.
    * no preference yet  -> legacy routing via ``settings.BROKER``; display ``real``
      only when the real account is fully ready, otherwise ``demo``.
    """
    saved = await get_saved_mode(db, user_id)
    if saved == "demo":
        return "demo", saved, False, []
    real = real_summary()
    if saved == "real":
        if real["ready"]:
            return "real", saved, False, []
        reasons = ["Real account is locked — no real-money orders can be placed until activation is complete."]
        reasons.extend(real["blockers"][:8])
        return "real", saved, True, reasons
    return ("real" if real["ready"] else "demo"), None, False, []
