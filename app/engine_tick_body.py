"""Per-depth-tick: microstructure analysis, decision, edge, adverse, paper/live fills."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from app import engine_setup as es
from app.config import settings
from app.execution_policy import maker_route_enabled
from app.decision import build_decision
from app.depth_book import DepthSnapshot
from app.engine_setup import (
    _event_key,
    _paper_fill,
    account_learning,
    adverse_filter,
    atr_tracker,
    circuit_breaker,
    kelly,
    learner,
    log,
    order_flow,
    ou_tracker,
    portfolio_risk,
    price_window,
    regime_clf,
    risk,
    shadows,
    state,
    sustained,
    wall_tracker,
    whale_tracker,
)
from app.events import BookTicker
from app.portfolio import size_from_free_cash
from app.atr_stops import compute_dynamic_targets, WickStopState
from app.autonomous_policy import regime_targets, vol_adjusted_notional, impact_capped_notional, assess_liquidity
from app.simulation import market_impact_bps
from app.strategy import analyze_market, entry_signal_from_analysis, exit_reason
from app.expectancy import expectancy_probe_policy
from app.live_reconciliation import live_trade_event_key
from app.live_execution_evidence import live_audit_blockers
from app.spot_sizing import size_live_spot_entry, verified_free_quote_balance
from app.capital_allocator import plan_position


async def handle_tick(
    depth: DepthSnapshot,
    store,
    history,
    features,
    mode: str,
    key: str,
    persist,
    confirmations: int,
    ticks: int,
) -> tuple[int, int]:
    if mode == "live" and (
        depth.testnet is not settings.binance_testnet or depth.symbol.upper() != settings.symbol.upper()
    ):
        state.last_message_at = None
        state.latest_depth = None
        state.last_error = "live_depth_network_or_symbol_mismatch"
        state.last_entry_eligible = False
        return 0, ticks
    if not depth.best_bid or not depth.best_ask or depth.age_seconds() > settings.max_data_age_seconds:
        return confirmations, ticks
    if getattr(state, "paused", False):
        return confirmations, ticks
    bid, bid_qty = depth.best_bid
    ask, ask_qty = depth.best_ask
    history.append(
        # Keep the delivered order replayable across symbols and REST seeds.
        timestamp_ns=time.time_ns(),
        event_type="depth",
        payload={
            "symbol": (getattr(state, "trade_symbol", None) or settings.symbol),
            "best_bid": [bid, bid_qty],
            "best_ask": [ask, ask_qty],
            "update_id": getattr(depth, "last_update_id", None),
            "exchange_at_ms": depth.exchange_at_ms,
            "received_at_ns": depth.received_at_ns,
            "testnet": depth.testnet,
            "bids": sorted(getattr(depth, "bids", {}).items(), reverse=True)[:20],
            "asks": sorted(getattr(depth, "asks", {}).items())[:20],
        },
    )
    if bid <= 0 or ask < bid:
        return confirmations, ticks
    trade_sym = (getattr(state, "trade_symbol", None) or settings.symbol).lower()
    risk.rollover_day(datetime.now(timezone.utc).date().isoformat())
    state.latest_depth = depth
    state.update_book(
        BookTicker(trade_sym, bid, bid_qty, ask, ask_qty,
                   datetime.fromtimestamp(depth.received_at_ns / 1e9, timezone.utc))
    )

    depth_bids = sorted(getattr(depth, "bids", {}).items(), reverse=True)[:15] or [(bid, bid_qty)]
    depth_asks = sorted(getattr(depth, "asks", {}).items())[:15] or [(ask, ask_qty)]
    wall_tracker.update(depth_bids, depth_asks)
    analysis = analyze_market(
        bid=bid, ask=ask, bid_qty=bid_qty, ask_qty=ask_qty,
        price_window=price_window, imbalance_threshold=settings.imbalance_threshold,
        target_price=settings.target_price, bids=depth_bids, asks=depth_asks,
        ou=ou_tracker, regime_classifier=regime_clf, wall_bias=wall_tracker.bias(),
    )
    whale = whale_tracker.update(depth_bids, depth_asks, analysis.mid)
    try:
        shadows.on_tick(
            score=analysis.score, bid=bid, ask=ask, size_usdt=settings.order_size_usdt,
            fee=settings.fee_rate, stop_pct=settings.stop_loss_pct, tp_pct=settings.take_profit_pct,
        )
        state.shadow_leaderboard = shadows.leaderboard(bid)
    except Exception:
        pass
    state.record_analysis(analysis)
    flow = order_flow.update(
        imbalance=float(analysis.imbalance or 0.5),
        micro_premium_bps=float(getattr(analysis, "micro_premium_bps", 0.0) or 0.0),
    )
    try:
        state.last_flow = {"pressure": flow.pressure, "ready": flow.ready, "note": flow.note, "samples": flow.samples}
    except Exception:
        pass
    atr_now = atr_tracker.update(analysis.mid) if analysis.mid and analysis.mid > 0 else float(atr_tracker.atr_pct or 0.0)
    try:
        features.append(
            ts_ns=time.time_ns(), symbol=trade_sym, mid=analysis.mid,
            spread_bps=analysis.spread_bps, imbalance=analysis.imbalance,
            momentum_bps=analysis.momentum_bps, score=analysis.score, bid=bid, ask=ask,
            extra={
                "trend": analysis.trend, "reasons": analysis.reasons[:5],
                "regime": analysis.regime, "weighted_obi": analysis.weighted_obi,
                "micro_premium_bps": analysis.micro_premium_bps, "ou_zscore": analysis.ou_zscore,
            },
        )
    except Exception:
        log.debug("feature append failed", exc_info=True)

    ticks += 1
    if ticks % 15 == 0:
        state.sample_equity()

    ex = es.executor
    if ex and ex.base_quantity > 0 and ex.average_entry_price > 0:
        if state.peak_price <= 0:
            state.peak_price = bid
        else:
            state.peak_price = max(float(state.peak_price), bid)

        if getattr(state, "wick_stop_state", None) is None:
            state.wick_stop_state = WickStopState()

        reason = exit_reason(
            bid=bid, average_entry=ex.average_entry_price,
            take_profit_pct=float(state.position_tp_pct or settings.take_profit_pct),
            stop_loss_pct=float(state.position_sl_pct or settings.stop_loss_pct),
            trailing_stop_pct=float(state.position_trail_pct or settings.trailing_stop_pct),
            peak_price=state.peak_price,
            target_price=settings.target_price,
            wick_confirmations=int(getattr(settings, "wick_stop_confirmations", 0) or 0),
            wick_state=state.wick_stop_state,
            momentum_1m_bps=getattr(analysis, "momentum_1m_bps", None),
            momentum_5m_bps=getattr(analysis, "momentum_5m_bps", None),
        )

        opened = getattr(state, "position_opened_at", None)
        held = (time.time() - float(opened)) if opened else 0.0
        max_hold = float(getattr(settings, "max_hold_seconds", 2700.0) or 0.0)
        if not reason and max_hold > 0 and opened and held >= max_hold:
            reason = "time_stop"

        if reason and reason not in ("stop_loss", "trailing_stop", "emergency", "kill", "time_stop", "momentum_reversal"):
            min_hold = float(getattr(settings, "min_hold_seconds", 90.0) or 0.0)
            if min_hold > 0 and opened and held < min_hold:
                reason = None
                if ticks % 40 == 0:
                    log.info("min_hold gate: held=%.0fs need=%.0fs", held, min_hold)

        if ticks % 60 == 0:
            move_pct = (bid / ex.average_entry_price - 1.0) * 100.0
            log.info(
                "in_pos held=%.0fs move=%.3f%% peak=%.2f tp=%.2f sl=%.2f trail=%.2f reason=%s",
                held, move_pct, state.peak_price,
                float(state.position_tp_pct or settings.take_profit_pct),
                float(state.position_sl_pct or settings.stop_loss_pct),
                float(state.position_trail_pct or settings.trailing_stop_pct),
                reason or "-",
            )

        if reason:
            try:
                if mode == "paper":
                    stress = reason in ("stop_loss", "trailing_stop", "time_stop")
                    fill = await _paper_fill(
                        "sell", bid, ex.base_quantity, book_levels=depth_bids, stress=stress,
                    )
                    trade = ex.sell_quantity(
                        quantity=fill.filled_quantity, price=fill.fill_price,
                        reason=(
                            f"{reason}; sim_fill={fill.filled_quantity / fill.requested_quantity:.4f}"
                            f"; slip_bps={fill.slippage_bps:.1f}"
                            f"{';stress' if getattr(fill, 'stress_applied', False) else ''}"
                        ),
                    )
                else:
                    if getattr(ex, "protective_order_list_id", None) is not None:
                        if not ex.cancel_protective_oco():
                            risk.activate_kill_switch("Could not safely cancel/reconcile protective OCO")
                            state.last_error = "protective_oco_reconciliation_failed"
                            persist()
                            return confirmations, ticks
                    if ex.base_quantity <= 0:
                        risk.activate_kill_switch("Position changed on exchange; reconcile fills")
                        state.last_error = "exchange_position_changed_requires_reconciliation"
                        persist()
                        return confirmations, ticks
                    trade = ex.sell_quantity(
                        quantity=ex.base_quantity, price=bid,
                        reason=f"{reason}; live_market_sell", decision_mid=analysis.mid,
                    )
                if trade:
                    accounting_complete = (
                        trade.get("accounting_complete", True) is True
                        and trade.get("pnl_usdt") is not None
                    )
                    if not accounting_complete:
                        trade["pnl_usdt"] = None
                        risk.activate_kill_switch("Exchange commission accounting incomplete")
                        state.last_error = "commission_accounting_incomplete"
                    event_key = live_trade_event_key(ex, trade) if mode == "live" else _event_key(key, trade)
                    store.append_trade(trade, event_key=event_key)
                    state.record_fill(trade)
                    pnl_v = float(trade.get("pnl_usdt") or 0.0) if accounting_complete else 0.0
                    if accounting_complete:
                        risk.record_realized_pnl(pnl_v, position_closed=ex.base_quantity <= 0)
                        try:
                            kelly.record_pnl(pnl_v)
                        except Exception:
                            pass
                    if ex.base_quantity <= 0:
                        state.peak_price = 0.0
                        try:
                            portfolio_risk.unregister(trade_sym)
                        except Exception:
                            pass
                        state.position_tp_pct = None
                        state.position_sl_pct = None
                        state.position_trail_pct = None
                        state.position_opened_at = None
                        state.wick_stop_state = None
                        if accounting_complete:
                            try:
                                account_learning.record_closed_trade(
                                    float(pnl_v),
                                    event_id=_event_key(key, trade),
                                    regime=str(getattr(analysis, "regime", "unknown") or "unknown"),
                                    reason=str(reason or ""),
                                    accounting_complete=accounting_complete,
                                    exchange_confirmed=(
                                        mode == "paper"
                                        or (
                                            trade.get("status") == "FILLED"
                                            and bool(trade.get("exchange_order_id"))
                                        )
                                    ),
                                )
                                state.learner_snapshot = learner.to_dict()
                            except Exception:
                                log.exception("learner.record_trade failed")
                        try:
                            circuit_breaker.record_closed_pnl(float(pnl_v))
                        except Exception:
                            log.exception("circuit_breaker.record_closed_pnl failed")
            except Exception:
                log.exception("Exit order failed (%s)", reason)
                state.last_error = f"exit_failed:{reason}"
                if getattr(ex, "order_state_uncertain", False):
                    risk.activate_kill_switch("Exchange order outcome uncertain")
            persist()
            return confirmations, ticks

    probe_policy = expectancy_probe_policy(
        state.session_expectancy(),
        min_trades=int(__import__("os").getenv("EXPECTANCY_MIN_TRADES", "12") or 12),
    )
    try:
        cb_min = float(circuit_breaker.effective_min_score(settings.entry_min_score))
        cb_allow = bool(circuit_breaker.allow_entry())
    except Exception:
        cb_min = float(settings.entry_min_score)
        cb_allow = True
    effective_min_score = min(0.95, max(float(settings.entry_min_score), cb_min) + probe_policy.score_boost)

    signal = entry_signal_from_analysis(analysis, min_score=effective_min_score)
    state.record_signal(signal)
    sus = sustained.update(analysis.score if analysis.score >= effective_min_score else 0.0)
    confirmations = sus.consecutive
    free = getattr(ex, "cash_usdt", settings.starting_cash_usdt) if ex else settings.starting_cash_usdt
    kd_preview = kelly.size(free_usdt=free, fee_rate=settings.effective_fee_rate())
    adverse_filter.update(mid=analysis.mid, spread_bps=analysis.spread_bps, micro_price=analysis.micro_price)
    auto_mode = bool(getattr(settings, "autonomous_mode", True))
    _pre = build_decision(
        analysis=analysis, sustained=sus, in_position=bool(ex and ex.base_quantity > 0),
        kill_switch=bool(risk.kill_switch), kill_reason=risk.kill_switch_reason,
        kelly_fraction=kd_preview.fraction, suggested_notional=kd_preview.notional_usdt,
        entry_min_score=effective_min_score,
        autonomous_mode=auto_mode,
    )
    impact_est = market_impact_bps(
        notional_usdt=kd_preview.notional_usdt or settings.order_size_usdt,
        visible_liquidity_usdt=max(ask * max(ask_qty, 1e-9), 1.0),
        coefficient=getattr(settings, "impact_coefficient", 0.1),
    )
    live_buy_route = "limit_maker" if maker_route_enabled("live", settings.prefer_maker) else "market"
    cost_model = getattr(state, "live_cost_model", None)
    cost_evidence = (
        cost_model.estimate(now=time.time(), notional=float(settings.max_order_size_usdt), buy_route=live_buy_route)
        if mode == "live" and cost_model is not None else None
    )
    observed_shortfall_bps = cost_evidence.round_trip_shortfall_bps if cost_evidence is not None else None
    state.live_execution_cost = cost_evidence.public_status() if cost_evidence is not None else {}
    try:
        from app.intelligence.edge import score_edge_for_desk
        atr_now = float(getattr(atr_tracker, "atr_pct", 0.0) or 0.0)
        soft = mode == "paper" and bool(getattr(settings, "paper_soft_gates", True))
        rt_impact = max(0.0, 2.0 * float(impact_est or 0.0))
        rt_fee_bps = max(0.0, 2.0 * float(settings.effective_fee_rate()) * 10_000)
        if cost_evidence is not None and cost_evidence.round_trip_fee_bps is not None:
            rt_fee_bps = max(rt_fee_bps, cost_evidence.round_trip_fee_bps)
        # Estimate alpha from the same dynamic target that will actually manage the position.
        # Include both-side fees, quoted spread, expected entry/exit slippage and impact.
        dynamic_targets_preview = None
        edge_tp_pct = float(settings.take_profit_pct)
        if bool(getattr(settings, "use_atr_targets", True)):
            all_in_round_trip_pct = (
                2.0 * float(settings.effective_fee_rate()) * 100.0
                + max(0.0, float(analysis.spread_bps or 0.0)) / 100.0
                + 2.0 * float(getattr(settings, "simulated_slippage_bps", 0.0) or 0.0) / 100.0
                + rt_impact / 100.0
            )
            dynamic_targets_preview = compute_dynamic_targets(
                atr_pct=atr_now, spread_bps=float(analysis.spread_bps or 0.0),
                regime=str(getattr(analysis, "regime", "unknown") or "unknown"),
                fee_round_trip_pct=all_in_round_trip_pct,
            )
            edge_tp_pct = float(dynamic_targets_preview.take_profit_pct)
        if mode == "paper":
            paper_latency_buffer_bps = 1.0
            edge = score_edge_for_desk(
                votes=_pre.votes,
                spread_bps=max(0.0, float(analysis.spread_bps or 0.0)),
                impact_bps=rt_impact,
                fee_bps=rt_fee_bps,
                latency_bps=paper_latency_buffer_bps,
                take_profit_pct=edge_tp_pct,
                atr_pct=atr_now,
                regime=str(getattr(analysis, "regime", "unknown") or "unknown"),
                mode="paper",
                entry_min_score=float(settings.entry_min_score),
                paper_soft_gates=soft,
                min_cost_multiple=float(settings.min_edge_over_fees),
            )
        else:
            spread_bps = max(0.0, float(analysis.spread_bps or 0.0))
            edge = score_edge_for_desk(
                votes=_pre.votes,
                spread_bps=spread_bps,
                impact_bps=rt_impact,
                fee_bps=rt_fee_bps,
                # Measured decision-to-fill shortfall already includes spread
                # and impact. Only charge the excess over the modeled floor.
                latency_bps=max(0.0, float(observed_shortfall_bps or 0.0) - spread_bps - rt_impact),
                take_profit_pct=edge_tp_pct,
                atr_pct=atr_now,
                regime=str(getattr(analysis, "regime", "unknown") or "unknown"),
                mode="live",
                entry_min_score=float(settings.entry_min_score),
                paper_soft_gates=False,
                min_cost_multiple=float(settings.min_edge_over_fees),
            )
    except Exception as exc:
        log.exception("score_edge failed; non-tradeable: %s", exc)
        from app.intelligence.edge import EdgeReport
        edge = EdgeReport(0.0, 0.0, 0.0, -999.0, False, [f"edge_error:{type(exc).__name__}"])
    execution_costs_calibrated = mode != "live" or observed_shortfall_bps is not None
    state.live_entry_cost_calibrated = mode == "live" and execution_costs_calibrated
    adv = adverse_filter.check(intend_long=True)
    whale_block = whale.side == "ask" and whale.strength >= 0.5
    adverse_reasons = list(adv.reasons)
    if whale_block:
        adverse_reasons.append(f"persistent_ask_wall:{whale.note}")
    decision = build_decision(
        analysis=analysis, sustained=sus, in_position=bool(ex and ex.base_quantity > 0),
        kill_switch=bool(risk.kill_switch), kill_reason=risk.kill_switch_reason,
        kelly_fraction=kd_preview.fraction, suggested_notional=kd_preview.notional_usdt,
        entry_min_score=effective_min_score,
        edge_tradeable=edge.tradeable and execution_costs_calibrated,
        edge_notes=edge.notes + ([] if execution_costs_calibrated else ["execution_cost_uncalibrated"]),
        adverse_toxic=adv.toxic or whale_block, adverse_reasons=adverse_reasons,
        autonomous_mode=auto_mode,
    )
    if probe_policy.active:
        decision.rationale.append(probe_policy.note)
    state.record_decision(decision)

    if ticks % 120 == 0:
        log.info(
            "pulse score=%.2f action=%s regime=%s edge_ok=%s flow=%s blockers=%s",
            analysis.score, decision.action, getattr(analysis, "regime", "?"),
            edge.tradeable, flow.note,
            ",".join(decision.blockers[:3]) if decision.blockers else "-",
        )

    auto = auto_mode
    flow_ok = bool(flow.bullish) if not auto else bool(flow.bullish or (flow.ready and flow.pressure > 0.05))
    if auto and not flow.ready and analysis.score >= max(settings.entry_min_score, 0.55):
        flow_ok = False

    churn_block = None
    now_ts = time.time()
    max_tph = int(getattr(settings, "max_trades_per_hour", 8) or 8)
    hourly = list(getattr(state, "hourly_trade_ts", []) or [])
    hourly = [x for x in hourly if now_ts - float(x) <= 3600.0]
    state.hourly_trade_ts = hourly
    if len(hourly) >= max_tph:
        churn_block = f"max_trades_per_hour:{len(hourly)}>={max_tph}"
    cool = float(getattr(settings, "entry_cooldown_seconds", 45.0) or 0.0)
    last_e = getattr(state, "last_entry_at", None)
    if churn_block is None and cool > 0 and last_e and (now_ts - float(last_e)) < cool:
        churn_block = f"entry_cooldown:{now_ts - float(last_e):.0f}s<{cool:.0f}s"
    max_fee = float(getattr(settings, "max_daily_fee_usdt", 3.0) or 3.0)
    sess_fee = float(getattr(state, "session_fees_usdt", 0.0) or 0.0)
    if churn_block is None and sess_fee >= max_fee:
        churn_block = f"max_daily_fee:{sess_fee:.2f}>={max_fee:.2f}"
    if churn_block and ticks % 90 == 0:
        log.info("anti_churn block: %s", churn_block)

    if not cb_allow and ticks % 90 == 0:
        try:
            snap = circuit_breaker.snapshot()
            log.info("circuit_breaker sleep: %s", snap.note)
        except Exception:
            pass

    # Negative rolling expectancy activates a cautious probe, not a permanent
    # no-trade lock. New fee-complete outcomes can prove recovery or deepen the halt.
    audit_blockers = live_audit_blockers(state, ex, now=time.monotonic()) if mode == "live" else []
    can_enter = (
        decision.action == "enter_long"

        and ex is not None
        and ex.base_quantity <= 0
        and not risk.kill_switch
        and signal is not None
        and sus.ready
        and flow_ok
        and churn_block is None
        and cb_allow
        and not audit_blockers
        and execution_costs_calibrated
    )
    state.last_entry_eligible = False
    try:
        bl = list(getattr(decision, "blockers", None) or [])
        if churn_block:
            bl = [str(churn_block)] + bl
        if not cb_allow:
            bl = ["circuit_breaker_sleep"] + bl
        state.blockers_live = (audit_blockers + bl)[:12]
    except Exception:
        pass

    live_free_cash = None
    if can_enter and mode == "live":
        try:
            scope = getattr(ex, "execution_evidence_scope", None)
            if scope is None:
                raise RuntimeError("live_account_scope_missing")
            account_snapshot = ex.client.account()
            live_free_cash, balance_error = verified_free_quote_balance(
                account=account_snapshot,
                quote_asset=ex.quote_asset,
                base_asset=ex.base_asset,
                expected_account_uid=scope.binance_uid,
                expected_free_quote=ex.cash_usdt,
                expected_locked_quote=ex.locked_quote_balance,
                expected_base_total=ex.base_quantity,
            )
            if balance_error:
                state.blockers_live = [balance_error] + state.blockers_live[:11]
                persist()
                return confirmations, ticks
        except Exception as exc:
            state.blockers_live = [f"live_balance_refresh_failed:{type(exc).__name__}"] + state.blockers_live[:11]
            persist()
            return confirmations, ticks

    if can_enter:
        free_cash = live_free_cash if mode == "live" else ex.cash_usdt
        atr_now = float(atr_tracker.atr_pct or 0.0)
        if bool(getattr(settings, "use_atr_targets", True)):
            dyn = dynamic_targets_preview or compute_dynamic_targets(
                atr_pct=atr_now, spread_bps=float(analysis.spread_bps or 0.0),
                regime=str(analysis.regime or "unknown"),
                fee_round_trip_pct=(
                    2.0 * float(settings.effective_fee_rate()) * 100.0
                    + max(0.0, float(analysis.spread_bps or 0.0)) / 100.0
                    + 2.0 * float(getattr(settings, "simulated_slippage_bps", 0.0) or 0.0) / 100.0
                ),
            )
            rt = regime_targets(
                regime=str(analysis.regime or "unknown"),
                base_tp=float(dyn.take_profit_pct), base_sl=float(dyn.stop_loss_pct),
                base_trail=float(dyn.trailing_stop_pct), vol_bps=atr_now * 10_000.0,
            )
            active_tp, active_sl, active_trail = dyn.take_profit_pct, dyn.stop_loss_pct, dyn.trailing_stop_pct
            size_scale = float(rt.size_scale) * float(getattr(learner, "size_bias", 1.0) or 1.0) * probe_policy.size_scale
        else:
            active_tp = float(settings.take_profit_pct)
            active_sl = float(settings.stop_loss_pct)
            active_trail = float(settings.trailing_stop_pct)
            size_scale = float(getattr(learner, "size_bias", 1.0) or 1.0) * probe_policy.size_scale

        equity = float(free_cash)
        if bool(getattr(settings, "vol_target_enabled", True)) and active_sl > 0:
            risk_budget = equity * (float(getattr(settings, "risk_per_trade_pct", 0.40)) / 100.0)
            vol_notional = risk_budget / (active_sl / 100.0)
        else:
            vol_notional = float(settings.order_size_usdt)

        kd = kelly.size(free_usdt=free_cash, fee_rate=settings.effective_fee_rate(), size_scale=size_scale)
        base_n = kd.notional_usdt if kd.notional_usdt > 0 else size_from_free_cash(
            free_usdt=free_cash,
            allocation_fraction=float(getattr(learner, "compound_fraction", settings.compound_fraction) or settings.compound_fraction),
            max_order_usdt=settings.max_order_size_usdt,
            min_order_usdt=float(getattr(settings, "min_order_usdt", 5) or 5),
        ).notional_usdt
        compound = float(getattr(learner, "compound_fraction", None) or settings.compound_fraction)
        desired = min(max(base_n, 0.0), max(vol_notional, 0.0)) if base_n > 0 else max(vol_notional, 0.0)
        if mode == "paper":
            # Half-Kelly already sizes against current free equity. Applying the
            # compounding fraction a second time made small Paper accounts fall
            # below MIN_ORDER_USDT forever. Bootstrap only the first 8 outcomes;
            # cash, stop-risk, book-impact and daily-risk caps remain active.
            from app.dynamic_gate import paper_bootstrap_notional
            desired = paper_bootstrap_notional(
                desired,
                sample_count=int(getattr(kelly, "sample_count", 0)),
                free_usdt=free_cash,
                min_order_usdt=float(getattr(settings, "min_order_usdt", 5) or 5),
                max_order_usdt=float(settings.max_order_size_usdt),
                fee_rate=float(settings.effective_fee_rate()),
            )
            min_n = float(getattr(settings, "min_order_usdt", 5) or 5)
            if int(getattr(kelly, "sample_count", 0)) < 8 and size_scale > 0:
                desired = min(max(desired, min_n / size_scale), max(vol_notional, 0.0))
        else:
            # Preserve the existing LIVE sizing policy; this is Paper-only.
            desired = desired * max(0.35, min(1.0, compound))
        desired = vol_adjusted_notional(
            base_notional=desired, size_scale=size_scale,
            min_order_usdt=float(getattr(settings, "min_order_usdt", 5) or 5),
            max_order_usdt=float(settings.max_order_size_usdt),
        )
        depth_vis = max(ask * max(ask_qty, 1e-9), 1.0) * 10.0
        try:
            liq = assess_liquidity(symbol=trade_sym, bids=depth_bids, asks=depth_asks, spread_bps=analysis.spread_bps)
            depth_vis = max(liq.depth_usdt, depth_vis)
        except Exception:
            pass
        desired = impact_capped_notional(
            desired_usdt=desired, visible_depth_usdt=depth_vis, max_book_fraction=0.08,
            min_order_usdt=float(getattr(settings, "min_order_usdt", 5) or 5),
            max_order_usdt=float(settings.max_order_size_usdt),
        )
        sizing_n = portfolio_risk.size_for_budget(
            equity_usdt=equity, stop_loss_pct=active_sl, desired_usdt=desired, symbol=trade_sym,
        )
        if sizing_n > 0:
            if mode == "live":
                capital_plan = plan_position(
                    route="spot_long",
                    equity_usdt=float(free_cash),
                    free_collateral_usdt=float(free_cash),
                    desired_notional_usdt=float(sizing_n),
                    max_notional_usdt=float(settings.max_order_size_usdt),
                    risk_per_trade_pct=float(settings.risk_per_trade_pct),
                    stop_loss_pct=float(active_sl),
                    round_trip_fee_pct=2.0 * float(settings.effective_fee_rate()) * 100.0,
                    round_trip_slippage_pct=max(0.0, float(observed_shortfall_bps or 0.0)) / 100.0,
                    exchange_min_notional_usdt=float(settings.min_order_usdt),
                    visible_depth_usdt=float(depth_vis),
                )
                if not capital_plan.allowed:
                    state.blockers_live = [capital_plan.reason] + state.blockers_live[:11]
                    persist()
                    return confirmations, ticks
                sizing_n = capital_plan.notional_usdt
                state.live_capital_plan = {
                    "route": capital_plan.route,
                    "notional_usdt": capital_plan.notional_usdt,
                    "leverage": capital_plan.leverage,
                    "risk_budget_usdt": capital_plan.risk_budget_usdt,
                    "modeled_loss_usdt": capital_plan.modeled_loss_usdt,
                    "total_cost_pct": capital_plan.total_cost_pct,
                    "reason": capital_plan.reason,
                }
                sizing = size_live_spot_entry(
                    desired_notional_usdt=sizing_n,
                    free_quote_usdt=float(free_cash),
                    max_order_usdt=float(settings.max_order_size_usdt),
                    min_order_usdt=float(settings.min_order_usdt),
                    fee_rate=float(settings.effective_fee_rate()),
                    bid=float(bid),
                    ask=float(ask),
                    stop_loss_pct=float(active_sl),
                    filters=ex._load_filters(),
                )
                if not sizing.allowed:
                    state.blockers_live = [sizing.reason] + state.blockers_live[:11]
                    persist()
                    return confirmations, ticks
                sizing_n = sizing.notional_usdt
                sizing_evidence = cost_model.estimate(now=time.time(), notional=sizing_n, buy_route=live_buy_route)
                exact_cost = sizing_evidence.round_trip_shortfall_bps
                if (
                    exact_cost is None or exact_cost > observed_shortfall_bps
                    or sizing_evidence.round_trip_fee_bps is None
                    or sizing_evidence.round_trip_fee_bps > rt_fee_bps
                ):
                    state.blockers_live = ["execution_cost_unverified_at_order_size"] + state.blockers_live[:11]
                    persist()
                    return confirmations, ticks
                try:
                    preflight_blocker = ex.entry_preflight(
                        notional=sizing_n, bid=bid, ask=ask, stop_loss_pct=active_sl,
                    )
                except Exception:
                    log.exception("Live entry preflight failed; no order submitted")
                    preflight_blocker = "entry_exchange_preflight_failed"
                post_read_blockers = live_audit_blockers(state, ex, now=time.monotonic())
                if preflight_blocker or post_read_blockers:
                    blockers = ([preflight_blocker] if preflight_blocker else []) + post_read_blockers
                    state.blockers_live = (blockers + state.blockers_live)[:12]
                    persist()
                    return confirmations, ticks
            risk_dec = risk.evaluate_entry(
                notional_usdt=sizing_n, available_cash=free_cash, bid=bid, ask=ask,
                data_age_seconds=depth.age_seconds(),
            )
            if mode == "live" and not risk_dec.allowed:
                state.blockers_live = [risk_dec.reason] + state.blockers_live[:11]
            if risk_dec.allowed:
                state.last_entry_eligible = True
                try:
                    if mode == "paper":
                        prefer_maker = maker_route_enabled(mode, settings.prefer_maker)
                        entry_px = float(bid if prefer_maker else ask)
                        book_side = depth_bids if prefer_maker else depth_asks
                        qty = sizing_n / max(entry_px, 1e-12)
                        fill = await _paper_fill("buy", entry_px, qty, book_levels=book_side, stress=False)
                        actual = fill.filled_quantity * fill.fill_price
                        if actual > 0:
                            tag = "maker" if prefer_maker else "taker"
                            trade = ex.buy(
                                notional_usdt=actual, price=fill.fill_price,
                                reason=f"edge_enter;{tag}; sim_fill={fill.filled_quantity / fill.requested_quantity:.4f}; slip_bps={fill.slippage_bps:.1f}",
                            )
                            if trade:
                                store.append_trade(trade, event_key=_event_key(key, trade))
                                state.record_fill(trade)
                                state.peak_price = entry_px
                                state.position_tp_pct = active_tp
                                state.position_sl_pct = active_sl
                                state.position_trail_pct = active_trail
                                state.position_opened_at = time.time()
                                state.last_entry_at = time.time()
                                try:
                                    portfolio_risk.register(trade_sym, sizing_n, active_sl)
                                except Exception:
                                    pass
                    else:
                        prefer_maker = bool(getattr(settings, "prefer_maker", False))
                        trade = None
                        if prefer_maker and hasattr(ex, "buy_limit"):
                            limit_px = min(float(bid), float(ask) * 0.9999)
                            trade = ex.buy_limit(
                                notional_usdt=sizing_n, limit_price=limit_px,
                                reason="edge_enter; live_limit_maker", decision_mid=analysis.mid,
                                wait_seconds=float(getattr(settings, "maker_wait_seconds", 8.0) or 8.0),
                                post_only=True,
                            )
                        if trade is None and not prefer_maker:
                            trade = ex.buy(
                                notional_usdt=sizing_n, price=ask,
                                reason="edge_enter; live_market_buy", decision_mid=analysis.mid,
                            )
                        if trade:
                            if not trade.get("accounting_complete", True):
                                risk.activate_kill_switch("Exchange commission accounting incomplete")
                                state.last_error = "commission_accounting_incomplete"
                            if hasattr(ex, "install_protection_or_flatten"):
                                protected = ex.install_protection_or_flatten(
                                    current_price=ask, take_profit_pct=active_tp,
                                    stop_loss_pct=active_sl, mark_price=ask,
                                )
                                if not protected:
                                    risk.activate_kill_switch("Exchange-hosted TP/SL OCO unavailable — emergency flatten")
                                    state.last_error = "oco_install_failed"
                            store.append_trade(trade, event_key=live_trade_event_key(ex, trade))
                            state.record_fill(trade)
                            state.peak_price = ask
                            state.position_tp_pct = active_tp
                            state.position_sl_pct = active_sl
                            state.position_trail_pct = active_trail
                            state.position_opened_at = time.time()
                            state.last_entry_at = time.time()
                            try:
                                portfolio_risk.register(trade_sym, sizing_n, active_sl)
                            except Exception:
                                pass
                except Exception:
                    log.exception("Entry order failed")
                    state.last_error = "entry_failed"
                    if getattr(ex, "order_state_uncertain", False):
                        risk.activate_kill_switch("Exchange order outcome uncertain")
                    confirmations = 0
    persist()
    return confirmations, ticks
