"""Read-only Binance Spot Testnet connectivity and wallet verification.

This command never submits orders, borrows, repays, transfers, or withdraws.
"""
from __future__ import annotations

import os
import sys

from app.binance_rest import BinanceRestClient


def main() -> int:
    if os.getenv("BINANCE_TESTNET", "").strip().lower() != "true":
        print("ERROR: BINANCE_TESTNET must be exactly 'true'.", file=sys.stderr)
        return 2
    if os.getenv("TRADING_MODE", "").strip().lower() != "paper":
        print("ERROR: account verification must run with TRADING_MODE=paper.", file=sys.stderr)
        return 2

    key = os.getenv("BINANCE_API_KEY", "")
    secret = os.getenv("BINANCE_API_SECRET", "")
    if not key or not secret:
        print("ERROR: dedicated Spot Testnet Actions secrets are missing.", file=sys.stderr)
        return 2

    client = BinanceRestClient(api_key=key, api_secret=secret, testnet=True)
    if not client.testnet or client.base != "https://testnet.binance.vision":
        print("ERROR: refusing a non-Testnet endpoint.", file=sys.stderr)
        return 2

    client.ping()
    account = client.account()
    if not isinstance(account, dict) or not isinstance(account.get("balances"), list):
        print("ERROR: Binance returned an unexpected account payload.", file=sys.stderr)
        return 1

    print("BINANCE_SPOT_TESTNET_CONNECTION=verified")
    print(f"ACCOUNT_CAN_TRADE={bool(account.get('canTrade', False))}")
    print("BALANCES (exchange-reported; free / locked):")
    found = False
    for item in account["balances"]:
        if not isinstance(item, dict):
            continue
        asset = str(item.get("asset") or "").upper()
        free = float(item.get("free") or 0)
        locked = float(item.get("locked") or 0)
        if not asset or free == 0 and locked == 0:
            continue
        found = True
        print(f"{asset}: {free:.12g} free / {locked:.12g} locked")
    if not found:
        print("No non-zero asset balances returned.")
    print("READ_ONLY_CHECK_COMPLETE=true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
