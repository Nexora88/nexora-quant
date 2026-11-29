from app.binance_accounts import account_snapshot, margin_account_snapshot, spot_account_snapshot


class FakeClient:
    def __init__(self, *, testnet=True, margin=None):
        self.testnet = testnet
        self.margin = margin or {}
        self.paths = []

    def account(self):
        return {
            "canTrade": True,
            "balances": [
                {"asset": "USDT", "free": "5.6", "locked": "0.4"},
                {"asset": "BTC", "free": "0.001", "locked": "0"},
                {"asset": "BNB", "free": "0", "locked": "0"},
            ],
        }

    def _request(self, method, path, params=None, *, signed=False):
        self.paths.append((method, path, signed))
        if path == "/sapi/v1/margin/account":
            return self.margin
        raise AssertionError(f"Unexpected request: {path}")


def test_spot_snapshot_uses_exchange_free_and_locked_balances():
    result = spot_account_snapshot(FakeClient())
    assert result["source"] == "binance_signed_account"
    assert result["can_trade"] is True
    assert result["balances"] == [
        {"asset": "USDT", "free": 5.6, "locked": 0.4, "total": 6.0},
        {"asset": "BTC", "free": 0.001, "locked": 0.0, "total": 0.001},
    ]


def test_spot_testnet_marks_margin_endpoint_unavailable():
    result = margin_account_snapshot(FakeClient(testnet=True))
    assert result["available"] is False
    assert "Testnet" in result["reason"]


def test_margin_snapshot_includes_borrowed_interest_and_net_asset():
    client = FakeClient(
        testnet=False,
        margin={
            "tradeEnabled": True,
            "borrowEnabled": True,
            "transferEnabled": True,
            "marginLevel": "3.2",
            "userAssets": [{
                "asset": "USDT", "free": "8", "locked": "1",
                "borrowed": "2", "interest": "0.01", "netAsset": "6.99",
            }],
        },
    )
    result = margin_account_snapshot(client)
    assert result["available"] is True
    assert result["balances"][0]["borrowed"] == 2.0
    assert result["balances"][0]["interest"] == 0.01
    assert result["balances"][0]["net_asset"] == 6.99
    assert client.paths == [("GET", "/sapi/v1/margin/account", True)]


def test_margin_failure_does_not_discard_verified_spot_snapshot():
    class BrokenMarginClient(FakeClient):
        def _request(self, method, path, params=None, *, signed=False):
            raise RuntimeError("margin disabled")

    result = account_snapshot(BrokenMarginClient(testnet=False))
    assert result["spot"]["balances"][0]["free"] == 5.6
    assert result["cross_margin"]["available"] is False
    assert result["cross_margin"]["error_type"] == "RuntimeError"
