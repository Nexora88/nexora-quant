# Execution-cost and reversal-risk acceptance gates

## Status

This is a research and engineering gate, not a live-trading approval. The historical OOS result recorded in PR #89 is negative: 128 completed round trips, 25% win rate, and -0.448% mean net trade expectancy across nine assets and three chronological test windows per asset, using 10 bps fee per side, 5 bps slippage per side, and one-bar signal latency. Do not reinterpret the synthetic stress report as evidence that the strategy has positive real-market expectancy.

## Cost arithmetic

For a round trip, define:

- (f_b, f_s): buy and sell fee rates.
- (s_b, s_s): adverse buy and sell slippage rates relative to a declared reference price.
- (h): spread and market-impact allowance not already included in the fill-price slippage.
- (g): gross price return before trading costs.

Approximate net return on deployed notional:

[
r_{net} approx g - (f_b + f_s + s_b + s_s + h)
]

The PR #89 baseline has 10 bps fee + 5 bps slippage per side. The modeled round-trip friction is therefore at least 30 bps (0.30%) before any additional spread/impact allowance. A gross move of 1–3 bps is not a small win: it is a mechanically negative trade under this cost model. A 30 bps gross move is only approximate break-even, not a robust edge.

For a target gross edge of 3–4 times modeled friction, require:

[
g_{target} ge 3C 	ext{ to } 4C, quad
C=f_b+f_s+s_b+s_s+h
]

At (C=30) bps, this means 90–120 bps gross before costs. This is a research hurdle, not a universal trading target; it must be tested against holding time, volatility, capacity, and opportunity cost.

Trade expectancy must be calculated after all costs:

[
E_{net}=p_war W_{net}-(1-p_w)ar L_{net}
]

Also report expectancy in R units, profit factor, payoff ratio, median trade, tail loss quantiles, and confidence intervals. A high win rate is not sufficient if the average loss is much larger than the average win.

## Reversal-risk controls

A long position should have a protective exit independent of the entry signal:

1. **Initial ATR stop:** derive distance from completed-bar ATR and cap it by a portfolio risk budget. Never widen the stop after entry.
2. **Chandelier/trailing stop:** (S_t=max(S_{t-1}, H_{since entry}-kcdot ATR_t)). Ratchet only upward for a long position; evaluate stop execution at the next executable price, including gap-through.
3. **Time stop:** exit when the expected move has not materialized within a predeclared number of bars or when edge decays below the cost hurdle.
4. **Momentum failure:** use a completed-bar confirmation such as close below a trend/ATR band plus negative momentum persistence. Do not use an unconfirmed intrabar low as if it were a completed close.
5. **Volume divergence:** treat volume as a confirmation or risk-reduction input, not a standalone oracle. Test whether price makes a new high while normalized volume and momentum fail to confirm, using only information available at that timestamp.
6. **Portfolio-level kill switch:** stop new entries when equity drawdown, daily realized+unrealized loss, stale market data, or execution-quality degradation breaches limits. Existing positions still require exit management.

Do not tune (k), time-stop bars, or divergence thresholds on the final holdout. Fit on training, choose on validation, then run a sealed chronological holdout once.

## Required execution-cost stress matrix

The historical OHLCV engine must evaluate each parameter candidate under at least these independent cost settings:

| Profile | Fee per side | Slippage per side | Latency |
|---|---:|---:|---:|
| optimistic diagnostic | 4 bps | 2 bps | 0 bars |
| baseline | 10 bps | 5 bps | 1 bar |
| stressed | 15 bps | 10 bps | 1 bar |
| severe | 20 bps | 20 bps | 2 bars |

Additionally inject:
- spread widening and adverse fills during volatility spikes;
- next-bar open gaps through stop prices;
- partial fills and unfilled passive orders (do not count an unfilled limit as a completed fill);
- delayed/stale depth snapshots and missing market-data intervals;
- simultaneous signals across assets with shared-cash reservation and portfolio exposure caps;
- fee tier and maker/taker uncertainty, without assuming maker fills unless queue/partial-fill behavior is modeled.

OHLCV cannot validate queue position, historical L2 liquidity, or realistic market impact. Use historical L2/trade replay or conservative calibrated execution simulations for those claims.

## Statistical acceptance gates

The current 18-minute synthetic scenarios and 5–6 trades in active cases are useful only as deterministic control-flow tests. They do not estimate a reliable win probability or expectancy.

Before considering a Paper integration:
- at least 6 months of clean synchronized data across the target universe, with completed candles and source hashes;
- chronological walk-forward windows with a sealed final holdout;
- at least 300 completed round trips aggregate and at least 50 per major asset/regime bucket before interpreting win rate; if the strategy trades less frequently, extend the observation horizon rather than lowering filters to manufacture a sample;
- positive aggregate net expectancy after the severe cost profile, with a confidence interval that does not straddle a materially negative result;
- positive expectancy in multiple non-overlapping OOS windows and more than one market regime;
- profit factor above 1.2 after costs as a minimum research hurdle, not a guarantee;
- bounded maximum drawdown and tail loss (95th/99th percentile) under reversal and gap scenarios;
- stable results under parameter perturbation; no narrow one-parameter optimum;
- no look-ahead, survivorship, symbol-selection, or unclosed-position accounting bias.

No-trade outcomes are valid controls. Do not force a target trade count. Report opportunity cost separately from strategy PnL.

## Paper transition

PaperExecutor validation must be separate from historical OHLCV evaluation. Replay synchronized event-time market data through the actual multi-symbol runtime, verify shared cash reservation, independent symbol exits, partial fills, fees, slippage, restart recovery, and reconciliation. Keep all exchange order methods disabled. Paper acceptance must be based on observed completed fills and cost-adjusted trade count, not elapsed wall-clock time alone.
