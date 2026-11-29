$ErrorActionPreference = "Stop"

# Called only by the manually dispatched, main-branch workflow.
$key = [Environment]::GetEnvironmentVariable("BINANCE_MAINNET_API_KEY", "Process")
$secret = [Environment]::GetEnvironmentVariable("BINANCE_MAINNET_API_SECRET", "Process")
if ([string]::IsNullOrWhiteSpace($key) -or [string]::IsNullOrWhiteSpace($secret)) {
    throw "Dedicated Mainnet GitHub Actions secrets are missing."
}

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$root = Join-Path $env:LOCALAPPDATA "NexoraQuant"
New-Item -ItemType Directory -Force -Path $root | Out-Null

# Restrict the directory to the runner identity, SYSTEM and local Administrators.
& icacls.exe $root /inheritance:r /grant:r "${identity}:(OI)(CI)F" "SYSTEM:(OI)(CI)F" "BUILTIN\Administrators:(OI)(CI)F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not secure the local credential directory ACL." }

$keySecure = ConvertTo-SecureString $key -AsPlainText -Force
$secretSecure = ConvertTo-SecureString $secret -AsPlainText -Force
$payload = @{
    version = 1
    user = $identity
    api_key_dpapi = ConvertFrom-SecureString $keySecure
    api_secret_dpapi = ConvertFrom-SecureString $secretSecure
} | ConvertTo-Json -Compress

$target = Join-Path $root "mainnet-credentials.dpapi.json"
$temp = Join-Path $root ("mainnet-credentials." + [Guid]::NewGuid().ToString("N") + ".tmp")
try {
    [IO.File]::WriteAllText($temp, $payload, [Text.Encoding]::UTF8)
    & icacls.exe $temp /inheritance:r /grant:r "${identity}:F" "SYSTEM:F" "BUILTIN\Administrators:F" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not secure the credential file ACL." }
    Move-Item -LiteralPath $temp -Destination $target -Force
}
finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
    $key = $null
    $secret = $null
    $keySecure.Dispose()
    $secretSecure.Dispose()
}
Write-Output "Mainnet credentials stored with Windows DPAPI for the current runner identity. No trading process was started."
