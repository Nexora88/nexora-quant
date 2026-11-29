"""Read-only exchange account snapshots for the dashboard.

No order, borrow, repay, transfer, or withdrawal operation is performed here.
"""
from __future__ import annotations

from typing import Any

from app.config import settings
from app.binance_rest import BinanceRestClient


def _asset_rows(items: Any) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    if not isinstance(items, list):
        return rows
    for item in items:
        if not isinstance(item, dict):
            continue
        asset = str(item.get("asset") or "").upper()
        if not asset:
            continue
        free = str(item.get("free") or "0")
        locked = str(item.get("locked") or "0")
        if float(free or 0) == 0 and float(locked or 0) == 0:
            continue
        rows.append({"asset": asset, "free": free, "locked": locked})
    return rows


def account_snapshot() -> dict[str, Any]:
    """Return real exchange balances; fail closed and never substitute configured capital."""
    if settings.trading_mode != "live":
        return {"configured": False, "source": "exchange", "reason": "live_mode_required"}
    if not settings.binance_api_key or not settings.binance_api_secret:
        return {"configured": False, "source": "exchange", "reason": "api_credentials_missing"}

    client = BinanceRestClient(
        api_key=settings.binance_api_key,
        api_secret=settings.binance_api_secret,
        testnet=settings.binance_testnet,
    )
    spot = client.account()
    result: dict[str, Any] = {
        "configured": True,
        "source": "binance_testnet" if settings.binance_testnet else "binance_mainnet",
        "spot": {
            "can_trade": bool(spot.get("canTrade", False)),
            "balances": _asset_rows(spot.get("balances", [])),
        },
        "margin": {
            "available": False,
            "reason": "margin_account_not_checked",
        },
    }

    # Binance Spot Testnet does not provide a dependable Margin account surface.
    # Do not silently report testnet Spot balances as Margin balances.
    if settings.binance_testnet:
        result["margin"] = {
            "available": False,
            "reason": "margin_account_unavailable_on_spot_testnet",
        }
        return result

    try:
        cross = client._request("GET", "/sapi/v1/margin/account", signed=True)
        user_assets = cross.get("userAssets", []) if isinstance(cross, dict) else []
        margin_assets = []
        for item in user_assets:
            if not isinstance(item, dict):
                continue
            asset = str(item.get("asset") or "").upper()
            if not asset:
                continue
            margin_assets.append({
                "asset": asset,
                "free": str(item.get("free") or "0"),
                "locked": str(item.get("locked") or "0"),
                "borrowed": str(item.get("borrowed") or "0"),
                "interest": str(item.get("interest") or "0"),
                "net_asset": str(item.get("netAsset") or "0"),
            })
        result["margin"] = {
            "available": True,
            "trade_enabled": bool(cross.get("tradeEnabled", False)),
            "borrow_enabled": bool(cross.get("borrowEnabled", False)),
            "margin_level": str(cross.get("marginLevel") or ""),
            "total_asset_btc": str(cross.get("totalAssetOfBtc") or "0"),
            "total_liability_btc": str(cross.get("totalLiabilityOfBtc") or "0"),
            "assets": margin_assets,
        }
    except Exception as exc:
        result["margin"] = {
            "available": False,
            "reason": "cross_margin_account_unavailable",
            "error_type": type(exc).__name__,
        }

    # Isolated Margin is a separate account and is queried independently.
    # A missing/disabled isolated account must not invalidate the Spot snapshot.
    try:
        isolated = client._request(
            "GET",
            "/sapi/v1/margin/isolated/account",
            {"symbols": settings.symbol.upper()},
            signed=True,
        )
        isolated_assets = []
        for item in isolated.get("assets", []) if isinstance(isolated, dict) else []:
            if not isinstance(item, dict):
                continue
            isolated_assets.append({
                "symbol": str(item.get("symbol") or ""),
                "margin_level": str(item.get("marginLevel") or ""),
                "base_asset": item.get("baseAsset", {}),
                "quote_asset": item.get("quoteAsset", {}),
            })
        result["isolated_margin"] = {
            "available": True,
            "assets": isolated_assets,
        }
    except Exception as exc:
        result["isolated_margin"] = {
            "available": False,
            "reason": "isolated_margin_account_unavailable",
            "error_type": type(exc).__name__,
        }
    return result
