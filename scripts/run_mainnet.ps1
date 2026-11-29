param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("I_UNDERSTAND_REAL_MONEY")]
    [string]$ConfirmRealMoney,
    [Parameter(Mandatory = $true)]
    [string]$Executable,
    [Parameter(Mandatory = $true)]
    [string[]]$ArgumentList
)

$ErrorActionPreference = "Stop"
$path = Join-Path $env:LOCALAPPDATA "NexoraQuant\mainnet-credentials.dpapi.json"
if (-not (Test-Path -LiteralPath $path)) {
    throw "No DPAPI Mainnet credential file found. Run the Mainnet credential installation workflow first."
}

$data = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
$currentIdentity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
if ($data.version -ne 1 -or $data.user -ne $currentIdentity) {
    throw "Credential file is bound to a different Windows identity or unsupported version."
}

$keySecure = ConvertTo-SecureString ([string]$data.api_key_dpapi)
$secretSecure = ConvertTo-SecureString ([string]$data.api_secret_dpapi)
$keyPtr = [IntPtr]::Zero
$secretPtr = [IntPtr]::Zero
try {
    $keyPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($keySecure)
    $secretPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secretSecure)
    $env:BINANCE_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPtr)
    $env:BINANCE_API_SECRET = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($secretPtr)
    $env:TRADING_MODE = "live"
    $env:BINANCE_TESTNET = "false"
    $env:LIVE_CONFIRM = $ConfirmRealMoney

    # This launches only the command explicitly supplied by the operator.
    & $Executable @ArgumentList
    if ($LASTEXITCODE -ne $null) { exit $LASTEXITCODE }
}
finally {
    if ($keyPtr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPtr) }
    if ($secretPtr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($secretPtr) }
    $keySecure.Dispose()
    $secretSecure.Dispose()
    Remove-Item Env:BINANCE_API_KEY -ErrorAction SilentlyContinue
    Remove-Item Env:BINANCE_API_SECRET -ErrorAction SilentlyContinue
    Remove-Item Env:LIVE_CONFIRM -ErrorAction SilentlyContinue
    Remove-Item Env:TRADING_MODE -ErrorAction SilentlyContinue
    Remove-Item Env:BINANCE_TESTNET -ErrorAction SilentlyContinue
}
