param(
    [switch]$UndoAll,
    [switch]$ListTargetsJson,
    [ValidateSet('configure','undo','reset-profile','sync-context')][string]$Action,
    [string]$Target,
    [switch]$ConfirmReset,
    [switch]$RequireWindowsProfile,
    [ValidateSet('current','router')][string]$DiscoveryMode
)

$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path
$envPath = Join-Path $root '.env'
$statePath = Join-Path $root '.llama-cpp-docker-opencode.state'
if (-not $ListTargetsJson -and -not (Test-Path -LiteralPath $envPath)) { Copy-Item (Join-Path $root '.env.example') $envPath }

function Get-EnvValue([string]$Name, [string]$Fallback) {
    if (-not (Test-Path -LiteralPath $envPath)) { return $Fallback }
    $line = Get-Content -LiteralPath $envPath | Where-Object { $_ -match ('^\s*' + [regex]::Escape($Name) + '\s*=') } | Select-Object -Last 1
    if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(.*)$')) {
        $value = $matches[1].Trim().Trim('"').Trim("'")
        if ($value) { return $value }
    }
    return $Fallback
}

function Get-PublishedLlamaPort([int]$Fallback) {
    $dockerCommand = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $dockerCommand) { return $Fallback }
    # A stopped container can retain an old HostConfig port. Only trust the
    # live NetworkSettings mapping; otherwise use the manager's saved port.
    try {
        $format = '{{.State.Running}}|{{range (index .NetworkSettings.Ports "8080/tcp")}}{{.HostPort}}{{end}}'
        $value = (& $dockerCommand.Source inspect --format $format llama-cpp 2>$null | Select-Object -First 1)
        if ([string]$value -match '^true\|(\d+)$') { return [int]$matches[1] }
    } catch { }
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

function Remove-EnvValue([string]$Name) {
    $lines = @([System.IO.File]::ReadAllLines($envPath))
    $updated = @($lines | Where-Object { $_ -notmatch ('^\s*' + [regex]::Escape($Name) + '\s*=') })
    [System.IO.File]::WriteAllLines($envPath, $updated, [System.Text.UTF8Encoding]::new($false))
}

function Read-SetupState {
    $state = @{}
    if (Test-Path -LiteralPath $statePath) {
        foreach ($line in [System.IO.File]::ReadAllLines($statePath)) {
            $parts = $line.Split('=', 2)
            if ($parts.Count -eq 2) { $state[$parts[0]] = $parts[1] }
        }
    }
    return $state
}

function Write-SetupState($State) {
    $lines = @($State.Keys | Sort-Object | ForEach-Object { "$_=$($State[$_])" })
    [System.IO.File]::WriteAllLines($statePath, $lines, [System.Text.UTF8Encoding]::new($false))
}

function Add-SetupTarget($State,[string]$Target) {
    $targets = @()
    if ($State.TARGETS) { $targets = @($State.TARGETS -split ',' | Where-Object { $_ }) }
    if ($targets -notcontains $Target) { $targets += $Target }
    $State.TARGETS = ($targets -join ',')
}

function Get-FileHashHex([string]$Path) { return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }

function Test-LegacySettings([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $true }
    try {
        $settings = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
        $contextValue = 0
        return ($settings.baseURL -is [string] -and [int]::TryParse([string]$settings.context,[ref]$contextValue) -and $settings.routerMode -is [bool] -and @($settings.PSObject.Properties).Count -eq 3)
    } catch { return $false }
}

function Test-ManagedFiles([string]$Directory) {
    $plugin = Join-Path $Directory 'llama-cpp-discovery.ts'
    $settings = Join-Path $Directory 'llama-cpp-discovery.settings.json'
    $manifest = Join-Path $Directory 'llama-cpp-docker.manifest'
    if (-not (Test-Path -LiteralPath $plugin) -and -not (Test-Path -LiteralPath $settings) -and -not (Test-Path -LiteralPath $manifest)) { return $true }
    if (Test-Path -LiteralPath $manifest) {
        $data = @{}
        foreach ($line in [System.IO.File]::ReadAllLines($manifest)) { $parts=$line.Split('=',2); if($parts.Count -eq 2){$data[$parts[0]]=$parts[1]} }
        if ($data.APP_ID -ne 'llama-cpp-docker') { return $false }
        if ((Test-Path -LiteralPath $plugin) -and (Get-FileHashHex $plugin) -ne $data.PLUGIN_SHA256) { return $false }
        if ((Test-Path -LiteralPath $settings) -and (Get-FileHashHex $settings) -ne $data.SETTINGS_SHA256) { return $false }
        return $true
    }
    $sourceHash = Get-FileHashHex (Join-Path $root 'docker/opencode-plugin/index.ts')
    return ((Test-Path -LiteralPath $plugin) -and (Get-FileHashHex $plugin) -eq $sourceHash -and (Test-LegacySettings $settings))
}

function Undo-WindowsPlugin([string]$Directory) {
    $plugin = Join-Path $Directory 'llama-cpp-discovery.ts'
    $settings = Join-Path $Directory 'llama-cpp-discovery.settings.json'
    $manifest = Join-Path $Directory 'llama-cpp-docker.manifest'
    if (-not (Test-ManagedFiles $Directory)) { Write-Host "Kept files that are not verified as unchanged app-managed files in $Directory" -ForegroundColor Yellow; return $false }
    if (Test-Path -LiteralPath $plugin) { Remove-Item -LiteralPath $plugin -Force }
    if (Test-Path -LiteralPath $settings) { Remove-Item -LiteralPath $settings -Force }
    if (Test-Path -LiteralPath $manifest) { Remove-Item -LiteralPath $manifest -Force }
    Write-Host "Removed the llama.cpp model discovery plugin from $Directory" -ForegroundColor Green
    return $true
}

