# Windows Mainnet credential runtime

This procedure transfers the repository's dedicated Mainnet Actions secrets to the
same Windows identity that runs the repository-scoped self-hosted GitHub Actions
runner. It does **not** start the trading engine or submit an order.

## Install the encrypted local credential file

1. Confirm that the self-hosted runner is online under the Windows account that
   will later run Nexora Quant.
2. In GitHub, open **Actions → Install Binance Mainnet credentials on Windows runner**.
3. Run it from `main` and enter exactly `STORE_MAINNET_CREDENTIALS`.
4. The workflow writes
   `%LOCALAPPDATA%\NexoraQuant\mainnet-credentials.dpapi.json`. The values are
   encrypted with Windows DPAPI for the runner's current Windows user, and the
   directory/file ACL is restricted to that user, SYSTEM and local Administrators.
   The workflow does not print the keys or start the bot.

DPAPI user-scope encryption means the same Windows identity on the same Windows
installation must decrypt the file. Reinstalling Windows, changing the runner
service account, or moving the file to another PC requires a fresh installation
workflow. Do not commit, upload, or share this file.

## Explicit operator launch

From the repository root in PowerShell, after installing dependencies and
reviewing the Mainnet approval checklist, launch the API/engine process with an
explicit command, for example:

```powershell
.\scripts\run_mainnet.ps1 -ConfirmRealMoney I_UNDERSTAND_REAL_MONEY -Executable python -ArgumentList @("-m", "uvicorn", "app.api:app", "--host", "127.0.0.1", "--port", "8000")
```

The launcher decrypts the credentials into the child process environment, sets
Mainnet/live mode, and clears its own process environment variables on exit. The
explicit confirmation string is required on every launch. The application still
requires a valid, current `data/GO_LIVE_OK` approval stamp and all existing
account/profile/evidence gates. It will fail closed if those requirements are
missing. The launcher is not a gate bypass and does not make a 5 USDT account
tradable.

Use the same Windows user that installed the encrypted credentials. Keep
withdrawals disabled and retain the Binance API IP allowlist. Never place keys in
PowerShell command-line arguments, source files, screenshots, or chat.

## Current limitations

- This installer only provisions the credential runtime. It does not install a
  Windows service, guarantee 24/7 uptime, or start the process automatically.
- Spot Mainnet order entry remains subject to the existing approval, exchange
  reconciliation, preflight, sizing, fee reserve, execution-cost calibration,
  and exchange-hosted OCO requirements.
- The Margin module currently exposes low-level account/borrow/order/OCO
  primitives; it is not wired into the strategy engine as a complete LONG/SHORT
  lifecycle with persistent recovery. Margin borrowing/repayment also requires
  the corresponding Binance API permission to be enabled. Do not enable
  withdrawals; they are never required.
- Do not bypass the minimum-notional, fee-reserve, protective-exit, or risk gates
  to force a trade with a small balance.
