"""Fail-closed, journaled Binance Margin position lifecycle.

This coordinator is deliberately opt-in and is not wired into automatic strategy
entry. It requires a synchronous file-backed WAL store and explicit operator
approval through BinanceMarginClient. Any uncertain exchange result leaves a
durable blocked state for manual reconciliation; it never retries side effects.
"""
from __future__ import annotations

import math
import time
from typing import Any, Literal


Direction = Literal["long", "short"]


class MarginLifecycleBlocked(RuntimeError):
    """An unresolved or unsafe Margin lifecycle state requires operator review."""


class MarginLifecycleCoordinator:
    def __init__(
        self,
        client: Any,
        store: Any,
        *,
        state_key: str,
        min_margin_level: float = 2.0,
        max_borrow_fraction: float = 0.25,
    ) -> None:
        if not state_key or not state_key.startswith("margin:"):
            raise ValueError("state_key must be namespaced with margin:")
        if not math.isfinite(min_margin_level) or min_margin_level <= 1:
            raise ValueError("min_margin_level must be finite and greater than 1")
        if not math.isfinite(max_borrow_fraction) or not 0 < max_borrow_fraction <= 1:
            raise ValueError("max_borrow_fraction must be in (0, 1]")
        self.client = client
        self.store = store
        self.state_key = state_key
        self.min_margin_level = min_margin_level
        self.max_borrow_fraction = max_borrow_fraction

    def _durable(self) -> None:
        require = getattr(self.store, "_require_live_durability", None)
        if not callable(require):
            raise MarginLifecycleBlocked("Margin lifecycle requires the durable live order journal")
        require()

    def _save(self, state: dict[str, Any]) -> None:
        self._durable()
        self.store.save_state(self.state_key, state)
        self.store.flush()

    def state(self) -> dict[str, Any]:
        self._durable()
        saved = self.store.load_state(self.state_key)
        return saved if isinstance(saved, dict) else {"status": "flat", "version": 1}

    def _assert_flat(self) -> None:
        current = self.state()
        if current.get("status", "flat") != "flat":
            raise MarginLifecycleBlocked(
                f"Margin account is blocked in state {current.get('status')!r}; reconcile before new exposure"
            )

    def _account_metrics(self) -> tuple[dict[str, Any], float, bool]:
        account = self.client.account()
        if not isinstance(account, dict):
            raise MarginLifecycleBlocked("Margin account response is invalid")
        if self.client.mode == "cross":
            level = float(account.get("marginLevel") or 0)
            enabled = bool(account.get("borrowEnabled", False)) and bool(account.get("tradeEnabled", False))
        else:
            rows = account.get("assets")
            if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
                raise MarginLifecycleBlocked("Isolated Margin account snapshot is incomplete")
            level = float(rows[0].get("marginLevel") or 0)
            base = rows[0].get("baseAsset") or {}
            quote = rows[0].get("quoteAsset") or {}
            enabled = bool(base.get("borrowEnabled") or quote.get("borrowEnabled"))
        if not math.isfinite(level) or level <= self.min_margin_level:
            raise MarginLifecycleBlocked("Exchange-reported margin level is at or below the configured safety floor")
        return account, level, enabled

    @staticmethod
    def _free_for_asset(account: dict[str, Any], mode: str, asset: str) -> float:
        name = asset.upper()
        if mode == "cross":
            rows = account.get("userAssets", [])
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and str(row.get("asset", "")).upper() == name:
                    value = float(row.get("free") or 0)
                    if math.isfinite(value) and value >= 0:
                        return value
            return 0.0
        rows = account.get("assets", [])
        if not isinstance(rows, list) or len(rows) != 1:
            raise MarginLifecycleBlocked("Cannot verify isolated free balance")
        for field in ("baseAsset", "quoteAsset"):
            row = rows[0].get(field) or {}
            if str(row.get("asset", "")).upper() == name:
                value = float(row.get("free") or 0)
                if math.isfinite(value) and value >= 0:
                    return value
                raise MarginLifecycleBlocked("Invalid isolated free balance")
        raise MarginLifecycleBlocked(f"{name} is not part of the selected isolated symbol")

    def open_position(
        self,
        *,
        direction: Direction,
        borrow_asset: str,
        borrow_amount: float,
        order_side: Literal["BUY", "SELL"],
        quantity: float,
        client_order_id: str,
        oco_side: Literal["BUY", "SELL"],
        take_profit_price: float,
        stop_price: float,
        stop_limit_price: float,
        oco_client_order_id: str,
    ) -> dict[str, Any]:
        """Borrow explicitly, open with NO_SIDE_EFFECT, then install exchange OCO."""
        self._assert_flat()
        if direction not in ("long", "short"):
            raise ValueError("direction must be long or short")
        expected = ("BUY", "SELL") if direction == "long" else ("SELL", "BUY")
        if (order_side, oco_side) != expected:
            raise ValueError("Order and OCO sides do not match the requested Margin direction")
        if not all(math.isfinite(float(v)) and float(v) > 0 for v in (borrow_amount, quantity)):
            raise ValueError("Borrow amount and quantity must be finite and positive")
        if not client_order_id or not oco_client_order_id:
            raise ValueError("Unique order and OCO client IDs are required")

        account, level, borrow_enabled = self._account_metrics()
        if not borrow_enabled:
            raise MarginLifecycleBlocked("Binance reports Margin borrowing/trading disabled")
        maximum = float(self.client.max_borrowable(borrow_asset).get("amount") or 0)
        if not math.isfinite(maximum) or maximum <= 0 or borrow_amount > maximum:
            raise MarginLifecycleBlocked("Requested borrow exceeds Binance max-borrowable amount")
        if borrow_amount > maximum * self.max_borrow_fraction:
            raise MarginLifecycleBlocked("Requested borrow exceeds the configured fraction of max-borrowable")

        state = {
            "version": 1, "status": "opening", "direction": direction,
            "borrow_asset": borrow_asset.upper(), "borrow_amount": float(borrow_amount),
            "quantity_requested": float(quantity), "client_order_id": client_order_id,
            "oco_client_order_id": oco_client_order_id, "margin_level_before": level,
            "started_at": time.time(), "stage": "intent_persisted",
        }
        self._save(state)
        try:
            borrow = self.client.borrow_repay(asset=borrow_asset, amount=borrow_amount, action="BORROW")
            state.update(stage="borrow_confirmed", borrow_transaction_id=int(borrow["tranId"]))
            self._save(state)
            order = self.client.market_order(
                side=order_side, quantity=quantity, client_order_id=client_order_id,
            )
            executed = float(order.get("executedQty") or 0)
            if not math.isfinite(executed) or executed <= 0:
                raise MarginLifecycleBlocked("Margin entry has no confirmed executed quantity")
            state.update(stage="entry_filled", order_id=int(order["orderId"]), executed_quantity=executed)
            self._save(state)
            oco = self.client.place_oco(
                side=oco_side, quantity=executed, take_profit_price=take_profit_price,
                stop_price=stop_price, stop_limit_price=stop_limit_price,
                list_client_order_id=oco_client_order_id,
            )
            state.update(
                status="protected", stage="oco_confirmed",
                order_list_id=int(oco["orderListId"]),
            )
            self._save(state)
            return dict(state)
        except Exception as exc:
            # Never erase the intent or auto-repeat borrow/order/OCO after an
            # exception: the exchange may have accepted a request before timeout.
            state.update(status="reconciliation_required", stage="uncertain", error_type=type(exc).__name__)
            self._save(state)
            raise MarginLifecycleBlocked(
                "Margin operation is unresolved; inspect Binance order/borrow/OCO history before resuming"
            ) from exc

    def acknowledge_flat_after_reconciliation(
        self,
        *,
        exchange_flat_confirmed: bool,
        liabilities_zero_confirmed: bool,
        open_orders_zero_confirmed: bool,
    ) -> None:
        """Clear a blocked state only after the operator verifies all exchange facts."""
        current = self.state()
        if current.get("status", "flat") == "flat":
            return
        if not all((exchange_flat_confirmed, liabilities_zero_confirmed, open_orders_zero_confirmed)):
            raise MarginLifecycleBlocked("Flat acknowledgement requires zero position, zero debt and zero open orders")
        self._save({"version": 1, "status": "flat", "reconciled_at": time.time()})


    def close_position(self, *, close_client_order_id: str) -> dict[str, Any]:
        """Cancel protection, close the exact confirmed quantity, then repay debt.

        Every external side effect is checkpointed. Any ambiguous response leaves
        a reconciliation-required state and is never blindly retried.
        """
        current = self.state()
        if current.get("status") != "protected":
            raise MarginLifecycleBlocked("Only a fully protected Margin position can enter the close workflow")
        if not close_client_order_id or len(close_client_order_id) > 36:
            raise ValueError("A unique close client order ID of at most 36 chars is required")
        list_id = int(current["order_list_id"])
        quantity = float(current["executed_quantity"])
        direction = current["direction"]
        close_side = "SELL" if direction == "long" else "BUY"
        asset = str(current["borrow_asset"]).upper()
        state = {**current, "status": "closing", "stage": "close_intent_persisted",
                 "close_client_order_id": close_client_order_id, "close_side": close_side}
        self._save(state)
        try:
            self.client.cancel_oco(order_list_id=list_id)
            state["stage"] = "oco_cancel_requested"
            self._save(state)
            order_list = self.client.order_list(order_list_id=list_id)
            list_status = str(order_list.get("listStatusType", "")).upper()
            if list_status in {"EXEC_STARTED", "EXECUTING"}:
                raise MarginLifecycleBlocked("Margin OCO is still active after cancellation")
            open_orders = self.client.open_orders()
            if open_orders:
                raise MarginLifecycleBlocked("Other open Margin orders remain; refusing market close")
            state["stage"] = "protection_cancelled"
            self._save(state)

            close_order = self.client.market_order(
                side=close_side, quantity=quantity, client_order_id=close_client_order_id,
            )
            executed = float(close_order.get("executedQty") or 0)
            tolerance = max(1e-10, quantity * 1e-8)
            if not math.isfinite(executed) or abs(executed - quantity) > tolerance:
                raise MarginLifecycleBlocked("Margin close was partial or unconfirmed; manual reconciliation required")
            state.update(stage="position_close_confirmed", close_order_id=int(close_order["orderId"]),
                         close_executed_quantity=executed)
            self._save(state)

            account = self.client.account()
            liability, _ = self.client._asset_liability(asset)
            free = self._free_for_asset(account, self.client.mode, asset)
            if liability > 1e-12:
                if free + 1e-12 < liability:
                    state.update(status="liability_remaining", stage="repayment_blocked",
                                 liability_remaining=liability, free_repay_balance=free)
                    self._save(state)
                    raise MarginLifecycleBlocked("Position closed but free balance cannot repay the full liability and interest")
                repayment = self.client.borrow_repay(
                    asset=asset, amount=liability, action="REPAY",
                )
                state.update(stage="repayment_confirmed", repay_transaction_id=int(repayment["tranId"]))
                self._save(state)
                remaining, _ = self.client._asset_liability(asset)
                if remaining > 1e-8:
                    state.update(status="liability_remaining", stage="repayment_incomplete",
                                 liability_remaining=remaining)
                    self._save(state)
                    raise MarginLifecycleBlocked("Binance still reports an outstanding Margin liability")
            if self.client.open_orders():
                raise MarginLifecycleBlocked("Open Margin orders remain after close and repayment")
            state.update(status="flat", stage="close_repaid_and_verified",
                         closed_at=time.time(), liability_remaining=0.0)
            self._save(state)
            return dict(state)
        except Exception as exc:
            if isinstance(exc, MarginLifecycleBlocked) and self.state().get("status") in {"liability_remaining"}:
                raise
            state.update(status="reconciliation_required", stage="uncertain",
                         error_type=type(exc).__name__)
            self._save(state)
            raise MarginLifecycleBlocked(
                "Margin close is unresolved; inspect Binance OCO, order, balance and liability history before resuming"
            ) from exc


    def reconcile_startup(self) -> dict[str, Any]:
        """Verify persisted Margin state against Binance before allowing a restart.

        This method is read-only: it never borrows, repays, cancels, or places orders.
        Any mismatch or ambiguous lifecycle stage is durably blocked for operator review.
        """
        current = self.state()
        status = str(current.get("status", "flat"))
        try:
            account = self.client.account()
            if not isinstance(account, dict):
                raise MarginLifecycleBlocked("Margin account snapshot is invalid")

            if self.client.mode == "cross":
                assets = account.get("userAssets")
                if not isinstance(assets, list):
                    raise MarginLifecycleBlocked("Cross Margin asset liabilities are unavailable")
                liabilities = []
                for row in assets:
                    if not isinstance(row, dict):
                        raise MarginLifecycleBlocked("Cross Margin asset row is invalid")
                    debt = float(row.get("borrowed") or 0) + float(row.get("interest") or 0)
                    if not math.isfinite(debt) or debt < 0:
                        raise MarginLifecycleBlocked("Cross Margin liability is invalid")
                    if debt > 1e-12:
                        liabilities.append((str(row.get("asset", "")).upper(), debt))
                margin_level = float(account.get("marginLevel") or 0)
                if not account.get("borrowEnabled") or not account.get("tradeEnabled"):
                    raise MarginLifecycleBlocked("Cross Margin borrowing or trading is disabled")
            else:
                pairs = account.get("assets")
                if not isinstance(pairs, list) or len(pairs) != 1 or not isinstance(pairs[0], dict):
                    raise MarginLifecycleBlocked("Isolated Margin account snapshot is incomplete")
                liabilities = []
                for field in ("baseAsset", "quoteAsset"):
                    row = pairs[0].get(field) or {}
                    if not isinstance(row, dict):
                        raise MarginLifecycleBlocked("Isolated Margin asset row is invalid")
                    debt = float(row.get("borrowed") or 0) + float(row.get("interest") or 0)
                    if not math.isfinite(debt) or debt < 0:
                        raise MarginLifecycleBlocked("Isolated Margin liability is invalid")
                    if debt > 1e-12:
                        liabilities.append((str(row.get("asset", "")).upper(), debt))
                margin_level = float(pairs[0].get("marginLevel") or 0)
                if not any(bool((pairs[0].get(field) or {}).get("borrowEnabled")) for field in ("baseAsset", "quoteAsset")):
                    raise MarginLifecycleBlocked("Isolated Margin borrowing is disabled")

            if not math.isfinite(margin_level):
                raise MarginLifecycleBlocked("Exchange margin level is invalid")
            open_orders = self.client.open_orders()
            if not isinstance(open_orders, list):
                raise MarginLifecycleBlocked("Margin open-order snapshot is invalid")

            if status == "flat":
                if open_orders or liabilities:
                    raise MarginLifecycleBlocked("Persisted flat state conflicts with exchange orders or liabilities")
                return {"status": "flat", "verified": True, "open_orders": 0, "liabilities": 0}

            if status != "protected":
                raise MarginLifecycleBlocked(
                    f"Persisted Margin stage {status!r} is not safe for automatic restart"
                )

            if margin_level <= self.min_margin_level:
                raise MarginLifecycleBlocked("Exchange margin level is at or below the restart safety floor")
            asset = str(current.get("borrow_asset", "")).upper()
            if not asset or not any(name == asset and amount > 1e-12 for name, amount in liabilities):
                raise MarginLifecycleBlocked("Expected Margin liability is absent from the exchange account")
            list_id = int(current.get("order_list_id", -1))
            order_list = self.client.order_list(order_list_id=list_id)
            if int(order_list.get("orderListId", -2)) != list_id:
                raise MarginLifecycleBlocked("Persisted protective OCO ID does not match Binance")
            list_status = str(order_list.get("listStatusType", "")).upper()
            if list_status not in {"EXEC_STARTED", "EXECUTING"}:
                raise MarginLifecycleBlocked("Exchange-hosted protective OCO is not active")
            oco_orders = [
                row for row in open_orders
                if isinstance(row, dict) and int(row.get("orderListId", -1)) == list_id
            ]
            if len(oco_orders) < 2:
                raise MarginLifecycleBlocked("Both protective OCO legs are not visible as open orders")

            recovered = {
                **current,
                "status": "protected",
                "stage": "restart_reconciled",
                "last_reconciled_at": time.time(),
                "exchange_margin_level": margin_level,
                "exchange_open_order_count": len(oco_orders),
                "exchange_liability": next(amount for name, amount in liabilities if name == asset),
            }
            self._save(recovered)
            return dict(recovered)
        except Exception as exc:
            blocked = {
                **current,
                "status": "reconciliation_required",
                "stage": "restart_reconciliation_failed",
                "reconciliation_error_type": type(exc).__name__,
                "reconciliation_failed_at": time.time(),
            }
            self._save(blocked)
            if isinstance(exc, MarginLifecycleBlocked):
                raise
            raise MarginLifecycleBlocked(
                "Margin restart reconciliation failed; trading remains blocked"
            ) from exc
