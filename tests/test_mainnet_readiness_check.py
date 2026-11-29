from __future__ import annotations

import pytest

from app.binance_rest import BinanceRestClient
from scripts.mainnet_readiness_check import audit


class FakeClient:
    testnet = False

    def __init__(self):
        self.restrictions = {
            "enableReading": True, "enableSpotAndMarginTrading": True,
            "enableWithdrawals": False, "enableMargin": False,
            "enableFutures": False, "enableInternalTransfer": False,
            "permitsUniversalTransfer": False, "enablePortfolioMarginTrading": False,
            "enableVanillaOptions": False, "enableFixApiTrade": False, "ipRestrict": True,
        }
        self.account_payload = {
            "uid": 123456789,
            "canTrade": True,
            "balances": [
                {"asset": "USDT", "free": "100", "locked": "0"},
                {"asset": "BTC", "free": "0", "locked": "0"},
            ],
        }
        self.orders = []
        self.lists = []

    def api_restrictions(self): return self.restrictions
    def account(self): return self.account_payload
    def exchange_info_symbol(self, symbol):
        return {
            "symbol": symbol.upper(), "status": "TRADING", "permissions": ["SPOT"],
            "baseAsset": "BTC", "quoteAsset": "USDT",
            "filters": [{"filterType": "NOTIONAL", "minNotional": "5"}],
        }
    def open_orders(self, symbol=None): return self.orders
    def open_order_lists(self): return self.lists


def run(client):
    return audit(client, symbol="btcusdt", fee_rate=0.001, stop_loss_pct=0.5, expected_account_uid=123456789)


def test_mainnet_readiness_passes_only_with_spot_only_restrictions():
    assert run(FakeClient()) == []


@pytest.mark.parametrize(("field", "value", "expected"), [
    ("enableWithdrawals", True, "api_permission_mismatch:enableWithdrawals"),
    ("enableMargin", True, "api_permission_mismatch:enableMargin"),
    ("enableFutures", True, "api_permission_mismatch:enableFutures"),
    ("enableInternalTransfer", True, "api_permission_mismatch:enableInternalTransfer"),
    ("permitsUniversalTransfer", True, "api_permission_mismatch:permitsUniversalTransfer"),
    ("enablePortfolioMarginTrading", True, "api_permission_mismatch:enablePortfolioMarginTrading"),
    ("enableVanillaOptions", True, "api_permission_mismatch:enableVanillaOptions"),
    ("enableFixApiTrade", True, "api_permission_mismatch:enableFixApiTrade"),
    ("ipRestrict", False, "api_permission_mismatch:ipRestrict"),
    ("enableSpotAndMarginTrading", False, "api_permission_mismatch:enableSpotAndMarginTrading"),
])
def test_permission_mismatch_blocks(field, value, expected):
    client = FakeClient()
    client.restrictions[field] = value
    assert expected in run(client)


def test_open_orders_or_order_lists_block_readiness():
    client = FakeClient()
    client.orders = [{"orderId": 1}]
    client.lists = [{"orderListId": 2}]
    blockers = run(client)
    assert "open_orders_present" in blockers
    assert "open_order_lists_present" in blockers


def test_existing_base_position_blocks_readiness():
    client = FakeClient()
    client.account_payload["balances"][1]["free"] = "0.01"
    assert "existing_base_position_requires_reconciliation" in run(client)


def test_small_quote_balance_is_not_forced_to_exchange_minimum():
    client = FakeClient()
    client.account_payload["balances"][0]["free"] = "5"
    assert "free_quote_below_minimum_protected_entry" in run(client)


def test_mainnet_readiness_refuses_testnet():
    client = FakeClient()
    client.testnet = True
    assert audit(client, symbol="BTCUSDT", fee_rate=0.001, stop_loss_pct=0.5) == [
        "wrong_network_not_mainnet"
    ]


def test_binance_api_restrictions_endpoint_is_signed_read_only():
    client = BinanceRestClient(api_key="key", api_secret="secret", testnet=False)
    calls = []
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        client, "_request",
        lambda method, path, params=None, *, signed=False: calls.append(
            (method, path, params, signed)
        ) or {"enableWithdrawals": False},
    )
    try:
        assert client.api_restrictions()["enableWithdrawals"] is False
        assert calls == [("GET", "/sapi/v1/account/apiRestrictions", None, True)]
    finally:
        monkeypatch.undo()



def test_missing_symbol_permissions_fail_closed():
    client = FakeClient()
    info = client.exchange_info_symbol
    client.exchange_info_symbol = lambda symbol: {
        **info(symbol), "permissions": None,
    }
    assert "symbol_spot_permission_missing" in run(client)


def test_open_orders_on_any_symbol_block_dedicated_account():
    client = FakeClient()
    client.orders = [{"orderId": 9, "symbol": "ETHUSDT"}]
    assert "open_orders_present" in run(client)



def test_new_nested_permission_sets_accept_explicit_spot_grant():
    client = FakeClient()
    original = client.exchange_info_symbol
    client.exchange_info_symbol = lambda symbol: {
        **original(symbol), "permissions": None,
        "permissionSets": [["SPOT", "MARGIN"]],
    }
    assert "symbol_spot_permission_missing" not in run(client)


def test_permission_sets_without_spot_still_block():
    client = FakeClient()
    original = client.exchange_info_symbol
    client.exchange_info_symbol = lambda symbol: {
        **original(symbol), "permissions": None,
        "permissionSets": [["MARGIN"]],
    }
    assert "symbol_spot_permission_missing" in run(client)


def test_unknown_permission_schema_fails_closed():
    client = FakeClient()
    original = client.exchange_info_symbol
    client.exchange_info_symbol = lambda symbol: {
        **original(symbol), "permissions": None, "permissionSets": None,
    }
    assert "symbol_spot_permission_missing" in run(client)


def test_boolean_balance_values_fail_closed():
    client = FakeClient()
    client.account_payload["balances"][0]["free"] = True
    assert "account_balance_invalid:USDT" in run(client)


def test_non_finite_balance_values_fail_closed():
    client = FakeClient()
    client.account_payload["balances"][0]["free"] = "NaN"
    assert "account_balance_invalid:USDT" in run(client)


def test_missing_api_restriction_field_blocks_readiness():
    client = FakeClient()
    del client.restrictions["ipRestrict"]
    assert "api_permission_mismatch:ipRestrict" in run(client)


def test_missing_expected_account_uid_blocks_readiness():
    client = FakeClient()
    blockers = audit(client, symbol="btcusdt", fee_rate=0.001, stop_loss_pct=0.5)
    assert "expected_account_uid_missing_or_invalid" in blockers


def test_wrong_or_missing_account_uid_blocks_readiness():
    client = FakeClient()
    client.account_payload["uid"] = 987654321
    assert "account_uid_mismatch_or_unavailable" in run(client)
    client.account_payload["uid"] = "123456789"
    assert "account_uid_mismatch_or_unavailable" in run(client)
