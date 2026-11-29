from __future__ import annotations

import pytest

from app.capital_allocator import plan_position


def base(**overrides):
    args = dict(
        route="spot_long", equity_usdt=100.0, free_collateral_usdt=50.0,
        desired_notional_usdt=30.0, max_notional_usdt=40.0,
        risk_per_trade_pct=0.35, stop_loss_pct=0.5,
        round_trip_fee_pct=0.2, round_trip_slippage_pct=0.1,
        exchange_min_notional_usdt=5.0, visible_depth_usdt=1000.0,
    )
    args.update(overrides)
    return plan_position(**args)


def test_spot_size_is_capped_by_total_cost_risk_budget():
    result = base()
    assert result.allowed
    assert result.leverage == 1.0
    assert result.modeled_loss_usdt <= result.risk_budget_usdt
    assert result.notional_usdt < 30.0


def test_margin_fails_closed_without_verified_account_and_protection():
    result = base(route="margin_short", requested_leverage=3, max_allowed_leverage=3)
    assert not result.allowed
    assert result.reason == "margin_account_unverified"


def test_margin_requires_borrow_permission():
    result = base(route="margin_long", account_verified=True)
    assert not result.allowed
    assert result.reason == "margin_borrow_permission_missing"


def test_margin_rejects_liquidation_distance_too_close():
    result = base(
        route="margin_short", requested_leverage=3, max_allowed_leverage=3,
        account_verified=True, borrow_permission=True, exchange_protection_verified=True,
        post_trade_margin_level=3.0, liquidation_distance_pct=4.0,
        stop_loss_pct=1.0, liquidation_buffer_pct=3.0,
    )
    assert not result.allowed
    assert result.reason == "liquidation_too_close_to_stop"


def test_margin_includes_interest_and_caps_leverage_to_verified_limit():
    result = base(
        route="margin_long", requested_leverage=5, max_allowed_leverage=2,
        account_verified=True, borrow_permission=True, exchange_protection_verified=True,
        post_trade_margin_level=4.0, liquidation_distance_pct=20.0,
        borrow_apr_pct=36.5, expected_hold_hours=24,
    )
    assert result.allowed
    assert result.leverage == 2
    assert result.total_cost_pct == pytest.approx(0.9)


def test_insufficient_capital_never_forces_exchange_minimum():
    result = base(equity_usdt=1.0, free_collateral_usdt=1.0,
                  desired_notional_usdt=10.0, max_notional_usdt=10.0)
    assert not result.allowed
    assert result.notional_usdt == 0.0


def test_non_finite_inputs_rejected():
    with pytest.raises(ValueError):
        base(equity_usdt=float("nan"))


def test_wait_route_never_sizes():
    result = base(route="wait")
    assert not result.allowed
    assert result.notional_usdt == 0.0
