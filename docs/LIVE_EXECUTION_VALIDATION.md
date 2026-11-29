# Live-execution validation gates

This document records required evidence before any live-execution claim. It does not enable Mainnet trading and is not evidence of profitability.

## Verified repository evidence (2026-11-29)

- Mainnet read-only readiness audit #3 passed on current `main` commit `1933f88e92325249d3e00132af57658d78c13073` (workflow run [46274296675](https://github.com/Nexora88/nexora-quant/actions/runs/46274296675)). Its log reports `MAINNET_READINESS_READ_ONLY_PASS`: API restrictions, Spot account, symbol filters, free quote reserve and empty order state were verified. It deliberately logged no balance amounts, account identifiers, or credentials and submitted no orders, cancellations, transfers, borrows, or repayments.
- Spot Testnet E2E run [46263137189](https://github.com/Nexora88/nexora-quant/actions/runs/46263137189) passed on source commit `87f0479dba9a124e73a4a27000452a5f895cdfcd`; its JUnit artifact was uploaded and build provenance attested. This source commit predates current `main` commit `1933f88e92325249d3e00132af57658d78c13073`. Re-run the Testnet workflow on the current trusted `main` before using its attestation in the current-build go-live gate.
- CI run [46269627441](https://github.com/Nexora88/nexora-quant/actions/runs/46269627441) and Security audit run [46269627439](https://github.com/Nexora88/nexora-quant/actions/runs/46269627439) passed on current `main`.
- No verified 168-hour paper evidence, current-build OOS package, operator scorecard, or 30-per-side Mainnet execution-cost calibration is established by the runs above. Do not infer or fabricate these from CI, readiness, or Testnet results.

## Current status

- [ ] Offline OCO fill reconciliation is complete and idempotent across every exchange history edge case.
- [x] Binance Spot Testnet order/OCO lifecycle has passed once on the exchange (run 46263137189); current-build re-run and the additional scenarios below remain outstanding.
- [ ] Net-of-fees profitability has been independently evaluated from verified chronological market data.
- [x] Added `scripts/evaluate_profitability.py` for reproducible multi-asset rolling walk-forward reports from separate chronological CSVs; no qualifying profitability report is established by the evidence listed above.
- [x] Implemented terminal OCO history discovery, child-order/trade retrieval, quantity reconciliation, trade-ID idempotency, and fail-closed handling for incomplete or unpriced commissions.
- [x] Added mocked recovery tests and an opt-in Testnet market/OCO-create/cancel/history smoke test.
- [x] Unknown or inconsistent state fails closed rather than placing a speculative replacement order.
- [x] Default mode remains paper and the default Binance endpoint remains testnet.
- [x] Mainnet startup requires explicit `LIVE_CONFIRM` and a valid, unexpired, profile/build/account-bound go-live approval stamp. The configuration does not unconditionally reject Mainnet live mode; it validates the approval gate.

## 1. OCO reconciliation after downtime

The exchange-hosted OCO can execute while the process is offline. On restart, account balances alone are not sufficient to infer realized PnL, cost basis, fees, commission asset, or which OCO leg executed. Do not mark the local ledger reconciled based only on balances or the currently open-order list.

Implemented:

1. The REST client retrieves historical order lists, individual OCO list details, child orders, and trade fills.
2. Startup discovers bot-owned terminal OCO lists even if the last local snapshot missed the list ID, and reconciles them before overwriting the ledger with current account balances.
3. Child order executed quantities must match the sum of exchange trades. Exchange trade IDs and OCO list IDs are persisted as idempotency keys.
4. Actual quote/base commissions are accounted for; unpriced third-asset commissions, missing/truncated history, nonterminal child orders, and mismatches fail closed before accounting mutations.
5. Unit tests cover a completed OCO fill, repeated recovery after snapshot restore, unpriced commission, and active OCO behavior.

**Remaining limitation:** mocked tests do not establish every exchange edge case. Stop-leg/TP-leg fills under real Testnet conditions, partial-fill scenarios, and restart/timeout races still require exchange-side validation. The bot intentionally stays fail-closed on ambiguous history.

## 2. Binance Spot Testnet end-to-end validation

Unit tests and CI do not prove that signed requests, exchange filters, order-list responses, fills, commissions, reconnects, or cancellation behavior work against the exchange.

Run this only with a dedicated Binance Spot Testnet account and Testnet-only credentials. Do not use Mainnet credentials in CI. The test must refuse to run if the configured REST endpoint is not the Spot Testnet endpoint.

Acceptance matrix:

- [x] Opt-in workflow verifies Testnet endpoint identity, public connectivity, signed account/balance, symbol filters, a small Testnet market buy, OCO creation/cancel, and historical list lookup.
- [x] One successful exchange-side workflow run exists (46263137189), with uploaded JUnit artifact and provenance attestation.
- [ ] Re-run the workflow on current `main` commit `1933f88e92325249d3e00132af57658d78c13073`; use that current-build artifact in the go-live gate.
- [ ] Verify both child-order states and reconcile every returned fill/trade against the local ledger.
- [ ] Exercise both OCO outcomes in isolated Testnet scenarios where the exchange permits; verify child states, trade IDs, commissions, balances and local ledger.
- [ ] Simulate network timeout after submission and reconnect; resolve by client order ID without submitting a duplicate.
- [ ] Restart with open OCO, completed OCO, and ambiguous exchange history; ambiguous cases must fail closed.
- [ ] Verify cancel/reconcile behavior, partial fills where reproducible, and repeated reconciliation idempotency.
- [x] Save sanitized JUnit result artifact and sign its build provenance. Never log API secrets or signed request URLs.

These checks require explicit Testnet credentials and exchange-side setup. A mocked client is not an end-to-end substitute.

## 3. Profitability and research validation

No profit guarantee or production-readiness claim is permitted from unit tests, CI, a single backtest, or a successful Testnet order.

Minimum evidence protocol:

- At least 168 continuous paper hours, 1,000 primary depth ticks, 50 fee-complete closed trades, and positive fee-net expectancy.
- Operator scorecard: drawdown below 8%, daily fees no greater than 0.75 USDT, zero unreported data/ledger gaps, four chronological OOS windows with at least three positive, Testnet E2E success, exchange reconciliation, and kill-switch review.
- The go-live gate cross-checks the overnight session metrics, current-build OOS archive/manifest, Testnet JUnit and provenance, and profile/account binding. Operator attestations must be supported by retained records.
- Use chronological rolling walk-forward windows across multiple assets and distinct market regimes. Keep final holdout periods out of parameter tuning.
- Include realistic fees, spread, adverse slippage, latency, partial/unfilled orders, market impact assumptions, and missing/disconnected data scenarios.
- Report net-of-cost expectancy, drawdown, tail losses, turnover, profit factor, sample size, and dispersion across windows/assets. Include negative results and uncertainty.
- Treat Testnet as an order-lifecycle check, not proof of live-market profitability.

## 4. Mainnet execution-cost calibration

The live readiness endpoint requires 30 fee-complete, directly measured market fills per side from the same Mainnet account, network and symbol, in a comparable notional range over the prior seven days. Maker/OCO execution is not calibrated by this model. Paper, replay, Testnet and synthetic fills cannot stand in for Mainnet measurements. A fresh live journal therefore blocks automatic entry until the required evidence is present. No automatic calibration or Mainnet bootstrap is authorized.

Do not create 30 buys and 30 sells merely to satisfy a counter. These are real fills with fees and market risk; collect them only through an independently reviewed, explicitly approved operator plan. Until then, `/ready` must remain blocked by `execution_cost_uncalibrated`.

## 5. Safety policy

Keep `TRADING_MODE=paper` for normal development. For Mainnet live mode, `app/config.py` requires the explicit `LIVE_CONFIRM=I_UNDERSTAND_REAL_MONEY` value and validates the go-live approval stamp. The stamp is produced only by `scripts/go_live_gate.py` after evidence checks; it binds the current source fingerprint, non-secret profile, account UID binding and exact evidence artifact bytes. It does not switch trading mode or submit orders. Mainnet live startup must not be attempted without the complete evidence package and explicit operator approval.

Keep API withdrawals disabled and IP restrictions enabled. Keep Margin disabled; the Margin lifecycle is not approved or fully validated. Do not cancel unknown open orders to make a readiness check pass.

## 6. GitHub Actions Testnet workflow

The manual workflow `.github/workflows/spot-testnet-e2e.yml` runs only on `workflow_dispatch`. It requires dedicated Spot Testnet-only repository Actions secrets named `BINANCE_SPOT_TESTNET_API_KEY` and `BINANCE_SPOT_TESTNET_API_SECRET`. Do not reuse Mainnet keys.

The workflow validates the secret presence and requested amount, sets the Testnet flag, runs only `tests/test_spot_testnet_e2e.py`, signs the JUnit report provenance, and uploads the result artifact. It is intentionally not triggered by pull requests or pushes because the E2E test submits a small market order and creates/cancels an OCO on the Testnet account.

A successful workflow run is evidence only for the scenarios exercised by that run. It does not prove strategy profitability or validate Mainnet execution.
