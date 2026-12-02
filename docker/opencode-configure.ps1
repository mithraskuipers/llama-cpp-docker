$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path
$envPath = Join-Path $root '.env'
if (-not (Test-Path -LiteralPath $envPath)) { Copy-Item (Join-Path $root '.env.example') $envPath }

function Get-EnvValue([string]$Name, [string]$Fallback) {
    $line = Get-Content -LiteralPath $envPath | Where-Object { $_ -match ('^\s*' + [regex]::Escape($Name) + '\s*=') } | Select-Object -Last 1
    if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(.*)$')) {
        $value = $matches[1].Trim().Trim('"').Trim("'")
        if ($value) { return $value }
    }
    return $Fallback
}

function Set-EnvValue([string]$Name, [string]$Value) {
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

function Install-WindowsPlugin([string]$BaseURL, [int]$Context, [bool]$RouterMode) {
    $pluginDirectory = Join-Path $env:USERPROFILE '.config/opencode/plugins'
    $null = New-Item -ItemType Directory -Force -Path $pluginDirectory
    Copy-Item -LiteralPath (Join-Path $root 'docker/opencode-plugin/index.ts') -Destination (Join-Path $pluginDirectory 'llama-cpp-discovery.ts') -Force
    $settings = @{ baseURL = $BaseURL; context = $Context; routerMode = $RouterMode } | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText((Join-Path $pluginDirectory 'llama-cpp-discovery.settings.json'), $settings, [System.Text.UTF8Encoding]::new($false))
    Write-Host "Installed dynamic model discovery in $pluginDirectory" -ForegroundColor Green
}

function Invoke-Wsl([string]$Command) {
    $output = @(& $script:wslCommand.Source -e bash -lc $Command 2>$null)
    return [pscustomobject]@{ Output = ($output -join [Environment]::NewLine); ExitCode = $LASTEXITCODE }
}

function Install-WslPlugin([string]$BaseURL, [int]$Context, [bool]$RouterMode) {
    $pluginText = [System.IO.File]::ReadAllText((Join-Path $root 'docker/opencode-plugin/index.ts'))
    $settingsText = @{ baseURL = $BaseURL; context = $Context; routerMode = $RouterMode } | ConvertTo-Json -Compress
    $plugin64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($pluginText))
    $settings64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($settingsText))
    $command = 'set -eu; target="$HOME/.config/opencode/plugins"; mkdir -p "$target"; printf %s ' + $plugin64 + ' | base64 -d > "$target/llama-cpp-discovery.ts"; printf %s ' + $settings64 + ' | base64 -d > "$target/llama-cpp-discovery.settings.json"; printf "Installed dynamic model discovery in %s\n" "$target"'
    $result = Invoke-Wsl $command
    if ($result.ExitCode -ne 0) { throw 'Could not install the OpenCode plugin in WSL.' }
    Write-Host $result.Output -ForegroundColor Green
}

$port = 8080
[void][int]::TryParse((Get-EnvValue 'LLAMA_PORT' '8080'), [ref]$port)
$context = 8192
[void][int]::TryParse((Get-EnvValue 'LLAMA_CTX' '8192'), [ref]$context)
$routerMode = (Get-EnvValue 'LLAMA_ROUTER_MODE' 'false') -match '^(?i:true|yes|1|on)$'
$windowsCommand = Get-Command opencode -ErrorAction SilentlyContinue
$windowsConfig = Join-Path $env:USERPROFILE '.config/opencode'
$windowsAvailable = [bool]$windowsCommand -or (Test-Path -LiteralPath $windowsConfig)
$script:wslCommand = Get-Command wsl.exe -ErrorAction SilentlyContinue
$wslOutput = ''
$wslAvailable = $false
if ($script:wslCommand) {
    $wslProbe = Invoke-Wsl 'command -v opencode >/dev/null 2>&1'
    $wslConfigProbe = Invoke-Wsl 'test -d "$HOME/.config/opencode"'
    $wslAvailable = ($wslProbe.ExitCode -eq 0) -or ($wslConfigProbe.ExitCode -eq 0)
    if ($wslProbe.ExitCode -eq 0) { $wslOutput = (Invoke-Wsl 'opencode --version 2>/dev/null || true').Output }
}

Write-Host ''
Write-Host 'OPENCODE CONNECTION SETUP' -ForegroundColor Cyan
Write-Host 'This installs a local OpenCode plugin that refreshes its model list from llama.cpp.' -ForegroundColor Gray
$rows = @(
    [pscustomobject]@{ Environment = 'Windows'; OpenCode = if ($windowsCommand) { 'Installed: ' + (& $windowsCommand.Source --version 2>$null | Select-Object -First 1) } elseif (Test-Path $windowsConfig) { 'Config found' } else { 'Not detected' } },
    [pscustomobject]@{ Environment = 'WSL'; OpenCode = if ($wslAvailable) { if ($wslOutput) { 'Installed: ' + $wslOutput } else { 'Config found' } } else { 'Not detected' } }
)
$rows | Format-Table -AutoSize | Out-Host
$health = $false
try { $null = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 3; $health = $true } catch { }
if ($health) {
    $modelCount = 0
    try { $inventory = Invoke-RestMethod -Uri "http://127.0.0.1:$port/models" -TimeoutSec 4; $modelCount = @($inventory.data).Count } catch {
        try { $inventory = Invoke-RestMethod -Uri "http://127.0.0.1:$port/v1/models" -TimeoutSec 4; $modelCount = @($inventory.data).Count } catch { }
    }
    Write-Host "llama.cpp: running on port $port; API currently lists $modelCount model(s)." -ForegroundColor Green
} else { Write-Host "llama.cpp: not reachable on port $port. The plugin will keep checking after the service starts." -ForegroundColor Yellow }

