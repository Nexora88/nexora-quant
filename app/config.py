"""Validated environment configuration.

  TRADING_MODE=paper | live
  AUTONOMOUS_MODE=true — self-decide; soft filters
  COMPOUND_FRACTION — redeploy free cash (small wins stack)
  MIN_REWARD_RISK_RATIO — require TP/SL asymmetry for expectancy
  UNIVERSE_AUTO — screen majors; DEPTH_TOP_N depth streams
  STARTING_CASH_USDT — paper bankroll (env wins; default 100)
  USE_ATR_TARGETS / RISK_PER_TRADE_PCT — dynamic size + stops
  ENTRY_MIN_SCORE default 0.20 — paper-learnable, not frozen
  MIN_HOLD_SECONDS / MAX_HOLD_SECONDS / MAX_TRADES_PER_HOUR / MAX_DAILY_FEE — anti-churn + time stop
  PAPER_SOFT_GATES — paper-only edge ceiling relax (never on live)
  PREFER_MAKER — post-only LIMIT_MAKER entry when True (live+paper)
  Scalp defaults: TP 0.55 / SL 0.18, BNB fee discount, wick stop confirmations
"""
from dataclasses import dataclass, fields
import json
import math
import os
from pathlib import Path
import warnings

from dotenv import load_dotenv

from app.live_approval import read_mainnet_approval
from app.windows_secret_store import apply_windows_binance_credentials

load_dotenv()
apply_windows_binance_credentials()


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    try:
        return default if raw is None else float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be numeric") from exc


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _min_edge_over_fees() -> float:
    """Keep legacy paper .env files bootable without weakening the edge gate."""
    configured = _float("MIN_EDGE_OVER_FEES", 2.0)
    if configured < 2.0:
        warnings.warn(
            "MIN_EDGE_OVER_FEES was below the safety floor; using 2.0. "
            "Update your .env to MIN_EDGE_OVER_FEES=2.0 or higher.",
            RuntimeWarning,
            stacklevel=2,
        )
        return 2.0
    return configured


def _optional_float(name: str) -> float | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be numeric") from exc
    return value if value > 0 else None


