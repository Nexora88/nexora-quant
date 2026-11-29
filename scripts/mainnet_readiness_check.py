"""Read-only Mainnet readiness audit. This command never submits or cancels orders."""
from __future__ import annotations

import math
import os

from app.binance_rest import BinanceRestClient
from app.config import Settings


def _free_balance(account: dict, asset: str) -> float:
    rows = account.get("balances")
    if not isinstance(rows, list):
        raise RuntimeError("account_balances_unavailable")
    matches = [row for row in rows if str(row.get("asset", "")).upper() == asset.upper()]
    if len(matches) != 1:
        raise RuntimeError(f"account_balance_row_invalid:{asset}")
    free = float(matches[0].get("free") or 0)
    locked = float(matches[0].get("locked") or 0)
    if not math.isfinite(free) or not math.isfinite(locked) or free < 0 or locked < 0:
        raise RuntimeError(f"account_balance_invalid:{asset}")
    return free


def audit(
    client: BinanceRestClient, *, symbol: str, fee_rate: float, stop_loss_pct: float,
    expected_account_uid: int | None = None,
) -> list[str]:
    """Return sanitized blockers; the caller prints no balances, UID, or credentials."""
    blockers: list[str] = []
    if client.testnet:
        return ["wrong_network_not_mainnet"]
    if not symbol or not symbol.isascii() or not symbol.isalnum():
        return ["invalid_symbol"]
    if not math.isfinite(fee_rate) or fee_rate <= 0 or fee_rate >= 0.1:
        return ["invalid_fee_assumption"]
    if not math.isfinite(stop_loss_pct) or not 0 < stop_loss_pct < 50:
        return ["invalid_stop_loss_assumption"]

    restrictions = client.api_restrictions()
    required_flags = {
        "enableReading": True,
        "enableSpotAndMarginTrading": True,
        "enableWithdrawals": False,
        "enableMargin": False,
        "enableFutures": False,
        "enableInternalTransfer": False,
        "permitsUniversalTransfer": False,
        "enablePortfolioMarginTrading": False,
        "enableVanillaOptions": False,
        "enableFixApiTrade": False,
        "ipRestrict": True,
    }
    for name, expected in required_flags.items():
        if restrictions.get(name) is not expected:
            blockers.append(f"api_permission_mismatch:{name}")

    account = client.account()
    if expected_account_uid is None or type(expected_account_uid) is not int or expected_account_uid <= 0:
        blockers.append("expected_account_uid_missing_or_invalid")
    elif type(account.get("uid")) is not int or account.get("uid") != expected_account_uid:
        blockers.append("account_uid_mismatch_or_unavailable")
    if account.get("canTrade") is not True:
        blockers.append("spot_trading_not_enabled")
    balances = account.get("balances")
    if not isinstance(balances, list):
        blockers.append("account_balances_unavailable")
        balances = []

    info = client.exchange_info_symbol(symbol)
    if info.get("status") != "TRADING":
        blockers.append("symbol_not_trading")
    # Binance exchangeInfo has returned both the legacy flat "permissions"
    # field and the newer nested "permissionSets" representation. Accept only
    # an explicit SPOT grant in either schema; missing/unknown data still blocks.
    permissions = info.get("permissions")
    permission_sets = info.get("permissionSets")
    has_spot_permission = (
        isinstance(permissions, list) and "SPOT" in permissions
    ) or (
        isinstance(permission_sets, list)
        and any(isinstance(group, list) and "SPOT" in group for group in permission_sets)
    )
    if not has_spot_permission:
        blockers.append("symbol_spot_permission_missing")

    filters = info.get("filters")
    if not isinstance(filters, list):
        raise RuntimeError("symbol_filters_unavailable")
    min_notional = None
    for row in filters:
        if row.get("filterType") in {"NOTIONAL", "MIN_NOTIONAL"}:
            raw = row.get("minNotional")
            if raw is not None:
                value = float(raw)
                if math.isfinite(value) and value > 0:
                    min_notional = value if min_notional is None else max(min_notional, value)
    if min_notional is None:
        blockers.append("exchange_min_notional_unavailable")

    base = str(info.get("baseAsset", "")).upper()
    quote = str(info.get("quoteAsset", "")).upper()
    if not base or not quote or base == quote:
        blockers.append("symbol_assets_invalid")
    else:
        for asset in (base, quote):
            rows = [row for row in balances if str(row.get("asset", "")).upper() == asset]
            if len(rows) != 1:
                blockers.append(f"account_balance_row_invalid:{asset}")
                continue
            raw_free = rows[0].get("free") or 0
            raw_locked = rows[0].get("locked") or 0
            if isinstance(raw_free, bool) or isinstance(raw_locked, bool):
                blockers.append(f"account_balance_invalid:{asset}")
                continue
            free = float(raw_free)
            locked = float(raw_locked)
            if not math.isfinite(free) or not math.isfinite(locked) or min(free, locked) < 0:
                blockers.append(f"account_balance_invalid:{asset}")
            if asset == base and free + locked > 1e-12:
                blockers.append("existing_base_position_requires_reconciliation")
            if asset == quote and min_notional is not None:
                # Leave enough quote for both-side fees and a stop-distance reserve.
                stop_factor = 1.0 - stop_loss_pct / 100.0
                required = min_notional / stop_factor * (1.0 + 2.0 * fee_rate + 0.005)
                if free < required:
                    blockers.append("free_quote_below_minimum_protected_entry")

    # This is a dedicated-account check: any outstanding order on any symbol
    # is treated as an unresolved external activity and blocks readiness.
    if client.open_orders():
        blockers.append("open_orders_present")
    if client.open_order_lists():
        blockers.append("open_order_lists_present")
    return sorted(set(blockers))


def main() -> int:
    settings = Settings()
    if not settings.binance_api_key or not settings.binance_api_secret:
        print("MAINNET_READINESS_FAIL: bot DPAPI credentials unavailable")
        return 1
    if settings.binance_testnet:
        print("MAINNET_READINESS_FAIL: BINANCE_TESTNET must be false for this read-only audit")
        return 1
    expected_uid_raw = os.getenv("NEXORA_EXPECTED_BINANCE_UID", "").strip()
    try:
        expected_uid = int(expected_uid_raw) if expected_uid_raw else None
    except ValueError:
        expected_uid = None
    client = BinanceRestClient(
        api_key=settings.binance_api_key,
        api_secret=settings.binance_api_secret,
        testnet=False,
    )
    try:
        blockers = audit(
            client,
            symbol=settings.symbol,
            fee_rate=settings.effective_fee_rate(),
            stop_loss_pct=settings.stop_loss_pct,
            expected_account_uid=expected_uid,
        )
    except Exception as exc:
        print(f"MAINNET_READINESS_FAIL: read-only exchange audit failed ({type(exc).__name__})")
        return 1
    if blockers:
        print("MAINNET_READINESS_BLOCKED")
        for item in blockers:
            print(f" - {item}")
        print("No order, cancellation, transfer, borrow, or repayment was submitted.")
        return 1
    print("MAINNET_READINESS_READ_ONLY_PASS")
    print("Expected Binance account UID, API restrictions, Spot account, symbol filters, free quote reserve and empty order state verified.")
    print("No balance amounts, account identifiers, or credentials were logged.")
    print("READ-ONLY: no order, cancellation, transfer, borrow, or repayment was submitted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