Write-Host ''
Write-Host 'MODEL DISCOVERY' -ForegroundColor Cyan
Write-Host '  1. Discover the model currently served by llama.cpp'
Write-Host '  2. Discover all cached models using llama.cpp multi-model router mode'
Write-Host '     Router mode loads at most one model at a time to limit memory use.' -ForegroundColor DarkGray
while ($true) {
    $choice = Read-Host 'Choose [1/2], or Q to cancel'
    if ($choice -match '^(?i:q)$') { Write-Host 'No changes made.'; exit 0 }
    if ($choice -in @('1','2')) { break }
    Write-Host 'Choose 1, 2, or Q.' -ForegroundColor Yellow
}
$enableRouter = $choice -eq '2'
$targets = @()
if ($windowsAvailable) { $targets += 'Windows OpenCode' }
if ($wslAvailable) { $targets += 'WSL OpenCode' }
if ($targets.Count -eq 0) {
    Write-Host 'OpenCode was not detected in Windows or WSL. Install it first, then choose this option again.' -ForegroundColor Yellow
    exit 0
}
Write-Host ''
Write-Host 'Choose where to install the discovery plugin:' -ForegroundColor Cyan
for ($index=0; $index -lt $targets.Count; $index++) { Write-Host ('  {0}. {1}' -f ($index+1),$targets[$index]) }
if ($targets.Count -gt 1) { Write-Host ('  {0}. Both environments' -f ($targets.Count+1)) }
Write-Host '  0. Cancel'
while ($true) {
    $targetChoice = Read-Host ('Choose [0-' + ($targets.Count + [int]($targets.Count -gt 1)) + ']')
    if ($targetChoice -eq '0') { Write-Host 'No plugin installed.'; exit 0 }
    if ($targetChoice -match '^\d+$' -and [int]$targetChoice -ge 1 -and [int]$targetChoice -le ($targets.Count + [int]($targets.Count -gt 1))) { break }
    Write-Host 'Choose one of the listed numbers.' -ForegroundColor Yellow
}
$installWindows = $false
$installWsl = $false
if ([int]$targetChoice -le $targets.Count) {
    $selectedTarget = $targets[[int]$targetChoice - 1]
    $installWindows = $selectedTarget -eq 'Windows OpenCode'
    $installWsl = $selectedTarget -eq 'WSL OpenCode'
} else {
    $installWindows = $true
    $installWsl = $true
}
if ($enableRouter -ne $routerMode) {
    Set-EnvValue 'LLAMA_ROUTER_MODE' $(if ($enableRouter) { 'true' } else { 'false' })
    if ($enableRouter) { Set-EnvValue 'LLAMA_MODELS_MAX' '1' }
    Write-Host 'Saved the llama.cpp model discovery mode in .env.' -ForegroundColor Green
}
$windowsURL = "http://127.0.0.1:$port"
$wslURL = "http://localhost:$port"
if ($installWsl) {
    $localhostProbe = Invoke-Wsl "curl -fsS --max-time 2 '$wslURL/health' >/dev/null 2>&1"
    if ($localhostProbe.ExitCode -ne 0) {
        $gateway = Invoke-Wsl 'ip route show | awk ''/default/ {print $3; exit}'''
        $gatewayIP = ([string]$gateway.Output).Trim()
        if ($gatewayIP -match '^\d{1,3}(\.\d{1,3}){3}$') { $wslURL = "http://${gatewayIP}:$port" }
        else { Write-Host 'Could not detect the WSL host address. The plugin will use localhost; change its settings.json if your WSL network uses NAT.' -ForegroundColor Yellow }
    }
}
if ($installWindows) { Install-WindowsPlugin $windowsURL $context $enableRouter }
if ($installWsl) { Install-WslPlugin $wslURL $context $enableRouter }
Write-Host ''
Write-Host 'Next steps' -ForegroundColor Cyan
Write-Host '  1. Restart llama.cpp with main menu option 3 if router mode changed.'
Write-Host '  2. Restart OpenCode so it loads the plugin.'
Write-Host '  3. In OpenCode, run /models and select a llama-cpp model.'
if (-not $routerMode -and $enableRouter) { Write-Host 'The first setup uses single-model mode. After restart, the plugin will list every model llama.cpp finds in its cache and models/manual folder.' -ForegroundColor Green }
