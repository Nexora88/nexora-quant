"""Shared multi-asset paper portfolio ledger with auditable net trade accounting.

This module is deliberately exchange-agnostic: it records simulated fills only.
It does not submit exchange orders or infer fills from OHLCV data.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from math import isfinite
from typing import Any


def _timestamp(value: datetime | None) -> datetime:
    result = value or datetime.now(timezone.utc)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return result.astimezone(timezone.utc)


def _positive(value: float, name: str, *, allow_zero: bool = False) -> float:
    number = float(value)
    if not isfinite(number) or (number < 0 if allow_zero else number <= 0):
        raise ValueError(f"{name} must be finite and {'nonnegative' if allow_zero else 'positive'}")
    return number


@dataclass(slots=True)
class OpenPosition:
    symbol: str
    quantity: float
    average_entry_price: float
    entry_fees_remaining_usdt: float
    entry_slippage_remaining_usdt: float
    opened_at: str
    entry_fees_paid_usdt: float = 0.0
    entry_slippage_paid_usdt: float = 0.0
    gross_realized_pnl_usdt: float = 0.0
    exit_fees_usdt: float = 0.0
    exit_slippage_usdt: float = 0.0


@dataclass
class SharedPortfolioLedger:
    """One cash pool and per-symbol inventory/cost basis for paper portfolios."""

    starting_cash_usdt: float
    fee_rate: float = 0.001
    cash_usdt: float = field(init=False)
    positions: dict[str, OpenPosition] = field(default_factory=dict, init=False)
    completed_trades: list[dict[str, Any]] = field(default_factory=list, init=False)
    fees_paid_usdt: float = field(default=0.0, init=False)
    slippage_paid_usdt: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        self.starting_cash_usdt = _positive(self.starting_cash_usdt, "starting_cash_usdt")
        if not isfinite(self.fee_rate) or not 0 <= self.fee_rate < 0.1:
            raise ValueError("fee_rate must be finite and in [0, 0.1)")
        self.cash_usdt = self.starting_cash_usdt

    @staticmethod
    def _symbol(symbol: str) -> str:
        normalized = symbol.strip().upper()
        if not normalized or not normalized.isalnum():
            raise ValueError("symbol must be a non-empty alphanumeric market symbol")
        return normalized

    @staticmethod
    def _slippage(side: str, quantity: float, fill_price: float, reference_price: float) -> float:
        adverse = fill_price - reference_price if side == "buy" else reference_price - fill_price
        return max(0.0, adverse) * quantity

    def buy(
        self, *, symbol: str, quantity: float, price: float,
        reference_price: float | None = None, timestamp: datetime | None = None,
    ) -> dict[str, Any]:
        symbol = self._symbol(symbol)
        quantity = _positive(quantity, "quantity")
        price = _positive(price, "price")
        reference = price if reference_price is None else _positive(reference_price, "reference_price")
        when = _timestamp(timestamp)
        notional = quantity * price
        fee = notional * self.fee_rate
        if notional + fee > self.cash_usdt + 1e-9:
            raise ValueError("insufficient shared cash including fees")
        slip = self._slippage("buy", quantity, price, reference)
        position = self.positions.get(symbol)
        if position is None:
            # The original entry is a paid cost just like every later add-on.
            # Keep both lifetime-paid and still-unallocated amounts so partial
            # exits and final net PnL reconcile without losing the first fill.
            position = OpenPosition(
                symbol=symbol,
                quantity=quantity,
                average_entry_price=price,
                entry_fees_remaining_usdt=fee,
                entry_slippage_remaining_usdt=slip,
                opened_at=when.isoformat(),
                entry_fees_paid_usdt=fee,
                entry_slippage_paid_usdt=slip,
            )
            self.positions[symbol] = position
        else:
            old_cost = position.quantity * position.average_entry_price
            new_quantity = position.quantity + quantity
            position.average_entry_price = (old_cost + notional) / new_quantity
            position.quantity = new_quantity
            position.entry_fees_remaining_usdt += fee
            position.entry_slippage_remaining_usdt += slip
            position.entry_fees_paid_usdt += fee
            position.entry_slippage_paid_usdt += slip
        self.cash_usdt -= notional + fee
        self.fees_paid_usdt += fee
        self.slippage_paid_usdt += slip
        return {
            "side": "buy", "symbol": symbol, "quantity": quantity, "price": price,
            "notional_usdt": notional, "fee_usdt": fee, "slippage_usdt": slip,
            "timestamp": when.isoformat(),
        }

    def sell(
        self, *, symbol: str, quantity: float, price: float,
        reference_price: float | None = None, timestamp: datetime | None = None,
    ) -> dict[str, Any]:
        symbol = self._symbol(symbol)
        quantity = _positive(quantity, "quantity")
        price = _positive(price, "price")
        reference = price if reference_price is None else _positive(reference_price, "reference_price")
        when = _timestamp(timestamp)
        position = self.positions.get(symbol)
        if position is None or quantity > position.quantity + 1e-10:
            raise ValueError("sell quantity exceeds the open position")
        quantity = min(quantity, position.quantity)
        prior_quantity = position.quantity
        fraction = quantity / prior_quantity
        allocated_entry_fees = position.entry_fees_remaining_usdt * fraction
        allocated_entry_slippage = position.entry_slippage_remaining_usdt * fraction
        gross = quantity * (price - position.average_entry_price)
        notional = quantity * price
        exit_fee = notional * self.fee_rate
        exit_slippage = self._slippage("sell", quantity, price, reference)
        self.cash_usdt += notional - exit_fee
        self.fees_paid_usdt += exit_fee
        self.slippage_paid_usdt += exit_slippage
        position.gross_realized_pnl_usdt += gross
        position.exit_fees_usdt += exit_fee
        position.exit_slippage_usdt += exit_slippage
        position.entry_fees_remaining_usdt -= allocated_entry_fees
        position.entry_slippage_remaining_usdt -= allocated_entry_slippage
        position.quantity = max(0.0, prior_quantity - quantity)
        result = {
            "side": "sell", "symbol": symbol, "quantity": quantity, "price": price,
            "notional_usdt": notional, "fee_usdt": exit_fee,
            "entry_fee_allocated_usdt": allocated_entry_fees,
            "slippage_usdt": exit_slippage,
            "entry_slippage_allocated_usdt": allocated_entry_slippage,
            "gross_realized_pnl_usdt": gross,
        }
        if position.quantity <= 1e-10:
            opened = datetime.fromisoformat(position.opened_at)
            holding_seconds = max(0.0, (when - opened).total_seconds())
            net = (
                position.gross_realized_pnl_usdt
                - position.entry_fees_paid_usdt - position.entry_slippage_paid_usdt
                - position.exit_fees_usdt - position.exit_slippage_usdt
            )
            completed = {
                "symbol": symbol,
                "gross_pnl_usdt": position.gross_realized_pnl_usdt,
                "entry_fees_usdt": position.entry_fees_paid_usdt,
                "exit_fees_usdt": position.exit_fees_usdt,
                "fees_usdt": position.entry_fees_paid_usdt + position.exit_fees_usdt,
                "slippage_usdt": position.entry_slippage_paid_usdt + position.exit_slippage_usdt,
                "net_pnl_usdt": net,
                "holding_seconds": holding_seconds,
                "closed_at": when.isoformat(),
            }
            self.completed_trades.append(completed)
            result["completed_trade"] = completed
            del self.positions[symbol]
        else:
            result["remaining_quantity"] = position.quantity
        return result

    def snapshot(self, mark_prices: dict[str, float] | None = None) -> dict[str, Any]:
        marks = {self._symbol(k): _positive(v, f"mark price for {k}") for k, v in (mark_prices or {}).items()}
        market_value = 0.0
        unrealized = 0.0
        position_rows: dict[str, dict[str, Any]] = {}
        for symbol, position in self.positions.items():
            mark = marks.get(symbol, position.average_entry_price)
            value = position.quantity * mark
            market_value += value
            unrealized += (
                (mark - position.average_entry_price) * position.quantity
                - position.entry_fees_remaining_usdt - position.entry_slippage_remaining_usdt
            )
            position_rows[symbol] = asdict(position) | {"mark_price": mark, "market_value_usdt": value}
        return {
            "starting_cash_usdt": self.starting_cash_usdt,
            "cash_usdt": self.cash_usdt,
            "market_value_usdt": market_value,
            "equity_usdt": self.cash_usdt + market_value,
            "unrealized_pnl_usdt": unrealized,
            "realized_net_pnl_usdt": sum(t["net_pnl_usdt"] for t in self.completed_trades),
            "fees_paid_usdt": self.fees_paid_usdt,
            "slippage_paid_usdt": self.slippage_paid_usdt,
            "positions": position_rows,
            "completed_trades": list(self.completed_trades),
            "metrics": self.metrics(),
        }

    def metrics(self) -> dict[str, Any]:
        trades = self.completed_trades
        wins = [t["net_pnl_usdt"] for t in trades if t["net_pnl_usdt"] > 0]
        losses = [t["net_pnl_usdt"] for t in trades if t["net_pnl_usdt"] < 0]
        return {
            "completed_trades": len(trades),
            "win_rate_pct": 100.0 * len(wins) / len(trades) if trades else None,
            "net_expectancy_usdt": sum(t["net_pnl_usdt"] for t in trades) / len(trades) if trades else None,
            "profit_factor": sum(wins) / -sum(losses) if losses else (float("inf") if wins else None),
            "average_holding_seconds": (
                sum(t["holding_seconds"] for t in trades) / len(trades) if trades else None
            ),
        }
}
