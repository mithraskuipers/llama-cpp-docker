param()

$ErrorActionPreference = 'Stop'
trap {
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
Set-Location $root
$envPath = Join-Path $root '.env'

function Get-EnvValue([string]$Name, [string]$Fallback = '') {
    $line = Get-Content -LiteralPath $envPath -ErrorAction SilentlyContinue | Where-Object { $_ -match ('^\s*' + [regex]::Escape($Name) + '\s*=') } | Select-Object -Last 1
    if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(.*)$')) { return $matches[1].Trim().Trim('"').Trim("'") }
    return $Fallback
}
function Invoke-ComposeStart {
    $backend = Get-EnvValue 'LLAMA_ROUTER_MODE' 'true'
    if ($backend -notmatch '^(?i:true|yes|1|on)$') { throw 'Router mode is no longer enabled. Return to the model menu and retry.' }
    $installation = ''
    if (Test-Path -LiteralPath (Join-Path $root '.backend')) { $installation = (Get-Content -LiteralPath (Join-Path $root '.backend') -Raw).Trim() }
    if (-not $installation) {
        $image = (& docker inspect --format '{{.Config.Image}}' llama-cpp 2>$null | Select-Object -First 1)
        if ($image -match ':cuda-prebuilt$') { $installation = 'cuda-prebuilt' }
        elseif ($image -match ':cpu-prebuilt$') { $installation = 'cpu-prebuilt' }
        elseif ($image -match ':cuda$') { $installation = 'cuda' }
        elseif ($image -match ':cpu$') { $installation = 'cpu' }
    }
    if (-not $installation) { throw 'No saved llama.cpp image choice was found. Install llama.cpp first.' }
    $profile = if ($installation -match '^cuda') { 'cuda' } else { 'cpu' }
    $mode = if ($installation -match 'prebuilt') { 'prebuilt' } else { 'source' }
    Write-Host 'Starting the multi-model service from the installed image...' -ForegroundColor Cyan
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'docker/compose-start.ps1') -Profile $profile -ImageMode $mode -StartInstalled -RouterMode
    if ($LASTEXITCODE -ne 0) { throw 'Docker could not start the installed llama.cpp image.' }
}

$model = Get-EnvValue 'LLAMA_MODEL'
if (-not $model) { Write-Host 'Choose a Hugging Face model in option 7 before starting a download.' -ForegroundColor Yellow; exit 1 }
if ($model -notmatch '(?i)\.gguf$' -and $model -notmatch '^[^/\s]+/[^/\s]+(?::[^/\s]+)?$') {
    Write-Host 'Router downloads need a Hugging Face model in user/repository:quantization format.' -ForegroundColor Red
    exit 1
}
if (Get-EnvValue 'LLAMA_ARG_HF_FILE') {
    Write-Host 'The selected model uses an individual Hugging Face file. Router mode downloads repository quantizations instead.' -ForegroundColor Yellow
    Write-Host 'Choose the model again and enter a repository with a quantization tag such as Q4_K_M.' -ForegroundColor Yellow
    exit 1
}

