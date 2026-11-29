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
