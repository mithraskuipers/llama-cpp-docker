$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path

function Write-UpdateBox([string]$Title, [string[]]$Rows, [ConsoleColor]$Color = [ConsoleColor]::Cyan) {
    $width = 62
    $border = '+' + ('-' * $width) + '+'
    Write-Host ''
    Write-Host $border -ForegroundColor $Color
    $padding = [math]::Max(0, [int][math]::Floor(($width - $Title.Length) / 2))
    Write-Host ('|' + (' ' * $padding) + $Title.PadRight($width - $padding) + '|') -ForegroundColor $Color
    Write-Host $border -ForegroundColor $Color
    foreach ($row in $Rows) { Write-Host ('| {0,-60} |' -f $row) -ForegroundColor Gray }
    Write-Host $border -ForegroundColor $Color
}

$git = Get-Command git -ErrorAction SilentlyContinue
if (-not $git) {
    Write-Host 'Automatic project updates require Git. Download the latest files from:' -ForegroundColor DarkGray
    Write-Host 'https://github.com/mithraskuipers/llama-cpp-docker' -ForegroundColor Cyan
    exit 0
}
$inside = & git -C $root rev-parse --is-inside-work-tree 2>$null
if ($LASTEXITCODE -ne 0 -or $inside -ne 'true') {
    Write-Host 'Automatic project updates are unavailable because this folder is not a Git checkout.' -ForegroundColor DarkGray
    Write-Host 'Latest project files: https://github.com/mithraskuipers/llama-cpp-docker' -ForegroundColor Cyan
    exit 0
}
$origin = & git -C $root remote get-url origin 2>$null
if ($LASTEXITCODE -ne 0 -or -not $origin) {
    Write-Host 'Update check skipped: this Git checkout has no origin remote.' -ForegroundColor Yellow
    exit 0
}

Write-Host 'Checking for project updates...' -ForegroundColor DarkGray
$oldPrompt = $env:GIT_TERMINAL_PROMPT
$oldSshCommand = $env:GIT_SSH_COMMAND
$env:GIT_TERMINAL_PROMPT = '0'
$env:GIT_SSH_COMMAND = 'ssh -o BatchMode=yes -o ConnectTimeout=8'
try {
    & git -C $root -c credential.interactive=never -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=10 fetch --quiet origin 2>$null
    $fetchResult = $LASTEXITCODE
} finally {
    if ($null -eq $oldPrompt) { Remove-Item Env:GIT_TERMINAL_PROMPT -ErrorAction SilentlyContinue } else { $env:GIT_TERMINAL_PROMPT = $oldPrompt }
    if ($null -eq $oldSshCommand) { Remove-Item Env:GIT_SSH_COMMAND -ErrorAction SilentlyContinue } else { $env:GIT_SSH_COMMAND = $oldSshCommand }
}
if ($fetchResult -ne 0) {
    Write-Host 'Could not reach the project remote. Continuing with the current version.' -ForegroundColor Yellow
    exit 0
}

$upstream = & git -C $root rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>$null
if ($LASTEXITCODE -ne 0 -or -not $upstream) {
    $branch = & git -C $root branch --show-current 2>$null
    if ($branch) {
        & git -C $root show-ref --verify --quiet "refs/remotes/origin/$branch"
        if ($LASTEXITCODE -eq 0) { $upstream = "origin/$branch" }
    }
}
if (-not $upstream) {
    Write-Host 'Update check unavailable: this branch has no matching upstream branch.' -ForegroundColor Yellow
    exit 0
}
$behindText = & git -C $root rev-list --count ("HEAD..$upstream") 2>$null
if ($LASTEXITCODE -ne 0) { Write-Host 'Could not compare versions. Continuing with the current version.' -ForegroundColor Yellow; exit 0 }
$behind = 0
if (-not [int]::TryParse([string]$behindText,[ref]$behind) -or $behind -le 0) {
    Write-Host 'Project files are up to date.' -ForegroundColor Green
    exit 0
}
$latest = & git -C $root log -1 --format='%h  %s' $upstream 2>$null
Write-UpdateBox 'PROJECT UPDATE AVAILABLE' @("$behind commit(s) available", "Latest: $latest")

$changes = & git -C $root status --porcelain 2>$null
if ($changes) {
    Write-Host 'Local changes were found. Automatic update is paused to protect your files.' -ForegroundColor Yellow
    Write-Host 'Save or commit those changes, then start again to update safely.'
    exit 0
}
if ([Console]::IsInputRedirected) {
    Write-Host 'No interactive terminal is available. Continuing with the installed version.' -ForegroundColor DarkGray
    exit 0
}
$answer = Read-Host 'Update the project now? [y/N]'
if ($answer -notmatch '^(?i:y|yes)$') {
    Write-Host 'Continuing with the current version.' -ForegroundColor DarkGray
    exit 0
}

& git -C $root -c merge.ff=only merge --quiet $upstream
if ($LASTEXITCODE -ne 0) {
    Write-Host 'The update could not be applied as a fast-forward. Continuing with the current version.' -ForegroundColor Yellow
    exit 0
}
Write-Host 'Update installed. Restarting with the updated project files...' -ForegroundColor Green
exit 10