$containerEnv = @(& docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' llama-cpp 2>$null)
$configuredAsRouter = ($containerEnv -contains 'LLAMA_ROUTER_MODE=true')
$serviceState = (& docker inspect --format '{{.State.Status}}' llama-cpp 2>$null | Select-Object -First 1)
$hostPort = (& docker inspect --format '{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>$null | Select-Object -First 1)
if ($serviceState -ne 'running' -or -not $configuredAsRouter -or $hostPort -notmatch '^\d+$') { Invoke-ComposeStart }
$containerEnv = @(& docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' llama-cpp 2>$null)
if ($containerEnv -notcontains 'LLAMA_ROUTER_MODE=true') {
    throw 'The container did not start in router mode. It was not used for downloading. Review the saved mode in .env and retry.'
}
$hostPort = (& docker inspect --format '{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}' llama-cpp 2>$null | Select-Object -First 1)
if ($hostPort -notmatch '^\d+$') { throw 'The router is running, but Docker did not publish container port 8080. The download cannot reach it from Windows. Check the Docker Compose port mapping and restart the service.' }
$port = [int]$hostPort
$baseUrl = "http://127.0.0.1:$port"
Write-Host "Waiting for the router at $baseUrl..." -ForegroundColor Cyan
$ready = $false
for ($attempt = 0; $attempt -lt 90; $attempt++) {
    try { $null = Invoke-RestMethod -Uri "$baseUrl/health" -TimeoutSec 3; $ready = $true; break } catch { Start-Sleep -Seconds 2 }
    $currentState = (& docker inspect --format '{{.State.Status}}' llama-cpp 2>$null | Select-Object -First 1)
    if ($currentState -ne 'running') {
        Write-Host 'The router container stopped before its health endpoint became ready. Recent logs:' -ForegroundColor Red
        & docker logs --tail 60 llama-cpp
        throw 'llama.cpp router startup failed. Review the container logs above.'
    }
    if ($attempt -gt 0 -and $attempt % 10 -eq 0) { Write-Host "Still waiting for the router health check ($($attempt * 2)s)..." -ForegroundColor DarkGray }
}
if (-not $ready) { throw "llama.cpp did not become ready at $baseUrl. Check the service logs and retry." }
if ($model -match '(?i)\.gguf$') {
    Write-Host 'This GGUF is already stored under .\models and is visible to the router. No download is needed.' -ForegroundColor Green
    exit 0
}

Write-Host ''
Write-Host 'MODEL DOWNLOAD' -ForegroundColor Cyan
Write-Host "Model: $model"
Write-Host 'Destination: .\models\downloaded'
Write-Host 'Press X at any time to pause. Partial files are kept so the download can resume.' -ForegroundColor DarkGray

$client = [System.Net.Http.HttpClient]::new()
$client.Timeout = [System.Threading.Timeout]::InfiniteTimeSpan
$response = $null
$stream = $null
$reader = $null
$finished = $false
$failed = $false
$lastMessage = [DateTime]::UtcNow
try {
    $sseRequest = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::Get, "$baseUrl/models/sse")
    $response = $client.SendAsync($sseRequest, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
    if (-not $response.IsSuccessStatusCode) { throw "llama.cpp progress API returned HTTP $([int]$response.StatusCode). Update llama.cpp and retry." }
    $stream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
    $reader = [System.IO.StreamReader]::new($stream)
    $postBody = @{ model = $model; sidecars = @('mmproj') } | ConvertTo-Json -Compress
    $postContent = [System.Net.Http.StringContent]::new($postBody, [System.Text.Encoding]::UTF8, 'application/json')
    $postResponse = $client.PostAsync("$baseUrl/models", $postContent).GetAwaiter().GetResult()
    $postText = $postResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult()
    if (-not $postResponse.IsSuccessStatusCode -or $postText -notmatch '"success"\s*:\s*true') {
        if ($postText -match '(?i)403|401|restricted|authorized|gated') { throw 'Hugging Face denied access to this model. Request or accept access on its Hugging Face page, save an authorized token with option 10, then retry option 7.' }
        throw "The router could not start this download: $postText"
    }

    $eventName = ''
    while (-not $finished -and -not $failed) {
        $lineTask = $reader.ReadLineAsync()
        while (-not $lineTask.IsCompleted) {
            try {
                if ([Console]::KeyAvailable) {
                    $key = [Console]::ReadKey($true)
                    if ($key.Key -eq [ConsoleKey]::X) {
                        $unload = @{ model = $model } | ConvertTo-Json -Compress
                        $content = [System.Net.Http.StringContent]::new($unload, [System.Text.Encoding]::UTF8, 'application/json')
                        $null = $client.PostAsync("$baseUrl/models/unload", $content).GetAwaiter().GetResult()
                        Write-Host "`nDownload paused. Partial files are saved under .\models\downloaded and will resume when you choose the model again." -ForegroundColor Yellow
                        exit 0
                    }
                }
            } catch { }
            if (([DateTime]::UtcNow - $lastMessage).TotalSeconds -ge 30) {
                Write-Host 'Still downloading or preparing the model. Waiting for llama.cpp progress...' -ForegroundColor DarkGray
                $lastMessage = [DateTime]::UtcNow
            }
            Start-Sleep -Milliseconds 200
        }
        $line = $lineTask.GetAwaiter().GetResult()
        if ($null -eq $line) { throw 'The llama.cpp progress stream closed before the download finished.' }
        if ($line.StartsWith('event:')) { $eventName = $line.Substring(6).Trim(); continue }
        if (-not $line.StartsWith('data:')) { continue }
        $json = $line.Substring(5).Trim()
        try { $item = $json | ConvertFrom-Json } catch { continue }
        if ([string]$item.model -ne $model) { continue }
        $downloadEvent = if ($item.event) { [string]$item.event } else { $eventName }
        if ($downloadEvent -eq 'download_finished') { $finished = $true; continue }
        if ($downloadEvent -eq 'download_failed') { $failed = $true; continue }
        if ($downloadEvent -eq 'download_progress') {
            [long]$done = 0; [long]$total = 0
            $progressData = $item.data
            if ($item.data.progress) { $progressData = $item.data.progress }
            foreach ($file in $progressData.PSObject.Properties) {
                [long]$fileDone = 0; [long]$fileTotal = 0
                [void][long]::TryParse([string]$file.Value.done, [ref]$fileDone)
                [void][long]::TryParse([string]$file.Value.total, [ref]$fileTotal)
                $done += $fileDone; $total += $fileTotal
            }
            if ($total -gt 0) {
                $percent = [Math]::Min(100, [int](100 * $done / $total))
                $doneText = [Math]::Round($done / 1GB, 2)
                $totalText = [Math]::Round($total / 1GB, 2)
                Write-Progress -Activity "Downloading $model" -Status "$percent%  $doneText / $totalText GB" -PercentComplete $percent
            }
        }
    }
} finally {
    Write-Progress -Activity 'Model download' -Completed
    if ($reader) { $reader.Dispose() }
    if ($response) { $response.Dispose() }
    $client.Dispose()
}
if ($failed) {
    Write-Host 'llama.cpp reported that the model download failed. Recent service logs:' -ForegroundColor Red
    $recentLogs = @(& docker logs --tail 60 llama-cpp 2>&1) -join [Environment]::NewLine
    Write-Host $recentLogs
    if ($recentLogs -match '(?i)403|401|restricted|authorized list|gated|access to model') {
        Write-Host 'Hugging Face access is required. Open the model URL in the logs, request or accept access, then save an authorized token with option 10 and retry option 7.' -ForegroundColor Yellow
    }
    exit 1
}
try { $null = Invoke-RestMethod -Uri "$baseUrl/models?reload=1" -TimeoutSec 15 } catch { }
Write-Host 'Model downloaded and added to the router cache.' -ForegroundColor Green
Write-Host "It is now available in the llama.cpp model list at http://localhost:$port." -ForegroundColor Cyan
