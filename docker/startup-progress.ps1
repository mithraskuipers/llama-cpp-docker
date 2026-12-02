param(
    [string]$ContainerId = '',
    [string]$ContainerState = 'waiting',
    [string]$HealthStatus = 'starting',
    [int]$ElapsedSeconds = 0,
    [switch]$Ready,
    [switch]$Existing
)

$script:PanelWidth = 78
function Write-PanelBorder {
    Write-Host ('+' + ('-' * $script:PanelWidth) + '+') -ForegroundColor Green
}
function Write-PanelTitle {
    param([string]$Title, [ConsoleColor]$Color = [ConsoleColor]::Green)
    $left = [int][math]::Floor(($script:PanelWidth - $Title.Length) / 2)
    $content = $Title.PadLeft($left + $Title.Length).PadRight($script:PanelWidth)
    Write-Host "|$content|" -ForegroundColor $Color
}
function Write-PanelRow {
    param([string]$Text, [ConsoleColor]$Color = [ConsoleColor]::Gray)
    $remaining = $Text
    while ($remaining.Length -gt ($script:PanelWidth - 2)) {
        $cut = $remaining.LastIndexOf(' ', $script:PanelWidth - 2)
        if ($cut -lt 1) { $cut = $script:PanelWidth - 2 }
        Write-Host ('| {0,-76} |' -f $remaining.Substring(0, $cut)) -ForegroundColor $Color
        $remaining = $remaining.Substring($cut).TrimStart()
    }
    Write-Host ('| {0,-76} |' -f $remaining) -ForegroundColor $Color
}

if ($Existing) {
    $inspectText = & docker inspect llama-cpp 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $inspectText) { exit 1 }
    $containers = ($inspectText -join [Environment]::NewLine) | ConvertFrom-Json
    $container = $containers[0]
    $state = [string]$container.State.Status
    $health = 'not available'
    if ($container.State.Health) { $health = [string]$container.State.Health.Status }
    $bindings = $container.NetworkSettings.Ports.'8080/tcp'
    $port = 'not published'
    if ($bindings -and $bindings.Count -gt 0) { $port = [string]$bindings[0].HostPort }
    $image = [string]$container.Config.Image
    if ($state -ne 'running') { $title = 'LLAMA.CPP IS STOPPED'; $statusColor = [ConsoleColor]::Yellow }
    elseif ($health -eq 'healthy') { $title = 'LLAMA.CPP IS ALREADY RUNNING'; $statusColor = [ConsoleColor]::Green }
    elseif ($health -eq 'starting') { $title = 'LLAMA.CPP IS STARTING'; $statusColor = [ConsoleColor]::Yellow }
    elseif ($health -eq 'unhealthy') { $title = 'LLAMA.CPP NEEDS ATTENTION'; $statusColor = [ConsoleColor]::Red }
    else { $title = 'LLAMA.CPP IS RUNNING'; $statusColor = [ConsoleColor]::Green }

    Write-Host ''
    Write-Host ('+' + ('-' * $script:PanelWidth) + '+') -ForegroundColor $statusColor
    Write-PanelTitle $title $statusColor
    Write-Host ('+' + ('-' * $script:PanelWidth) + '+') -ForegroundColor $statusColor
    if ($state -ne 'running') {
        Write-PanelRow 'Service: stopped. The installed container is ready to start.' Yellow
        Write-PanelRow "Container image: $image"
        if ($port -ne 'not published') { Write-PanelRow "Configured port: host $port -> container 8080/tcp" }
        Write-PanelRow 'Next step: return to the main menu and choose 1. Start service.' Cyan
        Write-PanelRow 'Downloaded and local model files under models/ are preserved.'
        Write-Host ('+' + ('-' * $script:PanelWidth) + '+') -ForegroundColor $statusColor
        Write-Host ''
        exit 0
    }
    Write-PanelRow "Service: $state; health: $health" $statusColor
    Write-PanelRow "Container image: $image"
    Write-PanelRow "Published port: Windows host $port -> container 8080/tcp"
    if ($port -ne 'not published') {
        Write-PanelRow "Windows apps and browsers: http://localhost:$port" Cyan
        Write-PanelRow "WSL mirrored networking: http://localhost:$port" Cyan
        Write-PanelRow 'WSL2 default NAT: use the Windows host IP for the port.'
        Write-PanelRow 'HOST_IP=$(ip route show | awk ''/default/ {print $3; exit}'')'
        Write-PanelRow "Then test: curl http://`$HOST_IP:$port/health"
        Write-PanelRow "API base URL on Windows: http://localhost:$port/v1" Cyan
        Write-PanelRow "API base URL in WSL NAT: http://<Windows-host-IP>:$port/v1" Cyan
    }
    Write-PanelRow 'OpenAI-compatible chat endpoint: POST /v1/chat/completions'
    if ($port -ne 'not published') { Write-PanelRow "Health check: http://localhost:$port/health" }
    else { Write-PanelRow 'No host port is currently published for 8080/tcp.' }
    Write-PanelRow 'List models: GET /v1/models'
    Write-PanelRow 'Live logs: docker logs -f llama-cpp' DarkGray
    Write-PanelRow 'Stop: stop.bat on Windows, ./stop.sh on Linux or WSL'
    Write-Host ('+' + ('-' * $script:PanelWidth) + '+') -ForegroundColor $statusColor
    Write-Host ''
    if ($health -eq 'unhealthy') {
        Write-Host 'Recent container logs:' -ForegroundColor Red
        & docker logs --tail 40 llama-cpp
        Write-Host ''
    }
    exit 0
}

