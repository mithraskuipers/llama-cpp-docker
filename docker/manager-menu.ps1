param()

$container = $null
$state = 'not installed'
$health = 'not available'
$hostPort = ''
$image = ''
$inspectText = & docker inspect llama-cpp 2>$null
if ($LASTEXITCODE -eq 0 -and $inspectText) {
    $container = (($inspectText -join [Environment]::NewLine) | ConvertFrom-Json)[0]
    $state = [string]$container.State.Status
    if ($container.State.Health) { $health = [string]$container.State.Health.Status }
    $bindings = $container.NetworkSettings.Ports.'8080/tcp'
    if ($bindings -and $bindings.Count -gt 0) { $hostPort = [string]$bindings[0].HostPort }
    $image = [string]$container.Config.Image
}

$installedImages = @()
foreach ($tag in @('local/llama-cpp:cpu-prebuilt','local/llama-cpp:cuda-prebuilt','local/llama-cpp:cpu','local/llama-cpp:cuda')) {
    & docker image inspect $tag *> $null
    if ($LASTEXITCODE -eq 0) { $installedImages += $tag }
}
$gpuNames = @(& nvidia-smi --query-gpu=name --format=csv,noheader 2>$null)
if ($LASTEXITCODE -ne 0) { $gpuNames = @() }
$configuredModel = ''
$configuredContext = '8192'
$configuredShift = 'false'
$configuredRouterMode = 'false'
$envPath = Join-Path (Get-Location) '.env'
if (Test-Path -LiteralPath $envPath) {
    $modelLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_MODEL\s*=' } | Select-Object -Last 1
    if ($modelLine -match '^\s*LLAMA_MODEL\s*=\s*(.*)$') { $configuredModel = $matches[1].Trim().Trim('"').Trim("'") }
    $contextLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_CTX\s*=' } | Select-Object -Last 1
    if ($contextLine -match '^\s*LLAMA_CTX\s*=\s*(.*)$') { $configuredContext = $matches[1].Trim().Trim('"').Trim("'") }
    $shiftLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_CONTEXT_SHIFT\s*=' } | Select-Object -Last 1
    if ($shiftLine -match '^\s*LLAMA_CONTEXT_SHIFT\s*=\s*(.*)$') { $configuredShift = $matches[1].Trim().Trim('"').Trim("'") }
    $routerLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_ROUTER_MODE\s*=' } | Select-Object -Last 1
    if ($routerLine -match '^\s*LLAMA_ROUTER_MODE\s*=\s*(.*)$') { $configuredRouterMode = $matches[1].Trim().Trim('"').Trim("'") }
}

Write-Host ''
Write-Host 'LLAMA.CPP MANAGER' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor DarkGray
if ($state -eq 'running') {
    $serviceColor = if ($health -eq 'healthy') { [ConsoleColor]::Green } else { [ConsoleColor]::Yellow }
    Write-Host "Service: RUNNING ($health)" -ForegroundColor $serviceColor
    if ($hostPort) { Write-Host "Address: http://localhost:$hostPort  |  API: http://localhost:$hostPort/v1" -ForegroundColor Cyan }
    else { Write-Host 'No host port is published. Choose Restart service to recreate the container with its saved port setting.' -ForegroundColor Yellow }
    if ($image) { Write-Host "Image:   $image" -ForegroundColor DarkGray }
} elseif ($state -eq 'exited' -or $state -eq 'created') {
    Write-Host 'Service: STOPPED. Choose Start service to start the installed container.' -ForegroundColor Yellow
    if ($image) { Write-Host "Image:   $image" -ForegroundColor DarkGray }
    if ($hostPort) { Write-Host "Port:    host $hostPort -> container 8080/tcp" -ForegroundColor DarkGray }
} else {
    if ($installedImages.Count -gt 0) { Write-Host 'Service: NOT RUNNING. Choose Start service to create it from an installed image.' -ForegroundColor Yellow }
    else { Write-Host 'Service: NOT INSTALLED. Choose Install or reinstall to set it up.' -ForegroundColor Yellow }
}
if ($installedImages.Count -gt 0) { Write-Host ('Installed images: ' + ($installedImages -join ', ')) -ForegroundColor Green }
else { Write-Host 'Installed images: none' -ForegroundColor DarkGray }
if ($gpuNames.Count -gt 0) { Write-Host ('NVIDIA GPU: ' + ($gpuNames -join ', ')) -ForegroundColor Green }
else { Write-Host 'NVIDIA GPU: not detected (CPU mode remains available)' -ForegroundColor DarkGray }
if ($configuredModel) { Write-Host "Configured model: $configuredModel" -ForegroundColor Cyan }
else { Write-Host 'Configured model: none (use Add or switch model)' -ForegroundColor Yellow }
Write-Host 'Downloaded models: .\models\downloaded    |    Your own GGUF files: .\models\manual' -ForegroundColor DarkGray
$shiftLabel = if ($configuredShift -match '^(?i:true|yes|1|on)$') { 'ON' } else { 'OFF' }
Write-Host "Context window: $configuredContext tokens | Context shifting: $shiftLabel" -ForegroundColor Cyan
if ($configuredRouterMode -match '^(?i:true|yes|1|on)$') { Write-Host 'Model service: multi-model router (models load on demand)' -ForegroundColor Green }

