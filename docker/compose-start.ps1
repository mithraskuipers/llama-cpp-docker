param(
    [ValidateSet('cpu', 'cuda')][string]$Profile = 'cpu',
    [ValidateSet('source', 'prebuilt')][string]$ImageMode = 'source',
    [switch]$StartInstalled,
    [switch]$RouterMode
)

$composeFiles = @('docker/docker-compose.yml')
if ($Profile -eq 'cuda') { $composeFiles += 'docker/docker-compose.cuda.yml' }
if ($ImageMode -eq 'prebuilt' -and $Profile -eq 'cpu') { $composeFiles += 'docker/docker-compose.prebuilt.yml' }
if ($ImageMode -eq 'prebuilt' -and $Profile -eq 'cuda') { $composeFiles += 'docker/docker-compose.prebuilt.cuda.yml' }
$expectedImage = if ($ImageMode -eq 'prebuilt') { "local/llama-cpp:$Profile-prebuilt" } else { "local/llama-cpp:$Profile" }
if ($StartInstalled) {
    & docker image inspect $expectedImage *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: Installed image $expectedImage was not found. Choose Install or reinstall from the main menu." -ForegroundColor Red
        exit 3
    }
}
$composeArgs = @('compose', '--env-file', '.env')
foreach ($file in $composeFiles) { $composeArgs += @('-f', $file) }
if ($StartInstalled) { $composeArgs += @('up', '-d', '--no-build', '--force-recreate') }
else { $composeArgs += @('up', '-d', '--build', '--force-recreate') }

$portFromEnvironment = -not [string]::IsNullOrWhiteSpace($env:LLAMA_PORT)
$portText = $env:LLAMA_PORT
if (-not $portFromEnvironment) {
    $envPath = Join-Path (Get-Location) '.env'
    if (Test-Path -LiteralPath $envPath) {
        $portLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_PORT\s*=' } | Select-Object -Last 1
        if ($portLine -match '^\s*LLAMA_PORT\s*=\s*([^#\s]+)') { $portText = $matches[1].Trim('"').Trim("'") }
    }
}
if ([string]::IsNullOrWhiteSpace($portText)) { $portText = '8080' }
$startingPort = 0
if (-not [int]::TryParse($portText, [ref]$startingPort) -or $startingPort -lt 1 -or $startingPort -gt 65535) {
    Write-Host "ERROR: LLAMA_PORT must be a number from 1 to 65535. Current value: $portText" -ForegroundColor Red
    exit 2
}

