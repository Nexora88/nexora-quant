from datetime import datetime, timedelta, timezone

import pytest

from app.portfolio_ledger import SharedPortfolioLedger


T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_two_symbols_share_one_cash_pool_and_positions_are_separate():
    ledger = SharedPortfolioLedger(1000, fee_rate=0.001)
    ledger.buy(symbol="BTCUSDT", quantity=1, price=100, timestamp=T0)
    ledger.buy(symbol="ETHUSDT", quantity=2, price=50, timestamp=T0)
    snap = ledger.snapshot({"BTCUSDT": 110, "ETHUSDT": 55})
    assert snap["cash_usdt"] == pytest.approx(799.8)
    assert snap["market_value_usdt"] == pytest.approx(220)
    assert set(snap["positions"]) == {"BTCUSDT", "ETHUSDT"}
    assert snap["equity_usdt"] == pytest.approx(1019.8)


def test_buy_rejects_spending_more_than_shared_cash():
    ledger = SharedPortfolioLedger(100, fee_rate=0.001)
    ledger.buy(symbol="BTCUSDT", quantity=0.5, price=50)
    with pytest.raises(ValueError, match="insufficient shared cash"):
        ledger.buy(symbol="ETHUSDT", quantity=1.1, price=50)


def test_partial_exit_allocates_entry_costs_and_records_completed_trade():
    ledger = SharedPortfolioLedger(1000, fee_rate=0.001)
    ledger.buy(symbol="XRPUSDT", quantity=100, price=1.0,
               reference_price=0.999, timestamp=T0)
    partial = ledger.sell(symbol="XRPUSDT", quantity=40, price=1.1,
                          reference_price=1.101, timestamp=T0 + timedelta(minutes=5))
    assert partial["entry_fee_allocated_usdt"] == pytest.approx(0.04)
    assert partial["entry_slippage_allocated_usdt"] == pytest.approx(0.04)
    assert ledger.snapshot()["positions"]["XRPUSDT"]["quantity"] == pytest.approx(60)
    assert "completed_trade" not in partial

    final = ledger.sell(symbol="XRPUSDT", quantity=60, price=1.05,
                        reference_price=1.051, timestamp=T0 + timedelta(minutes=10))
    trade = final["completed_trade"]
    assert trade["holding_seconds"] == pytest.approx(600)
    assert trade["fees_usdt"] == pytest.approx(0.207)
    assert trade["slippage_usdt"] == pytest.approx(0.10 + 0.10)
    assert trade["net_pnl_usdt"] == pytest.approx(6.593)
    assert ledger.metrics()["completed_trades"] == 1
    assert ledger.metrics()["net_expectancy_usdt"] == pytest.approx(6.593)


def test_first_entry_fee_and_slippage_are_counted_in_lifetime_costs():
    ledger = SharedPortfolioLedger(1000, fee_rate=0.001)
    ledger.buy(
        symbol="BTCUSDT", quantity=1, price=100,
        reference_price=99.9, timestamp=T0,
    )
    position = ledger.snapshot()["positions"]["BTCUSDT"]
    assert position["entry_fees_remaining_usdt"] == pytest.approx(0.1)
    assert position["entry_fees_paid_usdt"] == pytest.approx(0.1)
    assert position["entry_slippage_remaining_usdt"] == pytest.approx(0.1)
    assert position["entry_slippage_paid_usdt"] == pytest.approx(0.1)

    closed = ledger.sell(
        symbol="BTCUSDT", quantity=1, price=100,
        reference_price=100.1, timestamp=T0 + timedelta(minutes=1),
    )["completed_trade"]
    assert closed["entry_fees_usdt"] == pytest.approx(0.1)
    assert closed["exit_fees_usdt"] == pytest.approx(0.1)
    assert closed["slippage_usdt"] == pytest.approx(0.2)
    assert closed["net_pnl_usdt"] == pytest.approx(-0.4)


def test_averaging_in_adds_weighted_cost_and_fee():
    ledger = SharedPortfolioLedger(1000, fee_rate=0.001)
    ledger.buy(symbol="SOLUSDT", quantity=1, price=100, timestamp=T0)
    ledger.buy(symbol="SOLUSDT", quantity=1, price=120, timestamp=T0 + timedelta(minutes=1))
    position = ledger.snapshot()["positions"]["SOLUSDT"]
    assert position["quantity"] == pytest.approx(2)
    assert position["average_entry_price"] == pytest.approx(110)
    assert position["entry_fees_remaining_usdt"] == pytest.approx(0.22)
    assert position["entry_fees_paid_usdt"] == pytest.approx(0.22)


def test_invalid_and_naive_timestamps_are_rejected():
    ledger = SharedPortfolioLedger(100)
    with pytest.raises(ValueError):
        ledger.buy(symbol="BTCUSDT", quantity=1, price=1, timestamp=datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        ledger.buy(symbol="BTCUSDT", quantity=float("nan"), price=1)
