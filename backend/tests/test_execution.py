import pytest

from app.services.execution.base import OrderRequest
from app.services.execution.paper import PaperBroker


@pytest.mark.asyncio
async def test_paper_buy_then_sell_round_trip():
    broker = PaperBroker()
    start = (await broker.get_account()).equity
    buy = await broker.submit_order(OrderRequest("AAPL", "buy", 10))
    assert buy.status == "filled"
    assert buy.avg_fill_price > 0
    positions = await broker.get_positions()
    assert len(positions) == 1
    assert positions[0].quantity == 10

    sell = await broker.submit_order(OrderRequest("AAPL", "sell", 10))
    assert sell.status == "filled"
    assert await broker.get_positions() == []
    end = (await broker.get_account()).cash
    # Round trip must cost something (slippage + commission), never gain
    assert end <= start + 1e-6


@pytest.mark.asyncio
async def test_paper_rejects_insufficient_cash():
    broker = PaperBroker()
    broker.cash = 100.0
    res = await broker.submit_order(OrderRequest("AAPL", "buy", 1000))
    assert res.status == "rejected"
    assert "insufficient cash" in res.reason


@pytest.mark.asyncio
async def test_paper_allows_short_without_position():
    broker = PaperBroker()
    res = await broker.submit_order(OrderRequest("MSFT", "sell", 5))
    assert res.status == "filled"
    pos = await broker.get_positions()
    assert pos[0].quantity == -5 and pos[0].side == "short"


@pytest.mark.asyncio
async def test_paper_avg_price_accounting():
    broker = PaperBroker()
    await broker.submit_order(OrderRequest("AAPL", "buy", 10))
    await broker.submit_order(OrderRequest("AAPL", "buy", 10))
    pos = (await broker.get_positions())[0]
    assert pos.quantity == 20
    assert pos.avg_price > 0


@pytest.mark.asyncio
async def test_cancel_order():
    broker = PaperBroker()
    await broker.submit_order(OrderRequest("AAPL", "buy", 1))
    orders = await broker.list_orders()
    assert orders
    assert await broker.cancel_order(orders[0]["id"]) is True
