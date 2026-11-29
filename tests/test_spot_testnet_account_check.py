from __future__ import annotations

from scripts import check_spot_testnet_account as check


class FakeClient:
    def __init__(self, *, api_key, api_secret, testnet):
        assert api_key == "test-key"
        assert api_secret == "test-secret"
        assert testnet is True
        self.testnet = True
        self.base = "https://testnet.binance.vision"
        self.pinged = False

    def ping(self):
        self.pinged = True

    def account(self):
        assert self.pinged
        return {
            "canTrade": True,
            "balances": [
                {"asset": "USDT", "free": "12.5", "locked": "0"},
                {"asset": "BTC", "free": "0", "locked": "0"},
            ],
        }


def test_check_requires_explicit_testnet_and_paper(monkeypatch, capsys):
    monkeypatch.setenv("BINANCE_TESTNET", "false")
    monkeypatch.setenv("TRADING_MODE", "paper")
    assert check.main() == 2
    assert "BINANCE_TESTNET" in capsys.readouterr().err


def test_check_prints_exchange_balance_without_order_actions(monkeypatch, capsys):
    monkeypatch.setenv("BINANCE_TESTNET", "true")
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("BINANCE_API_KEY", "test-key")
    monkeypatch.setenv("BINANCE_API_SECRET", "test-secret")
    monkeypatch.setattr(check, "BinanceRestClient", FakeClient)

    assert check.main() == 0
    output = capsys.readouterr().out
    assert "BINANCE_SPOT_TESTNET_CONNECTION=verified" in output
    assert "USDT: 12.5 free / 0 locked" in output
    assert "READ_ONLY_CHECK_COMPLETE=true" in output
    assert "test-secret" not in output


def test_check_fails_when_testnet_credentials_missing(monkeypatch, capsys):
    monkeypatch.setenv("BINANCE_TESTNET", "true")
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.delenv("BINANCE_API_KEY", raising=False)
    monkeypatch.delenv("BINANCE_API_SECRET", raising=False)

    assert check.main() == 2
    assert "secrets are missing" in capsys.readouterr().err
