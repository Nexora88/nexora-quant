import pytest

from app.dynamic_gate import paper_bootstrap_notional


def test_paper_bootstrap_reaches_minimum_order_before_kelly_has_eight_outcomes():
    assert paper_bootstrap_notional(
        0.84, sample_count=0, free_usdt=20.0,
        min_order_usdt=6.0, max_order_usdt=6.0, fee_rate=0.001,
    ) == pytest.approx(6.0)


def test_paper_bootstrap_respects_cash_and_configured_caps():
    assert paper_bootstrap_notional(
        0.5, sample_count=3, free_usdt=5.0,
        min_order_usdt=6.0, max_order_usdt=10.0, fee_rate=0.001,
    ) == pytest.approx(0.5)
    assert paper_bootstrap_notional(
        0.5, sample_count=3, free_usdt=20.0,
        min_order_usdt=6.0, max_order_usdt=5.0, fee_rate=0.001,
    ) == pytest.approx(0.5)


def test_paper_bootstrap_stops_after_eight_closed_outcomes():
    assert paper_bootstrap_notional(
        0.84, sample_count=8, free_usdt=20.0,
        min_order_usdt=6.0, max_order_usdt=6.0, fee_rate=0.001,
    ) == pytest.approx(0.84)


def test_paper_bootstrap_never_uses_cash_that_cannot_cover_minimum_plus_fee():
    assert paper_bootstrap_notional(
        0.5, sample_count=0, free_usdt=6.0,
        min_order_usdt=6.0, max_order_usdt=10.0, fee_rate=0.001,
    ) == pytest.approx(0.5)
