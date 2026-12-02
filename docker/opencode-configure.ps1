$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path
$envPath = Join-Path $root '.env'
$statePath = Join-Path $root '.llama-cpp-docker-opencode.state'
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

function Undo-WslPlugin([string]$Directory, [string]$Distro) {
    $sourceHash = Get-FileHashHex (Join-Path $root 'docker/opencode-plugin/index.ts')
    $command = 'set -eu; config="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/plugins"; target="$config"; plugin="$target/llama-cpp-discovery.ts"; settings="$target/llama-cpp-discovery.settings.json"; manifest="$target/llama-cpp-docker.manifest"; if [ -f "$manifest" ]; then grep -qx "APP_ID=llama-cpp-docker" "$manifest" || exit 4; expected_plugin=$(sed -n "s/^PLUGIN_SHA256=//p" "$manifest"); expected_settings=$(sed -n "s/^SETTINGS_SHA256=//p" "$manifest"); if [ -f "$plugin" ]; then [ "$(sha256sum "$plugin" | cut -d" " -f1)" = "$expected_plugin" ] || exit 5; rm "$plugin"; fi; if [ -f "$settings" ]; then [ "$(sha256sum "$settings" | cut -d" " -f1)" = "$expected_settings" ] || exit 5; rm "$settings"; fi; rm "$manifest"; echo removed; elif [ -f "$plugin" ] && [ "$(sha256sum "$plugin" | cut -d" " -f1)" = "' + $sourceHash + '" ]; then rm "$plugin"; if [ -f "$settings" ] && grep -q "\\\"baseURL\\\"" "$settings" && grep -q "\\\"context\\\"" "$settings" && grep -q "\\\"routerMode\\\"" "$settings" && ! grep -q "\\\"managedBy\\\"" "$settings"; then rm "$settings"; fi; echo legacy; else echo absent; fi'
    $result = Invoke-Wsl $command $Distro
    if ($result.ExitCode -ne 0) { Write-Host 'WSL plugin files were customized or failed ownership checks, so they were kept.' -ForegroundColor Yellow; return $false }
    if ($result.Output -match '^(removed|legacy)') { Write-Host "Removed the llama.cpp model discovery plugin from $Directory" -ForegroundColor Green; return $true }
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
    $pluginDirectory = Join-Path $env:USERPROFILE '.config/opencode/plugins'
    $null = New-Item -ItemType Directory -Force -Path $pluginDirectory
    if (-not (Test-ManagedFiles $pluginDirectory)) { throw 'Existing OpenCode plugin files were customized or are not owned by this app. They were left untouched.' }
    Copy-Item -LiteralPath (Join-Path $root 'docker/opencode-plugin/index.ts') -Destination (Join-Path $pluginDirectory 'llama-cpp-discovery.ts') -Force
    $settings = @{ baseURL = $BaseURL; context = $Context; routerMode = $RouterMode; managedBy = 'llama-cpp-docker' } | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText((Join-Path $pluginDirectory 'llama-cpp-discovery.settings.json'), $settings, [System.Text.UTF8Encoding]::new($false))
    Install-Manifest $pluginDirectory
    Write-Host "Installed dynamic model discovery in $pluginDirectory" -ForegroundColor Green
}

function Invoke-Wsl([string]$Command, [string]$Distro = '') {
    # Transport arbitrary shell scripts as base64 so PowerShell, wsl.exe, and
    # the distro shell do not reinterpret quotes, parentheses, or newlines.
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Command))
    $wrapper = "printf %s $encoded | base64 -d | sh"
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($Distro) { $output = @(& $script:wslCommand.Source --distribution $Distro --exec sh -c $wrapper 2>&1) }
        else { $output = @(& $script:wslCommand.Source --exec sh -c $wrapper 2>&1) }
        $exitCode = $LASTEXITCODE
    } catch {
        $output = @($_.Exception.Message)
        $exitCode = 1
    } finally { $ErrorActionPreference = $previousPreference }
    return [pscustomobject]@{ Output = ($output -join [Environment]::NewLine); ExitCode = $exitCode }
}