Write-Host ''
Write-Host 'SERVICE AND ACCESS' -ForegroundColor Cyan
Write-Host '  1. Start service / show its address'
Write-Host '  2. Stop service'
Write-Host '  3. Restart service'
Write-Host '  4. Show status and connection instructions'
Write-Host ''
Write-Host 'INSTALLATION' -ForegroundColor Cyan
Write-Host '  5. Install or reinstall llama.cpp'
Write-Host '  6. Uninstall llama.cpp images and container (keeps all files under models)'
Write-Host ''
Write-Host 'MODELS' -ForegroundColor Cyan
Write-Host '  7. Add or switch model (downloads if needed and starts the service)'
Write-Host ''
Write-Host 'CONFIGURATION' -ForegroundColor Cyan
Write-Host '  8. Configure context window and context shifting'
Write-Host ''
Write-Host 'MODEL CACHE' -ForegroundColor Cyan
Write-Host '  9. List or delete tool-downloaded models (local files in models\manual stay untouched)'
Write-Host ''
Write-Host 'HUGGING FACE' -ForegroundColor Cyan
$tokenLine = Get-Content -LiteralPath $envPath -ErrorAction SilentlyContinue | Where-Object { $_ -match '^\s*HF_TOKEN\s*=' } | Select-Object -Last 1
if ($tokenLine -match '^\s*HF_TOKEN\s*=\s*.+$') { Write-Host 'Token: saved (hidden)' -ForegroundColor Green } else { Write-Host 'Token: not set' -ForegroundColor DarkGray }
Write-Host '  10. Set or remove Hugging Face token'
Write-Host ''
Write-Host 'OPENCODE' -ForegroundColor Cyan
Write-Host '  11. Configure or undo OpenCode connection'
Write-Host ''
Write-Host 'WEB SEARCH' -ForegroundColor Cyan
Write-Host '  12. Configure OpenCode web search (SearXNG)'
Write-Host ''
Write-Host 'Q. Quit' -ForegroundColor Gray
Write-Host ''

while ($true) {
    $selection = Read-Host 'Choose [1-12, Q to quit]'
    switch ($selection) {
        { $_ -match '^(?i:q)$' } { exit 27 }
        '1' { exit 21 }
        '2' { exit 22 }
        '3' { exit 23 }
        '4' { exit 24 }
        '5' { exit 25 }
        '6' { exit 26 }
        '7' { exit 28 }
        '8' { exit 29 }
        '9' { exit 30 }
        '10' { exit 31 }
        '11' { exit 32 }
        '12' { exit 33 }
        default { Write-Host 'Enter a number from 1 to 12, or Q to quit.' -ForegroundColor Yellow }
    }
}
