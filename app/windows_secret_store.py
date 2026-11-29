"""Load optional Windows DPAPI-protected Binance credentials for the current user."""
from __future__ import annotations
import json
import os
import subprocess
from pathlib import Path

def _secret_dir() -> Path:
    override = os.getenv("NEXORA_WINDOWS_SECRET_DIR")
    if override:
        return Path(override)
    local = os.getenv("LOCALAPPDATA")
    if not local:
        raise RuntimeError("LOCALAPPDATA is unavailable for Windows DPAPI credentials")
    return Path(local) / "NexoraQuant" / "secrets"

def load_windows_binance_credentials() -> dict[str, str]:
    """Decrypt CurrentUser DPAPI blobs; return empty mapping off Windows or when absent."""
    if os.name != "nt":
        return {}
    root = _secret_dir()
    key_path, secret_path = root / "binance_api_key.dpapi", root / "binance_api_secret.dpapi"
    if not key_path.is_file() or not secret_path.is_file():
        return {}
    script = r"""
$keySecure = ConvertTo-SecureString -String (Get-Content -LiteralPath $env:NEXORA_DPAPI_KEY_FILE -Raw)
$secretSecure = ConvertTo-SecureString -String (Get-Content -LiteralPath $env:NEXORA_DPAPI_SECRET_FILE -Raw)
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
    result = subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "NEXORA_DPAPI_KEY_FILE": str(key_path),
             "NEXORA_DPAPI_SECRET_FILE": str(secret_path)},
        capture_output=True, text=True, timeout=15, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError("Unable to decrypt Windows DPAPI Binance credentials")
    try:
        data = json.loads(result.stdout)
        key, secret = str(data["BINANCE_API_KEY"]).strip(), str(data["BINANCE_API_SECRET"]).strip()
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
