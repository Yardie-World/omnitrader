import json

import httpx
import pytest

from app.services.execution.alpaca import AlpacaBroker, alpaca_symbol
from app.services.execution.base import OrderRequest
from app.services.execution.ccxt_broker import CCXTBroker
from app.services.execution.deriv import DerivBroker
from app.services.execution.oanda import OandaBroker, oanda_instrument
from app.services.execution.paper import PaperBroker


class FakeHTTPError(httpx.HTTPError):
    def __init__(self, response):
        super().__init__("fake http error")
        self.response = response


class FakeResponse:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data or {}
        self.text = json.dumps(self._data)

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise FakeHTTPError(self)


class FakeClient:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    def _pick(self, url):
        for needle, resp in self.mapping.items():
            if needle in url:
                return resp
        return FakeResponse(404, {"error": "not found"})

    async def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self._pick(url)

    async def post(self, url, json=None, **kw):
        self.calls.append(("POST", url, json, kw))
        return self._pick(url)

    async def delete(self, url, **kw):
        self.calls.append(("DELETE", url, kw))
        return self._pick(url)

    async def aclose(self):
        return None


def test_symbol_mapping():
    assert alpaca_symbol("AAPL") == "AAPL"
    assert alpaca_symbol("BTC/USD", "crypto") == "BTC/USD"
    assert alpaca_symbol("BTCUSDT", "crypto") == "BTC/USD"
    assert oanda_instrument("EURUSD") == "EUR_USD"
    assert oanda_instrument("EUR/USD") == "EUR_USD"


def test_crypto_symbol_normalization():
    from app.services.execution.ccxt_broker import CCXTBroker
    from app.services.market_data import MarketDataService

    assert MarketDataService.classify("BTCUSDT") == "crypto"
    assert MarketDataService.classify("ETH/USDT") == "crypto"
    assert MarketDataService.classify("EURUSD") == "forex"
    assert CCXTBroker()._symbol("BTCUSDT") == "BTC/USDT"
    assert CCXTBroker()._symbol("ETHUSDC") == "ETH/USDT"
    assert CCXTBroker()._symbol("ETH/USDC") == "ETH/USDC"
    assert MarketDataService._yahoo_symbol("BTCUSDT", "crypto") == "BTC-USD"


@pytest.mark.asyncio
async def test_alpaca_submit_and_get_order():
    broker = AlpacaBroker()
    broker.api_key, broker.api_secret = "k", "s"
    broker._client = FakeClient({
        "/v2/orders/abc": FakeResponse(200, {"id": "abc", "status": "filled", "filled_qty": "2", "filled_avg_price": "101.5"}),
        "/v2/orders": FakeResponse(200, {"id": "abc", "status": "filled", "filled_qty": "2", "filled_avg_price": "101.5"}),
    })
    res = await broker.submit_order(OrderRequest("AAPL", "buy", 2))
    assert res.status == "filled"
    assert res.avg_fill_price == 101.5
    posted = [c for c in broker._client.calls if c[0] == "POST"][0]
    assert posted[2]["symbol"] == "AAPL"
    state = await broker.get_order("abc")
    assert state["status"] == "filled"
    assert state["filled_quantity"] == 2


@pytest.mark.asyncio
async def test_alpaca_unconfigured_rejects():
    broker = AlpacaBroker()
    broker._client = FakeClient({})
    # keys are empty in the test env
    res = await broker.submit_order(OrderRequest("AAPL", "buy", 1))
    assert res.status == "rejected"


@pytest.mark.asyncio
async def test_oanda_submit_fill_and_account():
    broker = OandaBroker()
    broker.token = "tok"
    broker.account_id = "101-001-1234567-001"
    broker._client = FakeClient({
        "/orders": FakeResponse(200, {"orderFillTransaction": {"id": "o1", "price": "1.1050", "units": "1000"}}),
        "/summary": FakeResponse(200, {"account": {"balance": "5000", "NAV": "5200", "marginAvailable": "4000", "currency": "USD"}}),
    })
    res = await broker.submit_order(OrderRequest("EURUSD", "buy", 1000, asset_class="forex"))
    assert res.status == "filled"
    assert res.avg_fill_price == 1.105
    posted = [c for c in broker._client.calls if c[0] == "POST"][0]
    assert posted[2]["order"]["instrument"] == "EUR_USD"
    assert posted[2]["order"]["units"] == "1000"
    acct = await broker.get_account()
    assert acct.equity == 5200


@pytest.mark.asyncio
async def test_deriv_and_ccxt_unconfigured_reject():
    for broker in (DerivBroker(), CCXTBroker()):
        res = await broker.submit_order(OrderRequest("EURUSD", "buy", 1, asset_class="forex"))
        assert res.status == "rejected"


@pytest.mark.asyncio
async def test_paper_supports_short_selling():
    broker = PaperBroker()
    sell = await broker.submit_order(OrderRequest("AAPL", "sell", 10))
    assert sell.status == "filled"
    pos = await broker.get_positions()
    assert len(pos) == 1 and pos[0].quantity == -10 and pos[0].side == "short"
    cover = await broker.submit_order(OrderRequest("AAPL", "buy", 10))
    assert cover.status == "filled"
    assert await broker.get_positions() == []


def test_symbol_validation_blocks_injection():
    from app.services.market_data import MarketDataService

    assert MarketDataService.validate_symbol("aapl") == "AAPL"
    assert MarketDataService.validate_symbol("BTC/USDT") == "BTC/USDT"
    for bad in ("../../etc/passwd", "AAPL;rm -rf /", "AAPL\nX", "../secret", ""):
        with pytest.raises(ValueError):
            MarketDataService.validate_symbol(bad)


@pytest.mark.asyncio
async def test_paper_concurrent_orders_are_consistent():
    import asyncio

    broker = PaperBroker()
    start_cash = broker.cash
    results = await asyncio.gather(*[broker.submit_order(OrderRequest("AAPL", "buy", 1)) for _ in range(10)])
    assert all(r.status == "filled" for r in results)
    positions = await broker.get_positions()
    assert len(positions) == 1
    assert positions[0].quantity == 10
    assert broker.cash < start_cash