function Undo-WslPlugin([string]$Directory, [string]$Distro, [string]$User) {
    $sourceHash = Get-FileHashHex (Join-Path $root 'docker/opencode-plugin/index.ts')
    $bootstrap = Get-WslOpenCodeBootstrap
    $configRootCommand = Get-WslOpenCodeConfigCommand
    $command = 'set -eu; ' + $bootstrap + ' config_root="$(' + $configRootCommand + ')"; target="$config_root/plugins"; plugin="$target/llama-cpp-discovery.ts"; settings="$target/llama-cpp-discovery.settings.json"; manifest="$target/llama-cpp-docker.manifest"; if [ -f "$manifest" ]; then grep -qx "APP_ID=llama-cpp-docker" "$manifest" || exit 4; expected_plugin=$(sed -n "s/^PLUGIN_SHA256=//p" "$manifest"); expected_settings=$(sed -n "s/^SETTINGS_SHA256=//p" "$manifest"); if [ -f "$plugin" ]; then [ "$(sha256sum "$plugin" | cut -d" " -f1)" = "$expected_plugin" ] || exit 5; rm "$plugin"; fi; if [ -f "$settings" ]; then [ "$(sha256sum "$settings" | cut -d" " -f1)" = "$expected_settings" ] || exit 5; rm "$settings"; fi; rm "$manifest"; echo removed; elif [ -f "$plugin" ] && [ "$(sha256sum "$plugin" | cut -d" " -f1)" = "' + $sourceHash + '" ]; then rm "$plugin"; if [ -f "$settings" ] && grep -q "\\\"baseURL\\\"" "$settings" && grep -q "\\\"context\\\"" "$settings" && grep -q "\\\"routerMode\\\"" "$settings" && ! grep -q "\\\"managedBy\\\"" "$settings"; then rm "$settings"; fi; echo legacy; else echo absent; fi'
    $result = Invoke-Wsl $command $Distro $User
    if ($result.ExitCode -ne 0) { Write-Host 'WSL plugin files were customized or failed ownership checks, so they were kept.' -ForegroundColor Yellow; return $false }
    if ($result.Output -match '^(removed|legacy)') { Write-Host "Removed the llama.cpp model discovery plugin from WSL: $Distro ($User)" -ForegroundColor Green; return $true }
    return ($result.Output -match '^absent')
}

function Restore-PreviousRouterSettings($State) {
    if ($State.ROUTER_MODE_APPLIED -and (Get-EnvValue 'LLAMA_ROUTER_MODE' '') -ieq $State.ROUTER_MODE_APPLIED) {
        if ($State.ROUTER_MODE_BEFORE_PRESENT -eq 'true') { Set-EnvValue 'LLAMA_ROUTER_MODE' $State.ROUTER_MODE_BEFORE }
        else { Remove-EnvValue 'LLAMA_ROUTER_MODE' }
    } elseif ($State.ROUTER_MODE_APPLIED) { Write-Host 'LLAMA_ROUTER_MODE changed after setup, so its current value was kept.' -ForegroundColor Yellow }
    if ($State.MODELS_MAX_TOUCHED -eq 'true') {
        if ((Get-EnvValue 'LLAMA_MODELS_MAX' '') -eq $State.MODELS_MAX_APPLIED) {
            if ($State.MODELS_MAX_BEFORE_PRESENT -eq 'true') { Set-EnvValue 'LLAMA_MODELS_MAX' $State.MODELS_MAX_BEFORE }
            else { Remove-EnvValue 'LLAMA_MODELS_MAX' }
        } else { Write-Host 'LLAMA_MODELS_MAX changed after setup, so its current value was kept.' -ForegroundColor Yellow }
    }
}

function Install-Manifest([string]$Directory) {
    $manifest = Join-Path $Directory 'llama-cpp-docker.manifest'
    $lines = @('APP_ID=llama-cpp-docker', ('PLUGIN_SHA256=' + (Get-FileHashHex (Join-Path $Directory 'llama-cpp-discovery.ts'))), ('SETTINGS_SHA256=' + (Get-FileHashHex (Join-Path $Directory 'llama-cpp-discovery.settings.json'))))
    [System.IO.File]::WriteAllLines($manifest, $lines, [System.Text.UTF8Encoding]::new($false))
}

function Install-WindowsPlugin([string]$BaseURL, [int]$Context, [bool]$RouterMode) {
    $pluginDirectory = Join-Path $windowsConfig 'plugins'
    $null = New-Item -ItemType Directory -Force -Path $pluginDirectory
    if (-not (Test-ManagedFiles $pluginDirectory)) { throw 'Existing OpenCode plugin files were customized or are not owned by this app. They were left untouched.' }
    Copy-Item -LiteralPath (Join-Path $root 'docker/opencode-plugin/index.ts') -Destination (Join-Path $pluginDirectory 'llama-cpp-discovery.ts') -Force
    $settings = @{ baseURL = $BaseURL; context = $Context; routerMode = $RouterMode; managedBy = 'llama-cpp-docker' } | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText((Join-Path $pluginDirectory 'llama-cpp-discovery.settings.json'), $settings, [System.Text.UTF8Encoding]::new($false))
    Install-Manifest $pluginDirectory
    Write-Host "Installed dynamic model discovery in $pluginDirectory" -ForegroundColor Green
}