@dataclass(frozen=True, slots=True)
class Settings:
    symbol: str = os.getenv("SYMBOL", "btcusdt").lower()
    symbols_raw: str = os.getenv("SYMBOLS", "")
    universe_auto: bool = _bool("UNIVERSE_AUTO", True)
    depth_top_n: int = int(os.getenv("DEPTH_TOP_N", "5"))
    universe_min_quote_volume: float = _float("UNIVERSE_MIN_QUOTE_VOLUME", 5_000_000.0)
    market_history_enabled: bool = _bool("MARKET_HISTORY_ENABLED", False)
    history_max_pending: int = int(os.getenv("HISTORY_MAX_PENDING", "1000"))
    trading_mode: str = os.getenv("TRADING_MODE", "paper").lower()
    starting_cash_usdt: float = _float("STARTING_CASH_USDT", 100.0)
    order_size_usdt: float = _float("ORDER_SIZE_USDT", 15.0)
    fee_rate: float = _float("FEE_RATE", 0.001)
    fee_vip_level: int = int(os.getenv("FEE_VIP_LEVEL", "0"))
    fee_use_bnb_discount: bool = _bool("FEE_USE_BNB_DISCOUNT", False)
    stop_stress_multiplier: float = _float("STOP_STRESS_MULTIPLIER", 2.5)
    stop_tail_bps: float = _float("STOP_TAIL_BPS", 8.0)
    max_order_size_usdt: float = _float("MAX_ORDER_SIZE_USDT", 25.0)
    max_daily_loss_usdt: float = _float("MAX_DAILY_LOSS_USDT", 2.0)
    max_consecutive_losses: int = int(os.getenv("MAX_CONSECUTIVE_LOSSES", "4"))
    max_spread_bps: float = _float("MAX_SPREAD_BPS", 22.0)
    max_data_age_seconds: float = _float("MAX_DATA_AGE_SECONDS", 8.0)
    imbalance_threshold: float = _float("IMBALANCE_THRESHOLD", 0.55)
    take_profit_pct: float = _float("TAKE_PROFIT_PCT", 0.55)
    stop_loss_pct: float = _float("STOP_LOSS_PCT", 0.18)
    trailing_stop_pct: float = _float("TRAILING_STOP_PCT", 0.12)
    min_reward_risk_ratio: float = _float("MIN_REWARD_RISK_RATIO", 2.0)
    entry_min_score: float = _float("ENTRY_MIN_SCORE", 0.20)
    signal_confirmations: int = int(os.getenv("SIGNAL_CONFIRMATIONS", "1"))
    target_price: float | None = _optional_float("TARGET_PRICE")
    target_equity_usdt: float | None = _optional_float("TARGET_EQUITY_USDT")
    simulated_slippage_bps: float = _float("SIMULATED_SLIPPAGE_BPS", 2.0)
    simulated_latency_ms: int = int(os.getenv("SIMULATED_LATENCY_MS", "50"))
    simulated_partial_fill_probability: float = _float("SIMULATED_PARTIAL_FILL_PROBABILITY", 0.0)
    simulation_seed: int = int(os.getenv("SIMULATION_SEED", "0"))
    store_path: str = (
        os.getenv(
            "LIVE_DB_PATH",
            "data/live-testnet.sqlite3" if _bool("BINANCE_TESTNET", True) else "data/live.sqlite3",
        )
        if os.getenv("TRADING_MODE", "paper").strip().lower() == "live"
        else os.getenv("PAPER_DB_PATH", "data/paper.sqlite3")
    )
    market_history_path: str = os.getenv("MARKET_HISTORY_PATH", "data/market-history.jsonl.gz")
    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()
    # Mainnet aliases allow a Windows DPAPI launcher or GitHub Actions to inject
    # the dedicated Mainnet secrets without changing the Testnet variable names.
    binance_api_key: str = os.getenv("BINANCE_API_KEY", os.getenv("BINANCE_MAINNET_API_KEY", ""))
    binance_api_secret: str = os.getenv("BINANCE_API_SECRET", os.getenv("BINANCE_MAINNET_API_SECRET", ""))
    binance_testnet: bool = _bool("BINANCE_TESTNET", True)
    live_confirm: str = os.getenv("LIVE_CONFIRM", "")
    autonomous_mode: bool = _bool("AUTONOMOUS_MODE", True)
    autonomous_symbol: bool = _bool("AUTONOMOUS_SYMBOL", True)
    compound_fraction: float = _float("COMPOUND_FRACTION", 0.50)
    use_atr_targets: bool = _bool("USE_ATR_TARGETS", True)
    wick_stop_confirmations: int = int(os.getenv("WICK_STOP_CONFIRMATIONS", "2"))
    min_edge_over_fees: float = _min_edge_over_fees()
    min_hold_seconds: float = _float("MIN_HOLD_SECONDS", 20.0)
    max_trades_per_hour: int = int(os.getenv("MAX_TRADES_PER_HOUR", "8"))
    max_daily_fee_usdt: float = _float("MAX_DAILY_FEE_USDT", 0.75)
    entry_cooldown_seconds: float = _float("ENTRY_COOLDOWN_SECONDS", 45.0)
    max_hold_seconds: float = _float("MAX_HOLD_SECONDS", 900.0)
    risk_per_trade_pct: float = _float("RISK_PER_TRADE_PCT", 0.35)
    max_concurrent_positions: int = int(os.getenv("MAX_CONCURRENT_POSITIONS", "1"))
    vol_target_enabled: bool = _bool("VOL_TARGET_ENABLED", True)
    min_order_usdt: float = _float("MIN_ORDER_USDT", 5.0)
    paper_soft_gates: bool = _bool("PAPER_SOFT_GATES", False)
    prefer_maker: bool = _bool("PREFER_MAKER", False)
    maker_wait_seconds: float = float(os.getenv("MAKER_WAIT_SECONDS", "8") or 8)
    impact_coefficient: float = _float("IMPACT_COEFFICIENT", 0.1)
    features_db_path: str = os.getenv("FEATURES_DB_PATH", "data/features.sqlite3")
    cors_origins: str = os.getenv("CORS_ORIGINS", "")
    jwt_secret: str = os.getenv("NEXORA_JWT_SECRET", "")
    jwt_ttl_seconds: int = int(os.getenv("NEXORA_JWT_TTL_SECONDS", "86400"))
    host: str = os.getenv("HOST", "0.0.0.0")  # nosec B104: configurable service bind address
    port: int = int(os.getenv("PORT", "8000"))

    def approval_profile(self) -> dict:
        """The effective non-secret policy, generated without a client or trading access."""
        excluded = {"binance_api_key", "binance_api_secret", "jwt_secret", "live_confirm"}
        profile = {field.name: getattr(self, field.name) for field in fields(self) if field.name not in excluded}
        profile["effective_fee_rate"] = self.effective_fee_rate()
        profile["runtime"] = {
            "account_id": os.getenv("ACCOUNT_ID", "live-main"),
            "dual_account_db_path": str(Path(os.getenv("DUAL_ACCOUNT_DB_PATH", "data/dual-account.sqlite3")).resolve()),
            "learner_frozen": _bool("LEARNER_FROZEN"),
            "learner_min_trades": int(os.getenv("LEARNER_MIN_TRADES", "25")),
            "reconciliation_interval_seconds": _float("RECONCILIATION_INTERVAL_SECONDS", 30.0),
            "reconciliation_history_interval_seconds": _float("RECONCILIATION_HISTORY_INTERVAL_SECONDS", 300.0),
        }
        profile["store_path"] = str(Path(self.store_path).resolve())
        return profile

    def mainnet_approval_account(self) -> str:
        return read_mainnet_approval(
            Path(os.getenv("GO_LIVE_STAMP_PATH", "data/GO_LIVE_OK")),
            root=Path(__file__).resolve().parents[1], profile=self.approval_profile(),
        )

    def _validate_policy(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"{field.name} must be finite")
        if self.trading_mode not in ("paper", "live"):
            raise ValueError("TRADING_MODE must be 'paper' or 'live'.")
        if not self.symbol or not self.symbol.isalnum():
            raise ValueError("SYMBOL must be alphanumeric, e.g. btcusdt.")
        if self.starting_cash_usdt <= 0 or self.order_size_usdt <= 0:
            raise ValueError("Starting cash and order size must be positive.")
        if self.order_size_usdt > self.max_order_size_usdt:
            raise ValueError("ORDER_SIZE_USDT cannot exceed MAX_ORDER_SIZE_USDT.")
        if not 0 <= self.fee_rate < 0.1:
            raise ValueError("FEE_RATE must be between 0 and 0.1.")
        if not 0 <= self.fee_vip_level <= 9:
            raise ValueError("FEE_VIP_LEVEL must be in 0..9.")
        if self.stop_stress_multiplier < 1.0:
            raise ValueError("STOP_STRESS_MULTIPLIER must be >= 1.")
        if self.stop_tail_bps < 0:
            raise ValueError("STOP_TAIL_BPS cannot be negative.")
        if min(
            self.max_order_size_usdt,
            self.max_daily_loss_usdt,
            self.max_spread_bps,
            self.max_data_age_seconds,
            self.take_profit_pct,
            self.stop_loss_pct,
        ) <= 0:
            raise ValueError("Risk limits and TP/SL percentages must be positive.")
        if self.trailing_stop_pct < 0:
            raise ValueError("TRAILING_STOP_PCT cannot be negative.")
        if self.max_consecutive_losses < 1 or self.signal_confirmations < 1:
            raise ValueError("Loss and signal confirmation counts must be at least 1.")
        if self.simulated_latency_ms < 0 or self.simulated_slippage_bps < 0:
            raise ValueError("Simulated latency and slippage cannot be negative.")
        if not 0 <= self.simulated_partial_fill_probability <= 1:
            raise ValueError("SIMULATED_PARTIAL_FILL_PROBABILITY must be in [0, 1].")
        if not 0.5 < self.imbalance_threshold <= 1:
            raise ValueError("IMBALANCE_THRESHOLD must be in (0.5, 1].")
        if self.impact_coefficient < 0:
            raise ValueError("IMPACT_COEFFICIENT cannot be negative.")
        if not 0 < self.entry_min_score <= 1:
            raise ValueError("ENTRY_MIN_SCORE must be in (0, 1].")
        if not 0 < self.compound_fraction <= 1:
            raise ValueError("COMPOUND_FRACTION must be in (0, 1].")
        if self.min_order_usdt <= 0:
            raise ValueError("MIN_ORDER_USDT must be positive.")
        if self.min_order_usdt > self.max_order_size_usdt:
            raise ValueError(
                "MIN_ORDER_USDT cannot exceed MAX_ORDER_SIZE_USDT; "
                "otherwise every order is guaranteed to be rejected."
            )
        if self.min_order_usdt * (1.0 + self.fee_rate) > self.starting_cash_usdt:
            raise ValueError("Minimum order plus quote fee exceeds starting cash.")
        if not 0.05 <= self.risk_per_trade_pct <= 5.0:
            raise ValueError("RISK_PER_TRADE_PCT must be in [0.05, 5].")
        if self.history_max_pending < 1:
            raise ValueError("HISTORY_MAX_PENDING must be >= 1.")
        if self.max_concurrent_positions < 1:
            raise ValueError("MAX_CONCURRENT_POSITIONS must be >= 1.")
        if self.wick_stop_confirmations < 0:
            raise ValueError("WICK_STOP_CONFIRMATIONS cannot be negative.")
        if self.min_edge_over_fees < 2.0:
            raise ValueError("MIN_EDGE_OVER_FEES must be >= 2.0.")
        if self.min_hold_seconds < 0:
            raise ValueError("MIN_HOLD_SECONDS cannot be negative.")
        if self.max_trades_per_hour < 1:
            raise ValueError("MAX_TRADES_PER_HOUR must be >= 1.")
        if self.max_daily_fee_usdt <= 0:
            raise ValueError("MAX_DAILY_FEE_USDT must be positive.")
        if self.entry_cooldown_seconds < 0:
            raise ValueError("ENTRY_COOLDOWN_SECONDS cannot be negative.")
        if self.max_hold_seconds < 0:
            raise ValueError("MAX_HOLD_SECONDS cannot be negative.")
        rr = self.take_profit_pct / self.stop_loss_pct if self.stop_loss_pct > 0 else 0
        if rr < self.min_reward_risk_ratio:
            raise ValueError(
                f"TP/SL ratio {rr:.2f} is below MIN_REWARD_RISK_RATIO {self.min_reward_risk_ratio}."
            )
        if self.trading_mode == "live":
            # This executor is single-symbol/single-position. Keep live exposure
            # bounded until multi-asset account reconciliation is implemented.
            if self.max_concurrent_positions != 1:
                raise ValueError("Live mode currently requires MAX_CONCURRENT_POSITIONS=1.")
            if self.max_data_age_seconds > 10:
                raise ValueError("Live mode requires MAX_DATA_AGE_SECONDS <= 10.")
            if self.risk_per_trade_pct > 1.0:
                raise ValueError("Live mode requires RISK_PER_TRADE_PCT <= 1.0.")
            if self.order_size_usdt > self.max_order_size_usdt:
                raise ValueError("Live ORDER_SIZE_USDT cannot exceed MAX_ORDER_SIZE_USDT.")
            if self.max_daily_fee_usdt > self.max_daily_loss_usdt:
                raise ValueError("Live MAX_DAILY_FEE_USDT cannot exceed MAX_DAILY_LOSS_USDT.")
            if self.max_order_size_usdt > self.starting_cash_usdt * 0.25:
                raise ValueError("Live MAX_ORDER_SIZE_USDT cannot exceed 25% of starting cash.")
            if self.max_daily_loss_usdt > self.starting_cash_usdt * 0.10:
                raise ValueError("Live MAX_DAILY_LOSS_USDT cannot exceed 10% of starting cash.")
            if self.min_edge_over_fees < 2.0:
                raise ValueError("Live mode requires MIN_EDGE_OVER_FEES >= 2.0.")
    def validate(self) -> "Settings":
        self._validate_policy()
        if self.trading_mode == "live":
            if not self.binance_api_key or not self.binance_api_secret:
                raise ValueError("Live mode requires BINANCE_API_KEY and BINANCE_API_SECRET.")
            if not self.binance_testnet:
                if self.live_confirm != "I_UNDERSTAND_REAL_MONEY":
                    raise ValueError(
                        "Mainnet live requires LIVE_CONFIRM=I_UNDERSTAND_REAL_MONEY."
                    )
                self.mainnet_approval_account()
        return self

    def watch_symbols(self) -> tuple[str, ...]:
        primary = self.symbol.lower()
        extra = [s.strip().lower() for s in (self.symbols_raw or "").split(",") if s.strip()]
        out: list[str] = [primary]
        for s in extra:
            if s and s not in out and s.isalnum():
                out.append(s)
        return tuple(out)

    def effective_fee_rate(self) -> float:
        from app.fees import effective_spot_fee_rate

        return effective_spot_fee_rate(
            base_rate=self.fee_rate,
            vip_level=self.fee_vip_level,
            use_bnb_discount=self.fee_use_bnb_discount,
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Describe a candidate Mainnet profile without opening an account")
    parser.add_argument("--describe-mainnet-profile", action="store_true", required=True)
    parser.parse_args()
    candidate = Settings()
    if candidate.trading_mode != "live" or candidate.binance_testnet:
        parser.error("requires a live Mainnet candidate configuration; this command does not start the engine")
    candidate._validate_policy()
    print(json.dumps(candidate.approval_profile(), indent=2, sort_keys=True, allow_nan=False))
else:
    settings = Settings().validate()
