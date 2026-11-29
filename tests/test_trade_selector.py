from datetime import datetime, timedelta, timezone

import pytest

from app.trade_selector import (
    MarketSignal, NewsSignal, Route, RouteEconomics, evaluate_routes,
)


NOW = datetime(2026, 11, 29, 8, 0, tzinfo=timezone.utc)


def economics(**overrides):
    values = dict(
        fee_bps=10, latency_bps=1, borrow_apr=0.20,
        expected_hold_hours=4, notional_usdt=10,
        available_quote_usdt=20, borrowable_base=2, required_base=1,
        account_verified=True, borrow_permission=True,
        protection_supported=True, margin_level_after=3.0,
    )
    values.update(overrides)
    return RouteEconomics(**values)


def market(**overrides):
    values = dict(
        score=0.8, observed_at=NOW, liquidity_usdt=1000,
        spread_bps=2, impact_bps=1, volatility_bps=100,
        sell_pressure=0.0,
    )
    values.update(overrides)
    return MarketSignal(**values)


def test_fresh_news_is_fused_and_spot_can_win():
    result = evaluate_routes(
        market=market(),
        news=(NewsSignal(0.9, NOW - timedelta(minutes=2), "wire", "a1"),),
        spot=economics(), margin_long=economics(fee_bps=30),
        margin_short=economics(),
        now=NOW,
    )
    assert result.news_used is True
    assert result.route == Route.SPOT_LONG
    assert result.candidates[0].eligible


def test_stale_news_is_ignored_not_used_as_signal():
    result = evaluate_routes(
        market=market(score=-0.8),
        news=(NewsSignal(1.0, NOW - timedelta(days=2), "wire", "old"),),
        spot=economics(), margin_long=economics(), margin_short=economics(),
        now=NOW,
    )
    assert result.news_used is False
    assert result.news_score == 0
    assert result.route == Route.WAIT


def test_margin_is_blocked_without_exchange_protection_and_account_verification():
    result = evaluate_routes(
        market=market(), news=(),
        spot=economics(available_quote_usdt=0),
        margin_long=economics(protection_supported=False),
        margin_short=economics(account_verified=False),
        now=NOW,
    )
    assert result.route == Route.WAIT
    assert "exchange_hosted_protection_unavailable" in result.candidates[1].blockers
    assert "margin_account_not_verified" in result.candidates[2].blockers


def test_short_only_considered_when_direction_is_negative():
    result = evaluate_routes(
        market=market(score=-0.9), news=(),
        spot=economics(), margin_long=economics(), margin_short=economics(),
        now=NOW,
    )
    assert result.route == Route.MARGIN_SHORT


def test_stale_market_data_fails_closed():
    with pytest.raises(ValueError, match="market signal is stale"):
        evaluate_routes(
            market=market(observed_at=NOW - timedelta(minutes=2)), news=(),
            spot=economics(), margin_long=economics(), margin_short=economics(),
            now=NOW,
        )


def test_invalid_news_provenance_is_not_used():
    result = evaluate_routes(
        market=market(), news=(NewsSignal(1.0, NOW, "", "id"),),
        spot=economics(), margin_long=economics(), margin_short=economics(),
        now=NOW,
    )
    assert result.news_used is False


def test_invalid_scores_raise_instead_of_silently_clamping():
    with pytest.raises(ValueError):
        evaluate_routes(
            market=market(score=2.0), news=(),
            spot=economics(), margin_long=economics(), margin_short=economics(),
            now=NOW,
        )