function Invoke-Wsl([string]$Command, [string]$Distro = '', [string]$User = '') {
    # Transport arbitrary shell scripts as base64 so PowerShell, wsl.exe, and
    # the distro shell do not reinterpret quotes, parentheses, or newlines.
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Command))
    $wrapper = "printf %s $encoded | base64 -d | sh"
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $arguments = @()
        if ($Distro) { $arguments += @('--distribution', $Distro) }
        if ($User) { $arguments += @('--user', $User) }
        $arguments += @('--exec', 'bash', '-lc', $wrapper)
        $output = @(& $script:wslCommand.Source @arguments 2>&1)
        $exitCode = $LASTEXITCODE
        if ($exitCode -ne 0 -and ($output -join "`n") -match '(?i)execvpe\(bash\).*failed|bash:.*(not found|no such file)') {
            $arguments = @()
            if ($Distro) { $arguments += @('--distribution', $Distro) }
            if ($User) { $arguments += @('--user', $User) }
            $arguments += @('--exec', 'sh', '-c', $wrapper)
            $output = @(& $script:wslCommand.Source @arguments 2>&1)
            $exitCode = $LASTEXITCODE
        }
    } catch {
        $output = @($_.Exception.Message)
        $exitCode = 1
    } finally { $ErrorActionPreference = $previousPreference }
    return [pscustomobject]@{ Output = ($output -join [Environment]::NewLine); ExitCode = $exitCode }
}

function Get-WslOpenCodeBootstrap {
    # WSL's non-interactive shell does not necessarily load ~/.bashrc, where
    # npm, bun, pnpm, mise, or the official installer commonly add OpenCode.
    # Add known user install locations before probing; reject Windows .exe
    # shims so the Windows app is not mistaken for a Linux WSL installation.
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

function Get-WslProfileProbeCommand {
    $probe = Get-WslOpenCodeProbeCommand
    $config = Get-WslOpenCodeConfigCommand
    return 'opencode_bin="$(' + $probe + ' 2>/dev/null || true)"; opencode_available=false; version=""; if [ -n "$opencode_bin" ]; then opencode_available=true; version="$(opencode --version 2>/dev/null | head -n 1 || true)"; fi; config_root="$(' + $config + ')"; config_available=false; [ -d "$config_root" ] && config_available=true; docker_available=false; command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 && docker_available=true; python_available=false; command -v python3 >/dev/null 2>&1 && python_available=true; plugin_configured=false; { [ -f "$config_root/plugins/llama-cpp-docker.manifest" ] || [ -f "$config_root/plugins/llama-cpp-discovery.ts" ]; } && plugin_configured=true; printf "opencode=%s\nversion=%s\nconfig=%s\ndocker=%s\npython=%s\nconfigured=%s\nconfigroot=%s\n" "$opencode_available" "$version" "$config_available" "$docker_available" "$python_available" "$plugin_configured" "$config_root"'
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

function Invoke-WslStream([string]$Command, [string]$Distro, [string]$User = '') {
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Command))
    $wrapper = "printf %s $encoded | base64 -d | sh"
    $previousPreference = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $arguments = @('--distribution', $Distro)
        if ($User) { $arguments += @('--user', $User) }
        $arguments += @('--exec', 'sh', '-c', $wrapper)
        & $script:wslCommand.Source @arguments 2>&1
        $script:wslStreamExitCode = $LASTEXITCODE
    }
    catch { Write-Host $_.Exception.Message -ForegroundColor Red; $script:wslStreamExitCode = 1 }
    finally { $ErrorActionPreference = $previousPreference }
}

function Install-WslPlugin([string]$BaseURL, [int]$Context, [bool]$RouterMode, [string]$Distro, [string]$User) {
    $pluginText = [System.IO.File]::ReadAllText((Join-Path $root 'docker/opencode-plugin/index.ts'))
    $networkMode = Invoke-Wsl 'wslinfo --networking-mode 2>/dev/null || true' $Distro $User
    $mode = $networkMode.Output.Trim().ToLowerInvariant()
    if ($mode -notin @('nat','mirrored')) { $mode = 'nat' }
    $settingsText = @{ baseURL = $BaseURL; context = $Context; routerMode = $RouterMode; wslHost = $true; networkMode = $mode; managedBy = 'llama-cpp-docker' } | ConvertTo-Json -Compress
    $plugin64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($pluginText))
    $settings64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($settingsText))
    $sourceHash = Get-FileHashHex (Join-Path $root 'docker/opencode-plugin/index.ts')
    $legacyCheck = 'if [ -e "$target/llama-cpp-discovery.ts" ] || [ -e "$target/llama-cpp-discovery.settings.json" ]; then [ -f "$target/llama-cpp-discovery.ts" ] && [ "$(sha256sum "$target/llama-cpp-discovery.ts" | cut -d" " -f1)" = "' + $sourceHash + '" ] || exit 4; if [ -f "$target/llama-cpp-discovery.settings.json" ]; then grep -q "\\\"baseURL\\\"" "$target/llama-cpp-discovery.settings.json" && grep -q "\\\"context\\\"" "$target/llama-cpp-discovery.settings.json" && grep -q "\\\"routerMode\\\"" "$target/llama-cpp-discovery.settings.json" && ! grep -q "\\\"managedBy\\\"" "$target/llama-cpp-discovery.settings.json" || exit 4; fi; fi; '
    $bootstrap = Get-WslOpenCodeBootstrap
    $configRootCommand = Get-WslOpenCodeConfigCommand
    $command = 'set -eu; ' + $bootstrap + ' config_root="$(' + $configRootCommand + ')"; target="$config_root/plugins"; mkdir -p "$target"; if [ -f "$target/llama-cpp-docker.manifest" ]; then grep -qx "APP_ID=llama-cpp-docker" "$target/llama-cpp-docker.manifest" || exit 4; [ "$(sha256sum "$target/llama-cpp-discovery.ts" | cut -d" " -f1)" = "$(sed -n "s/^PLUGIN_SHA256=//p" "$target/llama-cpp-docker.manifest")" ] || exit 5; [ "$(sha256sum "$target/llama-cpp-discovery.settings.json" | cut -d" " -f1)" = "$(sed -n "s/^SETTINGS_SHA256=//p" "$target/llama-cpp-docker.manifest")" ] || exit 5; else ' + $legacyCheck + 'fi; printf %s ' + $plugin64 + ' | base64 -d > "$target/llama-cpp-discovery.ts"; printf %s ' + $settings64 + ' | base64 -d > "$target/llama-cpp-discovery.settings.json"; chmod 600 "$target/llama-cpp-discovery.settings.json"; printf "APP_ID=llama-cpp-docker\nPLUGIN_SHA256=%s\nSETTINGS_SHA256=%s\n" "$(sha256sum "$target/llama-cpp-discovery.ts" | cut -d" " -f1)" "$(sha256sum "$target/llama-cpp-discovery.settings.json" | cut -d" " -f1)" > "$target/llama-cpp-docker.manifest"; chmod 600 "$target/llama-cpp-docker.manifest"; printf "Installed model discovery in %s; WSL host address will be refreshed whenever OpenCode starts.\n" "$target"'
    Write-Host "Installing model discovery in WSL profile '$Distro' for user '$User'..." -ForegroundColor Cyan
    Invoke-WslStream $command $Distro $User
    if ($script:wslStreamExitCode -ne 0) { throw "Could not install the OpenCode plugin in WSL distribution '$Distro' for user '$User'. Exit code: $($script:wslStreamExitCode)." }
}

