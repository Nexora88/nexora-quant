import math

import pytest

from app.risk import RiskManager


def manager():
    return RiskManager(max_order_size_usdt=50, max_daily_loss_usdt=25, max_consecutive_losses=3, max_spread_bps=20, max_data_age_seconds=5)


def test_allows_safe_paper_entry():
    decision = manager().evaluate_entry(notional_usdt=25, available_cash=100, bid=99.99, ask=100.00, data_age_seconds=0.2)
    assert decision.allowed


def test_blocks_stale_data():
    decision = manager().evaluate_entry(notional_usdt=25, available_cash=100, bid=99.99, ask=100.00, data_age_seconds=10)
    assert not decision.allowed and "stale" in decision.reason


def test_blocks_wide_spread():
    decision = manager().evaluate_entry(notional_usdt=25, available_cash=100, bid=99, ask=101, data_age_seconds=0.1)
    assert not decision.allowed


def test_loss_streak_activates_kill_switch():
    risk = manager()
    for _ in range(3):
        risk.record_closed_trade(-1)
    assert risk.kill_switch


@pytest.mark.parametrize("field,value", [
    ("notional_usdt", math.nan),
    ("notional_usdt", math.inf),
    ("available_cash", math.nan),
    ("available_cash", math.inf),
    ("bid", math.nan),
    ("ask", math.inf),
    ("data_age_seconds", math.nan),
    ("data_age_seconds", math.inf),
    ("data_age_seconds", -0.1),
])
def test_non_finite_or_invalid_inputs_never_approve_entry(field, value):
    args = {
        "notional_usdt": 10, "available_cash": 100, "bid": 99.9,
        "ask": 100, "data_age_seconds": 0.1,
    }
    args[field] = value
    decision = manager().evaluate_entry(**args)
    assert not decision.allowed


@pytest.mark.parametrize("field,value", [
    ("max_order_size_usdt", math.nan),
    ("max_daily_loss_usdt", math.inf),
    ("max_spread_bps", 0),
    ("max_data_age_seconds", -1),
])
def test_invalid_risk_configuration_is_rejected(field, value):
    args = {
        "max_order_size_usdt": 50, "max_daily_loss_usdt": 25,
        "max_consecutive_losses": 3, "max_spread_bps": 20,
        "max_data_age_seconds": 5,
    }
    args[field] = value
    with pytest.raises(ValueError):
        RiskManager(**args)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, -0.1])
def test_invalid_fee_measurement_is_rejected(value):
    with pytest.raises(ValueError, match="finite and nonnegative"):
        manager().record_fee(value)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_pnl_measurement_is_rejected(value):
    with pytest.raises(ValueError, match="finite"):
        manager().record_realized_pnl(value)
