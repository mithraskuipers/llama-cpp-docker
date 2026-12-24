param(
    [switch]$StatusJson,
    [ValidateSet('configure','connect','undo','default-on','default-off','start','restart','stop','remove')][string]$Action,
    [string]$Target
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
# The Windows installer can be launched while the checkout is addressed through
# WSL's UNC share. Resolve mounted Windows drives back to a native path so
# Docker Compose can create bind mounts reliably from Windows PowerShell.
if ($root -match '^\\\\wsl(?:\$|\.localhost)\\[^\\]+\\mnt\\([a-z])\\(.*)$') {
    $root = '{0}:\{1}' -f $matches[1].ToUpperInvariant(), $matches[2]
}
Set-Location $root
$envPath = Join-Path $root '.env'
$configBase = if ($env:XDG_CONFIG_HOME) { $env:XDG_CONFIG_HOME } else { Join-Path $env:USERPROFILE '.config' }
$configRoot = Join-Path $configBase 'opencode'
$statePath = Join-Path $configRoot '.llama-cpp-docker-websearch.state.json'
$commandPath = Join-Path $configRoot 'commands/llama-search.md'
$mcpImage = 'isokoliuk/mcp-searxng:2.14.0'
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
function Invoke-Wsl([string]$Command, [string]$Distro, [string]$User = '') {
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Command))
    $wrapper = "printf %s $encoded | base64 -d | sh"
    $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $arguments = @('--distribution', $Distro)
        if ($User) { $arguments += @('--user', $User) }
        $arguments += @('--exec', 'bash', '-lc', $wrapper)
        $output = @(& $script:wslCommand.Source @arguments 2>&1)
        $exitCode = $LASTEXITCODE
        if ($exitCode -ne 0 -and ($output -join "`n") -match '(?i)execvpe\(bash\).*failed|bash:.*(not found|no such file)') {
            $arguments = @('--distribution', $Distro)
            if ($User) { $arguments += @('--user', $User) }
            $arguments += @('--exec', 'sh', '-c', $wrapper)
            $output = @(& $script:wslCommand.Source @arguments 2>&1)
            $exitCode = $LASTEXITCODE
        }
    } catch { $output = @($_.Exception.Message); $exitCode = 1 }
    finally { $ErrorActionPreference = $previous }
    return [pscustomobject]@{ Output = ($output -join [Environment]::NewLine); ExitCode = $exitCode }
}
function Invoke-WslTarget([ValidateSet('check','configure','undo','default-on','default-off')][string]$Action, [string]$Distro, [string]$User, [string]$DockerExe = '') {
    $sourcePath = Join-Path $root 'docker/web-search-target.sh'
    $source64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($sourcePath))
    $docker64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($DockerExe))
    $command = 'set -eu; source_path="$(wslpath -u "$(printf %s ' + $source64 + ' | base64 -d)")"; '
    $command += '[ -r "$source_path" ] || { printf "Cannot read the Web Search setup script at %s\n" "$source_path" >&2; exit 1; }; '
    $command += 'sed "s/\r$//" "$source_path" | WEB_SEARCH_TARGET_DIR="${source_path%/*}" WEB_SEARCH_TARGET_ACTION=' + $Action
    $command += ' WEB_SEARCH_WINDOWS_DOCKER_B64="' + $docker64 + '" bash'
    Write-Host "Running WSL Web Search '$Action' in '$Distro' as '$User'..." -ForegroundColor Cyan
    $result = Invoke-Wsl $command $Distro $User
    if ($result.Output) { Write-Host ($result.Output -replace "`0",'') }
    if ($result.ExitCode -ne 0) { throw "WSL Web Search '$Action' failed in '$Distro' as '$User' (exit $($result.ExitCode)). See the WSL output above." }
}
function Get-Hash([string]$Path) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Invoke-NativeCapture([string]$Executable, [string[]]$Arguments) {
    $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $output = @(& $Executable @Arguments 2>&1); $code = $LASTEXITCODE }
    catch { $output = @($_.Exception.Message); $code = 1 }
    finally { $ErrorActionPreference = $previous }
    return [pscustomobject]@{ Output = ($output -join [Environment]::NewLine); ExitCode = $code }
}
function Invoke-NativeStream([string]$Executable, [string[]]$Arguments) {
    $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & $Executable @Arguments; $script:nativeStreamExitCode = $LASTEXITCODE }
    catch { Write-Host $_.Exception.Message -ForegroundColor Red; $script:nativeStreamExitCode = 1 }
    finally { $ErrorActionPreference = $previous }
}
function Get-RunningSearxngPort {
    $result = Invoke-NativeCapture 'docker' @('inspect','llama-cpp-searxng')
    if ($result.ExitCode -ne 0) { return $null }
    try {
        $data = $result.Output | ConvertFrom-Json
        $container = @($data)[0]
        if (-not $container.State.Running) { return $null }
        $binding = $container.NetworkSettings.Ports.'8080/tcp'
        if ($binding -and ([string]$binding[0].HostPort -match '^\d+$')) { return [int]$binding[0].HostPort }
    } catch { }
    return $null
}
function Test-HostPortAvailable([int]$Port) {
    $llamaPort = 8080; [void][int]::TryParse((Get-EnvValue 'LLAMA_PORT' '8080'),[ref]$llamaPort)
    if ($Port -eq $llamaPort) { return $false }
    $containers = Invoke-NativeCapture 'docker' @('ps','--filter',"publish=$Port",'--format','{{.Names}}')
    if ($containers.ExitCode -eq 0 -and @($containers.Output -split '\r?\n' | Where-Object { $_.Trim() -and $_.Trim() -ne 'llama-cpp-searxng' }).Count -gt 0) { return $false }
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Any, $Port)
        $listener.Start()
        return $true
    } catch [System.Net.Sockets.SocketException] {
        return $false
    } finally {
        if ($listener) { $listener.Stop() }
    }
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
    $containerRunning = (Invoke-NativeCapture 'docker' @('inspect','--format={{.State.Status}}','llama-cpp-searxng')).Output.Trim() -eq 'running'
    $port = 8888; [void][int]::TryParse((Get-EnvValue 'SEARXNG_PORT' '8888'),[ref]$port)
    if ($port -lt 1 -or $port -gt 65535) { $port = 8888 }
    $requestedPort = $port
    if ($containerRunning) {
        $actualPort = Get-RunningSearxngPort
        if ($actualPort) { $port = $actualPort }
    } else {
        $checked = 0
        while (-not (Test-HostPortAvailable $port)) {
            $port = if ($port -ge 65535) { 1 } else { $port + 1 }
            $checked++
            if ($checked -ge 65535) { throw 'No free port was found for SearXNG.' }
        }
    }
    $portSettingExists = [bool](Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*SEARXNG_PORT\s*=' } | Select-Object -First 1)
    if (-not $portSettingExists -or $port -ne [int](Get-EnvValue 'SEARXNG_PORT' '8888')) { Set-EnvValue 'SEARXNG_PORT' ([string]$port) }
    if ($port -ne $requestedPort) { Write-Host "Port $requestedPort is unavailable. SearXNG will use port $port; the selection is saved in .env." -ForegroundColor Yellow }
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
    $port = [int](Get-EnvValue 'SEARXNG_PORT' '8888')
    $started = $false
    for ($attempt=0; $attempt -lt 65535; $attempt++) {
        $result = Invoke-NativeCapture 'docker' @('compose','--project-name','llama-cpp-websearch','--env-file','.env','-f','docker/docker-compose.searxng.yml','up','-d')
        if ($result.Output) { Write-Host $result.Output }
        if ($result.ExitCode -eq 0) { $started = $true; break }
        if ($result.Output -match '(?i)port.*(already allocated|in use)|address already in use|failed to bind|ports are not available|cannot assign requested address') {
            $port = if ($port -ge 65535) { 1 } else { $port + 1 }
            $checked = 0
            while (-not (Test-HostPortAvailable $port)) {
                $port = if ($port -ge 65535) { 1 } else { $port + 1 }
                $checked++
                if ($checked -ge 65535) { throw 'No free port was found for SearXNG.' }
            }
            Set-EnvValue 'SEARXNG_PORT' ([string]$port)
            Write-Host "SearXNG's port was claimed during startup. Trying and saving port $port instead." -ForegroundColor Yellow
            continue
        }
        Write-Host 'Docker could not start the SearXNG container.' -ForegroundColor Red
        return $false
    }
    if (-not $started) { Write-Host 'Could not find an available SearXNG port.' -ForegroundColor Red; return $false }
    $port = Get-EnvValue 'SEARXNG_PORT' '8888'
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try {
            $reply = Invoke-RestMethod -Uri "http://127.0.0.1:$port/search?q=llama.cpp&format=json" -TimeoutSec 3
            if ($null -ne $reply.results -and @($reply.results).Count -gt 0) { Write-Host "SearXNG is ready at http://localhost:$port" -ForegroundColor Green; return $true }
        } catch { }
        if (($attempt + 1) % 5 -eq 0) { Write-Host "Waiting for SearXNG to become ready ($((($attempt + 1) * 2)) seconds)..." -ForegroundColor Gray }
        Start-Sleep -Seconds 2
    }
    Write-Host 'SearXNG did not return any JSON search results within 90 seconds. Recent logs:' -ForegroundColor Red
    Write-Host 'If JSON format is disabled, update .data/searxng/config/settings.yml so search.formats includes json, then restart SearXNG.' -ForegroundColor Yellow
    docker logs --tail 60 llama-cpp-searxng
    return $false
}
function Wait-SearxngReady {
    $port = Get-RunningSearxngPort
    if (-not $port) { $port = Get-EnvValue 'SEARXNG_PORT' '8888' }
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try {
            $reply = Invoke-RestMethod -Uri "http://127.0.0.1:$port/search?q=llama.cpp&format=json" -TimeoutSec 3
            if ($null -ne $reply.results -and @($reply.results).Count -gt 0) { Write-Host "SearXNG is ready at http://localhost:$port" -ForegroundColor Green; return $true }
        } catch { }
        if (($attempt + 1) % 5 -eq 0) { Write-Host "Waiting for SearXNG to become ready ($((($attempt + 1) * 2)) seconds)..." -ForegroundColor Gray }
        Start-Sleep -Seconds 2
    }
    Write-Host 'SearXNG did not return any JSON search results within 90 seconds. Recent logs:' -ForegroundColor Red
    Write-Host 'If JSON format is disabled, update .data/searxng/config/settings.yml so search.formats includes json, then restart SearXNG.' -ForegroundColor Yellow
    docker logs --tail 60 llama-cpp-searxng
    return $false
}
function Get-WslOpenCodeBootstrap {
    return 'for dir in "$HOME/.opencode/bin" "$HOME/.local/bin" "$HOME/bin" "$HOME/.bun/bin" "$HOME/.npm-global/bin" "$HOME/.volta/bin" "$HOME/.asdf/shims" "$HOME/.cargo/bin" "$HOME/go/bin" "$HOME/.nix-profile/bin" "/nix/var/nix/profiles/default/bin" "$HOME/.local/share/pnpm" "$HOME/.local/share/mise/shims" "$HOME/.config/yarn/global/node_modules/.bin" "$HOME/.nvm/versions/node/"*/bin "$HOME/.local/share/fnm/node-versions/"*/installation/bin "$HOME/.fnm/node-versions/"*/installation/bin "$HOME/.local/share/mise/installs/node/"*/bin; do [ -d "$dir" ] && PATH="$dir:$PATH"; done; export PATH;'
}
function Get-WslOpenCodeProbeCommand {
    $bootstrap = Get-WslOpenCodeBootstrap
    return $bootstrap + ' opencode_bin="$(command -v opencode 2>/dev/null || true)"; if [ -z "$opencode_bin" ]; then for candidate in "$HOME/.opencode/bin/opencode" "$HOME/.local/bin/opencode" "$HOME/.bun/bin/opencode"; do if [ -x "$candidate" ]; then opencode_bin="$candidate"; break; fi; done; fi; [ -n "$opencode_bin" ] || exit 1; resolved="$(readlink -f "$opencode_bin" 2>/dev/null || printf "%s" "$opencode_bin")"; case "$resolved" in /mnt/*|*.exe) exit 1 ;; esac; printf "%s\n" "$opencode_bin"'
}
function Get-WslOpenCodeConfigCommand {
    $bootstrap = Get-WslOpenCodeBootstrap
    return $bootstrap + ' config_root="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"; cli_config="$(opencode debug paths config 2>/dev/null | tail -n 1 | tr -d "\r" || true)"; if [ -z "$cli_config" ]; then cli_config="$(opencode path config 2>/dev/null | tail -n 1 | tr -d "\r" || true)"; fi; case "$cli_config" in /*) if [ -d "$cli_config" ]; then config_root="$cli_config"; elif [ -f "$cli_config" ]; then config_root="$(dirname -- "$cli_config")"; fi ;; esac; printf "%s\n" "$config_root"'
}
function Get-WslProfileProbeCommand([string]$WindowsDockerPath = '') {
    $probe = Get-WslOpenCodeProbeCommand
    $config = Get-WslOpenCodeConfigCommand
    $dockerPath64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($WindowsDockerPath))
    $dockerProbe = 'docker_available=false; docker_exe=""; windows_docker="$(printf %s ' + $dockerPath64 + ' | base64 -d 2>/dev/null || true)"; if [ -n "$windows_docker" ]; then docker_exe="$(wslpath -u "$windows_docker" 2>/dev/null || true)"; if [ -n "$docker_exe" ] && "$docker_exe" info --format="{{.ServerVersion}}" >/dev/null 2>&1; then docker_available=true; else docker_exe=""; fi; fi; '
    return 'opencode_bin="$(' + $probe + ' 2>/dev/null || true)"; opencode_available=false; version=""; if [ -n "$opencode_bin" ]; then opencode_available=true; version="$(opencode --version 2>/dev/null | head -n 1 || true)"; fi; config_root="$(' + $config + ')"; config_available=false; [ -d "$config_root" ] && config_available=true; ' + $dockerProbe + 'python_available=false; command -v python3 >/dev/null 2>&1 && python_available=true; search_configured=false; [ -f "$config_root/.llama-cpp-docker-websearch.state" ] && search_configured=true; default_search=false; grep -Fq "<!-- llama-cpp-docker: web search guidance begin -->" "$config_root/AGENTS.md" 2>/dev/null && grep -Fq "<!-- llama-cpp-docker: web search guidance end -->" "$config_root/AGENTS.md" 2>/dev/null && default_search=true; printf "opencode=%s\nversion=%s\nconfig=%s\ndocker=%s\ndocker_exe=%s\npython=%s\nconfigured=%s\ndefault_search=%s\nconfig_root=%s\n" "$opencode_available" "$version" "$config_available" "$docker_available" "$docker_exe" "$python_available" "$search_configured" "$default_search" "$config_root"'
}
function Get-WslProfileUsers([string]$Distro) {
    $accountCommand = 'awk -F: ''($3 == 0 || ($3 >= 1000 && $7 !~ /(nologin|false)$/)) { printf "%s|%s|%s\n", $1, $3, $6 }'' /etc/passwd'
    $accounts = Invoke-Wsl $accountCommand $Distro 'root'
    $users = @()
    foreach ($line in ($accounts.Output -split "`r?`n")) {
        $parts = $line -split '\|', 3
        if ($parts.Count -eq 3 -and $parts[0] -match '^[a-zA-Z0-9_.-]+$') {
            $users += [pscustomobject]@{ Name=$parts[0]; Uid=$parts[1]; Home=$parts[2] }
        }
    }
    $defaultUser = (Invoke-Wsl 'id -un' $Distro).Output.Trim()
    if ($defaultUser -match '^[a-zA-Z0-9_.-]+$' -and -not ($users | Where-Object { $_.Name -eq $defaultUser })) {
        $users += [pscustomobject]@{ Name=$defaultUser; Uid=''; Home='' }
    }
    if ($users.Count -eq 0 -and $defaultUser) { $users += [pscustomobject]@{ Name=$defaultUser; Uid=''; Home='' } }
    return @($users | Sort-Object -Property @{Expression={ if ($_.Name -eq $defaultUser) { 0 } elseif ($_.Name -eq 'root') { 1 } else { 2 } }},Name -Unique)
}
function Restart-Searxng {
    Invoke-NativeStream 'docker' @('compose','--project-name','llama-cpp-websearch','--env-file','.env','-f','docker/docker-compose.searxng.yml','restart','searxng')
    if ($script:nativeStreamExitCode -ne 0) { throw 'Docker could not restart SearXNG.' }
    if (-not (Wait-SearxngReady)) { throw 'SearXNG did not become ready after restart.' }
    return $true
}
function Get-ProfileTargets {
    $targets = @(); $opencode = Get-Command opencode -ErrorAction SilentlyContinue
    $config = Test-Path -LiteralPath $configRoot
    $dockerCommand = Get-Command docker -ErrorAction SilentlyContinue
    $dockerAvailable = $dockerCommand -and (Invoke-NativeCapture $dockerCommand.Source @('info','--format={{.ServerVersion}}')).ExitCode -eq 0
    $pythonAvailable = Test-Path -LiteralPath (Join-Path $root '.venv/Scripts/python.exe')
    $configured = Test-Path -LiteralPath $statePath
    $desktopCandidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs/opencode-desktop/opencode-desktop.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs/opencode-desktop/OpenCode.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs/OpenCode/OpenCode.exe')
    )
    $desktop = $desktopCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    $openCodeState = if($opencode){'CLI available'}elseif($desktop){'Desktop available'}elseif($config){'Config found'}else{'Not detected'}
    $defaultSearch = $false
    if (Test-Path -LiteralPath (Join-Path $configRoot 'AGENTS.md')) { $defaultSearch = (Invoke-NativeCapture (Join-Path $root '.venv/Scripts/python.exe') @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--search-instructions-status',$configRoot)).Output.Trim() -eq 'enabled' }
    $targets += [pscustomobject]@{ Label='Windows'; Id='windows'; ConfigRoot=$configRoot; Distro=''; OpenCode=$openCodeState; Docker=if($dockerAvailable){'Available'}else{'Unavailable'}; Python=if($pythonAvailable){'Available'}else{'Unavailable'}; Configured=$configured; DefaultSearch=$defaultSearch; Command=$opencode }
    if ($script:wslCommand) {
        $list = @(& $script:wslCommand.Source --list --quiet 2>$null)
        foreach ($raw in $list) {
            $distro = ([string]$raw -replace "`0",'').Trim().TrimStart('*').Trim(); if (-not $distro) { continue }
            if ($distro -match '^(?i:docker-desktop(?:-data)?)$') { continue }
            $users = @(Get-WslProfileUsers $distro)
            $distroTargets = @()
            foreach ($account in $users) {
                $dockerPath = if ($dockerCommand) { [string]$dockerCommand.Source } else { '' }
                $probe = Invoke-Wsl (Get-WslProfileProbeCommand $dockerPath) $distro $account.Name
                $values = @{}
                foreach ($line in ($probe.Output -split "`r?`n")) { if ($line -match '^([a-z_]+)=(.*)$') { $values[$matches[1]] = $matches[2] } }
                $available = $values.opencode -eq 'true' -or $values.config -eq 'true'
                $distroTargets += [pscustomobject]@{
                    Label="WSL: $distro ($($account.Name))"; Id="wsl:$distro`:$($account.Name)"; Distro=$distro; User=$account.Name
                    OpenCode=if($values.opencode -eq 'true'){'CLI available'}elseif($values.config -eq 'true'){'Config found'}else{'Not detected'}
                    Docker=if($values.docker -eq 'true'){'Available'}else{'Unavailable'}
                    Python=if($values.python -eq 'true'){'Available'}else{'Unavailable'}
                    ConfigRoot=$values.config_root; Configured=($values.configured -eq 'true'); DefaultSearch=($values.default_search -eq 'true'); DockerExe=$values.docker_exe; Command=$null; Available=$available
                }
            }
            $foundTargets = @($distroTargets | Where-Object { $_.Available })
            if ($foundTargets.Count -gt 0) { $targets += $foundTargets }
            elseif ($distroTargets.Count -gt 0) { $targets += $distroTargets[0] }
        }
    }
    return $targets
}
function Test-TargetMcpConflict($Profile) {
    if ($Profile.Configured -or $Profile.OpenCode -eq 'Not detected') { return $false }
    if ($Profile.Distro) {
        return $false # The target checks the actual config before it writes anything.
    }
    $python = Join-Path $root '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python)) { return $false }
    $result = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--check',$configRoot,$mcpServer)
    return $result.ExitCode -eq 3 -or $result.ExitCode -eq 1
}
function Write-WindowsSearchCommand {
    $command = "---`ndescription: Search the web with the local SearXNG service`n---`n$marker`nUse llama-cpp-web-search_searxng_web_search with the required query parameter. Then use llama-cpp-web-search_web_url_read on the most relevant result URLs. Answer concisely and include the source URLs.`n`nSearch for: `$ARGUMENTS`n"
    [System.IO.File]::WriteAllText($commandPath,$command,[System.Text.UTF8Encoding]::new($false))
}
function Install-SearchGuidance($State) {
    $python = Join-Path $root '.venv/Scripts/python.exe'
    $result = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--install-search-instructions',$configRoot)
    if ($result.ExitCode -ne 0) { throw $result.Output }
    $wasCreated = $false
    if ($State -is [System.Collections.IDictionary]) {
        if ($State.Contains('InstructionsFileCreated')) { $wasCreated = [bool]$State['InstructionsFileCreated'] }
    } elseif ($State.PSObject.Properties['InstructionsFileCreated']) { $wasCreated = [bool]$State.InstructionsFileCreated }
    $created = $result.Output.Trim() -eq 'created'
    if ($State -is [System.Collections.IDictionary]) { $State['InstructionsFileCreated'] = $wasCreated -or $created }
    elseif ($State.PSObject.Properties['InstructionsFileCreated']) { $State.InstructionsFileCreated = $wasCreated -or $created }
    else { $State | Add-Member -NotePropertyName InstructionsFileCreated -NotePropertyValue ($wasCreated -or $created) -Force }
    Write-Host 'Enabled the optional SearXNG default-search preference in global OpenCode instructions.' -ForegroundColor Green
}
function Set-WindowsDefaultSearch([bool]$Enabled) {
    if (-not (Test-Path -LiteralPath $statePath)) { throw 'Install Web Search for this profile before changing its default-search preference.' }
    $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    if ($state.AppId -ne 'llama-cpp-docker-websearch') { throw 'The Web Search ownership record is invalid. No files were changed.' }
    $python = Join-Path $root '.venv/Scripts/python.exe'
    $check = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--check',$configRoot,$mcpServer)
    if ($check.ExitCode -ne 3) { throw 'Repair Web Search before changing its default-search preference. The MCP entry could not be verified.' }
    if ($Enabled) {
        Install-SearchGuidance $state
        [System.IO.File]::WriteAllText($statePath,($state | ConvertTo-Json -Depth 8),[System.Text.UTF8Encoding]::new($false))
        Write-Host 'Default search preference enabled. Start a new OpenCode session to apply it.' -ForegroundColor Green
    } else {
        $removeEmpty = $false
        if ($state.PSObject.Properties['InstructionsFileCreated']) { $removeEmpty = [bool]$state.InstructionsFileCreated }
        $result = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--remove-search-instructions',$configRoot,([string]$removeEmpty))
        if ($result.ExitCode -ne 0) { throw $result.Output }
        $state.InstructionsFileCreated = $false
        [System.IO.File]::WriteAllText($statePath,($state | ConvertTo-Json -Depth 8),[System.Text.UTF8Encoding]::new($false))
        Write-Host 'Default search preference cleared. Start a new OpenCode session to apply it.' -ForegroundColor Green
    }
}
function Configure-WindowsTarget {
    $python = Join-Path $root '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'The project Python environment is missing. Restart the manager from start.bat, then retry.' }
    $dockerCommand = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $dockerCommand) { throw 'Docker CLI is unavailable on Windows. Start Docker Desktop and verify docker info before connecting OpenCode.' }
    $version = 'unknown'
    $openCode = Get-Command opencode -ErrorAction SilentlyContinue
    if ($openCode) {
        $versionProbe = Invoke-NativeCapture $openCode.Source @('--version')
        if ($versionProbe.ExitCode -eq 0 -and $versionProbe.Output.Trim()) { $version = $versionProbe.Output.Trim() }
    }
    Write-Host "OpenCode version for Web Search configuration: $version"
    $null = New-Item -ItemType Directory -Force -Path $configRoot,(Join-Path $configRoot 'commands')
    if (Test-Path -LiteralPath $statePath) {
        $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        if ($state.AppId -ne 'llama-cpp-docker-websearch') { throw 'The Web Search ownership record is invalid. No files were changed.' }
        $unchangedFiles = @($state.ConfigFiles | Where-Object {
            $file = Join-Path $configRoot $_.Name
            (Test-Path -LiteralPath $file) -and (Get-Hash $file) -eq $_.AfterHash
        })
        if (Test-Path $commandPath) { if ((Get-Hash $commandPath) -ne $state.CommandHash) { throw 'The /llama-search command changed since setup; it was left untouched.' } }
        $replace = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--replace-managed',$configRoot,$mcpServer,$dockerCommand.Source,$networkName,$mcpImage,$version)
        if ($replace.ExitCode -ne 0) { throw $replace.Output }
        # Keep the original hash for files with unrelated user edits. Undo
        # must remove only the managed entry from those files.
        foreach ($item in $unchangedFiles) {
            $file = Join-Path $configRoot $item.Name
            if (Test-Path -LiteralPath $file) { $item.AfterHash = Get-Hash $file }
        }
        Write-WindowsSearchCommand
        $state.CommandHash = Get-Hash $commandPath
        [System.IO.File]::WriteAllText($statePath,($state | ConvertTo-Json -Depth 8),[System.Text.UTF8Encoding]::new($false))
        Write-Host $replace.Output
        Verify-WindowsOpenCodeMcp
        return
    }
    if (Test-Path -LiteralPath $commandPath) { throw "The global command $commandPath already exists and was left untouched." }
    $check = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--check',$configRoot,$mcpServer)
    if ($check.ExitCode -eq 3) { throw "An MCP server named $mcpServer already exists but is not managed by this app. It was left untouched." }
    if ($check.ExitCode -ne 0) { throw "OpenCode config could not be inspected safely: $($check.Output)" }
    $backups = @(); foreach ($name in @('opencode.json','opencode.jsonc')) {
        $path = Join-Path $configRoot $name; $exists = Test-Path -LiteralPath $path; $before = if($exists){Get-Hash $path}else{''}; $backupName = ".llama-cpp-docker-websearch.backup.$name"
        if ($exists) { Copy-Item -LiteralPath $path -Destination (Join-Path $configRoot $backupName) -Force }
        $backups += [pscustomobject]@{ Name=$name; BeforeExists=$exists; BeforeHash=$before; AfterHash=''; BackupName=$backupName }
    }
    $addArguments = @((Join-Path $root 'docker/set-opencode-mcp-protocol.py')) + @('--add',$configRoot,$mcpServer,$dockerCommand.Source,$networkName,$mcpImage,$version)
    $add = Invoke-NativeCapture -Executable $python -Arguments $addArguments
    if ($add.ExitCode -ne 0) {
        Write-Host $add.Output -ForegroundColor Red
        foreach ($item in $backups) { $path=Join-Path $configRoot $item.Name; if($item.BeforeExists){Copy-Item (Join-Path $configRoot $item.BackupName) $path -Force}else{Remove-Item $path -Force -ErrorAction SilentlyContinue}; Remove-Item (Join-Path $configRoot $item.BackupName) -Force -ErrorAction SilentlyContinue }
        throw 'OpenCode could not add the SearXNG MCP server.'
    }
    $changed = @(); foreach ($item in $backups) { $path=Join-Path $configRoot $item.Name; if(Test-Path $path){$after=Get-Hash $path;if($after -ne $item.BeforeHash){$item.AfterHash=$after;$changed+=$item}} }
    if ($changed.Count -eq 0) { throw 'OpenCode reported success, but no global config file changed. Review OpenCode output.' }
    Write-WindowsSearchCommand
    $state = @{ AppId='llama-cpp-docker-websearch'; ConfigFiles=$changed; CommandHash=(Get-Hash $commandPath); InstructionsFileCreated=$false }
    [System.IO.File]::WriteAllText($statePath,($state | ConvertTo-Json -Depth 8),[System.Text.UTF8Encoding]::new($false))
    Write-Host $add.Output
    Verify-WindowsOpenCodeMcp
}
function Undo-WindowsTarget {
    if (-not (Test-Path -LiteralPath $statePath)) { Write-Host 'No app-managed SearXNG setup was found for Windows OpenCode.' -ForegroundColor Yellow; return }
    $python = Join-Path $root '.venv/Scripts/python.exe'
    $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json; $complete=$true
    if ($state.AppId -ne 'llama-cpp-docker-websearch') { throw 'The Web Search ownership record is invalid. No files were removed.' }
    if (Test-Path -LiteralPath $commandPath) {
        if ((Get-Content -LiteralPath $commandPath -Raw).Contains($marker)) { Remove-Item -LiteralPath $commandPath -Force; Write-Host 'Removed /llama-search.' -ForegroundColor Green }
        else { Write-Host 'The search command changed after setup, so it was kept.' -ForegroundColor Yellow; $complete=$false }
    }
    foreach ($item in $state.ConfigFiles) {
        $path=Join-Path $configRoot $item.Name; $actual=if(Test-Path $path){Get-Hash $path}else{'missing'}
        if ($actual -ne $item.AfterHash) {
            Write-Host "OpenCode config $($item.Name) changed after setup; keeping its edits while removing the manager's SearXNG entry." -ForegroundColor Yellow
            $remove = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--remove',$configRoot,$mcpServer,'isokoliuk/mcp-searxng|llama-cpp-docker-websearch')
            $check = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--check',$configRoot,$mcpServer)
            if ($remove.ExitCode -ne 0 -or $check.ExitCode -ne 0) {
                Write-Host "The SearXNG entry in $($item.Name) did not pass managed ownership checks and was kept." -ForegroundColor Yellow
                $complete=$false; continue
            }
            Remove-Item -LiteralPath (Join-Path $configRoot $item.BackupName) -Force -ErrorAction SilentlyContinue
            continue
        }
        if ($item.BeforeExists) { Copy-Item -LiteralPath (Join-Path $configRoot $item.BackupName) -Destination $path -Force }
        else { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
        Remove-Item -LiteralPath (Join-Path $configRoot $item.BackupName) -Force -ErrorAction SilentlyContinue
    }
    $removeEmptyInstructions = $false
    if ($state.PSObject.Properties['InstructionsFileCreated']) { $removeEmptyInstructions = [bool]$state.InstructionsFileCreated }
    $instructions = Invoke-NativeCapture $python @((Join-Path $root 'docker/set-opencode-mcp-protocol.py'),'--remove-search-instructions',$configRoot,([string]$removeEmptyInstructions))
    if ($instructions.ExitCode -ne 0) { Write-Host $instructions.Output -ForegroundColor Yellow; $complete=$false }
    elseif ($instructions.Output.Trim() -eq 'removed') { Write-Host 'Removed the app-managed global search instructions.' -ForegroundColor Green }
    if ($complete) { Remove-Item -LiteralPath $statePath -Force; Write-Host 'OpenCode web search was removed. SearXNG and its data were kept.' -ForegroundColor Green }
    else { throw 'Undo could not finish. Changed files were kept. Review the activity output before retrying.' }
}

function Verify-WindowsOpenCodeMcp {
    $openCode = Get-Command opencode -ErrorAction SilentlyContinue
    if (-not $openCode) {
        Write-Host "The MCP entry is saved in $configRoot. Restart OpenCode Desktop or start a new session, then confirm llama-cpp-web-search in /mcps. Default search preference is separate." -ForegroundColor Green
        return
    }
    Write-Host 'Checking the registered server with OpenCode mcp list...' -ForegroundColor Cyan
    $listed = $null
    $serverLine = $null
    for ($attempt=1; $attempt -le 15; $attempt++) {
        $listed = Invoke-NativeCapture $openCode.Source @('mcp','list')
        $serverLine = @($listed.Output -split '\r?\n' | Where-Object { $_ -match [regex]::Escape($mcpServer) }) | Select-Object -First 1
        if ($listed.ExitCode -eq 0 -and $serverLine -match '\bconnected\b' -and $serverLine -notmatch 'not connected|failed|disconnected|disabled|error|timeout') { break }
        if ($attempt -eq 1) { Write-Host 'Waiting for OpenCode to finish loading the global MCP profile...' -ForegroundColor Gray }
        if ($attempt -lt 15) { Start-Sleep -Seconds 2 }
    }
    if ($listed.Output) { Write-Host $listed.Output }
    if ($listed.ExitCode -ne 0) { throw "OpenCode mcp list failed with exit code $($listed.ExitCode). Review the output above, then verify the profile in /mcps." }
    if (-not $serverLine) { throw "The global config contains '$mcpServer', but OpenCode mcp list still reports no server after 30 seconds. Restart OpenCode, then check /mcps. Profile: $configRoot" }
    if ($serverLine -notmatch '\bconnected\b' -or $serverLine -match 'not connected|failed|disconnected|disabled|error|timeout') { throw "OpenCode lists '$mcpServer' but did not connect after 30 seconds: $serverLine. Check Docker and review /mcps." }
    Write-Host "OpenCode mcp list verified '$mcpServer'. Restart OpenCode or start a new session to load the MCP server." -ForegroundColor Green
}

function Connect-OpenCodeTarget([string]$TargetName, [bool]$StartServiceFirst = $false) {
    $selectedTarget = $targets | Where-Object { $_.Id -eq $TargetName -or $_.Label -eq $TargetName -or $_.Distro -eq $TargetName } | Select-Object -First 1
    if (-not $selectedTarget) { throw "OpenCode profile '$TargetName' was not found. Refresh profiles and select it again." }
    $hostProfile = $targets | Where-Object { $_.Label -eq 'Windows' } | Select-Object -First 1
    if (-not $hostProfile -or $hostProfile.Docker -ne 'Available') { throw 'Docker is unavailable on the Windows host. Start Docker Desktop and verify docker info before connecting OpenCode.' }
    if ($selectedTarget.OpenCode -eq 'Not detected') { throw "OpenCode Desktop or its global config was not found in $($selectedTarget.Label). Install or open OpenCode, then refresh profiles." }
    if ($selectedTarget.Docker -ne 'Available') { throw "Windows Docker Desktop could not be reached from $($selectedTarget.Label). Start Docker Desktop and check WSL Windows app interop. Docker Desktop WSL Integration and a Linux Docker Engine are not required." }
    if ($selectedTarget.Python -ne 'Available') { throw "Python 3 is required in $($selectedTarget.Label) to safely update OpenCode's JSONC config. Install Python 3 there, then retry." }
    if ($selectedTarget.Conflict) { throw "The MCP server name '$mcpServer' is already used by an unmanaged OpenCode entry in $($selectedTarget.Label). Rename or remove that entry before setup." }

    if ($selectedTarget.Distro) { Invoke-WslTarget 'check' $selectedTarget.Distro $selectedTarget.User $selectedTarget.DockerExe }
    if ($StartServiceFirst) {
        if (-not (Start-Searxng)) { throw 'SearXNG did not become ready. Start the SearXNG service first, then connect OpenCode.' }
    } else {
        $running = Invoke-NativeCapture 'docker' @('inspect','--format={{.State.Running}}','llama-cpp-searxng')
        if ($running.ExitCode -ne 0 -or $running.Output.Trim() -ne 'true') {
            throw 'SearXNG is not running. Step 1: install and start SearXNG. Then return here for Step 2: connect the selected OpenCode profile.'
        }
        if (-not (Wait-SearxngReady)) { throw 'SearXNG is running but its JSON search API is not ready. Check the SearXNG service before connecting OpenCode.' }
    }

    $imagePresent = Invoke-NativeCapture 'docker' @('image','inspect',$mcpImage)
    if ($imagePresent.ExitCode -ne 0) {
        Write-Host "Downloading the OpenCode search connector image ($mcpImage)..." -ForegroundColor Cyan
        Invoke-NativeStream 'docker' @('pull',$mcpImage)
        if ($script:nativeStreamExitCode -ne 0) { throw 'Docker could not download the OpenCode search connector image.' }
    } else { Write-Host "OpenCode search connector image is already available ($mcpImage)." -ForegroundColor Gray }

    if ($selectedTarget.Distro) { Invoke-WslTarget 'configure' $selectedTarget.Distro $selectedTarget.User $selectedTarget.DockerExe }
    else { Configure-WindowsTarget }
}

if (-not $StatusJson -and $Action -notin @('undo','connect','check','default-on','default-off') -and -not (Test-Path -LiteralPath $envPath)) { Copy-Item (Join-Path $root '.env.example') $envPath }
if ($Action) { Write-Host 'Checking Docker and OpenCode profiles before setup...' -ForegroundColor Cyan }
$windowsOpenCode = Get-Command opencode -ErrorAction SilentlyContinue
if ($windowsOpenCode) {
    $configProbe = Invoke-NativeCapture $windowsOpenCode.Source @('debug','paths','config')
    if ($configProbe.ExitCode -ne 0 -or -not $configProbe.Output.Trim()) { $configProbe = Invoke-NativeCapture $windowsOpenCode.Source @('path','config') }
    if ($configProbe.ExitCode -eq 0) {
        $reportedConfig = (($configProbe.Output -split '\r?\n' | Where-Object { $_.Trim() } | Select-Object -Last 1).Trim())
        if ([System.IO.Path]::IsPathRooted($reportedConfig)) {
            if (Test-Path -LiteralPath $reportedConfig -PathType Container) { $configRoot = $reportedConfig }
            elseif ([System.IO.Path]::GetExtension($reportedConfig) -in @('.json','.jsonc')) { $configRoot = Split-Path -Parent $reportedConfig }
            $statePath = Join-Path $configRoot '.llama-cpp-docker-websearch.state.json'
            $commandPath = Join-Path $configRoot 'commands/llama-search.md'
        }
    }
}
$targets = @(Get-ProfileTargets)
foreach ($profile in $targets) { $profile | Add-Member -NotePropertyName Conflict -NotePropertyValue (Test-TargetMcpConflict $profile) -Force }
$serviceProbe = Invoke-NativeCapture 'docker' @('inspect','--format={{.State.Status}}','llama-cpp-searxng')
$serviceState = $serviceProbe.Output.Trim()
if ($serviceProbe.ExitCode -ne 0 -and $serviceState -match '(?i)no such (object|container)|not found') { $serviceState = 'not installed' }
elseif ($serviceProbe.ExitCode -ne 0) { $serviceState = 'unavailable' }
elseif (-not $serviceState) { $serviceState = 'not installed' }

if ($StatusJson) {
    $profiles = @($targets | ForEach-Object { [ordered]@{ Label=$_.Label; Id=$_.Id; ConfigRoot=$_.ConfigRoot; Distro=$_.Distro; User=$_.User; OpenCode=$_.OpenCode; Docker=$_.Docker; Python=$_.Python; Configured=[bool]$_.Configured; DefaultSearch=[bool]$_.DefaultSearch; Conflict=[bool]$_.Conflict } })
    $reportedPort = Get-RunningSearxngPort
    if (-not $reportedPort) { $reportedPort = Get-EnvValue 'SEARXNG_PORT' '8888' }
    [ordered]@{ Service=$serviceState; Port=$reportedPort; Profiles=$profiles } | ConvertTo-Json -Compress -Depth 5
    exit 0
}
if ($Action) {
    try {
        if ($Action -in @('configure','connect','undo','default-on','default-off')) {
            if ($Action -in @('configure','connect')) {
                Connect-OpenCodeTarget $Target ($Action -eq 'configure')
            } else {
            $selectedTarget = $targets | Where-Object { $_.Id -eq $Target -or $_.Label -eq $Target -or $_.Distro -eq $Target } | Select-Object -First 1
            if (-not $selectedTarget) { throw "OpenCode profile '$Target' was not found." }
            if ($Action -in @('default-on','default-off') -and -not $selectedTarget.Configured) { throw 'Install Web Search for this profile before changing its default-search preference.' }
            if ($selectedTarget.Distro) { Invoke-WslTarget $Action $selectedTarget.Distro $selectedTarget.User $selectedTarget.DockerExe }
            elseif ($Action -eq 'undo') { Undo-WindowsTarget }
            else { Set-WindowsDefaultSearch ($Action -eq 'default-on') }
            }
        } elseif ($Action -eq 'start') {
            if (-not (Start-Searxng)) { throw 'SearXNG did not become ready. Review the service output above.' }
        } elseif ($Action -eq 'restart') {
            Restart-Searxng | Out-Null
        } elseif ($Action -eq 'stop') {
            docker compose --project-name llama-cpp-websearch --env-file .env -f docker/docker-compose.searxng.yml stop searxng
            if ($LASTEXITCODE -ne 0) { throw 'Docker could not stop SearXNG.' }
            Write-Host 'SearXNG stopped. Its settings and data are preserved.'
        } elseif ($Action -eq 'remove') {
            docker rm -f llama-cpp-searxng 2>$null | Out-Null
            Write-Host 'SearXNG container removed. Its configuration and data were kept.'
        }
        exit 0
    } catch {
        # This helper is launched from the TUI with stderr merged into its live
        # activity log. Write-Error plus Stop preference formats the entire
        # ErrorRecord (including invocation/stack detail) as a terminating
        # PowerShell error, which can close the launcher's console before users
        # can read the failure. Keep the error concise and leave the process
        # alive long enough for the TUI to display its normal failure state.
        $message = ([string]$_.Exception.Message -replace '[\r\n]+', ' ').Trim()
        $line = $_.InvocationInfo.ScriptLineNumber
        if ($line) { Write-Host "Web Search failed near line ${line}: $message" -ForegroundColor Red }
        else { Write-Host "Web Search failed: $message" -ForegroundColor Red }
        exit 1
    }
}

function Get-TargetBlockers($Target) {
    $blockers = @()
    $hostProfile = $targets | Where-Object { $_.Label -eq 'Windows' } | Select-Object -First 1
    if ($Target.Label -ne 'Windows' -and (-not $hostProfile -or $hostProfile.Docker -ne 'Available')) { $blockers += 'Docker unavailable on Windows host' }
    if ($Target.OpenCode -eq 'Not detected') {
        $blockers += 'OpenCode Desktop or config not found'
    }
    if ($Target.Docker -ne 'Available') { $blockers += 'Docker unavailable' }
    if ($Target.Python -ne 'Available') { $blockers += 'Python 3 unavailable' }
    if ($Target.Conflict) { $blockers += 'MCP server name already in use' }
    return $blockers
}
function Show-TargetGuidance($Target) {
    if ($Target.Conflict) {
        Write-Host "An unmanaged OpenCode MCP entry already uses '$mcpServer'. Rename or remove that entry before setup." -ForegroundColor Yellow
    }
    $hostProfile = $targets | Where-Object { $_.Label -eq 'Windows' } | Select-Object -First 1
    if (-not $hostProfile -or $hostProfile.Docker -ne 'Available') {
        Write-Host 'Start Docker Desktop on Windows and verify from PowerShell: docker info' -ForegroundColor Yellow
    }
    if ($Target.Distro) {
        if ($Target.OpenCode -eq 'Not detected') {
            Write-Host 'Install the OpenCode CLI inside this WSL distro, or open OpenCode in this distro and refresh profiles.' -ForegroundColor Yellow
        }
        if ($Target.Docker -ne 'Available') {
            Write-Host 'Start Docker Desktop on Windows and check that Windows application interop is enabled for this WSL user.' -ForegroundColor Yellow
            Write-Host 'A Linux Docker Engine and Docker Desktop WSL Integration are not required for this profile.' -ForegroundColor Gray
        }
        if ($Target.Python -ne 'Available') { Write-Host 'Install Python 3 in this WSL distro and verify: python3 --version' -ForegroundColor Yellow }
    } elseif ($Target.OpenCode -eq 'Not detected') {
        Write-Host 'Install OpenCode Desktop or OpenCode CLI for Windows, then refresh profiles. Desktop does not need the CLI on PATH.' -ForegroundColor Yellow
    } elseif ($Target.Python -ne 'Available') {
        Write-Host 'The manager Python environment is missing. Restart the manager from start.bat so it can be created, then retry.' -ForegroundColor Yellow
    }
}

Write-Host ''
Write-Host 'WEB SEARCH' -ForegroundColor Cyan
$serviceLabel = if ($serviceState -eq 'running') { 'Running' } elseif ($serviceState -eq 'not installed') { 'Not installed' } elseif ($serviceState -eq 'unavailable') { 'Status unavailable' } else { 'Stopped' }
$serviceColor = if ($serviceState -eq 'running') { 'Green' } elseif ($serviceState -eq 'unavailable') { 'Red' } else { 'Gray' }
$addressPort = Get-RunningSearxngPort
if (-not $addressPort) { $addressPort = Get-EnvValue 'SEARXNG_PORT' '8888' }
Write-Host ('  SearXNG  {0}' -f $serviceLabel) -ForegroundColor $serviceColor
Write-Host "  Address  http://localhost:$addressPort" -ForegroundColor Gray
Write-Host '  SearXNG and its MCP connector run through Docker Desktop on Windows.' -ForegroundColor Gray
Write-Host '  WSL profiles need Windows app interop; they do not need a Linux Docker Engine or Docker Desktop WSL Integration.' -ForegroundColor Gray
Write-Host ''
Write-Host 'OPENCODE PROFILES' -ForegroundColor Cyan
foreach ($target in $targets) {
    $blockers = @(Get-TargetBlockers $target)
    Write-Host "  $($target.Label)" -ForegroundColor Cyan
    Write-Host ('    Web search  {0}' -f $(if ($target.Configured) { 'Configured' } else { 'Not configured' })) -ForegroundColor $(if ($target.Configured) { 'Green' } else { 'Gray' })
    if ($blockers.Count -eq 0) {
        Write-Host '    Setup       Ready' -ForegroundColor Green
    } else {
        Write-Host ('    Setup       Needs {0}' -f ($blockers -join ' and ')) -ForegroundColor Yellow
    }
}
Write-Host ''
Write-Host 'OPENCODE' -ForegroundColor Cyan
Write-Host '  1. Manage an OpenCode profile'
Write-Host ''
Write-Host 'SEARXNG SERVICE' -ForegroundColor Cyan
$serviceRunning = $serviceState -eq 'running'
if ($serviceRunning) {
    Write-Host '  2. Stop SearXNG'
    Write-Host '  3. Restart SearXNG'
    Write-Host '  4. Remove the container (keeps settings and data)'
} else {
    Write-Host '  2. Start or repair SearXNG'
    Write-Host '  3. Remove the container (keeps settings and data)'
}
Write-Host ''
Write-Host '  Q. Back to the main menu' -ForegroundColor Gray
Write-Host ''
while ($true) {
    $choice=Read-Host 'Select an option'
    if ($choice -match '^(?i:q)$') { Write-Host 'Returning to the main menu.'; exit 0 }
    $validChoices = if ($serviceRunning) { @('1','2','3','4') } else { @('1','2','3') }
    if ($choice -in $validChoices) { break }
    Write-Host 'Choose one of the listed numbers, or Q to go back.' -ForegroundColor Yellow
}
switch ($choice) {
    '1' {
        if ($targets.Count -eq 0) { Write-Host 'No OpenCode profiles were detected.' -ForegroundColor Yellow; exit 0 }
        Write-Host ''
        Write-Host 'SELECT AN OPENCODE PROFILE' -ForegroundColor Cyan
        for ($i=0; $i -lt $targets.Count; $i++) {
            $target = $targets[$i]
            $blockers = @(Get-TargetBlockers $target)
            $profileState = if ($target.Configured) { 'Configured' } else { 'Not configured' }
            if ($blockers.Count -gt 0) { $profileState += '; needs ' + ($blockers -join ' and ') }
            Write-Host ('  {0}. {1}' -f ($i + 1), $target.Label) -ForegroundColor Cyan
            Write-Host ('     {0}' -f $profileState) -ForegroundColor $(if ($blockers.Count -gt 0) { 'Yellow' } elseif ($target.Configured) { 'Green' } else { 'Gray' })
        }
        Write-Host ''
        while ($true) {
            $targetChoice = Read-Host "Select a profile [1-$($targets.Count)], or Q to go back"
            if ($targetChoice -match '^(?i:q)$') { exit 0 }
            if ($targetChoice -match '^\d+$' -and [int]$targetChoice -ge 1 -and [int]$targetChoice -le $targets.Count) { break }
            Write-Host 'Enter one of the listed numbers, or Q to go back.' -ForegroundColor Yellow
        }
        $target = $targets[[int]$targetChoice - 1]
        $blockers = @(Get-TargetBlockers $target)
        Write-Host ''
        Write-Host "PROFILE: $($target.Label)" -ForegroundColor Cyan
        Write-Host ('Web search: ' + $(if ($target.Configured) { 'Configured' } else { 'Not configured' })) -ForegroundColor $(if ($target.Configured) { 'Green' } else { 'Gray' })
        if ($blockers.Count -eq 0) {
            Write-Host '  1. Connect or repair web search'
            if ($serviceState -ne 'running') { Write-Host '     Start SearXNG from the service menu first.' -ForegroundColor Yellow }
        }
        elseif (-not $target.Configured) { Show-TargetGuidance $target; exit 0 }
        if ($target.Configured) { Write-Host '  2. Remove web search from this profile' }
        Write-Host ''
        Write-Host '  Q. Back' -ForegroundColor Gray
        Write-Host ''
        while ($true) {
            $action = Read-Host 'Select an option'
            if ($action -match '^(?i:q)$') { exit 0 }
            if (($action -eq '1' -and $blockers.Count -eq 0) -or ($action -eq '2' -and $target.Configured)) { break }
            Write-Host 'Choose an available action, or Q to go back.' -ForegroundColor Yellow
        }
        if ($action -eq '1') {
            Connect-OpenCodeTarget $target.Label $false
        } else {
            if ($target.Distro) { Invoke-WslTarget 'undo' $target.Distro $target.User $target.DockerExe } else { Undo-WindowsTarget }
        }
        exit 0
    }
    '2' {
        if ($serviceRunning) { docker compose --project-name llama-cpp-websearch --env-file .env -f docker/docker-compose.searxng.yml stop searxng; if ($LASTEXITCODE -ne 0) { exit 1 }; Write-Host 'SearXNG stopped. Its settings and data are preserved.' -ForegroundColor Gray }
        elseif (-not (Start-Searxng)) { exit 1 }
    }
    '3' {
        if ($serviceRunning) { Restart-Searxng | Out-Null }
        else { $answer=Read-Host 'Remove the SearXNG container? Settings and data will be kept. [y/N]'; if($answer -match '^(?i:y|yes)$'){docker rm -f llama-cpp-searxng 2>$null | Out-Null; Write-Host 'Container removed. Settings and data are kept.' -ForegroundColor Green}else{Write-Host 'Cancelled.' -ForegroundColor Gray} }
    }
    '4' { $answer=Read-Host 'Remove the SearXNG container? Settings and data will be kept. [y/N]'; if($answer -match '^(?i:y|yes)$'){docker rm -f llama-cpp-searxng 2>$null | Out-Null; Write-Host 'Container removed. Settings and data are kept.' -ForegroundColor Green}else{Write-Host 'Cancelled.' -ForegroundColor Gray} }
}