$configuredPort = 8080
$processPort = 0
if ([int]::TryParse([string]$env:LLAMA_PORT, [ref]$processPort) -and $processPort -ge 1 -and $processPort -le 65535) {
    $configuredPort = $processPort
    if (-not $ListTargetsJson) { Write-Host "Using the running manager's saved llama.cpp port: $configuredPort." -ForegroundColor Cyan }
} else {
    [void][int]::TryParse((Get-EnvValue 'LLAMA_PORT' '8080'), [ref]$configuredPort)
    if (-not $ListTargetsJson) { Write-Host "Using the project .env llama.cpp port: $configuredPort." -ForegroundColor Cyan }
}
$port = Get-PublishedLlamaPort $configuredPort
if ($port -ne $configuredPort -and -not $ListTargetsJson) { Write-Host "Docker reports the live llama.cpp port as $port (manager setting was $configuredPort)." -ForegroundColor Cyan }
$context = 8192
[void][int]::TryParse((Get-EnvValue 'LLAMA_CTX' '8192'), [ref]$context)
$parallel = 1
[void][int]::TryParse((Get-EnvValue 'LLAMA_PARALLEL' '1'), [ref]$parallel)
$contextPerRequest = [int][Math]::Max(512, [Math]::Floor($context / [Math]::Max(1, $parallel)))
$routerMode = (Get-EnvValue 'LLAMA_ROUTER_MODE' 'false') -match '^(?i:true|yes|1|on)$'
$windowsCommand = Get-Command opencode -ErrorAction SilentlyContinue
$windowsConfigBase = if ($env:XDG_CONFIG_HOME) { $env:XDG_CONFIG_HOME } else { Join-Path $env:USERPROFILE '.config' }
$windowsConfig = Join-Path $windowsConfigBase 'opencode'
if ($windowsCommand) {
    foreach ($arguments in @(@('debug','paths','config'), @('path','config'))) {
        try {
            $reported = & $windowsCommand.Source @arguments 2>$null | Select-Object -Last 1
            if ($LASTEXITCODE -eq 0 -and $reported -and [System.IO.Path]::IsPathRooted($reported)) {
                if (Test-Path -LiteralPath $reported -PathType Container) { $windowsConfig = $reported; break }
                if (Test-Path -LiteralPath $reported -PathType Leaf) { $windowsConfig = Split-Path -Parent $reported; break }
            }
        } catch { }
    }
}
$desktopCandidates = @(
    (Join-Path $env:LOCALAPPDATA 'Programs/opencode-desktop/opencode-desktop.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs/opencode-desktop/OpenCode.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs/OpenCode/OpenCode.exe')
)
$windowsDesktop = $desktopCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
$windowsPluginDirectory = Join-Path $windowsConfig 'plugins'
if ($Action -eq 'sync-context') {
    $settingsPath = Join-Path $windowsPluginDirectory 'llama-cpp-discovery.settings.json'
    $pluginPath = Join-Path $windowsPluginDirectory 'llama-cpp-discovery.ts'
    $manifestPath = Join-Path $windowsPluginDirectory 'llama-cpp-docker.manifest'
    if (-not (Test-Path -LiteralPath $settingsPath) -or -not (Test-Path -LiteralPath $manifestPath)) {
        if ($RequireWindowsProfile) {
            Write-Host "Connect the Windows model library under OpenCode to install the managed discovery settings in $windowsConfig."
            exit 1
        }
        exit 0
    }
    if (-not (Test-ManagedFiles $windowsPluginDirectory)) {
        Write-Host 'Windows OpenCode discovery files were customized. Review the Windows profile before updating its context settings.'
        exit 1
    }
    $settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
    $baseURL = "http://127.0.0.1:$port"
    $bundledPlugin = Join-Path $root 'docker/opencode-plugin/index.ts'
    if ($settings.context -eq $contextPerRequest -and $settings.baseURL -eq $baseURL -and
        $settings.routerMode -eq $routerMode -and (Test-Path -LiteralPath $pluginPath) -and
        (Get-FileHashHex $pluginPath) -eq (Get-FileHashHex $bundledPlugin)) { exit 0 }
    Install-WindowsPlugin $baseURL $contextPerRequest $routerMode
    Write-Host "Saved $contextPerRequest tokens per request for Windows OpenCode model discovery. OpenCode uses the loaded model's live limit when available."
    exit 0
}
$windowsPluginPresent = (Test-Path (Join-Path $windowsPluginDirectory 'llama-cpp-docker.manifest')) -or (Test-Path (Join-Path $windowsPluginDirectory 'llama-cpp-discovery.ts'))
$windowsAvailable = [bool]$windowsCommand -or [bool]$windowsDesktop -or (Test-Path -LiteralPath $windowsConfig)
$script:wslCommand = Get-Command wsl.exe -ErrorAction SilentlyContinue
$wslProfiles = @()
$wslDefaultDistro = ''
if ($script:wslCommand) {
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $verboseList = @(& $script:wslCommand.Source --list --verbose 2>&1) -join "`n"
        $listOutput = @(& $script:wslCommand.Source --list --quiet 2>$null)
    } catch { $verboseList = ''; $listOutput = @() }
    finally { $ErrorActionPreference = $previousPreference }
    foreach ($rawDistro in $listOutput) {
        $distro = ([string]$rawDistro -replace "`0", '').Trim().TrimStart('*').Trim()
        if (-not $distro) { continue }
        if ($distro -match '^(?i:docker-desktop(?:-data)?)$') { continue }
        if ($verboseList -match ('(?m)^\s*\*\s*' + [regex]::Escape($distro) + '\s')) { $wslDefaultDistro = $distro }
        $users = @(Get-WslProfileUsers $distro)
        $distroProfiles = @()
        foreach ($account in $users) {
            $probe = Invoke-Wsl (Get-WslProfileProbeCommand) $distro $account.Name
            $values = @{}
            foreach ($line in ($probe.Output -split "`r?`n")) { if ($line -match '^([a-z]+)=(.*)$') { $values[$matches[1]] = $matches[2] } }
            $cliAvailable = $values.opencode -eq 'true'
            $configAvailable = $values.config -eq 'true'
            $available = $cliAvailable -or $configAvailable
            $openCodeState = if($cliAvailable){'CLI available'}elseif($configAvailable){'Config found'}else{'Not detected'}
            $distroProfiles += [pscustomobject]@{
                Distro = $distro; User = $account.Name; Label = "WSL: $distro ($($account.Name))"; Id = "wsl:$distro`:$($account.Name)"
                ConfigRoot = $values.configroot; Available = $available; Version = $values.version; OpenCode = $openCodeState; Configured = ($values.configured -eq 'true')
            }
        }
        $foundOpenCodeProfiles = @($distroProfiles | Where-Object { $_.Available })
        if ($foundOpenCodeProfiles.Count -gt 0) { $wslProfiles += $foundOpenCodeProfiles }
        elseif ($distroProfiles.Count -gt 0) { $wslProfiles += $distroProfiles[0] }
    }
}

