# Margin lifecycle coordinator

The Margin API primitives are not a complete trading system. The
`MarginLifecycleCoordinator` adds a durable, fail-closed opening sequence:

1. Verify exchange-reported margin level and borrow/trade permissions.
2. Check Binance max-borrowable and a configured fraction cap.
3. Persist an intent before any borrow/order/OCO side effect.
4. Borrow explicitly, submit a `NO_SIDE_EFFECT` market entry, and install an
   exchange-hosted OCO protection.
5. Persist each confirmed stage. Any timeout or uncertain result leaves
   `reconciliation_required`; the coordinator never retries a possibly
   accepted exchange side effect.

Both LONG (borrow quote, BUY, SELL OCO) and SHORT (borrow base, SELL, BUY OCO)
directions are supported by the coordinator's opening workflow.

## Deliberate limitations

- This coordinator is not wired into automatic strategy entry and does not
  claim Margin live readiness.
- Margin close/repay settlement, exchange history/fill/commission accounting,
  OCO child-order reconciliation, interest accrual, liquidation monitoring,
  and restart recovery from exchange evidence still require implementation and
  validation before Margin can be enabled.
- Binance Spot Testnet does not validate Margin SAPI. Margin requires a
  separately authorized Mainnet account and a dedicated, reviewed test plan.
- The operator must not clear a blocked state unless Binance confirms zero
  exposure, zero liabilities (including interest), and zero open orders.
- Keep Margin loan/repay/transfer permissions disabled until the operator
  explicitly chooses to use Margin. Withdrawals must remain disabled.

The coordinator requires the same synchronous, file-backed WAL journal used
for live order intents. It never stores API credentials.


## Close and repay

The coordinator now also exposes an explicit `close_position(close_client_order_id=...)`
operation for a fully protected position. It:

1. Persists a close intent and requests cancellation of the exchange-hosted OCO.
2. Reads the OCO list back and refuses to continue while it is executing.
3. Confirms there are no remaining open Margin orders for the configured symbol.
4. Closes the exact exchange-confirmed entry quantity using the opposite side.
5. Reads the live liability (borrowed principal plus accrued interest) and free
   balance, repays only when the full verified liability is available, then
   re-reads the liability.
6. Marks the position flat only after zero remaining liability and zero open
   orders are confirmed.

A partial close, timeout, unknown OCO status, insufficient repayment balance,
or nonzero residual debt blocks further exposure. A `liability_remaining`
state requires an operator to fund/repay and reconcile; it is not flat.

**Restart boundary:** the journal preserves every stage and blocks duplicate
entry, but this coordinator does not automatically replay uncertain Margin
side effects after restart. Do not retry a borrow, close order, OCO cancel or
repayment from a stale state. Inspect Binance order/OCO/borrow-repay history,
balances and liabilities first. A dedicated exchange-history recovery routine
and live Margin validation are still required before enabling Margin.
