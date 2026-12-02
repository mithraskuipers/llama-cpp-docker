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
    $width = 78
    $rule = '+' + ('-' * $width) + '+'
    $title = 'LLAMA.CPP IS READY'
    $titleLeft = [int][math]::Floor(($width - $title.Length) / 2)
    $titleLine = $title.PadLeft($titleLeft + $title.Length).PadRight($width)
    function Write-ReadyRow {
        param([string]$Text, [ConsoleColor]$Color = [ConsoleColor]::Gray)
        $remaining = $Text
        while ($remaining.Length -gt 76) {
            $cut = $remaining.LastIndexOf(' ', 76)
            if ($cut -lt 1) { $cut = 76 }
            Write-Host ('| {0,-76} |' -f $remaining.Substring(0, $cut)) -ForegroundColor $Color
            $remaining = $remaining.Substring($cut).TrimStart()
        }
        Write-Host ('| {0,-76} |' -f $remaining) -ForegroundColor $Color
    }
    Write-Host ''
    Write-Host $rule -ForegroundColor Green
    Write-Host "|$titleLine|" -ForegroundColor Green
    Write-Host $rule -ForegroundColor Green
    Write-ReadyRow 'Service: running and healthy' Green
    Write-ReadyRow 'Address: http://localhost:8080' Cyan
    Write-ReadyRow "Backend: $env:APP_READY_BACKEND ($env:APP_READY_IMAGE image)"
    Write-ReadyRow "Started: $elapsedLabel"
    Write-ReadyRow "Logs: $env:APP_READY_LOG_COMMAND" DarkGray
    Write-ReadyRow 'Stop: stop.bat'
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
