from __future__ import annotations

import pytest

from app.margin_lifecycle import MarginLifecycleBlocked, MarginLifecycleCoordinator


class Store:
    def __init__(self):
        self.data = {}
        self.flushes = 0

    def _require_live_durability(self):
        return None

    def save_state(self, key, value):
        self.data[key] = dict(value)

    def load_state(self, key):
        return self.data.get(key)

    def flush(self):
        self.flushes += 1


class FakeMargin:
    mode = "cross"

    def __init__(self):
        self.calls = []
        self.fail_at = None
        self.cancelled = []

    def account(self):
        return {"marginLevel": "5.0", "borrowEnabled": True, "tradeEnabled": True,
                "userAssets": [{"asset": "USDT", "free": "100", "borrowed": "2", "interest": "0"}]}

    def max_borrowable(self, asset):
        return {"amount": "10"}

    def market_order(self, **kwargs):
        self.calls.append(("order", kwargs))
        if self.fail_at == "order":
            raise TimeoutError()
        return {"orderId": 22, "executedQty": "0.01"}

    def place_oco(self, **kwargs):
        self.calls.append(("oco", kwargs))
        if self.fail_at == "oco":
            raise TimeoutError()
        return {"orderListId": 33}

    def cancel_oco(self, **kwargs):
        self.cancelled.append(kwargs)
        return {"orderListId": 33, "listStatusType": "ALL_DONE"}

    def order_list(self, **kwargs):
        return {"orderListId": 33, "listStatusType": "ALL_DONE"}

    def open_orders(self):
        return []

    def _asset_liability(self, asset):
        return (2.0, True) if not getattr(self, "repaid", False) else (0.0, True)

    def borrow_repay(self, **kwargs):
        if kwargs.get("action") == "REPAY":
            self.repaid = True
            return {"tranId": 44}
        self.calls.append(("borrow", kwargs))
        if self.fail_at == "borrow":
            raise TimeoutError()
        return {"tranId": 11}


def coordinator(client=None, store=None):
    return MarginLifecycleCoordinator(
        client or FakeMargin(), store or Store(), state_key="margin:BTCUSDT",
        min_margin_level=2.0, max_borrow_fraction=0.5,
    )


def open_long(c):
    return c.open_position(
        direction="long", borrow_asset="USDT", borrow_amount=2,
        order_side="BUY", quantity=0.01, client_order_id="nq-long-1",
        oco_side="SELL", take_profit_price=70000, stop_price=65000,
        stop_limit_price=64900, oco_client_order_id="nq-long-oco-1",
    )


def test_margin_long_persists_borrow_entry_and_exchange_oco():
    store = Store()
    client = FakeMargin()
    result = open_long(coordinator(client, store))
    assert result["status"] == "protected"
    assert result["order_list_id"] == 33
    assert [call[0] for call in client.calls] == ["borrow", "order", "oco"]
    assert store.flushes >= 4


def test_margin_short_uses_sell_entry_and_buy_protection():
    client = FakeMargin()
    c = coordinator(client)
    result = c.open_position(
        direction="short", borrow_asset="BTC", borrow_amount=0.01,
        order_side="SELL", quantity=0.01, client_order_id="nq-short-1",
        oco_side="BUY", take_profit_price=60000, stop_price=65000,
        stop_limit_price=65100, oco_client_order_id="nq-short-oco-1",
    )
    assert result["status"] == "protected"
    assert client.calls[1][1]["side"] == "SELL"
    assert client.calls[2][1]["side"] == "BUY"


@pytest.mark.parametrize("failure", ["borrow", "order", "oco"])
def test_uncertain_margin_side_effect_is_durable_and_blocks_retries(failure):
    client = FakeMargin()
    client.fail_at = failure
    c = coordinator(client)
    with pytest.raises(MarginLifecycleBlocked, match="unresolved"):
        open_long(c)
    assert c.state()["status"] == "reconciliation_required"
    call_count = len(client.calls)
    with pytest.raises(MarginLifecycleBlocked, match="blocked"):
        open_long(c)
    assert len(client.calls) == call_count


def test_margin_entry_rejects_weak_exchange_margin_level():
    client = FakeMargin()
    client.account = lambda: {"marginLevel": "1.2", "borrowEnabled": True, "tradeEnabled": True}
    with pytest.raises(MarginLifecycleBlocked, match="margin level"):
        open_long(coordinator(client))


def test_margin_entry_rejects_borrow_disabled():
    client = FakeMargin()
    client.account = lambda: {"marginLevel": "5", "borrowEnabled": False, "tradeEnabled": True}
    with pytest.raises(MarginLifecycleBlocked, match="disabled"):
        open_long(coordinator(client))


