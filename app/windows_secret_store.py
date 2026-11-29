"""Load Windows DPAPI-protected Binance credentials for the current user."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


def _credential_paths() -> tuple[Path, Path, Path]:
    local = os.getenv("LOCALAPPDATA")
    if not local:
        raise RuntimeError("LOCALAPPDATA is unavailable for Windows DPAPI credentials")
    root = Path(local) / "NexoraQuant"
    # The installed runner workflow currently writes this single JSON envelope.
    envelope = root / "mainnet-credentials.dpapi.json"
    # Keep compatibility with the earlier two-file installer layout.
    legacy_root = root / "secrets"
    return envelope, legacy_root / "binance_api_key.dpapi", legacy_root / "binance_api_secret.dpapi"


def load_windows_binance_credentials() -> dict[str, str]:
    """Decrypt the runner's CurrentUser DPAPI envelope; return empty off Windows/when absent."""
    if os.name != "nt":
        return {}
    envelope, key_path, secret_path = _credential_paths()
    if not envelope.is_file() and not (key_path.is_file() and secret_path.is_file()):
        return {}

    script = r"""
if (Test-Path -LiteralPath $env:NEXORA_DPAPI_ENVELOPE_FILE) {
  $payload = Get-Content -LiteralPath $env:NEXORA_DPAPI_ENVELOPE_FILE -Raw | ConvertFrom-Json
  $keySecure = ConvertTo-SecureString -String $payload.api_key_dpapi
  $secretSecure = ConvertTo-SecureString -String $payload.api_secret_dpapi
} else {
  $keySecure = ConvertTo-SecureString -String (Get-Content -LiteralPath $env:NEXORA_DPAPI_KEY_FILE -Raw)
  $secretSecure = ConvertTo-SecureString -String (Get-Content -LiteralPath $env:NEXORA_DPAPI_SECRET_FILE -Raw)
}
$keyPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($keySecure)
$secretPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secretSecure)
try {
  @{ BINANCE_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPtr)
     BINANCE_API_SECRET = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($secretPtr) } |
     ConvertTo-Json -Compress | Write-Output
} finally {
  [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPtr)
  [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($secretPtr)
  $keySecure.Dispose(); $secretSecure.Dispose()
}
"""
    env = {
        **os.environ,
        "NEXORA_DPAPI_ENVELOPE_FILE": str(envelope) if envelope.is_file() else "",
        "NEXORA_DPAPI_KEY_FILE": str(key_path),
        "NEXORA_DPAPI_SECRET_FILE": str(secret_path),
    }
    result = subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env, capture_output=True, text=True, timeout=15, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError("Unable to decrypt Windows DPAPI Binance credentials")
    try:
        data = json.loads(result.stdout)
        key = str(data["BINANCE_API_KEY"]).strip()
        secret = str(data["BINANCE_API_SECRET"]).strip()
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("Windows DPAPI Binance credential payload is invalid") from exc
    if not key or not secret:
        raise RuntimeError("Windows DPAPI Binance credentials are empty")
    return {"BINANCE_API_KEY": key, "BINANCE_API_SECRET": secret}


def apply_windows_binance_credentials() -> None:
    """Populate unset process variables; explicit environment always takes precedence."""
    for name, value in load_windows_binance_credentials().items():
        if not os.getenv(name):
            os.environ[name] = value
