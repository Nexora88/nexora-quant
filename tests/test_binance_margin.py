import pytest

from app.binance_margin import BinanceMarginClient


class FakeRest:
    testnet = False

    def __init__(self):
        self.calls = []

    def _request(self, method, path, params=None, *, signed=False):
        self.calls.append((method, path, params or {}, signed))
        if path.endswith("/account"):
            return {"userAssets": []}
        if path.endswith("/maxBorrowable"):
            return {"amount": "3.5", "borrowLimit": "10"}
        if path.endswith("/borrow-repay"):
            return {"tranId": 123}
        if path.endswith("/order/oco"):
            return {"orderListId": 0, "listStatusType": "EXEC_STARTED"}
        if path.endswith("/order") and method == "POST":
            return {"orderId": 99, "status": "FILLED"}
        if path.endswith("/order") and method == "GET":
            return {"orderId": 99, "status": "FILLED"}
        return {"ok": True}


def test_margin_is_unavailable_on_spot_testnet():
    class TestnetRest(FakeRest):
        testnet = True

    with pytest.raises(RuntimeError, match="Testnet"):
        BinanceMarginClient(TestnetRest(), mode="cross", symbol="BTCUSDT")


def test_cross_and_isolated_account_scope_is_explicit():
    cross_rest = FakeRest()
    cross = BinanceMarginClient(cross_rest, mode="cross", symbol="BTCUSDT")
    cross.account()
    assert cross_rest.calls[-1][1] == "/sapi/v1/margin/account"

    isolated_rest = FakeRest()
    isolated = BinanceMarginClient(isolated_rest, mode="isolated", symbol="BTCUSDT")
    isolated.account()
    assert isolated_rest.calls[-1][2] == {"symbols": "BTCUSDT"}


def test_isolated_borrow_and_repay_include_symbol_and_scope(monkeypatch):
    monkeypatch.setattr(BinanceMarginClient, "_require_approved_mainnet", lambda self: None)
    client = BinanceMarginClient(FakeRest(), mode="isolated", symbol="BTCUSDT")
    monkeypatch.setattr(client, "_asset_liability", lambda asset: (0.0, True))
    monkeypatch.setattr(client, "max_borrowable", lambda asset: {"amount": "5"})
    result = client.borrow_repay(asset="USDT", amount=2.5, action="BORROW")
    assert result["tranId"] == 123
    method, path, params, signed = client.client.calls[-1]
    assert method == "POST"
    assert path == "/sapi/v1/margin/borrow-repay"
    assert params["isIsolated"] == "TRUE"
    assert params["symbol"] == "BTCUSDT"
    assert params["type"] == "BORROW"
    assert signed is True


def test_margin_market_order_disables_automatic_borrow(monkeypatch):
    monkeypatch.setattr(BinanceMarginClient, "_require_approved_mainnet", lambda self: None)
    client = BinanceMarginClient(FakeRest(), mode="cross", symbol="BTCUSDT")
    result = client.market_order(side="BUY", quantity=0.001, client_order_id="nq-margin-1")
    assert result["orderId"] == 99
    params = client.client.calls[-1][2]
    assert params["sideEffectType"] == "NO_SIDE_EFFECT"
    assert params["isIsolated"] == "FALSE"
    assert "symbol" not in params or params["symbol"] == "BTCUSDT"


def test_margin_oco_is_exchange_hosted_and_scoped(monkeypatch):
    monkeypatch.setattr(BinanceMarginClient, "_require_approved_mainnet", lambda self: None)
    client = BinanceMarginClient(FakeRest(), mode="isolated", symbol="BTCUSDT")
    result = client.place_oco(
        side="SELL", quantity=0.001, take_profit_price=70000,
        stop_price=65000, stop_limit_price=64900,
        list_client_order_id="nq-margin-oco-1",
    )
    assert result["orderListId"] == 0
    params = client.client.calls[-1][2]
    assert params["isIsolated"] == "TRUE"
    assert params["sideEffectType"] == "NO_SIDE_EFFECT"
    assert params["stopLimitTimeInForce"] == "GTC"


def test_margin_borrow_rejects_invalid_amount_and_side_effect(monkeypatch):
    monkeypatch.setattr(BinanceMarginClient, "_require_approved_mainnet", lambda self: None)
    client = BinanceMarginClient(FakeRest(), mode="cross", symbol="BTCUSDT")
    with pytest.raises(ValueError):
        client.borrow_repay(asset="USDT", amount=0, action="BORROW")
    with pytest.raises(ValueError):
        client.market_order(
            side="BUY", quantity=1, client_order_id="nq-margin-2",
            side_effect="MARGIN_BUY",
        )


def test_isolated_max_borrowable_uses_isolated_symbol():
    client = BinanceMarginClient(FakeRest(), mode="isolated", symbol="BTCUSDT")
    result = client.max_borrowable("USDT")
    assert result["amount"] == "3.5"
    method, path, params, signed = client.client.calls[-1]
    assert method == "GET"
    assert path == "/sapi/v1/margin/maxBorrowable"
    assert params == {"asset": "USDT", "isolatedSymbol": "BTCUSDT"}
    assert signed is True


def test_margin_oco_rejects_inverted_protection_prices(monkeypatch):
    monkeypatch.setattr(BinanceMarginClient, "_require_approved_mainnet", lambda self: None)
    client = BinanceMarginClient(FakeRest(), mode="cross", symbol="BTCUSDT")
    with pytest.raises(ValueError, match="SELL OCO"):
        client.place_oco(
            side="SELL", quantity=0.001, take_profit_price=64000,
            stop_price=65000, stop_limit_price=64900,
            list_client_order_id="nq-margin-oco-invalid",
        )


def test_margin_borrow_and_repay_are_bounded_by_exchange_state(monkeypatch):
    monkeypatch.setattr(BinanceMarginClient, "_require_approved_mainnet", lambda self: None)
    client = BinanceMarginClient(FakeRest(), mode="cross", symbol="BTCUSDT")
    monkeypatch.setattr(client, "_asset_liability", lambda asset: (1.0, True))
    monkeypatch.setattr(client, "max_borrowable", lambda asset: {"amount": "1.5"})
    with pytest.raises(RuntimeError, match="max-borrowable"):
        client.borrow_repay(asset="USDT", amount=2.0, action="BORROW")
    with pytest.raises(RuntimeError, match="outstanding liability"):
        client.borrow_repay(asset="USDT", amount=1.1, action="REPAY")
