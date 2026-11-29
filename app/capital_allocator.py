"""Account-aware, fee-complete position sizing and route safety checks.

Pure calculations only: this module never places orders, borrows, repays, or changes
the selected trading mode. Missing exchange evidence blocks margin routes.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Literal


Route = Literal["spot_long", "margin_long", "margin_short", "wait"]


@dataclass(frozen=True, slots=True)
class CapitalPlan:
    allowed: bool
    route: Route
    notional_usdt: float
    leverage: float
    risk_budget_usdt: float
    modeled_loss_usdt: float
    total_cost_pct: float
    reason: str


def _number(name: str, value: float, *, minimum: float = 0.0) -> float:
    number = float(value)
    if not math.isfinite(number) or number < minimum:
        raise ValueError(f"{name} must be finite and >= {minimum}")
    return number


def plan_position(
    *,
    route: Route,
    equity_usdt: float,
    free_collateral_usdt: float,
    desired_notional_usdt: float,
    max_notional_usdt: float,
    risk_per_trade_pct: float,
    stop_loss_pct: float,
    round_trip_fee_pct: float,
    round_trip_slippage_pct: float,
    borrow_apr_pct: float = 0.0,
    expected_hold_hours: float = 0.0,
    requested_leverage: float = 1.0,
    max_allowed_leverage: float = 1.0,
    account_verified: bool = False,
    borrow_permission: bool = False,
    exchange_protection_verified: bool = False,
    post_trade_margin_level: float | None = None,
    minimum_margin_level: float = 2.0,
    liquidation_distance_pct: float | None = None,
    liquidation_buffer_pct: float = 3.0,
    exchange_min_notional_usdt: float = 5.0,
    visible_depth_usdt: float = 0.0,
    max_depth_fraction: float = 0.08,
) -> CapitalPlan:
    """Size a position from free funds and a total-cost-aware loss budget.

    Leverage is never increased above the caller's verified cap. For Margin,
    the exchange account, borrow permission, exchange-hosted protection,
    post-trade margin level and liquidation distance are mandatory evidence.
    """
    if route not in ("spot_long", "margin_long", "margin_short"):
        return CapitalPlan(False, "wait", 0.0, 1.0, 0.0, 0.0, 0.0, "route_wait")
    values = {
        "equity_usdt": equity_usdt,
        "free_collateral_usdt": free_collateral_usdt,
        "desired_notional_usdt": desired_notional_usdt,
        "max_notional_usdt": max_notional_usdt,
        "risk_per_trade_pct": risk_per_trade_pct,
        "stop_loss_pct": stop_loss_pct,
        "round_trip_fee_pct": round_trip_fee_pct,
        "round_trip_slippage_pct": round_trip_slippage_pct,
        "borrow_apr_pct": borrow_apr_pct,
        "expected_hold_hours": expected_hold_hours,
        "requested_leverage": requested_leverage,
        "max_allowed_leverage": max_allowed_leverage,
        "minimum_margin_level": minimum_margin_level,
        "liquidation_buffer_pct": liquidation_buffer_pct,
        "exchange_min_notional_usdt": exchange_min_notional_usdt,
        "visible_depth_usdt": visible_depth_usdt,
        "max_depth_fraction": max_depth_fraction,
    }
    v = {key: _number(key, value) for key, value in values.items()}
    if v["equity_usdt"] <= 0 or v["free_collateral_usdt"] <= 0:
        return CapitalPlan(False, route, 0.0, 1.0, 0.0, 0.0, 0.0, "no_verified_free_capital")
    if v["risk_per_trade_pct"] <= 0 or v["risk_per_trade_pct"] > 2:
        return CapitalPlan(False, route, 0.0, 1.0, 0.0, 0.0, 0.0, "risk_budget_out_of_bounds")
    if v["stop_loss_pct"] <= 0 or v["stop_loss_pct"] >= 100:
        return CapitalPlan(False, route, 0.0, 1.0, 0.0, 0.0, 0.0, "invalid_stop_distance")
    if v["requested_leverage"] < 1 or v["max_allowed_leverage"] < 1:
        return CapitalPlan(False, route, 0.0, 1.0, 0.0, 0.0, 0.0, "invalid_leverage")
    leverage = min(v["requested_leverage"], v["max_allowed_leverage"])
    if route == "spot_long":
        leverage = 1.0
    else:
        if not account_verified:
            return CapitalPlan(False, route, 0.0, leverage, 0.0, 0.0, 0.0, "margin_account_unverified")
        if not borrow_permission:
            return CapitalPlan(False, route, 0.0, leverage, 0.0, 0.0, 0.0, "margin_borrow_permission_missing")
        if not exchange_protection_verified:
            return CapitalPlan(False, route, 0.0, leverage, 0.0, 0.0, 0.0, "exchange_protection_unverified")
        if post_trade_margin_level is None or not math.isfinite(float(post_trade_margin_level)):
            return CapitalPlan(False, route, 0.0, leverage, 0.0, 0.0, 0.0, "post_trade_margin_level_missing")
        if float(post_trade_margin_level) < v["minimum_margin_level"]:
            return CapitalPlan(False, route, 0.0, leverage, 0.0, 0.0, 0.0, "post_trade_margin_level_below_floor")
        if liquidation_distance_pct is None or not math.isfinite(float(liquidation_distance_pct)):
            return CapitalPlan(False, route, 0.0, leverage, 0.0, 0.0, 0.0, "liquidation_distance_missing")
        if float(liquidation_distance_pct) <= v["stop_loss_pct"] + v["liquidation_buffer_pct"]:
            return CapitalPlan(False, route, 0.0, leverage, 0.0, 0.0, 0.0, "liquidation_too_close_to_stop")

    borrow_pct = (
        v["borrow_apr_pct"] * v["expected_hold_hours"] / (365.0 * 24.0)
        if route != "spot_long" else 0.0
    )
    total_cost_pct = (
        v["stop_loss_pct"] + v["round_trip_fee_pct"]
        + v["round_trip_slippage_pct"] + borrow_pct
    )
    if total_cost_pct <= 0 or not math.isfinite(total_cost_pct):
        return CapitalPlan(False, route, 0.0, leverage, 0.0, 0.0, 0.0, "invalid_total_cost")
    risk_budget = v["equity_usdt"] * v["risk_per_trade_pct"] / 100.0
    risk_cap = risk_budget / (total_cost_pct / 100.0)
    collateral_cap = v["free_collateral_usdt"] * leverage
    depth_cap = (
        v["visible_depth_usdt"] * min(0.25, v["max_depth_fraction"])
        if v["visible_depth_usdt"] > 0 else 0.0
    )
    caps = [v["desired_notional_usdt"], v["max_notional_usdt"], risk_cap, collateral_cap]
    if depth_cap > 0:
        caps.append(depth_cap)
    notional = min(caps)
    if notional < v["exchange_min_notional_usdt"]:
        return CapitalPlan(False, route, 0.0, leverage, risk_budget, 0.0, total_cost_pct,
                           "capital_risk_or_liquidity_below_exchange_minimum")
    modeled_loss = notional * total_cost_pct / 100.0
    if modeled_loss > risk_budget + 1e-9:
        return CapitalPlan(False, route, 0.0, leverage, risk_budget, modeled_loss,
                           total_cost_pct, "modeled_loss_exceeds_risk_budget")
    if notional / leverage > v["free_collateral_usdt"] + 1e-9:
        return CapitalPlan(False, route, 0.0, leverage, risk_budget, modeled_loss,
                           total_cost_pct, "insufficient_free_collateral")
    return CapitalPlan(True, route, round(notional, 8), leverage, risk_budget,
                       modeled_loss, total_cost_pct, "approved_within_verified_capital_and_risk")
