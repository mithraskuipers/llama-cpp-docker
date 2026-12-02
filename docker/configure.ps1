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
$gpuRows = @()
$nvidiaCommand = Get-Command nvidia-smi -ErrorAction SilentlyContinue
$gpuQuery = @()
if ($nvidiaCommand) { $gpuQuery = @(& $nvidiaCommand.Source --query-gpu=name,memory.total,memory.free --format=csv,noheader,nounits 2>$null) }
if ($nvidiaCommand -and $LASTEXITCODE -eq 0) {
    foreach ($row in $gpuQuery) {
        if ([string]$row -match '^\s*(.*?),\s*(\d+)\s*,\s*(\d+)\s*$') {
            $gpuRows += [pscustomobject]@{ Name = $matches[1].Trim(); Total = [int]$matches[2]; Free = [int]$matches[3] }
        }
    }
}
$systemRamGiB = 0
try { $systemRamGiB = [math]::Round((Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).TotalVisibleMemorySize / 1MB, 0) } catch {
    try { $systemRamGiB = [math]::Round((Get-WmiObject Win32_OperatingSystem -ErrorAction Stop).TotalVisibleMemorySize / 1MB, 0) } catch { }
}
$backendPath = Join-Path (Get-Location) '.backend'
$isCuda = (Test-Path -LiteralPath $backendPath) -and ((Get-Content -LiteralPath $backendPath -TotalCount 1) -match '^cuda')
$recommendation = 4096
$resourceBasis = "system RAM ($systemRamGiB GiB)"
if ($isCuda -and $gpuRows.Count -gt 0) {
    $gpuMemoryMiB = ($gpuRows | Measure-Object -Property Free -Maximum).Maximum
    $resourceBasis = "free NVIDIA GPU memory ($([math]::Round($gpuMemoryMiB / 1024, 1)) GiB)"
    if ($gpuMemoryMiB -ge 24576) { $recommendation = 32768 }
    elseif ($gpuMemoryMiB -ge 12288) { $recommendation = 16384 }
    elseif ($gpuMemoryMiB -ge 8192) { $recommendation = 8192 }
} else {
    if ($systemRamGiB -ge 96) { $recommendation = 32768 }
    elseif ($systemRamGiB -ge 48) { $recommendation = 16384 }
    elseif ($systemRamGiB -ge 24) { $recommendation = 8192 }
}
Write-Host ''
Write-Host 'LLAMA.CPP CONFIGURATION' -ForegroundColor Cyan
Write-Host 'Context window size is measured in tokens. Larger values use more system and GPU memory, and the model may impose a lower maximum.' -ForegroundColor Yellow
Write-Host "Current context window: $currentContext tokens" -ForegroundColor Cyan
Write-Host "System memory: $systemRamGiB GiB" -ForegroundColor DarkGray
if ($gpuRows.Count -gt 0) {
    foreach ($gpu in $gpuRows) { Write-Host ("NVIDIA GPU: {0} | {1:N1} GiB total, {2:N1} GiB currently free" -f $gpu.Name,($gpu.Total / 1024),($gpu.Free / 1024)) -ForegroundColor DarkGray }
} else { Write-Host 'NVIDIA GPU memory: not detected; recommendation uses system RAM.' -ForegroundColor DarkGray }
Write-Host "Suggested for this setup: $recommendation tokens, based on $resourceBasis. This is a conservative estimate; the selected model, GPU offload, and other running apps affect the real limit." -ForegroundColor Green
Write-Host ''
Write-Host 'Choose a context preset:' -ForegroundColor Cyan
$presets = @(4096,8192,16384,32768,65536)
for ($index = 0; $index -lt $presets.Count; $index++) {
    $value = $presets[$index]
    $label = switch ($value) {
        4096 { 'Low memory / short prompts' }
        8192 { 'Balanced' }
        16384 { 'Longer prompts (use more memory)' }
        32768 { 'Long context (high memory use)' }
        65536 { 'Very long context (may exceed this machine or model)' }
    }
    $marker = if ([string]$value -eq [string]$recommendation) { '  (suggested)' } else { '' }
    if ([string]$value -eq [string]$currentContext) { $marker += '  (current)' }
    Write-Host ("  {0}. {1,6} tokens  {2}{3}" -f ($index + 1),$value,$label,$marker)
}
Write-Host '  6. Enter a custom value' -ForegroundColor Gray
while ($true) {
    $presetChoice = Read-Host 'Choose [1-6]'
    if ($presetChoice -match '^[1-5]$') { $parsedContext = $presets[[int]$presetChoice - 1]; break }
    if ($presetChoice -eq '6') {
        while ($true) {
            $newContext = Read-Host 'Custom context size in tokens (512 to 1048576)'
            $parsedContext = 0
            if ([int]::TryParse($newContext, [ref]$parsedContext) -and $parsedContext -ge 512 -and $parsedContext -le 1048576) { break }
            Write-Host 'Enter a whole number between 512 and 1048576.' -ForegroundColor Yellow
        }
        break
    }
    Write-Host 'Choose a number from 1 to 6.' -ForegroundColor Yellow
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