if ($UndoAll) {
    $failures = @()
    if ($windowsPluginPresent -and -not (Undo-WindowsPlugin $windowsPluginDirectory)) { $failures += 'Windows OpenCode' }
    foreach ($profile in $wslProfiles | Where-Object { $_.Configured }) {
        if (-not (Undo-WslPlugin $null $profile.Distro $profile.User)) { $failures += "$($profile.Label) OpenCode" }
    }
    if ($failures.Count -eq 0) {
        $state = Read-SetupState
        if (Test-Path -LiteralPath $statePath) {
            if ($state.APP_ID -eq 'llama-cpp-docker') {
                Restore-PreviousRouterSettings $state
                Remove-Item -LiteralPath $statePath -Force
            } else {
                Write-Host 'The project OpenCode state file has no recognized ownership marker, so it was kept.' -ForegroundColor Yellow
                exit 1
            }
        }
        Write-Host 'All app-managed llama.cpp OpenCode plugins were removed.' -ForegroundColor Green
        Write-Host 'User OpenCode settings outside the app-managed plugin files were left untouched.' -ForegroundColor Gray
        exit 0
    }
    Write-Host ('Some OpenCode files were kept because ownership checks failed: ' + ($failures -join ', ')) -ForegroundColor Yellow
    exit 1
}

