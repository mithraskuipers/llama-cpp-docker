$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path
$hub = Join-Path $root 'cache/huggingface/hub'
$llama = Join-Path $root 'cache/llama.cpp'
function Get-Size($path) { $sum = (Get-ChildItem -LiteralPath $path -File -Recurse -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum; if ($null -eq $sum) { return [long]0 }; return [long]$sum }
function Format-Size([long]$size) { if ($size -ge 1GB) { return ('{0:N1} GB' -f ($size / 1GB)) }; if ($size -ge 1MB) { return ('{0:N0} MB' -f ($size / 1MB)) }; return ('{0:N0} KB' -f ($size / 1KB)) }
$items = New-Object 'System.Collections.Generic.List[object]'
if (Test-Path -LiteralPath $hub) {
    foreach ($dir in Get-ChildItem -LiteralPath $hub -Directory -Filter 'models--*' -ErrorAction SilentlyContinue) {
        $name = $dir.Name.Substring(8).Replace('--','/')
        $items.Add([pscustomobject]@{ Name=$name; Path=$dir.FullName; Bytes=(Get-Size $dir.FullName) })
    }
}
if (Test-Path -LiteralPath $llama) {
    foreach ($file in Get-ChildItem -LiteralPath $llama -File -Filter '*.gguf' -ErrorAction SilentlyContinue) {
        $items.Add([pscustomobject]@{ Name=$file.Name; Path=$file.FullName; Bytes=[long]$file.Length })
    }
}
Write-Host ''
Write-Host 'DOWNLOADED MODEL CACHE' -ForegroundColor Cyan
Write-Host 'These files are stored under .\cache. Local files in .\models are not listed.' -ForegroundColor DarkGray
if ($items.Count -eq 0) { Write-Host 'No downloaded models found.' -ForegroundColor Yellow; exit 0 }
for ($i=0; $i -lt $items.Count; $i++) { Write-Host ('  {0}. {1}  ({2})' -f ($i+1),$items[$i].Name,(Format-Size $items[$i].Bytes)) -ForegroundColor Green }
Write-Host '  0. Return to main menu'
$answer = Read-Host 'Enter a number to delete a cached model'
if ($answer -eq '0' -or [string]::IsNullOrWhiteSpace($answer)) { exit 0 }
$index=0
if (-not [int]::TryParse($answer,[ref]$index) -or $index -lt 1 -or $index -gt $items.Count) { Write-Host 'That number is not in the list.' -ForegroundColor Yellow; exit 2 }
$item=$items[$index-1]
Write-Host "Selected: $($item.Name) ($(Format-Size $item.Bytes))" -ForegroundColor Yellow
if ((docker inspect --format '{{.State.Running}}' llama-cpp 2>$null) -eq 'true') { Write-Host 'Stop the running service before deleting cache files.' -ForegroundColor Yellow; exit 2 }
$full=[IO.Path]::GetFullPath($item.Path)
$allowed=@([IO.Path]::GetFullPath($hub)+[IO.Path]::DirectorySeparatorChar,[IO.Path]::GetFullPath($llama)+[IO.Path]::DirectorySeparatorChar)
if (-not ($allowed | Where-Object { $full.StartsWith($_,[StringComparison]::OrdinalIgnoreCase) })) { throw 'Refusing to delete a path outside the model cache.' }
$confirm=Read-Host 'Delete this cached item? [y/N]'
if ($confirm -notmatch '^(?i:y|yes)$') { Write-Host 'No changes made.' -ForegroundColor DarkGray; exit 0 }
Remove-Item -LiteralPath $full -Recurse -Force
Write-Host 'Cached model data deleted.' -ForegroundColor Green
