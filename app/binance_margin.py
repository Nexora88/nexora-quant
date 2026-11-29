"""Binance Cross/Isolated Spot Margin REST primitives.

Trading calls are Mainnet-only and require the repository's existing Mainnet
approval stamp. No automatic borrowing is used: callers must explicitly
borrow/repay and reconcile every transaction.
"""
from __future__ import annotations

import math
import re
from typing import Any, Literal

from app.binance_rest import BinanceRestClient

MarginMode = Literal["cross", "isolated"]
_ASSET = re.compile(r"^[A-Z0-9]{2,20}$")
_SYMBOL = re.compile(r"^[A-Z0-9]{5,20}$")


class BinanceMarginClient:
    """Explicit Cross/Isolated Margin endpoints over the signed REST transport."""

    def __init__(
        self, client: BinanceRestClient, *, mode: MarginMode, symbol: str,
    ) -> None:
        if client.testnet:
            raise RuntimeError(
                "Binance Spot Testnet does not provide Margin SAPI; Margin requires Mainnet"
            )
        if mode not in ("cross", "isolated"):
            raise ValueError("Margin mode must be 'cross' or 'isolated'")
        normalized = str(symbol or "").upper()
        if not _SYMBOL.fullmatch(normalized):
            raise ValueError("A valid symbol is required for Margin operations")
        self.client = client
        self.mode = mode
        self.symbol = normalized

    def _scope(self) -> dict[str, str]:
        return {"isIsolated": "TRUE" if self.mode == "isolated" else "FALSE",
                **({"symbol": self.symbol} if self.mode == "isolated" else {})}

    @staticmethod
    def _asset(asset: str) -> str:
        value = str(asset or "").upper()
        if not _ASSET.fullmatch(value):
            raise ValueError("Invalid Margin asset")
        return value

    @staticmethod
    def _amount(amount: float) -> str:
        value = float(amount)
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Margin amount must be finite and positive")
        return format(value, ".12f").rstrip("0").rstrip(".")

    def account(self) -> dict[str, Any]:
        if self.mode == "cross":
            raw = self.client._request("GET", "/sapi/v1/margin/account", signed=True)
        else:
            raw = self.client._request(
                "GET", "/sapi/v1/margin/isolated/account",
                {"symbols": self.symbol}, signed=True,
            )
        if not isinstance(raw, dict):
            raise RuntimeError("Unexpected Margin account response")
        return raw

    def max_borrowable(self, asset: str) -> dict[str, Any]:
        params = {"asset": self._asset(asset)}
        if self.mode == "isolated":
            params["isolatedSymbol"] = self.symbol
        raw = self.client._request(
            "GET", "/sapi/v1/margin/maxBorrowable", params, signed=True,
        )
        if not isinstance(raw, dict):
            raise RuntimeError("Unexpected maxBorrowable response")
        amount = float(raw.get("amount") or 0)
        limit = float(raw.get("borrowLimit") or 0)
        if not all(math.isfinite(v) and v >= 0 for v in (amount, limit)):
            raise RuntimeError("Invalid Binance max-borrowable values")
        return raw

    def _require_approved_mainnet(self) -> None:
        from app.config import settings

        if settings.trading_mode != "live" or settings.binance_testnet:
            raise RuntimeError("Margin trading requires approved live Mainnet mode")
        settings.mainnet_approval_account()

    def _asset_liability(self, asset: str) -> tuple[float, bool]:
        snapshot = self.account()
        name = self._asset(asset)
        if self.mode == "cross":
            rows = snapshot.get("userAssets", [])
            enabled = bool(snapshot.get("borrowEnabled", False))
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and str(row.get("asset", "")).upper() == name:
                    debt = float(row.get("borrowed") or 0) + float(row.get("interest") or 0)
                    if not math.isfinite(debt) or debt < 0:
                        raise RuntimeError("Invalid Cross Margin liability")
                    return debt, enabled
            return 0.0, enabled
        assets = snapshot.get("assets", [])
        if not isinstance(assets, list) or len(assets) != 1:
            raise RuntimeError("Isolated Margin account snapshot is incomplete for the selected symbol")
        pair = assets[0]
        for key in ("baseAsset", "quoteAsset"):
            row = pair.get(key, {}) if isinstance(pair, dict) else {}
            if isinstance(row, dict) and str(row.get("asset", "")).upper() == name:
                debt = float(row.get("borrowed") or 0) + float(row.get("interest") or 0)
                enabled = bool(row.get("borrowEnabled", False))
                if not math.isfinite(debt) or debt < 0:
                    raise RuntimeError("Invalid Isolated Margin liability")
                return debt, enabled
        raise RuntimeError(f"{name} is not part of the selected Isolated Margin symbol")

    def borrow_repay(self, *, asset: str, amount: float, action: Literal["BORROW", "REPAY"]) -> dict[str, Any]:
        """Submit an explicit borrow or repay transaction; never auto-borrows."""
        if action not in ("BORROW", "REPAY"):
            raise ValueError("action must be BORROW or REPAY")
        normalized_asset = self._asset(asset)
        normalized_amount = float(amount)
        amount_text = self._amount(normalized_amount)
        self._require_approved_mainnet()
        liability, borrow_enabled = self._asset_liability(normalized_asset)
        if action == "BORROW":
            if not borrow_enabled:
                raise RuntimeError("Margin borrowing is disabled for this account or asset")
            maximum = float(self.max_borrowable(normalized_asset).get("amount") or 0)
            if not math.isfinite(maximum) or maximum <= 0 or normalized_amount > maximum + 1e-12:
                raise RuntimeError("Requested borrow exceeds Binance's current max-borrowable amount")
        elif normalized_amount > liability + 1e-12:
            raise RuntimeError("Repay amount exceeds the verified outstanding liability")
        params: dict[str, Any] = {
            "asset": normalized_asset,
            "amount": amount_text,
            "type": action,
            **self._scope(),
        }
        raw = self.client._request("POST", "/sapi/v1/margin/borrow-repay", params, signed=True)
        if not isinstance(raw, dict) or not raw.get("tranId"):
            raise RuntimeError("Binance did not confirm the Margin borrow/repay transaction")
        return raw

    def market_order(
        self, *, side: Literal["BUY", "SELL"], quantity: float,
        client_order_id: str, side_effect: Literal["NO_SIDE_EFFECT"] = "NO_SIDE_EFFECT",
    ) -> dict[str, Any]:
        """Place one Margin market order using existing assets only."""
        if side not in ("BUY", "SELL") or side_effect != "NO_SIDE_EFFECT":
            raise ValueError("Only BUY/SELL with NO_SIDE_EFFECT is supported")
        if not client_order_id or len(client_order_id) > 36:
            raise ValueError("A unique client_order_id of at most 36 chars is required")
        self._require_approved_mainnet()
        params = {
            "symbol": self.symbol, "side": side, "type": "MARKET",
            "quantity": self._amount(quantity), "newClientOrderId": client_order_id,
            "newOrderRespType": "FULL", "sideEffectType": "NO_SIDE_EFFECT",
            **self._scope(),
        }
        raw = self.client._request("POST", "/sapi/v1/margin/order", params, signed=True)
        if not isinstance(raw, dict) or not raw.get("orderId"):
            raise RuntimeError("Binance did not confirm the Margin order")
        return raw

    def order_by_client_id(self, client_order_id: str) -> dict[str, Any]:
        if not client_order_id:
            raise ValueError("client_order_id is required")
        raw = self.client._request(
            "GET", "/sapi/v1/margin/order",
            {"symbol": self.symbol, "origClientOrderId": client_order_id, **self._scope()},
            signed=True,
        )
        if not isinstance(raw, dict) or not raw.get("orderId"):
            raise RuntimeError("Margin order lookup returned no matching order")
        return raw

    def place_oco(
        self, *, side: Literal["BUY", "SELL"], quantity: float,
        take_profit_price: float, stop_price: float, stop_limit_price: float,
        list_client_order_id: str,
    ) -> dict[str, Any]:
        """Place exchange-hosted Margin OCO with a stop-limit protective leg."""
        values = (take_profit_price, stop_price, stop_limit_price)
        if side not in ("BUY", "SELL") or not all(math.isfinite(float(v)) and float(v) > 0 for v in values):
            raise ValueError("Invalid Margin OCO side or price")
        tp, stop, stop_limit = map(float, values)
        if side == "SELL" and not (tp > stop > stop_limit):
            raise ValueError("SELL OCO requires take-profit > stop > stop-limit")
        if side == "BUY" and not (tp < stop < stop_limit):
            raise ValueError("BUY OCO requires take-profit < stop < stop-limit")
        if not list_client_order_id or len(list_client_order_id) > 36:
            raise ValueError("A unique list client order ID of at most 36 chars is required")
        self._require_approved_mainnet()
        params = {
            "symbol": self.symbol, "side": side, "quantity": self._amount(quantity),
            "price": self._amount(take_profit_price), "stopPrice": self._amount(stop_price),
            "stopLimitPrice": self._amount(stop_limit_price), "stopLimitTimeInForce": "GTC",
            "listClientOrderId": list_client_order_id,
            "sideEffectType": "NO_SIDE_EFFECT", **self._scope(),
        }
        raw = self.client._request("POST", "/sapi/v1/margin/order/oco", params, signed=True)
        if not isinstance(raw, dict) or "orderListId" not in raw or int(raw["orderListId"]) < 0:
            raise RuntimeError("Binance did not confirm the Margin OCO list")
        return raw

    def cancel_order(self, *, order_id: int | None = None, client_order_id: str | None = None) -> dict[str, Any]:
        if order_id is None and not client_order_id:
            raise ValueError("order_id or client_order_id is required")
        self._require_approved_mainnet()
        params: dict[str, Any] = {"symbol": self.symbol, **self._scope()}
        if order_id is not None:
            params["orderId"] = int(order_id)
        if client_order_id:
            params["origClientOrderId"] = client_order_id
        return self.client._request("DELETE", "/sapi/v1/margin/order", params, signed=True)

    def cancel_oco(self, *, order_list_id: int) -> dict[str, Any]:
        if int(order_list_id) < 0:
            raise ValueError("order_list_id must be nonnegative")
        self._require_approved_mainnet()
        return self.client._request(
            "DELETE", "/sapi/v1/margin/orderList",
            {"symbol": self.symbol, "orderListId": int(order_list_id), **self._scope()},
            signed=True,
        )


    def order_list(self, *, order_list_id: int) -> dict[str, Any]:
        """Read one Margin OCO list for close/restart reconciliation."""
        if int(order_list_id) < 0:
            raise ValueError("order_list_id must be nonnegative")
        raw = self.client._request(
            "GET", "/sapi/v1/margin/orderList",
            {"symbol": self.symbol, "orderListId": int(order_list_id), **self._scope()},
            signed=True,
        )
        if not isinstance(raw, dict) or "orderListId" not in raw:
            raise RuntimeError("Margin OCO lookup returned no matching list")
        return raw

    def open_orders(self) -> list[dict[str, Any]]:
        """Return all open Margin orders for the configured symbol/scope."""
        raw = self.client._request(
            "GET", "/sapi/v1/margin/openOrders",
            {"symbol": self.symbol, **self._scope()}, signed=True,
        )
        if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
            raise RuntimeError("Unexpected Margin open-orders response")
        return raw