$targets = @()
$windowsStatus = if ($windowsCommand) { 'CLI available: ' + (& $windowsCommand.Source --version 2>$null | Select-Object -First 1) } elseif ($windowsDesktop) { 'Desktop available' } elseif (Test-Path $windowsConfig) { 'Config found' } else { 'Not detected' }
if ($windowsAvailable) { $targets += [pscustomobject]@{ Label = 'Windows'; Id = 'windows'; ConfigRoot = $windowsConfig; Distro = ''; Configured = $windowsPluginPresent; OpenCode = if($windowsCommand){'CLI available'}elseif($windowsDesktop){'Desktop available'}elseif(Test-Path $windowsConfig){'Config found'}else{'Not detected'} } }
foreach ($profile in $wslProfiles) {
    if ($profile.Available) { $targets += [pscustomobject]@{ Label = $profile.Label; Id = $profile.Id; ConfigRoot = $profile.ConfigRoot; Distro = $profile.Distro; User = $profile.User; Configured = $profile.Configured; OpenCode = $profile.OpenCode } }
}
if ($ListTargetsJson) {
    $jsonProfiles = @($targets | ForEach-Object { [ordered]@{ Label=$_.Label; Id=$_.Id; ConfigRoot=$_.ConfigRoot; Distro=$_.Distro; User=$_.User; Configured=[bool]$_.Configured; OpenCode=$_.OpenCode; Available=$true } })
    foreach ($profile in $wslProfiles | Where-Object { -not $_.Available }) {
        $jsonProfiles += [ordered]@{ Label=$profile.Label; Id=$profile.Id; ConfigRoot=$profile.ConfigRoot; Distro=$profile.Distro; User=$profile.User; Configured=[bool]$profile.Configured; OpenCode=$profile.OpenCode; Available=$false; Diagnostic="OpenCode CLI or profile was not found for WSL user '$($profile.User)' in this distro. Checked that user's login-shell PATH and common install locations." }
    }
    [ordered]@{ Profiles = $jsonProfiles } | ConvertTo-Json -Compress -Depth 4
    exit 0
}
Write-Host ''
$rows = @()
$choiceNumber = 0
if ($windowsAvailable) { $choiceNumber++; $windowsChoice = [string]$choiceNumber } else { $windowsChoice = '-' }
$rows += [pscustomobject]@{ Choice = $windowsChoice; Environment = 'Windows'; OpenCode = $windowsStatus; llamaCpp = if ($windowsPluginPresent) { 'Configured' } else { 'Not configured' } }
foreach ($profile in $wslProfiles) {
    $openCodeStatus = if ($profile.Available) { if ($profile.Version) { 'Installed: ' + $profile.Version } else { 'Config found' } } else { 'Not detected' }
    $llamaStatus = if ($profile.Configured) { 'Configured' } else { 'Not configured' }
    $profileChoice = '-'
    if ($profile.Available) { $choiceNumber++; $profileChoice = [string]$choiceNumber }
    $rows += [pscustomobject]@{ Choice = $profileChoice; Environment = $profile.Label; OpenCode = $openCodeStatus; llamaCpp = $llamaStatus }
}
Write-Host 'OPENCODE ENVIRONMENTS' -ForegroundColor Cyan
Write-Host 'Select a detected OpenCode environment to configure it or undo its setup.' -ForegroundColor Gray
$rows | Format-Table -AutoSize | Out-Host
Write-Host ''
if ($targets.Count -eq 0) {
    Write-Host 'No OpenCode installation or configuration was found in Windows or the registered WSL distributions.' -ForegroundColor Yellow
    exit 0
}
if ($Target) {
    $selectedTarget = $targets | Where-Object { $_.Id -eq $Target -or $_.Label -eq $Target -or $_.Distro -eq $Target } | Select-Object -First 1
    if (-not $selectedTarget) { throw "OpenCode profile '$Target' was not found." }
} else {
    while ($true) {
        $targetChoice = Read-Host "Choose an environment [1-$($targets.Count)], or Q to cancel"
        if ($targetChoice -match '^(?i:q)$') { Write-Host 'No changes made.'; exit 0 }
        if ($targetChoice -match '^\d+$' -and [int]$targetChoice -ge 1 -and [int]$targetChoice -le $targets.Count) { break }
        Write-Host 'Choose one of the numbered environments, or Q.' -ForegroundColor Yellow
    }
    $selectedTarget = $targets[[int]$targetChoice - 1]
}
if ($Action -eq 'reset-profile') {
    if (-not $ConfirmReset) { throw 'Full OpenCode profile reset requires the explicit confirmation shown in the manager.' }
    if ($selectedTarget.Id -eq 'windows') {
        $profileConfig = $windowsConfig
        if (Test-Path -LiteralPath $profileConfig) { Remove-Item -LiteralPath $profileConfig -Recurse -Force }
        $null = New-Item -ItemType Directory -Force -Path $profileConfig
        Write-Host "Erased all OpenCode settings in $profileConfig and recreated an empty profile folder." -ForegroundColor Green
    } else {
        $bootstrap = Get-WslOpenCodeBootstrap
        $configRootCommand = Get-WslOpenCodeConfigCommand
        $resetCommand = 'set -eu; ' + $bootstrap + ' profile_config="$(' + $configRootCommand + ')"; case "$profile_config" in /*) ;; *) printf "OpenCode config path must be absolute. No files were removed.\n" >&2; exit 2 ;; esac; profile_config="$(realpath -m -- "$profile_config")"; [ "$profile_config" != "/" ] && [ "$profile_config" != "$HOME" ] || { printf "Refusing to erase an unsafe OpenCode config path.\n" >&2; exit 2; }; rm -rf -- "$profile_config"; mkdir -p -- "$profile_config"; printf "Erased all OpenCode settings in %s and recreated an empty profile folder.\n" "$profile_config"'
        Write-Host "Erasing the full OpenCode config for WSL '$($selectedTarget.Distro)' user '$($selectedTarget.User)'..." -ForegroundColor Cyan
        Invoke-WslStream $resetCommand $selectedTarget.Distro $selectedTarget.User
        if ($script:wslStreamExitCode -ne 0) { throw "Could not reset the OpenCode profile in WSL '$($selectedTarget.Distro)' for user '$($selectedTarget.User)' (exit code $($script:wslStreamExitCode))." }
    }
    $state = Read-SetupState
    if ($state.APP_ID -eq 'llama-cpp-docker') {
        $stateTargets = @($state.TARGETS -split ',' | Where-Object { $_ })
        $removeId = $selectedTarget.Id
        if ($removeId -like 'wsl:*' -and $stateTargets -contains 'wsl') { $removeId = 'wsl' }
        $remainingTargets = @($stateTargets | Where-Object { $_ -ne $selectedTarget.Id -and $_ -ne $removeId })
        if ($remainingTargets.Count -eq 0) {
            Restore-PreviousRouterSettings $state
            Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue
        } else {
            $state.TARGETS = $remainingTargets -join ','
            Write-SetupState $state
        }
    }
    Write-Host 'OpenCode profile reset is complete. Chat history and sign-in data stored outside the config folder were kept.' -ForegroundColor Green
    Write-Host 'Restart OpenCode to finish applying the reset.' -ForegroundColor Cyan
    exit 0
}
Write-Host ''
Write-Host "Selected environment: $($selectedTarget.Label)" -ForegroundColor Cyan
Write-Host ('llama.cpp connection: ' + $(if ($selectedTarget.Configured) { 'Configured' } else { 'Not configured' }))
Write-Host ''
Write-Host '  1. Configure or update llama.cpp model discovery'
Write-Host '  2. Undo this app''s OpenCode changes in this environment'
if ($Action) { $actionChoice = if($Action -eq 'undo'){'2'}else{'1'} }
else {
    while ($true) {
        $actionChoice = Read-Host 'Choose [1/2], or Q to go back'
        if ($actionChoice -match '^(?i:q)$') { Write-Host 'No changes made.'; exit 0 }
        if ($actionChoice -in @('1','2')) { break }
        Write-Host 'Choose 1, 2, or Q.' -ForegroundColor Yellow
    }
}
if ($actionChoice -eq '2') {
    $removed = $false
    if ($selectedTarget.Id -eq 'windows') { $removed = Undo-WindowsPlugin $windowsPluginDirectory }
    else { $removed = Undo-WslPlugin $null $selectedTarget.Distro $selectedTarget.User }
    if ($removed) {
        $state = Read-SetupState
        if ($state.APP_ID -eq 'llama-cpp-docker') {
            $stateTargets = @($state.TARGETS -split ',' | Where-Object { $_ })
            $removeId = $selectedTarget.Id
            if ($removeId -like 'wsl:*' -and $stateTargets -contains 'wsl') { $removeId = 'wsl' }
            $remainingTargets = @($stateTargets | Where-Object { $_ -ne $selectedTarget.Id -and $_ -ne $removeId })
            $state.TARGETS = $remainingTargets -join ','
            if ($remainingTargets.Count -eq 0) {
                Restore-PreviousRouterSettings $state
                Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue
                Write-Host 'Restored prior llama.cpp settings where they were unchanged.' -ForegroundColor Green
            } else { Write-SetupState $state }
        }
        Write-Host 'Restart OpenCode in this environment to apply plugin removal.' -ForegroundColor Cyan
    } elseif (-not $selectedTarget.Configured) { Write-Host 'No llama.cpp plugin setup was found in this environment.' -ForegroundColor Yellow }
    else { exit 1 }
    exit 0
}
$health = $false
Write-Host "Checking llama.cpp on Windows port $port..." -ForegroundColor Cyan
try { $null = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 3; $health = $true } catch { }
$modelCount = 0
if ($health) {
    $modelIds = @()
    try { $inventory = Invoke-RestMethod -Uri "http://127.0.0.1:$port/models" -TimeoutSec 4; $modelCount = @($inventory.data).Count } catch {
        try { $inventory = Invoke-RestMethod -Uri "http://127.0.0.1:$port/v1/models" -TimeoutSec 4; $modelCount = @($inventory.data).Count } catch { }
    }
    if ($inventory -and $inventory.data) { $modelIds = @($inventory.data | ForEach-Object { if ($_.id) { [string]$_.id } }) }
    Write-Host "llama.cpp: running on port $port; API currently lists $modelCount model(s)." -ForegroundColor Green
    if ($modelIds.Count -gt 0) { Write-Host ('Available model: ' + ($modelIds -join ', ')) -ForegroundColor Gray }
    if (-not $routerMode) {
        $toolTemplateDetected = $false
        try {
            $props = Invoke-RestMethod -Uri "http://127.0.0.1:$port/props" -TimeoutSec 4
            $toolTemplateDetected = ($props.chat_template_tool_use -eq $true) -or ($props.chat_template_tool_use -is [string] -and -not [string]::IsNullOrWhiteSpace($props.chat_template_tool_use))
        } catch { }
        if ($toolTemplateDetected) {
            Write-Host 'llama.cpp reports an OpenCode tool-use chat template for the active model.' -ForegroundColor Green
        } else {
            Write-Host 'OpenCode tools will be disabled for this model because llama.cpp did not report a tool-use chat template. Plain chat can still work.' -ForegroundColor Yellow
        }
        if (($modelIds -join ' ') -match '(?i)1\.5B|deepseek-r1-distill-qwen-1\.5') {
            Write-Host 'OpenCode warning: the active 1.5B model is for basic chat and is too small for dependable coding-agent instructions or tool calls. Switch to Qwen2.5 Coder 7B Instruct (about 4.7 GB) for a better fit.' -ForegroundColor Yellow
        }
    } else {
        Write-Host 'Router mode: model tool support is read from each model entry; models without tool support remain chat-only.' -ForegroundColor Gray
    }
} else { Write-Host "llama.cpp: not reachable on port $port. The connection cannot be verified until the service starts." -ForegroundColor Yellow }
if ($Action -eq 'configure' -and (-not $health -or $modelCount -lt 1)) {
    Write-Host 'CONNECTION_STATUS=WAITING_FOR_LLAMA_CPP' -ForegroundColor Yellow
    Write-Host 'The OpenCode connection will be saved now. Start the service and load a model afterward; model discovery will retry automatically.' -ForegroundColor Yellow
}

