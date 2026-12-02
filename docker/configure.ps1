$ErrorActionPreference = 'Stop'

$envPath = Join-Path (Get-Location) '.env'
if (-not (Test-Path -LiteralPath $envPath)) {
    Copy-Item -LiteralPath (Join-Path (Get-Location) '.env.example') -Destination $envPath
}

function Get-Setting {
    param([string]$Name, [string]$Fallback)
    $line = Get-Content -LiteralPath $envPath | Where-Object { $_ -match ('^\s*' + [regex]::Escape($Name) + '\s*=') } | Select-Object -Last 1
    if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(.*)$')) {
        $value = $matches[1].Trim().Trim('"').Trim("'")
        if ($value) { return $value }
    }
    return $Fallback
}

function Set-Setting {
    param([string]$Name, [string]$Value)
    $lines = @([System.IO.File]::ReadAllLines($envPath))
    $updated = New-Object 'System.Collections.Generic.List[string]'
    $written = $false
    foreach ($line in $lines) {
        if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=')) {
            if (-not $written) { $updated.Add("$Name=$Value"); $written = $true }
        } else { $updated.Add($line) }
    }
    if (-not $written) { $updated.Add("$Name=$Value") }
    [System.IO.File]::WriteAllLines($envPath, $updated.ToArray(), [System.Text.UTF8Encoding]::new($false))
}

$currentContext = Get-Setting 'LLAMA_CTX' '8192'
Write-Host ''
Write-Host 'LLAMA.CPP CONFIGURATION' -ForegroundColor Cyan
Write-Host 'Context window size is measured in tokens. Larger values use more system and GPU memory, and the model may impose a lower maximum.' -ForegroundColor Yellow
Write-Host "Current context window: $currentContext tokens" -ForegroundColor Cyan
while ($true) {
    $newContext = Read-Host "New context size in tokens (Enter keeps $currentContext)"
    if ([string]::IsNullOrWhiteSpace($newContext)) { $newContext = $currentContext }
    $parsedContext = 0
    if ([int]::TryParse($newContext, [ref]$parsedContext) -and $parsedContext -ge 512 -and $parsedContext -le 1048576) { break }
    Write-Host 'Enter a whole number between 512 and 1048576.' -ForegroundColor Yellow
}

$currentShift = (Get-Setting 'LLAMA_CONTEXT_SHIFT' 'false') -match '^(?i:true|yes|1|on)$'
Write-Host ''
Write-Host 'Context shifting can discard older tokens during generation to make room for more output.' -ForegroundColor Yellow
Write-Host 'It does not preserve discarded text, enlarge the context, or reliably trim oversized OpenCode chat history.' -ForegroundColor Yellow
Write-Host 'For OpenCode, use its conversation compaction to manage long chat history.' -ForegroundColor Yellow
$shiftDefault = if ($currentShift) { 'Y' } else { 'N' }
while ($true) {
    $shiftAnswer = Read-Host "Enable context shifting? [y/N] (current: $shiftDefault)"
    if ([string]::IsNullOrWhiteSpace($shiftAnswer)) { $enableShift = $currentShift; break }
    if ($shiftAnswer -match '^(?i:y|yes)$') { $enableShift = $true; break }
    if ($shiftAnswer -match '^(?i:n|no)$') { $enableShift = $false; break }
    Write-Host 'Enter Y or N.' -ForegroundColor Yellow
}

Set-Setting 'LLAMA_CTX' ([string]$parsedContext)
Set-Setting 'LLAMA_CONTEXT_SHIFT' $(if ($enableShift) { 'true' } else { 'false' })
Write-Host ''
Write-Host "Saved context window: $parsedContext tokens" -ForegroundColor Green
Write-Host ('Saved context shifting: ' + $(if ($enableShift) { 'enabled' } else { 'disabled' })) -ForegroundColor Green
Write-Host 'The settings are saved in .env. A service restart is required to apply them.' -ForegroundColor Cyan
