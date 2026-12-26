"""End-to-end demonstration of the OmniTrader AI engine.

Shows the real, out-of-sample pipeline: hybrid signals, backtest vs walk-forward,
ML precision-by-confidence, and a paper-trading round trip.

    python -m scripts.demo
"""
from __future__ import annotations

import asyncio

import numpy as np

from app.services import ml_model
from app.services.backtest_engine import run_backtest, walk_forward
from app.services.execution.base import OrderRequest
from app.services.execution.paper import PaperBroker
from app.services.local_engine import scan_universe
from app.services.market_data import MarketDataService

UNIVERSE = ["SPY", "AAPL", "NVDA", "TSLA", "BTC/USDT", "ETH/USDT", "XAUUSD", "EURUSD"]
START, END = "2016-01-01", "2026-01-01"
LINE = "-" * 100


async def main() -> None:
    market = MarketDataService()
    print("=" * 100)
    print("OmniTrader AI - Hybrid Engine Demonstration")
    print("=" * 100)

    # 1) Live hybrid signals -------------------------------------------------
    print("\n[1] Hybrid signals (technical ensemble + ML meta-model)")
    print(LINE)
    scan = await scan_universe(UNIVERSE)
    print(f"{'SYMBOL':10} {'ACTION':7} {'CONF':>6} {'SCORE':>8} {'ML P(up)':>9} {'PRICE':>12}")
    for r in scan["top_signals"]:
        print(f"{r.get('symbol',''):10} {r.get('action',''):7} {r.get('confidence',0):6.0%} "
              f"{r.get('score',0):+8.3f} {r.get('ml_probability',0):9.3f} {r.get('price',0):12,.4f}")

    # 2) Backtest vs walk-forward -------------------------------------------
    print("\n[2] Hybrid backtest (full period) vs walk-forward (out-of-sample)")
    print(LINE)
    print(f"{'SYMBOL':10} {'RET%':>9} {'SHARPE':>7} {'MAXDD%':>8} {'WIN%':>6} {'TRADES':>7} | {'OOS SHARPE':>10} {'OOS RET%':>9}")
    sharpe_list = []
    for sym in UNIVERSE:
        df = await market.get_history_df(sym, START, END, "1d")
        bt = run_backtest(df, strategy="hybrid")
        wf = walk_forward(df, strategy="hybrid", n_splits=5)
        sharpe_list.append(bt["sharpe"])
        print(f"{sym:10} {bt['total_return_pct']:9.2f} {bt['sharpe']:7.2f} {bt['max_drawdown_pct']:8.2f} "
              f"{bt['win_rate']:6.1f} {bt['trades']:7d} | {wf.get('oos_sharpe',0):10.2f} {wf.get('oos_return_pct',0):9.2f}")
    arr = np.array(sharpe_list)
    print(LINE)
    print(f"Mean Sharpe: {arr.mean():.2f}   Median: {np.median(arr):.2f}   Positive: {(arr>0).sum()}/{len(arr)}")

    # 3) ML precision (out-of-sample) ---------------------------------------
    print("\n[3] ML meta-model - out-of-sample precision by confidence (the real edge evidence)")
    print(LINE)
    print(f"{'SYMBOL':10} {'ACC':>6} {'BASE':>6} {'EDGE':>7} {'AUC':>6} | precision@0.55  @0.60")
    for sym in ["SPY", "AAPL", "BTC/USDT", "ETH/USDT", "XAUUSD"]:
        df = await market.get_history_df(sym, "2014-01-01", END, "1d")
        ev = ml_model.evaluate(df, horizon=5, n_splits=6)
        buckets = {b["threshold"]: b for b in ml_model.precision_by_confidence(df, horizon=5, n_splits=6)}
        p55 = buckets.get(0.55, {}).get("precision")
        p60 = buckets.get(0.60, {}).get("precision")
        if ev.get("available"):
            print(f"{sym:10} {ev['oos_accuracy']:6.3f} {ev['baseline_accuracy']:6.3f} {ev['edge']:+7.3f} {ev['auc']:6.3f} "
                  f"| {str(p55):>13}  {str(p60):>5}")

    # 4) Paper-trading round trip -------------------------------------------
    print("\n[4] Paper execution round trip")
    print(LINE)
    broker = PaperBroker()
    acct0 = await broker.get_account()
    buy = await broker.submit_order(OrderRequest("AAPL", "buy", 50))
    acct1 = await broker.get_account()
    sell = await broker.submit_order(OrderRequest("AAPL", "sell", 50))
    acct2 = await broker.get_account()
    print(f"start equity   : {acct0.equity:>12,.2f}")
    print(f"buy  50 AAPL   : {buy.status:>8}  @ {buy.avg_fill_price}")
    print(f"equity on fill : {acct1.equity:>12,.2f}")
    print(f"sell 50 AAPL   : {sell.status:>8}  @ {sell.avg_fill_price}")
    print(f"end cash       : {acct2.cash:>12,.2f}  (round-trip cost captured)")

    print("\nNotes: hybrid = technical ensemble blended with a purged-walk-forward ML model;")
    print("positions are volatility-targeted and cost-aware. Out-of-sample tracking of")
    print("in-sample performance and precision rising with confidence are the real evidence.")
    print("=" * 100)


if __name__ == "__main__":
    asyncio.run(main())