def test_margin_entry_caps_borrow_to_configured_fraction():
    c = coordinator()
    c.max_borrow_fraction = 0.1
    with pytest.raises(MarginLifecycleBlocked, match="configured fraction"):
        open_long(c)


def test_margin_state_requires_durable_store():
    class UnsafeStore(Store):
        def _require_live_durability(self):
            raise RuntimeError("not durable")
    with pytest.raises(RuntimeError, match="not durable"):
        coordinator(store=UnsafeStore()).state()


def test_margin_flat_acknowledgement_requires_all_exchange_confirmations():
    c = coordinator()
    c._save({"version": 1, "status": "reconciliation_required"})
    with pytest.raises(MarginLifecycleBlocked, match="zero position"):
        c.acknowledge_flat_after_reconciliation(
            exchange_flat_confirmed=True, liabilities_zero_confirmed=False,
            open_orders_zero_confirmed=True,
        )
    c.acknowledge_flat_after_reconciliation(
        exchange_flat_confirmed=True, liabilities_zero_confirmed=True,
        open_orders_zero_confirmed=True,
    )
    assert c.state()["status"] == "flat"


def test_margin_close_cancels_oco_closes_position_and_repays_full_debt():
    client = FakeMargin()
    store = Store()
    c = coordinator(client, store)
    open_long(c)
    result = c.close_position(close_client_order_id="nq-long-close-1")
    assert result["status"] == "flat"
    assert result["stage"] == "close_repaid_and_verified"
    assert client.cancelled == [{"order_list_id": 33}]
    assert client.repaid is True
    assert c.state()["status"] == "flat"


def test_margin_close_refuses_to_repay_when_free_asset_is_insufficient():
    client = FakeMargin()
    client.account = lambda: {"marginLevel": "5", "borrowEnabled": True, "tradeEnabled": True,
                              "userAssets": [{"asset": "USDT", "free": "1"}]}
    c = coordinator(client)
    open_long(c)
    with pytest.raises(MarginLifecycleBlocked, match="cannot repay"):
        c.close_position(close_client_order_id="nq-long-close-2")
    assert c.state()["status"] == "liability_remaining"
    assert not getattr(client, "repaid", False)


def test_margin_close_requires_confirmed_protection_cancellation():
    client = FakeMargin()
    client.order_list = lambda **kwargs: {"orderListId": 33, "listStatusType": "EXECUTING"}
    c = coordinator(client)
    open_long(c)
    with pytest.raises(MarginLifecycleBlocked, match="unresolved"):
        c.close_position(close_client_order_id="nq-long-close-3")
    assert c.state()["status"] == "reconciliation_required"



def test_margin_startup_reconciliation_recovers_only_verified_protected_state():
    client = FakeMargin()
    store = Store()
    c = coordinator(client, store)
    open_long(c)
    client.order_list = lambda **kwargs: {"orderListId": 33, "listStatusType": "EXECUTING"}
    client.open_orders = lambda: [
        {"orderId": 101, "orderListId": 33},
        {"orderId": 102, "orderListId": 33},
    ]
    result = c.reconcile_startup()
    assert result["status"] == "protected"
    assert result["stage"] == "restart_reconciled"
    assert result["exchange_open_order_count"] == 2


def test_margin_startup_reconciliation_blocks_missing_protection():
    client = FakeMargin()
    store = Store()
    c = coordinator(client, store)
    open_long(c)
    client.order_list = lambda **kwargs: {"orderListId": 33, "listStatusType": "ALL_DONE"}
    with pytest.raises(MarginLifecycleBlocked, match="OCO is not active"):
        c.reconcile_startup()
    assert c.state()["status"] == "reconciliation_required"


def test_margin_startup_reconciliation_blocks_unresolved_close_stage():
    client = FakeMargin()
    store = Store()
    c = coordinator(client, store)
    c._save({"version": 1, "status": "closing", "direction": "long"})
    with pytest.raises(MarginLifecycleBlocked, match="not safe for automatic restart"):
        c.reconcile_startup()
    assert c.state()["status"] == "reconciliation_required"


def test_margin_startup_reconciliation_verifies_flat_account():
    client = FakeMargin()
    client.account = lambda: {"marginLevel": "5.0", "borrowEnabled": True, "tradeEnabled": True,
                              "userAssets": [{"asset": "USDT", "free": "100", "borrowed": "0", "interest": "0"}]}
    result = coordinator(client).reconcile_startup()
    assert result == {"status": "flat", "verified": True, "open_orders": 0, "liabilities": 0}