if ($Ready) {
    $elapsedLabel = if ($ElapsedSeconds -ge 60) {
        '{0}m {1}s' -f [math]::Floor($ElapsedSeconds / 60), ($ElapsedSeconds % 60)
    } else {
        '{0}s' -f $ElapsedSeconds
    }
    Write-Host ''
    Write-PanelBorder
    Write-PanelTitle 'LLAMA.CPP IS READY'
    Write-PanelBorder
    Write-PanelRow 'Service: running and healthy' Green
    $port = $env:APP_READY_PORT
    if (-not $port) { $port = '8080' }
    if ($port -eq 'not published') {
        Write-PanelRow 'No host port is published for container port 8080/tcp.' Yellow
        Write-PanelRow 'The service is healthy inside Docker but cannot be reached from Windows or WSL.' Yellow
        Write-PanelRow 'Choose Restart service to recreate it with the current port settings.' Cyan
    } else {
        Write-PanelRow "Published port: Windows host $port -> container 8080/tcp"
        Write-PanelRow "Windows apps and browsers: http://localhost:$port" Cyan
        Write-PanelRow "WSL mirrored networking: http://localhost:$port" Cyan
        Write-PanelRow 'WSL2 default NAT: use the Windows host IP for the port.'
        Write-PanelRow 'HOST_IP=$(ip route show | awk ''/default/ {print $3; exit}'')'
        Write-PanelRow "Then test: curl http://`$HOST_IP:$port/health"
        Write-PanelRow "API base URL on Windows: http://localhost:$port/v1" Cyan
        Write-PanelRow "API base URL in WSL NAT: http://<Windows-host-IP>:$port/v1" Cyan
        Write-PanelRow 'OpenAI-compatible chat: POST /v1/chat/completions'
        Write-PanelRow 'Health check: /health    Model list: /v1/models'
    }
    Write-PanelRow "Backend: $env:APP_READY_BACKEND ($env:APP_READY_IMAGE image)"
    Write-PanelRow "Started: $elapsedLabel"
    Write-PanelRow "Logs: $env:APP_READY_LOG_COMMAND" DarkGray
    Write-PanelRow 'Stop: stop.bat'
    Write-PanelBorder
    Write-Host ''
    exit 0
}

if ($ElapsedSeconds -gt 0 -and $ElapsedSeconds % 30 -eq 0) {
    $elapsedLabel = if ($ElapsedSeconds -ge 60) {
        '{0}m {1}s' -f [math]::Floor($ElapsedSeconds / 60), ($ElapsedSeconds % 60)
    } else {
        '{0}s' -f $ElapsedSeconds
    }
    Write-Host "  Still starting after $elapsedLabel. Container: $ContainerState. Server health: $HealthStatus." -ForegroundColor Yellow
}

if (-not $ContainerId) { exit 0 }
$downloadProgress = $null
$loadProgress = $null
$sseLines = @(& docker exec $ContainerId curl -fsS --no-buffer --max-time 1 'http://127.0.0.1:8080/models/sse' 2>$null)
foreach ($line in $sseLines) {
    if ([string]$line -notmatch '^data:\s*(\{.*\})\s*$') { continue }
    $jsonText = ([string]$line -replace '^data:\s*', '').Trim()
    try { $event = ConvertFrom-Json -InputObject $jsonText -ErrorAction Stop } catch { continue }
    # llama.cpp wraps the per-file counters in data.progress.
    if ($event.event -eq 'download_progress') { $downloadProgress = $event.data.progress }
    elseif ($event.event -eq 'model_status' -and $event.data.status -eq 'loading') { $loadProgress = $event.data.progress }
}
$downloadedBytes = [long]0
$totalBytes = [long]0
if ($downloadProgress) {
    foreach ($file in $downloadProgress.PSObject.Properties) {
        $downloadedBytes += [long]$file.Value.done
        $totalBytes += [long]$file.Value.total
    }
}
$logLines = @(& docker logs --since 10s --tail 40 $ContainerId 2>&1)
if ($LASTEXITCODE -eq 0 -and $logLines.Count -gt 0) {
    Write-Host ''
    Write-Host '  SERVER ACTIVITY' -ForegroundColor Cyan
}
foreach ($line in $logLines) {
    $text = [string]$line
    if ($text -match 'model loaded|listening on') {
        Write-Host "    $text" -ForegroundColor Green
    } else {
        Write-Host "    $text" -ForegroundColor DarkGray
    }
}
$percent = $null
if ($totalBytes -gt 0) {
    $percent = [math]::Min(100, [math]::Floor(100 * $downloadedBytes / $totalBytes))
    $filled = [int][math]::Floor(24 * $percent / 100)
    $bar = ('#' * $filled) + ('.' * (24 - $filled))
    Write-Host ("  MODEL DOWNLOAD  [{0}] {1:N0}%  ({2:N1} / {3:N1} GB)" -f $bar,$percent,($downloadedBytes / 1GB),($totalBytes / 1GB)) -ForegroundColor Cyan
} elseif ($loadProgress -and $null -ne $loadProgress.value) {
    $stage = [string]$loadProgress.current
    $percent = [math]::Min(100, [math]::Floor(100 * [double]$loadProgress.value))
    Write-Host ("  MODEL LOAD      {0}%  {1}" -f $percent,$stage) -ForegroundColor Cyan
} else {
    Write-Host '  MODEL STATUS    No download progress reported. llama.cpp may be loading cached files; missing files will show download progress here.' -ForegroundColor Cyan
}
