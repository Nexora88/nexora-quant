# Historical Binance OHLCV and OOS protocol

## Purpose

This research path measures signal response and cost-adjusted trade outcomes on real historical Binance Spot candles. It is separate from synthetic stress tests and does not submit exchange orders.

## Data collection

Run `scripts/download_binance_klines.py` with a fixed symbol universe, interval, and lookback. The default research set is nine USDT spot pairs at 5-minute resolution over 180 days. The downloader uses the public `/api/v3/klines` endpoint, excludes the still-forming candle, validates chronological pagination, and writes one CSV per symbol plus `manifest.json`. The manifest records retrieval time, exact time range, row counts, and SHA-256 for each CSV. Keep the manifest with the report; do not overwrite a dataset after evaluation.

## Chronological evaluation

Run `scripts/evaluate_profitability.py` against the downloaded directory. The current scalp-frequency baseline uses 10,000 training bars followed by 13,000 unseen test bars, stepping forward by one test segment. On the 180-day, 5-minute dataset this produces three non-overlapping OOS windows per asset. Buy-and-hold is not an eligible signal candidate because it does not generate completed round trips; it must not win a scalp-frequency evaluation. Parameters are selected using the training slice only. The immediately following test slice is never used to rank candidates. Each symbol is evaluated independently; do not concatenate different assets into one price series.

The candidate set includes flat/no-entry, higher-threshold state-aware momentum hysteresis, volatility breakouts with trend exits across several lookback/buffer settings, and mean reversion. Candidate selection remains training-only; higher breakout thresholds are intended to reduce fee-heavy churn, not to guarantee a target trade count. Stateful policies receive the current position so they can hold through minor pullbacks instead of paying another round-trip fee on every small signal reversal. The flat policy is a deliberate control: if every active policy has a non-positive training selection score after modeled costs and drawdown penalty, the evaluator should not force a trade.

## Cost and execution assumptions

The baseline assumes 0.10% fee per side, 5 bps slippage per side, and one-bar signal latency. These are research assumptions, not a statement of the user's actual Binance fee tier or realized fills. Run sensitivity checks with higher fees/slippage before treating a result as robust. OHLCV cannot reconstruct historical order-book depth, queue position, partial fills, or market impact; those require separate L2 evidence.

## Metrics

For each out-of-sample window and symbol, inspect net return, maximum drawdown, entry/exit counts, completed round trips, trade win rate, average net trade expectancy, trade profit factor, average holding bars, open position at window end, and estimated round trips per 30 days. A high trade count is not a success criterion unless the cost-adjusted expectancy is positive and drawdown remains within limits.

## Acceptance gate

Do not integrate research changes into the actual Paper engine solely because the training return is positive or because trade frequency increased. Require positive aggregate OOS expectancy, positive results across multiple non-overlapping windows and several assets/regimes, sufficient completed round trips, plausible cost sensitivity, and independent holdout confirmation. Record negative and no-trade windows as evidence; do not tune against them and then relabel them as unseen data.

Synthetic data is for stress testing only. Historical OHLCV results are evidence about past candles, not a guarantee of future profitability. No real-money or Mainnet orders are part of this workflow.
