import pytest

from app.spot_sizing import size_live_spot_entry, verified_free_quote_balance


FILTERS = {
    "LOT_SIZE": {"stepSize": "0.0001", "minQty": "0.0001"},
    "PRICE_FILTER": {"tickSize": "0.01"},
    "MIN_NOTIONAL": {"minNotional": "5"},
}


def test_live_spot_size_is_capped_by_fresh_free_quote_balance_and_fee():
    result = size_live_spot_entry(
        desired_notional_usdt=10, free_quote_usdt=5.5, max_order_usdt=10,
        min_order_usdt=5, fee_rate=0.001, bid=100, ask=100.1,
        stop_loss_pct=0.5, filters=FILTERS,
    )
    assert not result.allowed
    assert result.reason == "protective_stop_below_exchange_min_notional"


def test_live_spot_size_never_exceeds_desired_or_risk_cap():
    result = size_live_spot_entry(
        desired_notional_usdt=8, free_quote_usdt=100, max_order_usdt=6,
        min_order_usdt=5, fee_rate=0.001, bid=100, ask=100.1,
        stop_loss_pct=0.1, filters=FILTERS,
    )
    assert result.allowed
    assert result.notional_usdt == pytest.approx(6)


def test_live_spot_size_blocks_when_free_balance_cannot_cover_minimum_and_fee():
    result = size_live_spot_entry(
        desired_notional_usdt=10, free_quote_usdt=4.99, max_order_usdt=10,
        min_order_usdt=5, fee_rate=0.001, bid=100, ask=100.1,
        stop_loss_pct=0.1, filters=FILTERS,
    )
    assert not result.allowed
    assert result.reason == "free_balance_or_risk_cap_below_configured_minimum"


def test_live_spot_size_blocks_missing_exchange_filters():
    result = size_live_spot_entry(
        desired_notional_usdt=10, free_quote_usdt=100, max_order_usdt=10,
        min_order_usdt=5, fee_rate=0.001, bid=100, ask=100.1,
        stop_loss_pct=0.1, filters={},
    )
    assert not result.allowed
    assert result.reason == "exchange_quantity_or_price_filter_missing"


def test_verified_balance_rejects_account_or_ledger_mismatch():
    account = {
        "uid": 7,
        "balances": [
            {"asset": "USDT", "free": "5.5", "locked": "0"},
            {"asset": "BTC", "free": "0", "locked": "0"},
        ],
    }
    free, error = verified_free_quote_balance(
        account=account, quote_asset="USDT", base_asset="BTC",
        expected_account_uid=7, expected_free_quote=5.5,
        expected_locked_quote=0, expected_base_total=0,
    )
    assert free == pytest.approx(5.5)
    assert error is None
    free, error = verified_free_quote_balance(
        account=account, quote_asset="USDT", base_asset="BTC",
        expected_account_uid=8, expected_free_quote=5.5,
        expected_locked_quote=0, expected_base_total=0,
    )
    assert free is None
    assert error == "entry_exchange_account_changed"