function Install-WslPlugin([string]$BaseURL, [int]$Context, [bool]$RouterMode, [string]$Distro) {
    $pluginText = [System.IO.File]::ReadAllText((Join-Path $root 'docker/opencode-plugin/index.ts'))
    $settingsText = @{ baseURL = $BaseURL; context = $Context; routerMode = $RouterMode; managedBy = 'llama-cpp-docker' } | ConvertTo-Json -Compress
    $plugin64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($pluginText))
    $settings64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($settingsText))
    $sourceHash = Get-FileHashHex (Join-Path $root 'docker/opencode-plugin/index.ts')
    $legacyCheck = 'if [ -e "$target/llama-cpp-discovery.ts" ] || [ -e "$target/llama-cpp-discovery.settings.json" ]; then [ -f "$target/llama-cpp-discovery.ts" ] && [ "$(sha256sum "$target/llama-cpp-discovery.ts" | cut -d" " -f1)" = "' + $sourceHash + '" ] || exit 4; if [ -f "$target/llama-cpp-discovery.settings.json" ]; then grep -q "\\\"baseURL\\\"" "$target/llama-cpp-discovery.settings.json" && grep -q "\\\"context\\\"" "$target/llama-cpp-discovery.settings.json" && grep -q "\\\"routerMode\\\"" "$target/llama-cpp-discovery.settings.json" && ! grep -q "\\\"managedBy\\\"" "$target/llama-cpp-discovery.settings.json" || exit 4; fi; fi; '
    $command = 'set -eu; config="${XDG_CONFIG_HOME:-$HOME/.config}"; target="$config/opencode/plugins"; mkdir -p "$target"; if [ -f "$target/llama-cpp-docker.manifest" ]; then grep -qx "APP_ID=llama-cpp-docker" "$target/llama-cpp-docker.manifest" || exit 4; [ "$(sha256sum "$target/llama-cpp-discovery.ts" | cut -d" " -f1)" = "$(sed -n "s/^PLUGIN_SHA256=//p" "$target/llama-cpp-docker.manifest")" ] || exit 5; [ "$(sha256sum "$target/llama-cpp-discovery.settings.json" | cut -d" " -f1)" = "$(sed -n "s/^SETTINGS_SHA256=//p" "$target/llama-cpp-docker.manifest")" ] || exit 5; fi; ' + $legacyCheck + 'printf %s ' + $plugin64 + ' | base64 -d > "$target/llama-cpp-discovery.ts"; printf %s ' + $settings64 + ' | base64 -d > "$target/llama-cpp-discovery.settings.json"; chmod 600 "$target/llama-cpp-discovery.settings.json"; printf "APP_ID=llama-cpp-docker\nPLUGIN_SHA256=%s\nSETTINGS_SHA256=%s\n" "$(sha256sum "$target/llama-cpp-discovery.ts" | cut -d" " -f1)" "$(sha256sum "$target/llama-cpp-discovery.settings.json" | cut -d" " -f1)" > "$target/llama-cpp-docker.manifest"; chmod 600 "$target/llama-cpp-docker.manifest"; printf "Installed dynamic model discovery in %s\n" "$target"'
    $result = Invoke-Wsl $command $Distro
    if ($result.ExitCode -ne 0) { throw "Could not install the OpenCode plugin in WSL distribution '$Distro'. Exit code: $($result.ExitCode). $($result.Output)" }
    Write-Host "$Distro`: $($result.Output)" -ForegroundColor Green
}

$port = 8080
[void][int]::TryParse((Get-EnvValue 'LLAMA_PORT' '8080'), [ref]$port)
$context = 8192
[void][int]::TryParse((Get-EnvValue 'LLAMA_CTX' '8192'), [ref]$context)
$routerMode = (Get-EnvValue 'LLAMA_ROUTER_MODE' 'false') -match '^(?i:true|yes|1|on)$'
$windowsCommand = Get-Command opencode -ErrorAction SilentlyContinue
$windowsConfig = Join-Path $env:USERPROFILE '.config/opencode'
$windowsPluginDirectory = Join-Path $windowsConfig 'plugins'
$windowsPluginPresent = (Test-Path (Join-Path $windowsPluginDirectory 'llama-cpp-docker.manifest')) -or (Test-Path (Join-Path $windowsPluginDirectory 'llama-cpp-discovery.ts'))
$windowsAvailable = [bool]$windowsCommand -or (Test-Path -LiteralPath $windowsConfig)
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
        if ($verboseList -match ('(?m)^\s*\*\s*' + [regex]::Escape($distro) + '\s')) { $wslDefaultDistro = $distro }
        $probe = Invoke-Wsl 'command -v opencode >/dev/null 2>&1' $distro
        $configProbe = Invoke-Wsl 'config="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"; test -d "$config"' $distro
        $available = ($probe.ExitCode -eq 0) -or ($configProbe.ExitCode -eq 0)
        $version = ''
        if ($probe.ExitCode -eq 0) { $version = (Invoke-Wsl 'opencode --version 2>/dev/null || true' $distro).Output.Trim() }
        $pluginProbe = Invoke-Wsl 'config="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/plugins"; test -f "$config/llama-cpp-docker.manifest" || test -f "$config/llama-cpp-discovery.ts"' $distro
        $wslProfiles += [pscustomobject]@{ Distro = $distro; Available = $available; Version = $version; Configured = ($pluginProbe.ExitCode -eq 0) }
    }
}

