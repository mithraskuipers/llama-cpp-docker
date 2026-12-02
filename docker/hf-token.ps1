param([switch]$Clear)
$ErrorActionPreference = 'Stop'
$envPath = Join-Path (Get-Location) '.env'
if (-not (Test-Path -LiteralPath $envPath)) { Copy-Item -LiteralPath '.env.example' -Destination $envPath }
$lines = @([System.IO.File]::ReadAllLines($envPath))
$existing = $lines | Where-Object { $_ -match '^\s*HF_TOKEN\s*=' } | Select-Object -Last 1
$hasToken = $existing -match '^\s*HF_TOKEN\s*=\s*.+$'
if ($Clear) { $token = '' }
else {
    Write-Host "Hugging Face token status: $(if ($hasToken) { 'saved (hidden)' } else { 'not set' })" -ForegroundColor Cyan
    Write-Host 'The token is saved only in .env, which is excluded from Git. It is never displayed.' -ForegroundColor DarkGray
    if ($hasToken) {
        $action = Read-Host 'Choose [R] replace token, [D] remove token, or [Enter] cancel'
        if ($action -match '^(?i:d|delete|remove)$') { $token = '' }
        elseif ($action -match '^(?i:r|replace)$') { $token = $null }
        else { Write-Host 'No changes made.' -ForegroundColor Yellow; exit 0 }
    }
    if ($null -eq $token) {
    $secure = Read-Host 'Paste token (leave blank to cancel)' -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    if ([string]::IsNullOrWhiteSpace($token)) { Write-Host 'No changes made.' -ForegroundColor Yellow; exit 0 }
    if ($token -notmatch '^[A-Za-z0-9._-]+$') { Write-Host 'Token contains characters that cannot be safely stored in a Compose .env file.' -ForegroundColor Red; exit 2 }
    }
}
$out = New-Object 'System.Collections.Generic.List[string]'
$written = $false
foreach ($line in $lines) {
    if ($line -match '^\s*HF_TOKEN\s*=') { if (-not $written) { $out.Add("HF_TOKEN=$token"); $written = $true } }
    else { $out.Add($line) }
}
if (-not $written) { $out.Add("HF_TOKEN=$token") }
[System.IO.File]::WriteAllLines($envPath, $out.ToArray(), [System.Text.UTF8Encoding]::new($false))
if ($Clear -or -not $token) { Write-Host 'Hugging Face token removed from .env.' -ForegroundColor Green }
else { Write-Host 'Hugging Face token saved in .env. The token remains hidden.' -ForegroundColor Green }
