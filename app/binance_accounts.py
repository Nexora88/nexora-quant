"""Read-only Binance account snapshots for Spot and Spot Margin.

This module never submits orders, borrows funds, or repays liabilities.
Margin account data is available only from Binance Mainnet; Spot Testnet does
not provide the SAPI margin account endpoints.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.binance_rest import BinanceRestClient


def _number(value: Any) -> float:
    result = float(value or 0)
    if result < 0:
        raise RuntimeError("Binance returned a negative account amount")
    return result


def spot_account_snapshot(client: BinanceRestClient) -> dict[str, Any]:
    """Return non-zero Spot balances as reported by the authenticated account."""
    raw = client.account()
    balances = []
    for item in raw.get("balances", []):
        free = _number(item.get("free"))
        locked = _number(item.get("locked"))
        if free or locked:
            balances.append({
                "asset": str(item.get("asset", "")).upper(),
                "free": free,
                "locked": locked,
                "total": free + locked,
            })
    return {
        "account_type": "spot",
        "can_trade": bool(raw.get("canTrade", False)),
        "balances": balances,
        "source": "binance_signed_account",
    }


def margin_account_snapshot(client: BinanceRestClient) -> dict[str, Any]:
    """Return cross-margin liabilities and assets; read-only, no borrowing."""
    if client.testnet:
        return {
            "account_type": "cross_margin",
            "available": False,
            "reason": "Binance Spot Testnet does not expose the Margin SAPI account endpoint.",
            "balances": [],
        }
    raw = client._request("GET", "/sapi/v1/margin/account", signed=True)
    balances = []
    for item in raw.get("userAssets", []):
        free = _number(item.get("free"))
        locked = _number(item.get("locked"))
        borrowed = _number(item.get("borrowed"))
        interest = _number(item.get("interest"))
        net_raw = float(item.get("netAsset") or 0)
        if any((free, locked, borrowed, interest, net_raw)):
            balances.append({
                "asset": str(item.get("asset", "")).upper(),
                "free": free,
                "locked": locked,
                "borrowed": borrowed,
                "interest": interest,
                "net_asset": net_raw,
            })
    return {
        "account_type": "cross_margin",
        "available": True,
        "trade_enabled": bool(raw.get("tradeEnabled", False)),
        "borrow_enabled": bool(raw.get("borrowEnabled", False)),
        "transfer_enabled": bool(raw.get("transferEnabled", False)),
        "margin_level": raw.get("marginLevel"),
        "total_asset_of_btc": raw.get("totalAssetOfBtc"),
        "total_liability_of_btc": raw.get("totalLiabilityOfBtc"),
        "total_net_asset_of_btc": raw.get("totalNetAssetOfBtc"),
        "balances": balances,
        "source": "binance_signed_margin_account",
    }


def account_snapshot(client: BinanceRestClient) -> dict[str, Any]:
    spot = spot_account_snapshot(client)
    try:
        margin = margin_account_snapshot(client)
    except Exception as exc:
        # Keep independently verified Spot data available if Margin SAPI is
        # disabled for this account or temporarily unavailable.
        margin = {
            "account_type": "cross_margin",
            "available": False,
            "reason": "Margin account data could not be verified.",
            "error_type": type(exc).__name__,
            "balances": [],
        }
    return {
        "environment": "spot_testnet" if client.testnet else "mainnet",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "spot": spot,
        "cross_margin": margin,
    }
