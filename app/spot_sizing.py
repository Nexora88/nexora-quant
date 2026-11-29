"""Conservative live Spot sizing from verified exchange free quote balance."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
import math
from typing import Any


@dataclass(frozen=True, slots=True)
class SpotSizingResult:
    allowed: bool
    notional_usdt: float
    reason: str


def _d(value: Any) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("sizing inputs must be finite")
    return result


def _floor_step(value: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        raise ValueError("exchange quantity step must be positive")
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def size_live_spot_entry(
    *,
    desired_notional_usdt: float,
    free_quote_usdt: float,
    max_order_usdt: float,
    min_order_usdt: float,
    fee_rate: float,
    bid: float,
    ask: float,
    stop_loss_pct: float,
    filters: dict[str, dict[str, Any]],
) -> SpotSizingResult:
    """Cap, never boost, an entry using current free funds and exit-leg filters."""
    values = (
        desired_notional_usdt, free_quote_usdt, max_order_usdt,
        min_order_usdt, fee_rate, bid, ask, stop_loss_pct,
    )
    if not all(math.isfinite(float(v)) for v in values):
        return SpotSizingResult(False, 0.0, "non_finite_sizing_input")
    if (
        desired_notional_usdt <= 0 or free_quote_usdt <= 0 or max_order_usdt <= 0
        or min_order_usdt <= 0 or fee_rate < 0 or fee_rate >= 1
        or bid <= 0 or ask < bid or stop_loss_pct <= 0 or stop_loss_pct >= 100
    ):
        return SpotSizingResult(False, 0.0, "invalid_sizing_input")

    try:
        lot = filters.get("LOT_SIZE") or filters.get("MARKET_LOT_SIZE") or {}
        price_filter = filters.get("PRICE_FILTER") or {}
        notional_filter = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}
        step = _d(lot.get("stepSize") or "0")
        min_qty = _d(lot.get("minQty") or "0")
        tick = _d(price_filter.get("tickSize") or "0")
        exchange_min = _d(notional_filter.get("minNotional") or notional_filter.get("notional") or "5")
        desired = _d(desired_notional_usdt)
        free = _d(free_quote_usdt)
        fee = _d(fee_rate)
        cap = min(desired, _d(max_order_usdt), free / (Decimal("1") + fee))
        software_min = _d(min_order_usdt)
        if cap < software_min:
            return SpotSizingResult(False, 0.0, "free_balance_or_risk_cap_below_configured_minimum")
        if cap < exchange_min:
            return SpotSizingResult(False, 0.0, "entry_below_exchange_min_notional")
        if step <= 0 or tick <= 0:
            return SpotSizingResult(False, 0.0, "exchange_quantity_or_price_filter_missing")

        qty = _floor_step((cap / _d(ask)) * (Decimal("1") - fee), step)
        stop_raw = _d(bid) * (Decimal("1") - _d(stop_loss_pct) / Decimal("100"))
        stop_price = _floor_step(stop_raw, tick)
        if qty <= 0 or qty < min_qty:
            return SpotSizingResult(False, 0.0, "rounded_quantity_below_exchange_minimum")
        # Reserve enough base quantity for a conservative base-asset fee and
        # ensure the stop leg remains above Binance's minimum notional.
        protected_qty = _floor_step(qty * (Decimal("1") - fee), step)
        if protected_qty * stop_price <= exchange_min:
            return SpotSizingResult(False, 0.0, "protective_stop_below_exchange_min_notional")
        return SpotSizingResult(True, float(cap), "sized_from_verified_free_quote_balance")
    except (ArithmeticError, ValueError, TypeError):
        return SpotSizingResult(False, 0.0, "exchange_filters_or_sizing_invalid")


def verified_free_quote_balance(
    *,
    account: dict[str, Any],
    quote_asset: str,
    base_asset: str,
    expected_account_uid: int,
    expected_free_quote: float,
    expected_locked_quote: float,
    expected_base_total: float,
) -> tuple[float | None, str | None]:
    """Return current free quote only when identity and the tracked ledger reconcile."""
    if not isinstance(account, dict) or account.get("uid") != expected_account_uid:
        return None, "entry_exchange_account_changed"
    rows = account.get("balances")
    if not isinstance(rows, list):
        return None, "entry_exchange_balance_payload_invalid"
    balances = {
        str(row.get("asset", "")).upper(): row
        for row in rows if isinstance(row, dict)
    }
    quote = balances.get(quote_asset.upper(), {})
    base = balances.get(base_asset.upper(), {})
    try:
        free = float(quote.get("free", 0) or 0)
        locked = float(quote.get("locked", 0) or 0)
        base_total = float(base.get("free", 0) or 0) + float(base.get("locked", 0) or 0)
        numbers = (free, locked, base_total)
        if not all(math.isfinite(value) and value >= 0 for value in numbers):
            return None, "entry_exchange_balance_payload_invalid"
        if (
            not math.isclose(free, expected_free_quote, rel_tol=0, abs_tol=1e-8)
            or not math.isclose(locked, expected_locked_quote, rel_tol=0, abs_tol=1e-8)
            or not math.isclose(base_total, expected_base_total, rel_tol=0, abs_tol=1e-12)
        ):
            return None, "entry_exchange_balance_changed_requires_reconciliation"
        return free, None
    except (TypeError, ValueError, OverflowError):
        return None, "entry_exchange_balance_payload_invalid"