Write-Host ''
Write-Host 'OPENCODE CONNECTION SETUP' -ForegroundColor Cyan
Write-Host 'This installs a local OpenCode plugin that refreshes its model list from llama.cpp.' -ForegroundColor Gray
$rows = @(
    [pscustomobject]@{ Environment = 'Windows'; OpenCode = if ($windowsCommand) { 'Installed: ' + (& $windowsCommand.Source --version 2>$null | Select-Object -First 1) } elseif (Test-Path $windowsConfig) { 'Config found' } else { 'Not detected' }; llamaCpp = if ($windowsPluginPresent) { 'Configured' } else { 'Not configured' } }
)
foreach ($profile in $wslProfiles) {
    $rows += [pscustomobject]@{ Environment = "WSL: $($profile.Distro)"; OpenCode = if ($profile.Available) { if ($profile.Version) { 'Installed: ' + $profile.Version } else { 'Config found' } } else { 'Not detected' }; llamaCpp = if ($profile.Configured) { 'Configured' } else { 'Not configured' } }
}
$rows | Format-Table -AutoSize | Out-Host
Write-Host ''
Write-Host 'OPENCODE SETUP' -ForegroundColor Cyan
Write-Host '  1. Configure or update the llama.cpp connection'
Write-Host '  2. Undo this app''s OpenCode changes'
while ($true) {
    $action = Read-Host 'Choose [1/2], or Q to cancel'
    if ($action -match '^(?i:q)$') { Write-Host 'No changes made.'; exit 0 }
    if ($action -in @('1','2')) { break }
    Write-Host 'Choose 1, 2, or Q.' -ForegroundColor Yellow
}
if ($action -eq '2') {
    $state = Read-SetupState
    $removedTargets = @()
    $candidateWindows = $windowsPluginPresent -or (($state.TARGETS -split ',') -contains 'windows')
    $stateTargets = @($state.TARGETS -split ',' | Where-Object { $_ })
    if ($candidateWindows -and (Undo-WindowsPlugin $windowsPluginDirectory)) { $removedTargets += 'windows' }
    $wslUndoTargets = @($stateTargets | Where-Object { $_ -like 'wsl:*' } | ForEach-Object { $_.Substring(4) })
    if ($stateTargets -contains 'wsl' -and $wslDefaultDistro) { $wslUndoTargets += $wslDefaultDistro }
    foreach ($profile in $wslProfiles) { if ($profile.Configured -and $wslUndoTargets -notcontains $profile.Distro) { $wslUndoTargets += $profile.Distro } }
    foreach ($distro in @($wslUndoTargets | Select-Object -Unique)) {
        if ($script:wslCommand -and (Undo-WslPlugin $null $distro)) { $removedTargets += "wsl:$distro"; if ($stateTargets -contains 'wsl') { $removedTargets += 'wsl' } }
    }
    if ($state.APP_ID -eq 'llama-cpp-docker') {
        $remainingTargets = @($state.TARGETS -split ',' | Where-Object { $_ -and $_ -notin $removedTargets })
        $state.TARGETS = $remainingTargets -join ','
        if ($remainingTargets.Count -eq 0) {
            Restore-PreviousRouterSettings $state
            Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue
            Write-Host 'Restored the llama.cpp settings that existed before OpenCode setup, where they were unchanged.' -ForegroundColor Green
            Write-Host 'Restart llama.cpp from the manager menu if its router setting was restored. Restart OpenCode to apply plugin removal.' -ForegroundColor Cyan
        } else { Write-SetupState $state; Write-Host ('Setup is still active in: ' + ($remainingTargets -join ', ')) -ForegroundColor Yellow }
    } elseif ($removedTargets.Count -gt 0) {
        Write-Host 'The legacy setup did not save its previous router setting, so .env was left unchanged.' -ForegroundColor Yellow
    } else { Write-Host 'No app-managed OpenCode setup was found. No files were changed.' -ForegroundColor Yellow }
    exit 0
}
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
if (-not $windowsAvailable -and @($wslProfiles | Where-Object Available).Count -eq 0) {
    Write-Host 'OpenCode was not detected in Windows or WSL. Install it first, then choose this option again.' -ForegroundColor Yellow
    exit 0
}
$targets = @()
if ($windowsAvailable) { $targets += [pscustomobject]@{ Label = 'Windows OpenCode'; Id = 'windows'; Distro = '' } }
foreach ($profile in $wslProfiles | Where-Object Available) { $targets += [pscustomobject]@{ Label = "WSL: $($profile.Distro)"; Id = "wsl:$($profile.Distro)"; Distro = $profile.Distro } }
Write-Host ''
Write-Host 'Choose where to configure OpenCode:' -ForegroundColor Cyan
for ($index=0; $index -lt $targets.Count; $index++) { Write-Host ('  {0}. {1}' -f ($index+1),$targets[$index].Label) }
if ($targets.Count -gt 1) { Write-Host ('  {0}. All listed environments' -f ($targets.Count+1)) }
Write-Host '  0. Cancel'
while ($true) {
    $targetChoice = Read-Host ('Choose [0-' + ($targets.Count + [int]($targets.Count -gt 1)) + ']')
    if ($targetChoice -eq '0') { Write-Host 'No plugin installed.'; exit 0 }
    if ($targetChoice -match '^\d+$' -and [int]$targetChoice -ge 1 -and [int]$targetChoice -le ($targets.Count + [int]($targets.Count -gt 1))) { break }
    Write-Host 'Choose one of the listed numbers.' -ForegroundColor Yellow
}
$installWindows = $false
$installWslProfiles = @()
if ([int]$targetChoice -le $targets.Count) {
    $selectedTarget = $targets[[int]$targetChoice - 1]
    $installWindows = $selectedTarget.Id -eq 'windows'
    if ($selectedTarget.Distro) { $installWslProfiles += $selectedTarget }
} else {
    $installWindows = @($targets | Where-Object Id -eq 'windows').Count -gt 0
    $installWslProfiles = @($targets | Where-Object { $_.Id -like 'wsl:*' })
}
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
    $wslURL = "http://localhost:$port"
    $localhostProbe = Invoke-Wsl "curl -fsS --max-time 2 '$wslURL/health' >/dev/null 2>&1" $profile.Distro
    if ($localhostProbe.ExitCode -ne 0) {
        $gateway = Invoke-Wsl 'ip route show | awk ''/default/ {print $3; exit}''' $profile.Distro
        $gatewayIP = ([string]$gateway.Output).Trim()
        if ($gatewayIP -match '^\d{1,3}(\.\d{1,3}){3}$') { $wslURL = "http://${gatewayIP}:$port" }
        else { Write-Host "Could not detect the host address from $($profile.Distro). That profile will use localhost; update its plugin settings if needed." -ForegroundColor Yellow }
    }
    $profile | Add-Member -NotePropertyName BaseURL -NotePropertyValue $wslURL
}
if ($installWindows) {
    Install-WindowsPlugin $windowsURL $context $enableRouter
    Add-SetupTarget $state 'windows'
    Write-SetupState $state
    if ($enableRouter -ne $routerMode) { Set-EnvValue 'LLAMA_ROUTER_MODE' $(if ($enableRouter) { 'true' } else { 'false' }); Write-Host 'Saved the llama.cpp model discovery mode in .env.' -ForegroundColor Green }
    if ($enableRouter -and (Get-EnvValue 'LLAMA_MODELS_MAX' '') -ne '1') { Set-EnvValue 'LLAMA_MODELS_MAX' '1' }
}
foreach ($profile in $installWslProfiles) {
    Install-WslPlugin $profile.BaseURL $context $enableRouter $profile.Distro
    Add-SetupTarget $state $profile.Id
    Write-SetupState $state
    if ($enableRouter -ne $routerMode) { Set-EnvValue 'LLAMA_ROUTER_MODE' $(if ($enableRouter) { 'true' } else { 'false' }); Write-Host 'Saved the llama.cpp model discovery mode in .env.' -ForegroundColor Green }
    if ($enableRouter -and (Get-EnvValue 'LLAMA_MODELS_MAX' '') -ne '1') { Set-EnvValue 'LLAMA_MODELS_MAX' '1' }
}
Write-Host ''
Write-Host 'Next steps' -ForegroundColor Cyan
Write-Host '  1. Restart llama.cpp with main menu option 3 if router mode changed.'
Write-Host '  2. Restart OpenCode so it loads the plugin.'
Write-Host '  3. In OpenCode, run /models and select a llama-cpp model.'
if (-not $routerMode -and $enableRouter) { Write-Host 'The first setup uses single-model mode. After restart, the plugin will list every model llama.cpp finds in its cache and models/manual folder.' -ForegroundColor Green }
