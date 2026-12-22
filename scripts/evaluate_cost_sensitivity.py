#!/usr/bin/env python3
"""Evaluate historical OOS performance under a fixed execution-cost stress matrix.

This is a per-asset walk-forward diagnostic. It is not a synchronized
cross-sectional portfolio backtest and does not model historical L2 queue fills.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.backtesting import BacktestConfig, load_ohlcv_csv, validate_multiple_assets
from scripts.evaluate_profitability import CANDIDATES


COST_PROFILES = {
    "optimistic_diagnostic": {"fee_rate": 0.0004, "slippage_bps": 2.0, "latency_bars": 0},
    "baseline": {"fee_rate": 0.0010, "slippage_bps": 5.0, "latency_bars": 1},
    "stressed": {"fee_rate": 0.0015, "slippage_bps": 10.0, "latency_bars": 1},
    "severe": {"fee_rate": 0.0020, "slippage_bps": 20.0, "latency_bars": 2},
}


def verify_manifest(data_dir: Path, files: list[Path]) -> dict | None:
    manifest_path = data_dir / "manifest.json"
    if not manifest_path.exists():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets = manifest.get("assets")
    if not isinstance(assets, dict):
        raise ValueError("manifest assets must be an object")
    for path in files:
        symbol = path.stem.upper()
        row = assets.get(symbol)
        if not isinstance(row, dict) or not isinstance(row.get("sha256"), str):
            raise ValueError(f"manifest missing SHA-256 for {symbol}")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != row["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {symbol}: dataset changed after download")
    return manifest


def summarize(report: dict) -> dict:
    trade_returns: list[float] = []
    window_returns: list[float] = []
    drawdowns: list[float] = []
    no_trade_windows = 0
    total_windows = 0
    open_positions_at_window_end = 0

    for asset in report["assets"].values():
        for window in asset["windows"]:
            result = window["test_result"]
            total_windows += 1
            window_returns.append(float(result["net_return_pct"]))
            drawdowns.append(float(result["max_drawdown_pct"]))
            returns = [float(value) for value in result.get("trade_returns_pct", [])]
            if not returns:
                no_trade_windows += 1
            trade_returns.extend(returns)
            open_positions_at_window_end += int(bool(result.get("open_position_at_end")))

    wins = [value for value in trade_returns if value > 0]
    losses = [-value for value in trade_returns if value < 0]
    ordered = sorted(trade_returns)
    tail_count = max(1, math.ceil(len(ordered) * 0.05)) if ordered else 0
    return {
        "asset_count": len(report["assets"]),
        "oos_windows": total_windows,
        "closed_round_trips": len(trade_returns),
        "no_trade_windows": no_trade_windows,
        "open_positions_at_window_end": open_positions_at_window_end,
        "positive_oos_window_fraction": (
            sum(value > 0 for value in window_returns) / total_windows if total_windows else None
        ),
        "mean_oos_return_pct": mean(window_returns) if window_returns else None,
        "worst_oos_return_pct": min(window_returns) if window_returns else None,
        "worst_window_max_drawdown_pct": max(drawdowns) if drawdowns else None,
        "trade_win_rate_pct": 100.0 * len(wins) / len(trade_returns) if trade_returns else None,
        "mean_net_trade_expectancy_pct": mean(trade_returns) if trade_returns else None,
        "pooled_trade_profit_factor": sum(wins) / sum(losses) if losses else None,
        "mean_worst_5pct_trade_return_pct": mean(ordered[:tail_count]) if ordered else None,
    }


def finite_json(value):
    """Replace non-standard JSON NaN/Infinity metrics with null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: finite_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [finite_json(item) for item in value]
    if isinstance(value, tuple):
        return [finite_json(item) for item in value]
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("cost-sensitivity-report.json"))
    parser.add_argument("--train-bars", type=int, default=10_000)
    parser.add_argument("--test-bars", type=int, default=13_000)
    parser.add_argument("--annualization-periods", type=int, default=105_120,
                        help="bars per year for 5-minute candles")
    args = parser.parse_args()

    files = sorted(args.data_dir.glob("*.csv"))
    if len(files) < 2:
        parser.error("at least two separate asset CSV files are required")
    if args.train_bars < 100 or args.test_bars < 20:
        parser.error("train-bars must be >= 100 and test-bars >= 20")
    datasets = {path.stem.upper(): load_ohlcv_csv(path) for path in files}
    required = args.train_bars + args.test_bars * 3
    short = {symbol: len(rows) for symbol, rows in datasets.items() if len(rows) < required}
    if short:
        parser.error(f"need three non-overlapping OOS windows ({required} candles): {short}")
    manifest = verify_manifest(args.data_dir, files)

    results = {}
    for name, costs in COST_PROFILES.items():
        config = BacktestConfig(
            fee_rate=costs["fee_rate"],
            slippage_bps=costs["slippage_bps"],
            latency_bars=costs["latency_bars"],
            annualization_periods=args.annualization_periods,
            min_train_bars=min(100, args.train_bars),
        ).validate()
        validation = validate_multiple_assets(
            datasets, CANDIDATES,
            train_bars=args.train_bars,
            test_bars=args.test_bars,
            config=config,
        )
        results[name] = {
            "cost_assumptions": costs,
            "summary": summarize(validation),
            "per_asset_walk_forward": validation,
        }
        print(
            f"{name}: trades={results[name]['summary']['closed_round_trips']} "
            f"expectancy={results[name]['summary']['mean_net_trade_expectancy_pct']} "
            f"worst_window={results[name]['summary']['worst_oos_return_pct']}",
            flush=True,
        )

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "method": "independent per-asset chronological walk-forward; each cost profile reselects candidates on training only",
        "limitations": [
            "This is not a synchronized cross-sectional shared-cash portfolio simulation.",
            "OHLCV does not reconstruct L2 depth, queue position, partial passive fills, or market impact.",
            "The same supplied assets may contain survivorship bias.",
            "No-trade windows are retained and are not counted as wins.",
        ],
        "source_manifest": manifest,
        "cost_profiles": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(finite_json(output), indent=2, sort_keys=True, allow_nan=False),
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
