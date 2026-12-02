$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
Set-Location $root
$envPath = Join-Path $root '.env'
$configRoot = Join-Path $env:USERPROFILE '.config/opencode'
$statePath = Join-Path $configRoot '.llama-cpp-docker-websearch.state.json'
$commandPath = Join-Path $configRoot 'commands/llama-search.md'
$mcpImage = 'isokoliuk/mcp-searxng:2.11.0'
$mcpServer = 'llama-cpp-web-search'
$networkName = 'llama-cpp-docker-websearch'
$marker = '<!-- managed-by: llama-cpp-docker -->'
$script:wslCommand = Get-Command wsl.exe -ErrorAction SilentlyContinue

function Get-EnvValue([string]$Name, [string]$Fallback) {
    $line = Get-Content -LiteralPath $envPath -ErrorAction SilentlyContinue | Where-Object { $_ -match ('^\s*' + [regex]::Escape($Name) + '\s*=') } | Select-Object -Last 1
    if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(.*)$')) { $value = $matches[1].Trim().Trim('"').Trim("'"); if ($value) { return $value } }
    return $Fallback
}
function Set-EnvValue([string]$Name, [string]$Value) {
    $lines = @([System.IO.File]::ReadAllLines($envPath)); $updated = New-Object 'System.Collections.Generic.List[string]'; $written = $false
    foreach ($line in $lines) {
        if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=')) { if (-not $written) { $updated.Add("$Name=$Value"); $written = $true } }
        else { $updated.Add($line) }
    }
    if (-not $written) { $updated.Add("$Name=$Value") }
    [System.IO.File]::WriteAllLines($envPath, $updated.ToArray(), [System.Text.UTF8Encoding]::new($false))
}
function Invoke-Wsl([string]$Command, [string]$Distro) {
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Command))
    $wrapper = "printf %s $encoded | base64 -d | sh"
    $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $bashCheck = @(& $script:wslCommand.Source --distribution $Distro --exec sh -c 'command -v bash 2>/dev/null || true' 2>$null)
        if ($bashCheck.Count -gt 0 -and [string]$bashCheck[0]) { $output = @(& $script:wslCommand.Source --distribution $Distro --exec bash -lc $wrapper 2>&1) }
        else { $output = @(& $script:wslCommand.Source --distribution $Distro --exec sh -c $wrapper 2>&1) }
        $exitCode = $LASTEXITCODE
    } catch { $output = @($_.Exception.Message); $exitCode = 1 }
    finally { $ErrorActionPreference = $previous }
    return [pscustomobject]@{ Output = ($output -join [Environment]::NewLine); ExitCode = $exitCode }
}
function Invoke-WslTarget([string]$Action, [string]$Distro) {
    $source = [System.IO.File]::ReadAllText((Join-Path $root 'docker/web-search-target.sh'))
    $script64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($source))
    $patcher = [System.IO.File]::ReadAllText((Join-Path $root 'docker/set-opencode-mcp-protocol.py'))
    $patcher64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($patcher))
    $command = "printf %s $script64 | base64 -d | bash -s -- $Action $patcher64"
    $result = Invoke-Wsl $command $Distro
    if ($result.ExitCode -ne 0) { throw "Web search setup failed in WSL '$Distro'. $($result.Output)" }
    Write-Host $result.Output
}
function Get-Hash([string]$Path) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Invoke-NativeCapture([string]$Executable, [string[]]$Arguments) {
    $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $output = @(& $Executable @Arguments 2>&1); $code = $LASTEXITCODE }
    catch { $output = @($_.Exception.Message); $code = 1 }
    finally { $ErrorActionPreference = $previous }
    return [pscustomobject]@{ Output = ($output -join [Environment]::NewLine); ExitCode = $code }
}
function Ensure-SearxngConfig {
    $settingsDir = Join-Path $root '.data/searxng/config'; $dataDir = Join-Path $root '.data/searxng/data'
    $null = New-Item -ItemType Directory -Force -Path $settingsDir,$dataDir
    $settingsPath = Join-Path $settingsDir 'settings.yml'
    if (-not (Test-Path -LiteralPath $settingsPath)) {
        $bytes = New-Object byte[] 32; $rng = [Security.Cryptography.RandomNumberGenerator]::Create(); $rng.GetBytes($bytes); $rng.Dispose()
        $secret = -join ($bytes | ForEach-Object { $_.ToString('x2') })
        $settings = "use_default_settings: true`n`nserver:`n  secret_key: '$secret'`n`nsearch:`n  formats:`n    - html`n    - json`n"
        [System.IO.File]::WriteAllText($settingsPath,$settings,[System.Text.UTF8Encoding]::new($false))
    }
    $port = 8888; [void][int]::TryParse((Get-EnvValue 'SEARXNG_PORT' '8888'),[ref]$port)
    $containerRunning = (Invoke-NativeCapture 'docker' @('inspect','--format={{.State.Status}}','llama-cpp-searxng')).Output.Trim() -eq 'running'
    if (-not $containerRunning) {
        while (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) { $port++; if ($port -gt 65535) { throw 'No free port was found for SearXNG.' } }
    }
    if ($port -ne [int](Get-EnvValue 'SEARXNG_PORT' '8888')) { Set-EnvValue 'SEARXNG_PORT' ([string]$port) }
}
function Start-Searxng {
    if (-not (Test-Path -LiteralPath $envPath)) { Copy-Item (Join-Path $root '.env.example') $envPath }
    Ensure-SearxngConfig
    $network = Invoke-NativeCapture 'docker' @('network','inspect',$networkName)
    if ($network.ExitCode -ne 0) {
        $created = Invoke-NativeCapture 'docker' @('network','create',$networkName)
        if ($created.ExitCode -ne 0) { Write-Host $created.Output -ForegroundColor Red; return $false }
    }
    Write-Host 'Starting the private SearXNG container...' -ForegroundColor Cyan
    $result = Invoke-NativeCapture 'docker' @('compose','--project-name','llama-cpp-websearch','--env-file','.env','-f','docker/docker-compose.searxng.yml','up','-d')
    if ($result.ExitCode -ne 0) { Write-Host $result.Output -ForegroundColor Red; return $false }
    Write-Host $result.Output
    $port = Get-EnvValue 'SEARXNG_PORT' '8888'
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try {
            $reply = Invoke-RestMethod -Uri "http://127.0.0.1:$port/search?q=llama.cpp&format=json" -TimeoutSec 3
            if ($null -ne $reply.results) { Write-Host "SearXNG is ready at http://localhost:$port" -ForegroundColor Green; return $true }
        } catch { }
        Start-Sleep -Seconds 2
    }
    Write-Host 'SearXNG did not return JSON search results within 90 seconds. Recent logs:' -ForegroundColor Red
    docker logs --tail 60 llama-cpp-searxng
    return $false
}
function Get-ProfileTargets {
    $targets = @(); $opencode = Get-Command opencode -ErrorAction SilentlyContinue
    $config = Test-Path -LiteralPath $configRoot
    $dockerAvailable = (Invoke-NativeCapture 'docker' @('info','--format={{.ServerVersion}}')).ExitCode -eq 0
    $configured = Test-Path -LiteralPath $statePath
    $targets += [pscustomobject]@{ Label='Windows'; Distro=''; OpenCode=if($opencode){'CLI available'}elseif($config){'Config found'}else{'Not detected'}; Docker=if($dockerAvailable){'Available'}else{'Unavailable'}; Configured=$configured; Command=$opencode }
    if ($script:wslCommand) {
        $list = @(& $script:wslCommand.Source --list --quiet 2>$null)
        foreach ($raw in $list) {
            $distro = ([string]$raw -replace "`0",'').Trim().TrimStart('*').Trim(); if (-not $distro) { continue }
            if ($distro -match '^(?i:docker-desktop(?:-data)?)$') { continue }
            $probe = Invoke-Wsl 'command -v opencode >/dev/null 2>&1 || test -x "$HOME/.opencode/bin/opencode"' $distro
            $configProbe = Invoke-Wsl 'test -d "${XDG_CONFIG_HOME:-$HOME/.config}/opencode"' $distro
            $dockerProbe = Invoke-Wsl 'docker info >/dev/null 2>&1' $distro
            $pluginProbe = Invoke-Wsl 'test -f "${XDG_CONFIG_HOME:-$HOME/.config}/opencode/.llama-cpp-docker-websearch.state"' $distro
            $available = ($probe.ExitCode -eq 0)
            $hasConfig = ($configProbe.ExitCode -eq 0)
            $targets += [pscustomobject]@{ Label="WSL: $distro"; Distro=$distro; OpenCode=if($available){'CLI available'}elseif($hasConfig){'Config found'}else{'Not detected'}; Docker=if($dockerProbe.ExitCode -eq 0){'Available'}else{'Unavailable'}; Configured=($pluginProbe.ExitCode -eq 0); Command=$null; Available=$available }
        }
    }
    return $targets
}
function Configure-WindowsTarget {
    $opencode = $targets[0].Command
    if (-not $opencode) { throw 'OpenCode CLI is not available in Windows. Install or add the opencode command to PATH, then retry.' }
    $python = Join-Path $root '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'The project Python environment is missing. Restart the manager from start.bat, then retry.' }
    $null = New-Item -ItemType Directory -Force -Path $configRoot,(Join-Path $configRoot 'commands')
    if (Test-Path -LiteralPath $statePath) {
        $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        foreach ($item in $state.ConfigFiles) { $file=Join-Path $configRoot $item.Name; $current=if(Test-Path $file){Get-Hash $file}else{'missing'}; if($current -ne $item.AfterHash){throw 'OpenCode config changed since setup; it was left untouched.'} }
        if (Test-Path $commandPath) { if ((Get-Hash $commandPath) -ne $state.CommandHash) { throw 'The /llama-search command changed since setup; it was left untouched.' } }
        $patch = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),$configRoot,$mcpServer)
        if ($patch.ExitCode -ne 0) { throw $patch.Output }
        foreach ($item in $state.ConfigFiles) { $file=Join-Path $configRoot $item.Name; if (Test-Path $file) { $item.AfterHash=Get-Hash $file } }
        [System.IO.File]::WriteAllText($statePath,($state | ConvertTo-Json -Depth 8),[System.Text.UTF8Encoding]::new($false))
        Write-Host $patch.Output
        Write-Host 'Web search is configured for Windows OpenCode using the compatible legacy MCP handshake.' -ForegroundColor Green; return
    }
    if (Test-Path -LiteralPath $commandPath) { throw "The global command $commandPath already exists and was left untouched." }
    $list = Invoke-NativeCapture $opencode.Source @('mcp','list')
    if ($list.Output -like "*$mcpServer*") { throw "An MCP server named $mcpServer already exists but is not managed by this app. It was left untouched." }
    $backups = @(); foreach ($name in @('opencode.json','opencode.jsonc')) {
        $path = Join-Path $configRoot $name; $exists = Test-Path -LiteralPath $path; $before = if($exists){Get-Hash $path}else{''}; $backupName = ".llama-cpp-docker-websearch.backup.$name"
        if ($exists) { Copy-Item -LiteralPath $path -Destination (Join-Path $configRoot $backupName) -Force }
        $backups += [pscustomobject]@{ Name=$name; BeforeExists=$exists; BeforeHash=$before; AfterHash=''; BackupName=$backupName }
    }
    $opencodeArgs = @('mcp','add',$mcpServer,'--global','--env','SEARXNG_URL=http://searxng:8080','--','docker','run','--rm','-i','--network',$networkName,'-e','SEARXNG_URL',$mcpImage)
    $add = Invoke-NativeCapture $opencode.Source $opencodeArgs
    if ($add.ExitCode -ne 0) {
        Write-Host $add.Output -ForegroundColor Red
        foreach ($item in $backups) { $path=Join-Path $configRoot $item.Name; if($item.BeforeExists){Copy-Item (Join-Path $configRoot $item.BackupName) $path -Force}else{Remove-Item $path -Force -ErrorAction SilentlyContinue}; Remove-Item (Join-Path $configRoot $item.BackupName) -Force -ErrorAction SilentlyContinue }
        throw 'OpenCode could not add the SearXNG MCP server.'
    }
    $patch = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),$configRoot,$mcpServer)
    if ($patch.ExitCode -ne 0) {
        Write-Host $patch.Output -ForegroundColor Red
        foreach ($item in $backups) { $path=Join-Path $configRoot $item.Name; if($item.BeforeExists){Copy-Item (Join-Path $configRoot $item.BackupName) $path -Force}else{Remove-Item $path -Force -ErrorAction SilentlyContinue}; Remove-Item (Join-Path $configRoot $item.BackupName) -Force -ErrorAction SilentlyContinue }
        throw 'OpenCode MCP server was not configured because the compatibility setting could not be applied.'
    }
    $changed = @(); foreach ($item in $backups) { $path=Join-Path $configRoot $item.Name; if(Test-Path $path){$after=Get-Hash $path;if($after -ne $item.BeforeHash){$item.AfterHash=$after;$changed+=$item}} }
    if ($changed.Count -eq 0) { throw 'OpenCode reported success, but no global config file changed. Review OpenCode output.' }
    $command = "---`ndescription: Search the web with the local SearXNG service`n---`n$marker`nUse the connected SearXNG web search tool to search the web for: `$ARGUMENTS`nOpen the most relevant results with the URL-reading tool when useful. Answer concisely and include the source URLs.`n"
    [System.IO.File]::WriteAllText($commandPath,$command,[System.Text.UTF8Encoding]::new($false))
    $state = @{ AppId='llama-cpp-docker-websearch'; ConfigFiles=$changed; CommandHash=(Get-Hash $commandPath) }
    [System.IO.File]::WriteAllText($statePath,($state | ConvertTo-Json -Depth 8),[System.Text.UTF8Encoding]::new($false))
    Write-Host $add.Output
    Write-Host $patch.Output
    Write-Host 'Configured web search in Windows OpenCode. Restart OpenCode and use /llama-search <question>.' -ForegroundColor Green
}
function Undo-WindowsTarget {
    if (-not (Test-Path -LiteralPath $statePath)) { Write-Host 'No app-managed SearXNG setup was found for Windows OpenCode.' -ForegroundColor Yellow; return }
    $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json; $complete=$true
    if (Test-Path -LiteralPath $commandPath) {
        if ((Get-Content -LiteralPath $commandPath -Raw).Contains($marker) -and (Get-Hash $commandPath) -eq $state.CommandHash) { Remove-Item -LiteralPath $commandPath -Force; Write-Host 'Removed /llama-search.' -ForegroundColor Green }
        else { Write-Host 'The search command changed after setup, so it was kept.' -ForegroundColor Yellow; $complete=$false }
    }
    foreach ($item in $state.ConfigFiles) {
        $path=Join-Path $configRoot $item.Name; $actual=if(Test-Path $path){Get-Hash $path}else{'missing'}
        if ($actual -ne $item.AfterHash) { Write-Host "OpenCode config $($item.Name) changed after setup, so it was kept." -ForegroundColor Yellow; $complete=$false; continue }
        if ($item.BeforeExists) { Copy-Item -LiteralPath (Join-Path $configRoot $item.BackupName) -Destination $path -Force }
        else { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
        Remove-Item -LiteralPath (Join-Path $configRoot $item.BackupName) -Force -ErrorAction SilentlyContinue
    }
    if ($complete) { Remove-Item -LiteralPath $statePath -Force; Write-Host 'OpenCode web search was removed. SearXNG and its data were kept.' -ForegroundColor Green }
    else { Write-Host 'Changed files were kept. Review them, then run Undo again if appropriate.' -ForegroundColor Yellow }
}

if (-not (Test-Path -LiteralPath $envPath)) { Copy-Item (Join-Path $root '.env.example') $envPath }
$targets = @(Get-ProfileTargets)
$serviceProbe = Invoke-NativeCapture 'docker' @('inspect','--format={{.State.Status}}','llama-cpp-searxng')
$serviceState = $serviceProbe.Output.Trim()
if ($serviceProbe.ExitCode -ne 0 -and $serviceState -match '(?i)no such (object|container)|not found') { $serviceState = 'not installed' }
elseif ($serviceProbe.ExitCode -ne 0) { $serviceState = 'unavailable' }
elseif (-not $serviceState) { $serviceState = 'not installed' }
Write-Host ''
Write-Host 'WEB SEARCH MANAGER' -ForegroundColor Cyan
Write-Host "SearXNG service: $serviceState | Search page: http://localhost:$(Get-EnvValue 'SEARXNG_PORT' '8888')" -ForegroundColor Gray
Write-Host 'Windows setup requirement: the OpenCode CLI (opencode.exe) must be installed and available on PATH.' -ForegroundColor Yellow
Write-Host 'An OpenCode config folder by itself is not enough to register the SearXNG MCP server.' -ForegroundColor Yellow
Write-Host 'WSL setup requirement: OpenCode CLI and Docker must both work inside the selected WSL distro.' -ForegroundColor Yellow
Write-Host 'In Docker Desktop, enable Settings > Resources > WSL Integration for that distro. A Windows CLI install does not count for WSL.' -ForegroundColor Yellow
$rows = @(); $selectable = @(); $index = 0
foreach ($target in $targets) {
    $usable = ($target.OpenCode -eq 'CLI available') -and ($target.Docker -eq 'Available')
    $choice = '-'
    if ($usable) { $index++; $choice=[string]$index; $selectable += $target }
    $openCodeStatus = if ($target.OpenCode -eq 'Config found') { 'Config found, CLI missing' } else { $target.OpenCode }
    $rows += [pscustomobject]@{ Choose=$choice; Environment=$target.Label; OpenCode=$openCodeStatus; Docker=$target.Docker; WebSearch=if($target.Configured){'Configured'}else{'Not configured'} }
}
$rows | Format-Table -AutoSize | Out-Host
Write-Host '  1. Configure or update web search (Windows requires OpenCode CLI)'
Write-Host '  2. Undo web search setup in an environment'
Write-Host '  3. Start or repair SearXNG'
Write-Host '  4. Stop SearXNG'
Write-Host '  5. Remove SearXNG container (keeps config and data)'
while ($true) {
    $choice=Read-Host 'Choose [1-5], or Q to return'
    if ($choice -match '^(?i:q)$') { Write-Host 'Returning to the main menu.'; exit 0 }
    if ($choice -in @('1','2','3','4','5')) { break }
    Write-Host 'Choose 1 to 5, or Q.' -ForegroundColor Yellow
}
if ($choice -in @('1','2')) {
    if ($selectable.Count -eq 0) {
        Write-Host 'No environment has both the OpenCode CLI and Docker available.' -ForegroundColor Yellow
        if ($targets[0].OpenCode -eq 'Config found') {
            Write-Host 'Windows has an OpenCode config folder, but the OpenCode CLI is missing from PATH.' -ForegroundColor Yellow
            Write-Host 'Install the Windows CLI by running this from Command Prompt or PowerShell when Git Bash is on PATH:' -ForegroundColor Yellow
            Write-Host '  curl -fsSL https://opencode.ai/v2/install | bash' -ForegroundColor Cyan
            Write-Host 'If bash is not recognized, run the command in Git Bash. Do not run it in WSL to configure Windows OpenCode.' -ForegroundColor Yellow
            Write-Host 'Then reopen this manager and choose this option again.' -ForegroundColor Yellow
        }
        foreach ($distroTarget in @($targets | Where-Object { $_.Distro })) {
            if ($distroTarget.OpenCode -ne 'CLI available') {
                Write-Host "$($distroTarget.Label): install or expose the OpenCode CLI inside this distro. Check with: command -v opencode" -ForegroundColor Yellow
            }
            if ($distroTarget.Docker -ne 'Available') {
                Write-Host "$($distroTarget.Label): the manager could not connect Docker from this distro." -ForegroundColor Yellow
                Write-Host 'If integration is already enabled, confirm this distro is selected in Docker Desktop > Settings > Resources > WSL Integration, then Apply & Restart.' -ForegroundColor Yellow
                Write-Host 'Open a new terminal in this distro and run: docker info' -ForegroundColor Yellow
            }
        }
        exit 0
    }
    for ($i=0; $i -lt $selectable.Count; $i++) { Write-Host ('  {0}. {1} {2}' -f ($i+1),$selectable[$i].Label,$(if($selectable[$i].Configured){'[configured]'}else{'[not configured]'})) }
    while ($true) { $targetChoice=Read-Host "Choose an environment [1-$($selectable.Count)], or Q to cancel"; if($targetChoice -match '^(?i:q)$'){exit 0}; if($targetChoice -match '^\d+$' -and [int]$targetChoice -ge 1 -and [int]$targetChoice -le $selectable.Count){break}; Write-Host 'Choose one of the listed numbers.' -ForegroundColor Yellow }
    $target=$selectable[[int]$targetChoice-1]
    if ($choice -eq '1') {
        if (-not (Start-Searxng)) { Write-Host 'SearXNG did not become ready.' -ForegroundColor Red; exit 1 }
        $pull=Invoke-NativeCapture 'docker' @('pull',$mcpImage); if($pull.ExitCode -ne 0){Write-Host $pull.Output -ForegroundColor Red; exit 1}; Write-Host $pull.Output
        if ($target.Distro) { Invoke-WslTarget 'configure' $target.Distro }
        else { Configure-WindowsTarget }
    } else {
        if ($target.Distro) { Invoke-WslTarget 'undo' $target.Distro }
        else { Undo-WindowsTarget }
    }
    exit 0
}
switch ($choice) {
    '3' { if (-not (Start-Searxng)) { exit 1 } }
    '4' { docker compose --project-name llama-cpp-websearch --env-file .env -f docker/docker-compose.searxng.yml stop searxng }
    '5' { $answer=Read-Host 'Remove the SearXNG container? Its config, data, and image will be kept. [y/N]'; if($answer -match '^(?i:y|yes)$'){docker rm -f llama-cpp-searxng 2>$null | Out-Null; Write-Host 'Container removed. .data/searxng was kept.' -ForegroundColor Green}else{Write-Host 'Cancelled.'} }
}
