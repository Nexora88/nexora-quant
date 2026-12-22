#!/usr/bin/env python3
"""Download public Binance Spot OHLCV klines with chronological integrity and SHA-256 manifests.

Public market data only. This script never reads API credentials or submits orders.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://api.binance.com"
INTERVAL_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000}
FIELDS = ("timestamp", "open", "high", "low", "close", "volume")


def _get_json(path: str, params: dict | None = None) -> object:
    url = f"{BASE_URL}{path}"
    if params:
        url += "?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "nexora-quant-research/1.0"})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 4:
                raise RuntimeError(f"Binance HTTP {exc.code} for {path}") from exc
            delay = float(exc.headers.get("Retry-After", 1 + attempt * 2))
            time.sleep(min(30.0, max(1.0, delay)))
        except (URLError, TimeoutError) as exc:
            if attempt == 4:
                raise RuntimeError(f"Binance request failed for {path}: {exc}") from exc
            time.sleep(1 + attempt * 2)
    raise RuntimeError("unreachable retry state")


def download_symbol(symbol: str, interval: str, start_ms: int, end_ms: int) -> list[list]:
    step = INTERVAL_MS[interval]
    cursor = start_ms
    rows: list[list] = []
    while cursor <= end_ms:
        batch = _get_json("/api/v3/klines", {"symbol": symbol.upper(), "interval": interval, "startTime": cursor, "endTime": end_ms, "limit": 1000})
        if not isinstance(batch, list):
            raise RuntimeError(f"Unexpected kline payload for {symbol}")
        if not batch:
            break
        for item in batch:
            if not isinstance(item, list) or len(item) < 7:
                raise RuntimeError(f"Malformed kline row for {symbol}")
            if rows and int(item[0]) <= int(rows[-1][0]):
                if int(item[0]) == int(rows[-1][0]):
                    continue
                raise RuntimeError(f"Out-of-order kline timestamp for {symbol}")
            rows.append(item)
        next_cursor = int(batch[-1][0]) + step
        if next_cursor <= cursor:
            raise RuntimeError(f"Kline pagination did not advance for {symbol}")
        cursor = next_cursor
        if len(batch) < 1000:
            break
        time.sleep(0.12)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", default=["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT", "DOGEUSDT", "AVAXUSDT", "LINKUSDT"])
    parser.add_argument("--interval", choices=sorted(INTERVAL_MS), default="5m")
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--output-dir", type=Path, default=Path("data/binance_klines_5m_180d"))
    args = parser.parse_args()
    if not 1 <= args.days <= 1500:
        parser.error("--days must be between 1 and 1500")
    symbols = sorted({s.upper() for s in args.symbols})
    if any(not s.isalnum() for s in symbols):
        parser.error("symbols must be alphanumeric Binance symbols")
    server = _get_json("/api/v3/time")
    if not isinstance(server, dict) or not isinstance(server.get("serverTime"), int):
        raise RuntimeError("Binance server time response is invalid")
    # Keep the current, still-forming candle out of the historical dataset.
    end_ms = int(server["serverTime"]) - INTERVAL_MS[args.interval] - 1
    start_ms = end_ms - args.days * 86_400_000
    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"source": "Binance Spot public REST /api/v3/klines", "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "server_time_ms": int(server["serverTime"]), "interval": args.interval, "days_requested": args.days, "start_time_ms": start_ms, "end_time_ms": end_ms, "fee_assumption_for_research": "0.10% per side unless user supplies verified account tier", "assets": {}, "limitations": ["OHLCV candles do not contain historical order-book depth or exact queue fills.", "The latest incomplete candle is excluded.", "Public candle history is not a guarantee of future profitability."]}
    for symbol in symbols:
        print(f"Downloading {symbol} {args.interval} ...", flush=True)
        rows = download_symbol(symbol, args.interval, start_ms, end_ms)
        if len(rows) < 1000:
            raise RuntimeError(f"Insufficient candles for {symbol}: {len(rows)}")
        path = args.output_dir / f"{symbol.lower()}.csv"
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(FIELDS)
            for row in rows:
                writer.writerow([int(row[0]), *[format(float(row[i]), ".12g") for i in (1, 2, 3, 4, 5)]])
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest["assets"][symbol] = {"file": path.name, "candles": len(rows), "first_open_time_ms": int(rows[0][0]), "last_open_time_ms": int(rows[-1][0]), "sha256": digest}
        print(f"  {len(rows)} candles; sha256={digest}", flush=True)
    manifest_path = args.output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Wrote {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
