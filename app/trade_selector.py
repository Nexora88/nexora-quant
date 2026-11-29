"""Fail-closed fusion of market/news signals and execution-route economics.

This module is deliberately pure: it evaluates candidate routes but never submits
orders. Live adapters must supply timestamped, provenance-bearing news and
exchange-verified account/risk facts before a route can be considered.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
import math


class Route(StrEnum):
    WAIT = "wait"
    SPOT_LONG = "spot_long"
    MARGIN_LONG = "margin_long"
    MARGIN_SHORT = "margin_short"


@dataclass(frozen=True, slots=True)
class NewsSignal:
    """Normalized asset-relevant news sentiment in [-1, 1]."""

    score: float
    published_at: datetime
    source: str
    article_id: str
    relevant: bool = True
    confidence: float = 1.0


@dataclass(frozen=True, slots=True)
class MarketSignal:
    """Normalized live market direction in [-1, 1]."""

    score: float
    observed_at: datetime
    liquidity_usdt: float
    spread_bps: float
    impact_bps: float
    volatility_bps: float
    sell_pressure: float = 0.0


@dataclass(frozen=True, slots=True)
class RouteEconomics:
    """Estimated round-trip route costs and verified execution constraints."""

    fee_bps: float
    latency_bps: float = 0.0
    borrow_apr: float = 0.0
    expected_hold_hours: float = 0.0
    notional_usdt: float = 0.0
    available_quote_usdt: float = 0.0
    borrowable_base: float = 0.0
    required_base: float = 0.0
    account_verified: bool = False
    borrow_permission: bool = False
    protection_supported: bool = False
    margin_level_after: float | None = None
    min_margin_level: float = 1.5


@dataclass(frozen=True, slots=True)
class CandidateResult:
    route: Route
    gross_edge_bps: float
    total_cost_bps: float
    net_edge_bps: float
    eligible: bool
    blockers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Selection:
    route: Route
    direction_score: float
    market_score: float
    news_score: float
    news_used: bool
    candidates: tuple[CandidateResult, ...]
    rationale: tuple[str, ...] = field(default_factory=tuple)


def _finite(name: str, value: float, *, minimum: float | None = None) -> float:
    number = float(value)
    if not math.isfinite(number) or (minimum is not None and number < minimum):
        raise ValueError(f"{name} must be finite" + (f" and >= {minimum}" if minimum is not None else ""))
    return number


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def _news_score(news: tuple[NewsSignal, ...], now: datetime, max_age_minutes: float) -> tuple[float, bool, tuple[str, ...]]:
    usable: list[tuple[float, float]] = []
    notes: list[str] = []
    for item in news:
        score = _finite("news.score", item.score)
        confidence = _finite("news.confidence", item.confidence, minimum=0.0)
        if abs(score) > 1 or confidence > 1:
            raise ValueError("news score and confidence must be within [-1, 1] and [0, 1]")
        if not item.relevant or not item.source.strip() or not item.article_id.strip():
            notes.append("news_item_missing_relevance_or_provenance")
            continue
        age = (now - _utc(item.published_at)).total_seconds() / 60.0
        if age < -2 or age > max_age_minutes:
            notes.append("stale_or_future_news_ignored")
            continue
        usable.append((score, confidence))
    weight = sum(conf for _, conf in usable)
    if weight <= 0:
        return 0.0, False, tuple(notes or ["no_fresh_relevant_news"])
    return sum(score * conf for score, conf in usable) / weight, True, tuple(notes)


def evaluate_routes(
    *,
    market: MarketSignal,
    news: tuple[NewsSignal, ...],
    spot: RouteEconomics,
    margin_long: RouteEconomics,
    margin_short: RouteEconomics,
    now: datetime | None = None,
    news_weight: float = 0.25,
    max_news_age_minutes: float = 180.0,
    min_direction_score: float = 0.20,
    min_net_edge_bps: float = 2.0,
    min_cost_multiple: float = 2.0,
) -> Selection:
    """Compare Spot LONG, Margin LONG and Margin SHORT; return WAIT on uncertainty."""
    now_utc = _utc(now or datetime.now(timezone.utc))
    observed = _utc(market.observed_at)
    if (now_utc - observed).total_seconds() < -2 or (now_utc - observed).total_seconds() > 30:
        raise ValueError("market signal is stale or from the future")
    mscore = _finite("market.score", market.score)
    liquidity = _finite("market.liquidity_usdt", market.liquidity_usdt, minimum=0)
    spread = _finite("market.spread_bps", market.spread_bps, minimum=0)
    impact = _finite("market.impact_bps", market.impact_bps, minimum=0)
    volatility = _finite("market.volatility_bps", market.volatility_bps, minimum=0)
    sell_pressure = _finite("market.sell_pressure", market.sell_pressure)
    if abs(mscore) > 1 or abs(sell_pressure) > 1:
        raise ValueError("market scores and sell_pressure must be within [-1, 1]")
    nw = _finite("news_weight", news_weight, minimum=0)
    if nw > 1:
        raise ValueError("news_weight must be <= 1")
    news_score, news_used, news_notes = _news_score(tuple(news), now_utc, max_news_age_minutes)
    effective_news_weight = nw if news_used else 0.0
    direction = mscore * (1.0 - effective_news_weight) + news_score * effective_news_weight
    # Order-flow sell pressure is directional evidence, not a free-standing short trigger.
    direction -= max(0.0, sell_pressure) * 0.20
    direction = max(-1.0, min(1.0, direction))

    # Gross edge is a conservative heuristic supplied by the caller's strategy forecast.
    # Here volatility only bounds a modest directional opportunity budget; it is not a forecast.
    gross = max(0.0, abs(direction) * min(80.0, max(4.0, volatility * 0.35)))
    if liquidity <= 0:
        gross = 0.0

    routes = (
        (Route.SPOT_LONG, spot, direction > 0),
        (Route.MARGIN_LONG, margin_long, direction > 0),
        (Route.MARGIN_SHORT, margin_short, direction < 0),
    )
    results: list[CandidateResult] = []
    for route, economics, direction_ok in routes:
        blockers: list[str] = []
        fee = _finite("fee_bps", economics.fee_bps, minimum=0)
        latency = _finite("latency_bps", economics.latency_bps, minimum=0)
        notional = _finite("notional_usdt", economics.notional_usdt, minimum=0)
        if not direction_ok or abs(direction) < min_direction_score:
            blockers.append("direction_not_confirmed")
        if notional <= 0:
            blockers.append("invalid_notional")
        if liquidity < notional * 3:
            blockers.append("insufficient_visible_liquidity")
        if route == Route.SPOT_LONG:
            if economics.available_quote_usdt < notional:
                blockers.append("insufficient_free_spot_quote")
        else:
            if not economics.account_verified:
                blockers.append("margin_account_not_verified")
            if not economics.borrow_permission:
                blockers.append("margin_borrow_permission_missing")
            if not economics.protection_supported:
                blockers.append("exchange_hosted_protection_unavailable")
            if economics.borrowable_base < economics.required_base or economics.required_base <= 0:
                blockers.append("insufficient_verified_borrowable_base")
            if economics.margin_level_after is None or not math.isfinite(economics.margin_level_after):
                blockers.append("post_trade_margin_level_unavailable")
            elif economics.margin_level_after < economics.min_margin_level:
                blockers.append("post_trade_margin_level_below_floor")
        apr = _finite("borrow_apr", economics.borrow_apr, minimum=0)
        hours = _finite("expected_hold_hours", economics.expected_hold_hours, minimum=0)
        borrow_cost = (apr * hours / (365.0 * 24.0)) * 10_000 if route != Route.SPOT_LONG else 0.0
        total_cost = spread + impact + fee + latency + borrow_cost
        net = gross - total_cost
        if total_cost > 0 and gross < total_cost * min_cost_multiple:
            blockers.append("gross_edge_below_cost_multiple")
        if net < min_net_edge_bps:
            blockers.append("net_edge_below_minimum")
        results.append(CandidateResult(
            route=route, gross_edge_bps=round(gross, 4),
            total_cost_bps=round(total_cost, 4), net_edge_bps=round(net, 4),
            eligible=not blockers, blockers=tuple(blockers),
        ))

    eligible = [r for r in results if r.eligible]
    chosen = max(eligible, key=lambda r: r.net_edge_bps) if eligible else None
    rationale = list(news_notes)
    rationale.append("fresh_news_fused" if news_used else "news_neutral_no_fresh_source")
    rationale.append("route_selected_by_highest_net_edge" if chosen else "all_routes_blocked_or_not_profitable")
    return Selection(
        route=chosen.route if chosen else Route.WAIT,
        direction_score=round(direction, 4),
        market_score=round(mscore, 4),
        news_score=round(news_score, 4),
        news_used=news_used,
        candidates=tuple(results),
        rationale=tuple(rationale),
    )
