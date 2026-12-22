import hashlib
import json
import math

import pytest

from scripts.evaluate_cost_sensitivity import COST_PROFILES, finite_json, summarize, verify_manifest


def test_cost_profiles_encode_round_trip_friction_stress():
    round_trip_bps = {
        name: 2 * (costs["fee_rate"] * 10_000 + costs["slippage_bps"])
        for name, costs in COST_PROFILES.items()
    }
    assert round_trip_bps["baseline"] == pytest.approx(30.0)
    assert round_trip_bps["stressed"] == pytest.approx(50.0)
    assert round_trip_bps["severe"] == pytest.approx(80.0)


def test_summarize_pools_closed_trades_and_keeps_no_trade_windows():
    report = {
        "assets": {
            "BTCUSDT": {
                "windows": [
                    {"test_result": {
                        "net_return_pct": 0.2,
                        "max_drawdown_pct": 0.1,
                        "trade_returns_pct": [0.3, -0.1],
                        "open_position_at_end": False,
                    }},
                    {"test_result": {
                        "net_return_pct": 0.0,
                        "max_drawdown_pct": 0.0,
                        "trade_returns_pct": [],
                        "open_position_at_end": False,
                    }},
                ]
            },
            "ETHUSDT": {
                "windows": [
                    {"test_result": {
                        "net_return_pct": -0.4,
                        "max_drawdown_pct": 0.5,
                        "trade_returns_pct": [-0.2],
                        "open_position_at_end": True,
                    }}
                ]
            },
        }
    }
    result = summarize(report)
    assert result["asset_count"] == 2
    assert result["oos_windows"] == 3
    assert result["closed_round_trips"] == 3
    assert result["no_trade_windows"] == 1
    assert result["open_positions_at_window_end"] == 1
    assert result["trade_win_rate_pct"] == pytest.approx(100 / 3)
    assert result["mean_net_trade_expectancy_pct"] == pytest.approx(0.0)
    assert result["pooled_trade_profit_factor"] == pytest.approx(0.3 / 0.3)


def test_verify_manifest_rejects_changed_market_data(tmp_path):
    csv_file = tmp_path / "btcusdt.csv"
    csv_file.write_text("timestamp,open,high,low,close,volume\n1,1,1,1,1,1\n", encoding="utf-8")
    digest = hashlib.sha256(csv_file.read_bytes()).hexdigest()
    (tmp_path / "manifest.json").write_text(
        json.dumps({"assets": {"BTCUSDT": {"sha256": digest}}}),
        encoding="utf-8",
    )
    assert verify_manifest(tmp_path, [csv_file])["assets"]["BTCUSDT"]["sha256"] == digest

    csv_file.write_text(csv_file.read_text(encoding="utf-8") + "2,2,2,2,2,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_manifest(tmp_path, [csv_file])


def test_non_finite_metrics_are_normalized_for_strict_json():
    value = {"positive": 1.25, "no_losses_profit_factor": math.inf, "nested": [math.nan]}
    normalized = finite_json(value)
    assert normalized == {"positive": 1.25, "no_losses_profit_factor": None, "nested": [None]}
    assert json.dumps(normalized, allow_nan=False)