$envPath = Join-Path (Get-Location) '.env'
$modelText = ''
if (Test-Path -LiteralPath $envPath) {
    $modelLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_MODEL\s*=' } | Select-Object -Last 1
    if ($modelLine -match '^\s*LLAMA_MODEL\s*=\s*(.*)$') { $modelText = $matches[1].Trim() }
}
if ($modelText.Length -ge 2 -and (($modelText.StartsWith('"') -and $modelText.EndsWith('"')) -or ($modelText.StartsWith("'") -and $modelText.EndsWith("'")))) {
    $modelText = $modelText.Substring(1, $modelText.Length - 2)
}
$routerModeText = 'false'
if (Test-Path -LiteralPath $envPath) {
    $routerLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_ROUTER_MODE\s*=' } | Select-Object -Last 1
    if ($routerLine -match '^\s*LLAMA_ROUTER_MODE\s*=\s*(.*)$') { $routerModeText = $matches[1].Trim().Trim('"').Trim("'") }
}
if ([string]::IsNullOrWhiteSpace($modelText) -and $routerModeText -notmatch '^(?i:true|yes|1|on)$') {
    Write-Host 'ERROR: No model is configured in .env. Choose a model in the setup prompt before starting the service.' -ForegroundColor Red
    exit 2
}
$modelsRoot = Join-Path (Get-Location) 'models'
$downloadRoot = Join-Path $modelsRoot 'downloaded'
$legacyRoot = Join-Path (Get-Location) 'cache'
$null = New-Item -ItemType Directory -Force -Path (Join-Path $modelsRoot 'manual'), (Join-Path $downloadRoot 'llama.cpp'), (Join-Path $downloadRoot 'huggingface')
function Move-ModelTreeSafely {
    param([string]$Source, [string]$Destination)
    if (-not (Test-Path -LiteralPath $Source -PathType Container)) { return }
    $null = New-Item -ItemType Directory -Force -Path $Destination
    foreach ($entry in Get-ChildItem -LiteralPath $Source -Force -ErrorAction SilentlyContinue) {
        $target = Join-Path $Destination $entry.Name
        if (-not (Test-Path -LiteralPath $target)) {
            Move-Item -LiteralPath $entry.FullName -Destination $target
        } elseif ($entry.PSIsContainer -and (Get-Item -LiteralPath $target).PSIsContainer) {
            Move-ModelTreeSafely -Source $entry.FullName -Destination $target
        } else {
            Write-Host "Kept a conflicting legacy cache item in $($entry.FullName); the file was not overwritten." -ForegroundColor Yellow
        }
    }
    if (-not (Get-ChildItem -LiteralPath $Source -Force -ErrorAction SilentlyContinue | Select-Object -First 1)) {
        Remove-Item -LiteralPath $Source -Force -ErrorAction SilentlyContinue
    }
}
$legacyLlama = Join-Path $legacyRoot 'llama.cpp'
$legacyHuggingFace = Join-Path $legacyRoot 'huggingface'
if ((Test-Path -LiteralPath $legacyLlama) -or (Test-Path -LiteralPath $legacyHuggingFace)) {
    $running = (& docker inspect --format '{{.State.Running}}' llama-cpp 2>$null) -eq 'true'
    if ($running) {
        Write-Host 'Stopping llama.cpp briefly to organize existing downloads under .\models.' -ForegroundColor Yellow
        & docker stop --time 10 llama-cpp *> $null
        if ($LASTEXITCODE -ne 0) { Write-Host 'Could not stop the service before moving its model cache.' -ForegroundColor Red; exit 4 }
    }
    Move-ModelTreeSafely -Source $legacyLlama -Destination (Join-Path $downloadRoot 'llama.cpp')
    Move-ModelTreeSafely -Source $legacyHuggingFace -Destination (Join-Path $downloadRoot 'huggingface')
    Remove-Item -LiteralPath $legacyRoot -Force -ErrorAction SilentlyContinue
}
# The model picker runs in a child PowerShell process. Read its saved choice
# here so Compose cannot pass an empty inherited LLAMA_MODEL into the container.
$env:LLAMA_MODEL = $modelText
$hfFileText = ''
if (Test-Path -LiteralPath $envPath) {
    $hfFileLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_ARG_HF_FILE\s*=' } | Select-Object -Last 1
    if ($hfFileLine -match '^\s*LLAMA_ARG_HF_FILE\s*=\s*(.*)$') { $hfFileText = $matches[1].Trim().Trim('"').Trim("'") }
}
$env:LLAMA_ARG_HF_FILE = $hfFileText
$tokenLine = ''
if (Test-Path -LiteralPath $envPath) {
    $tokenLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*HF_TOKEN\s*=' } | Select-Object -Last 1
}
if ($tokenLine -match '^\s*HF_TOKEN\s*=\s*(.*)$') {
    $tokenText = $matches[1].Trim()
    if ($tokenText.Length -ge 2 -and (($tokenText.StartsWith('"') -and $tokenText.EndsWith('"')) -or ($tokenText.StartsWith("'") -and $tokenText.EndsWith("'")))) {
        $tokenText = $tokenText.Substring(1, $tokenText.Length - 2)
    }
    $env:HF_TOKEN = $tokenText
} else {
    $env:HF_TOKEN = ''
}
$contextText = '8192'
$contextShiftText = 'false'
if (Test-Path -LiteralPath $envPath) {
    $contextLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_CTX\s*=' } | Select-Object -Last 1
    if ($contextLine -match '^\s*LLAMA_CTX\s*=\s*(.*)$') { $contextText = $matches[1].Trim().Trim('"').Trim("'") }
    $shiftLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_CONTEXT_SHIFT\s*=' } | Select-Object -Last 1
    if ($shiftLine -match '^\s*LLAMA_CONTEXT_SHIFT\s*=\s*(.*)$') { $contextShiftText = $matches[1].Trim().Trim('"').Trim("'") }
}
$env:LLAMA_CTX = $contextText
$env:LLAMA_CONTEXT_SHIFT = $contextShiftText
$env:LLAMA_ROUTER_MODE = 'false'
$env:LLAMA_MODELS_MAX = '1'
if (Test-Path -LiteralPath $envPath) {
    $routerLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_ROUTER_MODE\s*=' } | Select-Object -Last 1
    if ($routerLine -match '^\s*LLAMA_ROUTER_MODE\s*=\s*(.*)$') { $env:LLAMA_ROUTER_MODE = $matches[1].Trim().Trim('"').Trim("'") }
    $modelsMaxLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_MODELS_MAX\s*=' } | Select-Object -Last 1
    if ($modelsMaxLine -match '^\s*LLAMA_MODELS_MAX\s*=\s*(.*)$') { $env:LLAMA_MODELS_MAX = $matches[1].Trim().Trim('"').Trim("'") }
}
if ($RouterMode) {
    $env:LLAMA_ROUTER_MODE = 'true'
    $env:LLAMA_MODEL = ''
    $env:LLAMA_ARG_HF_FILE = ''
    Write-Host 'Starting llama.cpp in router mode without loading the saved single-model selection.' -ForegroundColor Cyan
}
$tempLog = Join-Path $env:TEMP ('llama-compose-start-' + [guid]::NewGuid().ToString('N') + '.log')
$existingState = (& docker inspect --format '{{.State.Status}}' llama-cpp 2>$null | Select-Object -First 1)
$existingPort = (& docker inspect --format '{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>$null | Select-Object -First 1)
if ($existingPort) { $existingPort = $existingPort.Trim() }

function Test-PortOccupied {
    param([int]$Port)
    $otherContainers = @(& docker ps --filter "publish=$Port" --format '{{.Names}}' 2>$null | Where-Object { $_ -and $_ -ne 'llama-cpp' })
    if ($otherContainers.Count -gt 0) { return $true }
    if ($existingState -eq 'running' -and $existingPort -eq [string]$Port) { return $false }
    try {
        return [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1)
    } catch {
        return $false
    }
}

function Save-PortToEnv {
    param([int]$Port)
    $lines = @()
    if (Test-Path -LiteralPath $envPath) { $lines = [System.IO.File]::ReadAllLines($envPath) }
    $updated = New-Object 'System.Collections.Generic.List[string]'
    $written = $false
    foreach ($line in $lines) {
        if ($line -match '^\s*LLAMA_PORT\s*=') {
            if (-not $written) { $updated.Add("LLAMA_PORT=$Port"); $written = $true }
        } else { $updated.Add($line) }
    }
    if (-not $written) { $updated.Add("LLAMA_PORT=$Port") }
    [System.IO.File]::WriteAllLines($envPath, $updated.ToArray(), [System.Text.UTF8Encoding]::new($false))
}

for ($attempt = 0; $attempt -lt 25; $attempt++) {
    $port = (($startingPort - 1 + $attempt) % 65535) + 1
    if (Test-PortOccupied $port) {
        $next = (($port) % 65535) + 1
        Write-Host "Port $port is already in use. Trying port $next..." -ForegroundColor Yellow
        continue
    }

    $env:LLAMA_PORT = [string]$port
    if ($port -eq $startingPort) { Write-Host "Starting llama.cpp on host port $port..." }
    else { Write-Host "Trying host port $port..." -ForegroundColor Cyan }
    [System.IO.File]::WriteAllText($tempLog, '')
    & docker @composeArgs 2>&1 | ForEach-Object {
        if ($_ -is [System.Management.Automation.ErrorRecord]) { $line = $_.Exception.Message }
        else { $line = [string]$_ }
        [Console]::Out.WriteLine($line)
        [System.IO.File]::AppendAllText($tempLog, $line + [Environment]::NewLine)
    }
    $composeExitCode = $LASTEXITCODE
    if ($composeExitCode -eq 0) {
        $publishedPort = (& docker inspect --format '{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>$null | Select-Object -First 1)
        if ($publishedPort -notmatch '^\d+$') {
            Write-Host 'ERROR: llama.cpp started, but Docker did not publish container port 8080 to the host.' -ForegroundColor Red
            Write-Host 'The Compose port mapping was not applied. The service cannot be reached from Windows or WSL.' -ForegroundColor Yellow
            Write-Host 'Review the resolved Compose configuration with: docker compose --env-file .env -f docker/docker-compose.yml config' -ForegroundColor Yellow
            Remove-Item -LiteralPath $tempLog -Force -ErrorAction SilentlyContinue
            exit 1
        }
        if ($port -ne $startingPort) {
            if ($portFromEnvironment) {
                Write-Host "The service is using port $port. The LLAMA_PORT environment variable overrides .env." -ForegroundColor Yellow
            } else {
                Save-PortToEnv $port
                Write-Host "The service is using port $port. Saved LLAMA_PORT=$port in .env for future starts." -ForegroundColor Green
            }
        }
        Remove-Item -LiteralPath $tempLog -Force -ErrorAction SilentlyContinue
        exit 0
    }

    $failureText = ''
    if (Test-Path -LiteralPath $tempLog) { $failureText = Get-Content -LiteralPath $tempLog -Raw }
    if ($failureText -match '(?i)port is already allocated|address already in use|ports are not available|failed to bind host port|only one usage of each socket address|forbidden by its access permissions') {
        $next = (($port) % 65535) + 1
        Write-Host "Port $port could not be bound. Trying port $next..." -ForegroundColor Yellow
        continue
    }
    Write-Host "ERROR: Docker could not start llama.cpp on port $port. See the Docker output above." -ForegroundColor Red
    Remove-Item -LiteralPath $tempLog -Force -ErrorAction SilentlyContinue
    exit $composeExitCode
}

Remove-Item -LiteralPath $tempLog -Force -ErrorAction SilentlyContinue
Write-Host "ERROR: Could not find an available host port after 25 attempts starting at $startingPort. Set LLAMA_PORT in .env to a free port." -ForegroundColor Red
exit 1
