"""In-memory runtime state with equity curve and analysis for the dashboard."""
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
import time
from typing import Any

from app.events import BookTicker, TradeTick
from app.config import settings
from app.depth_book import DepthSnapshot


class RuntimeState:
    def __init__(self) -> None:
        self.latest_book: BookTicker | None = None
        self.trades: deque[TradeTick] = deque(maxlen=1000)
        self.last_message_at = None
        self.latest_depth: DepthSnapshot | None = None
        self.depth_drops: dict[str, int] = {}
        self.exchange_reconciliation: dict[str, Any] = {}
        self.exchange_reconciled_at_monotonic: float | None = None
        self.exchange_reconciled_revision: tuple | None = None
        self.exchange_reconciliation_max_age_seconds = 65.0
        self.live_entry_cost_calibrated = False
        self.live_cost_model = None
        self.live_execution_cost: dict[str, Any] = {}
        self.live_capital_plan: dict[str, Any] = {}
        self.reconnect_count = 0
        self.events_seen = 0
        self.last_error = None
        self.executor = None
        self.risk_manager = None
        self.last_analysis: dict[str, Any] | None = None
        self.last_signal: dict[str, Any] | None = None
        self.peak_price: float = 0.0
        self.equity_curve: deque[dict[str, Any]] = deque(maxlen=500)
        self.price_curve: deque[dict[str, Any]] = deque(maxlen=500)
        self.recent_fills: deque[dict[str, Any]] = deque(maxlen=50)
        self.shadow_leaderboard: list[dict[str, Any]] = []
        self.last_decision: dict[str, Any] | None = None
        self.decision_history: deque = deque(maxlen=50)
        self.emergency: bool = False
        self.emergency_reason: str | None = None
        self.io_queue_stats: dict[str, Any] = {}
        self.learner_snapshot: dict[str, Any] = {}
        self.memory_lessons: list[dict[str, Any]] = []
        self.motor_report: dict[str, Any] | None = None
        self.score_history: deque = deque(maxlen=180)
        self.universe_board: list[dict[str, Any]] = []
        self.depth_watch: list[str] = []
        self.paused: bool = False
        self.peak_equity: float = 0.0
        self.live_log: deque = deque(maxlen=80)
        self.trade_symbol: str | None = None
        self.side_books: dict = {}
        self.router_board: list = []
        self.symbol_diagnostics: dict[str, dict[str, Any]] = {}
        self.symbol_runtime_state: dict[str, dict[str, Any]] = {}
        self.last_entry_eligible: bool = False
        self.position_tp_pct: float | None = None
        self.position_sl_pct: float | None = None
        self.position_trail_pct: float | None = None
        self.dynamic_targets_note: str | None = None
        self.last_sizing_note: str | None = None
        self.wick_stop_state = None
        self.btc_block: bool = False
        self.btc_filter_snap: str | None = None
        self.last_flow: dict | None = None
        self.score_ema: float = 0.0
        self._score_ema_seeded: bool = False
        self.position_opened_at: float | None = None  # unix ts
        self.last_entry_at: float | None = None
        self.session_fees_usdt: float = 0.0
        self.session_fee_day: str | None = None
        self.hourly_trade_ts: list[float] = []
        self.session_closed_trade_pnls: list[float] = []
        self.current_position_realized_pnl_usdt: float = 0.0
        self.session_exit_reasons: dict[str, int] = {}
        self.max_drawdown_usdt: float = 0.0
        self.max_drawdown_pct_observed: float = 0.0
        self.blockers_live: list[str] = []
        self.closed_trade_count: int = 0
        self.session_realized_pnl_usdt: float = 0.0
        self.last_exit_reason: str | None = None
        # Maker entry metrics (paper + live). Timeout rate > ~30% ??? maker path weak.
        self.maker_entry_attempts: int = 0
        self.maker_entry_fills: int = 0
        self.maker_entry_timeouts: int = 0
        self.markout_pending: list[dict[str, Any]] = []
        self.markout_history: deque[dict[str, Any]] = deque(maxlen=500)

    def evidence_snapshot(self) -> dict[str, Any]:
        """JSON-safe evidence counters persisted with the paper account state."""
        return {
            "session_fees_usdt": self.session_fees_usdt,
            "session_fee_day": self.session_fee_day,
            "hourly_trade_ts": list(self.hourly_trade_ts),
            "session_closed_trade_pnls": list(self.session_closed_trade_pnls),
            "current_position_realized_pnl_usdt": self.current_position_realized_pnl_usdt,
            "session_exit_reasons": dict(self.session_exit_reasons),
            "max_drawdown_usdt": self.max_drawdown_usdt,
            "max_drawdown_pct_observed": self.max_drawdown_pct_observed,
            "closed_trade_count": self.closed_trade_count,
            "session_realized_pnl_usdt": self.session_realized_pnl_usdt,
            "last_exit_reason": self.last_exit_reason,
            "maker_entry_attempts": self.maker_entry_attempts,
            "maker_entry_fills": self.maker_entry_fills,
            "maker_entry_timeouts": self.maker_entry_timeouts,
            "markout_pending": list(self.markout_pending),
            "markout_history": list(self.markout_history),
            "peak_equity": self.peak_equity,
        }

    def restore_evidence(self, data: dict[str, Any] | None) -> None:
        """Restore persisted evidence; reject malformed values instead of fabricating zeroes."""
        if not data:
            return
        self.session_fees_usdt = max(0.0, float(data.get("session_fees_usdt", 0.0)))
        self.session_fee_day = data.get("session_fee_day")
        self.hourly_trade_ts = [
            float(x) for x in data.get("hourly_trade_ts", [])
            if isinstance(x, (int, float))
        ]
        self.session_closed_trade_pnls = [
            float(x) for x in data.get("session_closed_trade_pnls", [])
        ]
        self.current_position_realized_pnl_usdt = float(
            data.get("current_position_realized_pnl_usdt", 0.0)
        )
        self.session_exit_reasons = {
            str(k): max(0, int(v)) for k, v in (data.get("session_exit_reasons") or {}).items()
        }
        self.max_drawdown_usdt = max(0.0, float(data.get("max_drawdown_usdt", 0.0)))
        self.max_drawdown_pct_observed = max(
            0.0, float(data.get("max_drawdown_pct_observed", 0.0))
        )
        self.closed_trade_count = max(0, int(data.get("closed_trade_count", len(self.session_closed_trade_pnls))))
        self.session_realized_pnl_usdt = float(data.get("session_realized_pnl_usdt", 0.0))
        self.last_exit_reason = data.get("last_exit_reason")
        self.maker_entry_attempts = max(0, int(data.get("maker_entry_attempts", 0)))
        self.maker_entry_fills = max(0, int(data.get("maker_entry_fills", 0)))
        self.maker_entry_timeouts = max(0, int(data.get("maker_entry_timeouts", 0)))
        self.markout_pending = [dict(x) for x in data.get("markout_pending", []) if isinstance(x, dict)]
        self.markout_history = deque(
            (dict(x) for x in data.get("markout_history", []) if isinstance(x, dict)),
            maxlen=500,
        )
        self.peak_equity = max(self.peak_equity, float(data.get("peak_equity", 0.0)))

    def session_expectancy(self) -> dict[str, Any]:
        """Fee-net expectancy across every fully closed trade in this process session."""
        pnls = list(self.session_closed_trade_pnls)
        if not pnls:
            return {
                "n": 0,
                "expectancy_usdt": None,
                "win_rate": None,
                "sum_pnl_usdt": 0.0,
                "avg_win_usdt": None,
                "avg_loss_usdt": None,
            }
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        n = len(pnls)
        return {
            "n": n,
            "expectancy_usdt": round(sum(pnls) / n, 4),
            "win_rate": round(len(wins) / n, 3),
            "sum_pnl_usdt": round(sum(pnls), 4),
            "avg_win_usdt": round(sum(wins) / len(wins), 4) if wins else None,
            "avg_loss_usdt": round(sum(losses) / len(losses), 4) if losses else None,
        }

    def maker_stats(self) -> dict[str, Any]:
        attempts = int(getattr(self, "maker_entry_attempts", 0) or 0)
        fills = int(getattr(self, "maker_entry_fills", 0) or 0)
        timeouts = int(getattr(self, "maker_entry_timeouts", 0) or 0)
        fill_rate = round(fills / attempts, 3) if attempts else None
        timeout_rate = round(timeouts / attempts, 3) if attempts else None
        return {
            "attempts": attempts,
            "fills": fills,
            "timeouts": timeouts,
            "fill_rate": fill_rate,
            "timeout_rate": timeout_rate,
            "weak_maker_path": bool(timeout_rate is not None and timeout_rate > 0.30),
        }

    def update_book(self, book: BookTicker) -> None:
        self.latest_book = book
        self.last_message_at = book.received_at
        self.events_seen += 1
        mid = (book.bid + book.ask) / 2 if book.bid and book.ask else book.bid
        now = datetime.now(timezone.utc).isoformat()
        self.price_curve.append({"ts": now, "mid": mid, "bid": book.bid, "ask": book.ask})
        if mid and mid > 0:
            self._advance_markouts(float(mid), book.received_at.timestamp())

    def _advance_markouts(self, mid: float, observed_at: float) -> None:
        remaining = []
        for pending in self.markout_pending:
            completed = pending.setdefault("completed", [])
            for horizon in (1, 5, 30):
                key = str(horizon)
                if key in completed:
                    continue
                target_at = float(pending["fill_ts"]) + horizon
                if observed_at >= target_at:
                    direction = 1.0 if pending.get("side") == "buy" else -1.0
                    markout = direction * (mid / float(pending["fill_price"]) - 1.0) * 10000.0
                    self.markout_history.append({
                        "fill_id": pending.get("fill_id"),
                        "symbol": pending.get("symbol"),
                        "horizon_seconds": horizon,
                        "target_delay_seconds": round(observed_at - float(pending["fill_ts"]), 3),
                        "markout_bps": round(markout, 3),
                        "mid": mid,
                    })
                    completed.append(key)
            if len(completed) < 3:
                remaining.append(pending)
        self.markout_pending = remaining

    def data_age_seconds(self) -> float | None:
        if not self.last_message_at:
            return None
        if self.latest_depth is not None:
            age = self.latest_depth.age_seconds()
            return age if age != float("inf") else None
        ref = self.last_message_at
        if getattr(ref, "tzinfo", None) is None:
            ref = ref.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - ref).total_seconds())

    def record_analysis(self, analysis: Any) -> None:
        """Update dashboard EMA; do NOT mutate analysis.score (entry uses raw)."""
        raw = float(getattr(analysis, "score", 0) or 0)
        alpha = 0.12
        if self.score_ema is None or (
            isinstance(self.score_ema, float)
            and self.score_ema == 0.0
            and not getattr(self, "_score_ema_seeded", False)
        ):
            self.score_ema = raw
            self._score_ema_seeded = True
        else:
            self.score_ema = alpha * raw + (1.0 - alpha) * float(self.score_ema)
            self._score_ema_seeded = True
        if hasattr(analysis, "__dataclass_fields__"):
            snap = asdict(analysis)
        elif isinstance(analysis, dict):
            snap = dict(analysis)
        else:
            snap = {"score": raw}
        snap["score"] = float(self.score_ema)
        snap["score_raw"] = raw
        self.last_analysis = snap
        self.score_history.append(
            {"ts": datetime.now(timezone.utc).isoformat(), "score": float(self.score_ema), "raw": raw}
        )

    def record_signal(self, signal: Any) -> None:
        if signal is None:
            self.last_signal = None
            return
        if hasattr(signal, "__dataclass_fields__"):
            self.last_signal = asdict(signal)
        elif isinstance(signal, dict):
            self.last_signal = dict(signal)

    def record_decision(self, decision: Any) -> None:
        if decision is None:
            return
        if hasattr(decision, "to_dict"):
            d = decision.to_dict()
        elif hasattr(decision, "__dataclass_fields__"):
            d = asdict(decision)
        elif isinstance(decision, dict):
            d = dict(decision)
        else:
            d = {"action": getattr(decision, "action", None)}
        self.last_decision = d
        self.decision_history.appendleft(d)

    def record_fill(self, trade: dict) -> None:
        row = dict(trade)
        if not row.get("symbol"):
            row["symbol"] = (self.trade_symbol or settings.symbol or "").lower()
        self.recent_fills.appendleft(row)
        side = str(row.get("side") or "").lower()
        try:
            fill_price = float(row.get("price") or 0.0)
            raw_ts = row.get("timestamp")
            if isinstance(raw_ts, (int, float)):
                fill_ts = float(raw_ts)
            elif raw_ts:
                fill_ts = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00")).timestamp()
            else:
                fill_ts = time.time()
            if fill_price > 0 and side in {"buy", "sell"}:
                self.markout_pending.append({
                    "fill_id": str(row.get("event_key") or f"{row.get('symbol')}:{fill_ts}:{side}"),
                    "symbol": row.get("symbol"),
                    "side": side,
                    "fill_price": fill_price,
                    "fill_ts": fill_ts,
                    "targets": {},
                    "completed": [],
                })
        except (TypeError, ValueError):
            pass
        fee = float(row.get("fee_usdt") or 0.0)
        if fee > 0:
            if self.risk_manager is not None:
                self.risk_manager.record_fee(fee)
            day = datetime.now(timezone.utc).date().isoformat()
            if self.session_fee_day != day:
                self.session_fee_day = day
                self.session_fees_usdt = 0.0
            self.session_fees_usdt += fee
        side = str(row.get("side") or "").lower()
        if side in {"buy", "long"}:
            import time as _t
            if self.position_opened_at is None:
                self.current_position_realized_pnl_usdt = 0.0
            self.position_opened_at = _t.time()
            self.last_entry_at = _t.time()
            self.hourly_trade_ts.append(_t.time())
            cutoff = _t.time() - 3600.0
            self.hourly_trade_ts = [x for x in self.hourly_trade_ts if x >= cutoff]
        elif side in {"sell", "short"}:
            if row.get("accounting_complete", True) is True and row.get("pnl_usdt") is not None:
                try:
                    pnl = float(row["pnl_usdt"])
                    self.session_realized_pnl_usdt += pnl
                    self.current_position_realized_pnl_usdt += pnl
                    remaining_qty = getattr(self.executor, "base_quantity", None)
                    position_closed = row.get("position_closed")
                    if position_closed is None:
                        position_closed = (
                            remaining_qty <= 1e-12 if remaining_qty is not None else True
                        )
                    if position_closed:
                        self.closed_trade_count += 1
                        self.session_closed_trade_pnls.append(
                            self.current_position_realized_pnl_usdt
                        )
                        self.current_position_realized_pnl_usdt = 0.0
                        self.position_opened_at = None
                        reason = str(row.get("reason") or "unknown").split(";")[0][:64]
                        self.last_exit_reason = reason
                        self.session_exit_reasons[reason] = self.session_exit_reasons.get(reason, 0) + 1
                except (TypeError, ValueError):
                    self.last_exit_reason = "accounting_incomplete"
            else:
                self.last_exit_reason = "accounting_incomplete"

    def sample_equity(self) -> None:
        if not self.executor:
            return
        mark = self.latest_book.bid if self.latest_book else None
        try:
            snap = self.executor.snapshot(mark)
            eq = float(snap.get("equity_usdt", 0))
            self.equity_curve.append({"ts": datetime.now(timezone.utc).isoformat(), "equity": eq})
            if eq > self.peak_equity:
                self.peak_equity = eq
            if self.peak_equity > 0:
                drawdown = max(0.0, self.peak_equity - eq)
                drawdown_pct = drawdown / self.peak_equity * 100.0
                self.max_drawdown_usdt = max(self.max_drawdown_usdt, drawdown)
                self.max_drawdown_pct_observed = max(
                    self.max_drawdown_pct_observed, drawdown_pct
                )
        except Exception:
            pass

    def snapshot(self) -> dict[str, Any]:
        age = self.data_age_seconds()
        mark = self.latest_book.bid if self.latest_book else None
        portfolio = self.executor.snapshot(mark) if self.executor else {}
        dd_pct = 0.0
        if self.peak_equity > 0 and portfolio:
            eq = float(portfolio.get("equity_usdt", 0) or 0)
            dd_pct = max(0.0, (self.peak_equity - eq) / self.peak_equity * 100.0)
        daily_used_pct = 0.0
        if self.risk_manager and settings.max_daily_loss_usdt > 0:
            try:
                used = float(getattr(self.risk_manager, "realized_pnl_today", 0) or 0)
                if used < 0:
                    daily_used_pct = min(100.0, abs(used) / settings.max_daily_loss_usdt * 100.0)
            except Exception:
                pass
        market = None
        if self.latest_book is not None:
            b = self.latest_book
            market = {
                "symbol": b.symbol,
                "bid": b.bid,
                "bid_qty": b.bid_qty,
                "ask": b.ask,
                "ask_qty": b.ask_qty,
                "received_at": str(getattr(b, "received_at", "")),
            }
        now_ts = time.time()
        scan_board: list[dict[str, Any]] = []
        primary_symbol = (
            str(getattr(self.latest_book, "symbol", "") or self.trade_symbol or settings.symbol)
            .lower()
        )
        for symbol in self.depth_watch:
            sym = str(symbol).lower()
            if self.latest_book is not None and sym == primary_symbol:
                bid = float(self.latest_book.bid or 0)
                ask = float(self.latest_book.ask or 0)
                age = self.data_age_seconds()
                bid_qty = float(getattr(self.latest_book, "bid_qty", 0) or 0)
                ask_qty = float(getattr(self.latest_book, "ask_qty", 0) or 0)
                source = "primary"
            else:
                book = self.side_books.get(sym) or {}
                bid = float(book.get("bid") or 0)
                ask = float(book.get("ask") or 0)
                updated_at = book.get("updated_at")
                age = max(0.0, now_ts - float(updated_at)) if updated_at else None
                bid_qty = float(book.get("bid_qty") or 0)
                ask_qty = float(book.get("ask_qty") or 0)
                source = "side_depth"
            mid = (bid + ask) / 2.0 if bid > 0 and ask > 0 else 0.0
            spread = ((ask - bid) / mid * 10_000.0) if mid > 0 else None
            synchronized = bool(
                age is not None and age <= settings.max_data_age_seconds
                and bid > 0 and ask > bid
            )
            scan_board.append({
                "symbol": sym,
                "status": "synchronized" if synchronized else ("stale" if age is not None else "awaiting"),
                "source": source,
                "bid": bid or None,
                "ask": ask or None,
                "mid": mid or None,
                "spread_bps": round(spread, 3) if spread is not None else None,
                "data_age_seconds": round(age, 3) if age is not None else None,
                "bid_qty": bid_qty,
                "ask_qty": ask_qty,
            })
        risk = self.risk_manager
        equity = float(portfolio.get("equity_usdt", portfolio.get("cash_usdt", 0.0)) or 0.0)
        fees_today = float(getattr(risk, "fees_paid_today", self.session_fees_usdt) or 0.0)
        fee_limit = float(getattr(risk, "max_daily_fee_usdt", settings.max_daily_fee_usdt))
        daily_loss_limit = float(getattr(risk, "max_daily_loss_usdt", settings.max_daily_loss_usdt))
        consecutive_loss_limit = int(
            getattr(risk, "max_consecutive_losses", settings.max_consecutive_losses)
        )
        goal = dict(getattr(self, "goal_status", None) or {})
        risk_book = {
            "equity_usdt": equity,
            "peak_equity_usdt": float(self.peak_equity),
            "drawdown_pct": round(dd_pct, 4),
            "session_pnl_usdt": round(float(self.session_realized_pnl_usdt), 4),
            "daily_realized_pnl_usdt": float(getattr(risk, "realized_pnl_today", 0.0) or 0.0),
            "daily_fee_usdt": round(fees_today, 4),
            "daily_fee_limit_usdt": fee_limit,
            "daily_fee_remaining_usdt": round(max(0.0, fee_limit - fees_today), 4),
            "daily_fee_halt": fees_today >= fee_limit,
            "daily_loss_limit_usdt": daily_loss_limit,
            "consecutive_losses": int(getattr(risk, "consecutive_losses", 0) or 0),
            "max_consecutive_losses": consecutive_loss_limit,
            "kill": bool(getattr(risk, "kill_switch", False)),
            "emergency": bool(self.emergency),
            "goal_halt": bool(goal.get("halt_entries", False)),
        }
        return {
            "risk_book": risk_book,
            "mode": settings.trading_mode,
            "symbol": (self.trade_symbol or settings.symbol),
            "target_price": settings.target_price,
            "connected": bool(age is not None and age <= settings.max_data_age_seconds),
            "reconnect_count": self.reconnect_count,
            "depth_drops": dict(self.depth_drops),
            "exchange_reconciliation": dict(self.exchange_reconciliation),
            "execution_cost_evidence": dict(self.live_execution_cost),
            "events_seen": self.events_seen,
            "data_age_seconds": age,
            "last_error": self.last_error,
            "kill_switch": bool(getattr(self.risk_manager, "kill_switch", False)) if self.risk_manager else False,
            "kill_switch_reason": getattr(self.risk_manager, "kill_switch_reason", None) if self.risk_manager else None,
            "realized_pnl_today": getattr(self.risk_manager, "realized_pnl_today", 0) if self.risk_manager else 0,
            "consecutive_losses": getattr(self.risk_manager, "consecutive_losses", 0) if self.risk_manager else 0,
            "market": market,
            "portfolio": portfolio,
            "analysis": self.last_analysis,
            "last_signal": self.last_signal,
            "peak_price": self.peak_price,
            "equity_curve": list(self.equity_curve)[-120:],
            "price_curve": list(self.price_curve)[-120:],
            "recent_fills": list(self.recent_fills)[:20],
            "session_fees_usdt": round(float(self.session_fees_usdt), 4),
            "hourly_trade_count": len(self.hourly_trade_ts),
            "closed_trade_count": int(getattr(self, "closed_trade_count", 0) or 0),
            "session_realized_pnl_usdt": round(float(getattr(self, "session_realized_pnl_usdt", 0) or 0), 4),
            "last_exit_reason": getattr(self, "last_exit_reason", None),
            "session_expectancy": self.session_expectancy(),
            "maker_stats": self.maker_stats(),
            "markout_history": list(self.markout_history)[-90:],
            "markout_pending_count": len(self.markout_pending),
            "trades_per_hour": len([
                ts for ts in self.hourly_trade_ts if ts >= time.time() - 3600.0
            ]),
            "session_exit_reasons": dict(self.session_exit_reasons),
            "max_drawdown_usdt": round(self.max_drawdown_usdt, 4),
            "max_drawdown_pct_observed": round(self.max_drawdown_pct_observed, 3),
            "daily_fee_budget_usdt": fee_limit,
            "daily_fee_budget_exceeded": fees_today >= fee_limit,
            "position_opened_at": self.position_opened_at,
            "blockers_live": list(self.blockers_live)[:12],
            "shadow_leaderboard": list(self.shadow_leaderboard)[:5],
            "last_decision": self.last_decision,
            "decision_history": list(self.decision_history)[:15],
            "emergency": self.emergency,
            "emergency_reason": self.emergency_reason,
            "io_queue_stats": dict(self.io_queue_stats) if self.io_queue_stats else {},
            "learner_snapshot": (
                asdict(self.learner_snapshot)
                if hasattr(self.learner_snapshot, "__dataclass_fields__")
                else dict(self.learner_snapshot)
                if isinstance(self.learner_snapshot, dict)
                else dict(self.learner_snapshot.to_dict())
                if callable(getattr(self.learner_snapshot, "to_dict", None))
                else {}
            ),
            "memory_lessons": list(self.memory_lessons)[:10],
            "motor_report": self.motor_report,
            "risk_limits": {
                "max_order_size_usdt": settings.max_order_size_usdt,
                "max_daily_loss_usdt": settings.max_daily_loss_usdt,
                "take_profit_pct": settings.take_profit_pct,
                "stop_loss_pct": settings.stop_loss_pct,
                "trailing_stop_pct": settings.trailing_stop_pct,
                "entry_min_score": settings.entry_min_score,
            },
            "score_history": list(self.score_history)[-120:],
            "universe_board": list(self.universe_board)[:12],
            "depth_watch": list(self.depth_watch)[:12],
            "scan_board": scan_board,
            "router_board": list(self.router_board)[:12],
            "symbol_diagnostics": {k: dict(v) for k, v in self.symbol_diagnostics.items()},
            "paused": bool(self.paused),
            "peak_equity": self.peak_equity,
            "max_drawdown_pct": round(dd_pct, 3),
            "daily_loss_used_pct": round(daily_used_pct, 2),
            "live_log": list(self.live_log)[:40],
            "trade_symbol": self.trade_symbol,
            "last_sizing_note": self.last_sizing_note,
            "btc_block": bool(getattr(self, "btc_block", False)),
            "btc_filter_snap": getattr(self, "btc_filter_snap", None),
            "last_flow": getattr(self, "last_flow", None),
            "last_book_flow": getattr(self, "last_book_flow", None),
            "last_trade_flow": getattr(self, "last_trade_flow", None),
            "last_depth_quality": getattr(self, "last_depth_quality", None),
            "last_market_indicators": getattr(self, "last_market_indicators", None),
            "last_macro_context": getattr(self, "last_macro_context", None),
            "dynamic_targets_note": self.dynamic_targets_note,
            "position_tp_pct": self.position_tp_pct,
            "position_sl_pct": self.position_sl_pct,
            "telemetry": {
                "data_age_ms": round((age or 0) * 1000, 1) if age is not None else None,
                "events_seen": self.events_seen,
                "reconnect_count": self.reconnect_count,
                "heartbeat_ok": bool(age is not None and age <= settings.max_data_age_seconds),
            },
        }