Write-Host ''
Write-Host 'MODEL LIBRARY' -ForegroundColor Cyan
Write-Host 'OpenCode will list downloaded models and local GGUFs. llama.cpp loads one model at a time on demand.'
$enableRouter = $true
$installWindows = $selectedTarget.Id -eq 'windows'
$installWslProfiles = @()
if ($selectedTarget.Distro) { $installWslProfiles += $selectedTarget }
$state = Read-SetupState
if ($state.APP_ID -ne 'llama-cpp-docker') {
    $routerBeforePresent = [bool](Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_ROUTER_MODE\s*=' } | Select-Object -Last 1)
    $modelsMaxBeforePresent = [bool](Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_MODELS_MAX\s*=' } | Select-Object -Last 1)
    $state = @{
        APP_ID = 'llama-cpp-docker'
        ROUTER_MODE_BEFORE_PRESENT = ([string]$routerBeforePresent).ToLowerInvariant()
        ROUTER_MODE_BEFORE = Get-EnvValue 'LLAMA_ROUTER_MODE' ''
        MODELS_MAX_BEFORE_PRESENT = ([string]$modelsMaxBeforePresent).ToLowerInvariant()
        MODELS_MAX_BEFORE = Get-EnvValue 'LLAMA_MODELS_MAX' ''
        MODELS_MAX_TOUCHED = 'false'
        TARGETS = ''
    }
}
$state.ROUTER_MODE_APPLIED = if ($enableRouter) { 'true' } else { 'false' }
if ($enableRouter) { $state.MODELS_MAX_TOUCHED = 'true'; $state.MODELS_MAX_APPLIED = '1' }
$windowsURL = "http://127.0.0.1:$port"
foreach ($profile in $installWslProfiles) {
    Write-Host "Checking the network route from WSL '$($profile.Distro)' user '$($profile.User)' to llama.cpp..." -ForegroundColor Cyan
    $networkMode = Invoke-Wsl 'wslinfo --networking-mode 2>/dev/null || true' $profile.Distro $profile.User
    $candidates = @("http://localhost:$port")
    $hostAddresses = Invoke-Wsl 'ip route show | awk ''/default/ {print $3}''; awk ''$1 == "nameserver" {print $2}'' /etc/resolv.conf 2>/dev/null || true' $profile.Distro $profile.User
    foreach ($address in ([string]$hostAddresses.Output -split "`r?`n")) {
        $address = $address.Trim()
        if ($address -match '^\d{1,3}(\.\d{1,3}){3}$') {
            $candidate = "http://${address}:$port"
            if ($candidates -notcontains $candidate) { $candidates += $candidate }
        }
    }
    $wslURL = $null
    $wslVerified = $false
    $wslHealthReachable = $false
    foreach ($candidate in $candidates) {
        Write-Host "Testing $candidate" -ForegroundColor Gray
        $healthProbe = Invoke-Wsl "curl -fsS -o /dev/null --max-time 3 '$candidate/health'" $profile.Distro $profile.User
        if ($healthProbe.ExitCode -eq 0) { $wslHealthReachable = $true }
        $probeCommand = [string]::Format('curl -fsS --max-time 3 "{0}/health" >/dev/null || exit 1; for endpoint in /models /v1/models; do payload="$(curl -fsS --max-time 4 "{0}$endpoint" 2>/dev/null || true)"; printf "%s" "$payload" | grep -Eq id && exit 0; done; exit 1', $candidate)
        $probe = Invoke-Wsl $probeCommand $profile.Distro $profile.User
        if ($probe.ExitCode -eq 0) { $wslURL = $candidate; $wslVerified = $true; break }
    }
    if (-not $wslURL) {
        $tested = $candidates -join ', '
        if ($networkMode.Output.Trim() -eq 'mirrored') { $wslURL = "http://localhost:$port" }
        else {
            $wslURL = $candidates | Where-Object { $_ -notmatch '://localhost:' } | Select-Object -First 1
            if (-not $wslURL) { $wslURL = $candidates[0] }
        }
        Write-Host 'CONNECTION_STATUS=WAITING_FOR_LLAMA_CPP' -ForegroundColor Yellow
        Write-Host "WSL '$($profile.Distro)' user '$($profile.User)' cannot verify a live model endpoint yet. Saving $wslURL as the initial route; the plugin will retry on startup and refresh." -ForegroundColor Yellow
        Write-Host "Tested: $tested" -ForegroundColor DarkGray
    }
    if ($wslVerified) { Write-Host "WSL: $($profile.Distro) ($($profile.User)) will connect to $wslURL (verified reachable)." -ForegroundColor Green }
    else { Write-Host "WSL: $($profile.Distro) ($($profile.User)) will use $wslURL; the route will be checked again after OpenCode starts." -ForegroundColor Yellow }
    $profile | Add-Member -NotePropertyName BaseURL -NotePropertyValue $wslURL
}
if ($installWindows) {
    Install-WindowsPlugin $windowsURL $contextPerRequest $enableRouter
    Add-SetupTarget $state 'windows'
    Write-SetupState $state
    if ($enableRouter -ne $routerMode) { Set-EnvValue 'LLAMA_ROUTER_MODE' $(if ($enableRouter) { 'true' } else { 'false' }); Write-Host 'Saved the llama.cpp model discovery mode in .env.' -ForegroundColor Green }
    if ($enableRouter -and (Get-EnvValue 'LLAMA_MODELS_MAX' '') -ne '1') { Set-EnvValue 'LLAMA_MODELS_MAX' '1' }
}
foreach ($profile in $installWslProfiles) {
    Write-Host "Installing the OpenCode model discovery files in '$($profile.Distro)' for user '$($profile.User)'..." -ForegroundColor Cyan
    Install-WslPlugin $profile.BaseURL $context $enableRouter $profile.Distro $profile.User
    Add-SetupTarget $state $profile.Id
    Write-SetupState $state
    if ($enableRouter -ne $routerMode) { Set-EnvValue 'LLAMA_ROUTER_MODE' $(if ($enableRouter) { 'true' } else { 'false' }); Write-Host 'Saved the llama.cpp model discovery mode in .env.' -ForegroundColor Green }
    if ($enableRouter -and (Get-EnvValue 'LLAMA_MODELS_MAX' '') -ne '1') { Set-EnvValue 'LLAMA_MODELS_MAX' '1' }
}
Write-Host ''
Write-Host 'Next steps' -ForegroundColor Cyan
if (-not $routerMode) { Write-Host 'Start llama.cpp, or restart the running service once, to make the full model library available.' }
Write-Host 'Restart OpenCode after installing the connection, then use /models to switch models.'
