param(
    [string]$ContainerId = '',
    [string]$ContainerState = 'waiting',
    [string]$HealthStatus = 'starting',
    [int]$ElapsedSeconds = 0,
    [switch]$Ready
)

if ($Ready) {
    $elapsedLabel = if ($ElapsedSeconds -ge 60) {
        '{0}m {1}s' -f [math]::Floor($ElapsedSeconds / 60), ($ElapsedSeconds % 60)
    } else {
        '{0}s' -f $ElapsedSeconds
    }
    $rule = '+------------------------------------------------------------------+'
    Write-Host ''
    Write-Host $rule -ForegroundColor Green
    Write-Host '|                     LLAMA.CPP IS READY                         |' -ForegroundColor Green
    Write-Host $rule -ForegroundColor Green
    Write-Host '  Service:   running and healthy' -ForegroundColor Green
    Write-Host '  Address:   http://localhost:8080' -ForegroundColor Cyan
    Write-Host "  Backend:   $env:APP_READY_BACKEND ($env:APP_READY_IMAGE image)"
    Write-Host "  Started:   $elapsedLabel"
    Write-Host "  Logs:      $env:APP_READY_LOG_COMMAND" -ForegroundColor DarkGray
    Write-Host '  Stop:      stop.bat'
    Write-Host $rule -ForegroundColor Green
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
$logLines = @(& docker logs --since 10s --tail 40 $ContainerId 2>&1)
if ($LASTEXITCODE -ne 0 -or $logLines.Count -eq 0) { exit 0 }

Write-Host ''
Write-Host '  SERVER ACTIVITY' -ForegroundColor Cyan
foreach ($line in $logLines) {
    $text = [string]$line
    if ($text -match 'model loaded|listening on') {
        Write-Host "    $text" -ForegroundColor Green
    } else {
        Write-Host "    $text" -ForegroundColor DarkGray
    }
}
