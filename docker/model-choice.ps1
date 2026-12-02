$ErrorActionPreference = 'Stop'

$suggestedModel = 'ggml-org/gemma-3-1b-it-GGUF'
$envPath = Join-Path (Get-Location) '.env'
$modelsPath = Join-Path (Get-Location) 'models'
$llamaCachePath = Join-Path (Get-Location) 'cache/llama.cpp'
$hubPath = Join-Path (Get-Location) 'cache/huggingface/hub'

function Get-ConfiguredModel {
    if (-not [string]::IsNullOrWhiteSpace($env:LLAMA_MODEL)) { return $env:LLAMA_MODEL.Trim().Trim('"').Trim("'") }
    $modelLine = Get-Content -LiteralPath $envPath | Where-Object { $_ -match '^\s*LLAMA_MODEL\s*=' } | Select-Object -Last 1
    if ($modelLine -match '^\s*LLAMA_MODEL\s*=\s*(.*)$') { return $matches[1].Trim().Trim('"').Trim("'") }
    return ''
}

function Test-ModelCached {
    param([string]$Model)
    if ([string]::IsNullOrWhiteSpace($Model)) { return $false }
    if ($Model -match '\.gguf$') {
        $relativePath = $Model -replace '^/models/', '' -replace '^models[\\/]', ''
        return Test-Path -LiteralPath (Join-Path $modelsPath $relativePath) -PathType Leaf
    }
    $repo = ($Model -split ':', 2)[0]
    $cachePrefix = ($repo -replace '/', '_') + '_'
    if (Test-Path -LiteralPath $llamaCachePath -PathType Container) {
        $cachedModel = Get-ChildItem -LiteralPath $llamaCachePath -Filter ($cachePrefix + '*.gguf') -File -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cachedModel) { return $true }
    }
    $cacheName = 'models--' + ($repo -replace '/', '--')
    $snapshotPath = Join-Path (Join-Path $hubPath $cacheName) 'snapshots'
    if (-not (Test-Path -LiteralPath $snapshotPath -PathType Container)) { return $false }
    return [bool](Get-ChildItem -LiteralPath $snapshotPath -Filter '*.gguf' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1)
}

function Save-ConfiguredModel {
    param([string]$Model)
    $lines = @()
    if (Test-Path -LiteralPath $envPath) { $lines = [System.IO.File]::ReadAllLines($envPath) }
    $updated = New-Object 'System.Collections.Generic.List[string]'
    foreach ($line in $lines) {
        if ($line -notmatch '^\s*LLAMA_MODEL\s*=') { $updated.Add($line) }
    }
    if ($Model -match '\s') { $updated.Add(('LLAMA_MODEL="{0}"' -f $Model.Replace('"', '\"'))) }
    else { $updated.Add("LLAMA_MODEL=$Model") }
    [System.IO.File]::WriteAllLines($envPath, $updated.ToArray(), [System.Text.UTF8Encoding]::new($false))
}

$configuredModel = Get-ConfiguredModel
$displayModel = if ($configuredModel) { $configuredModel } else { $suggestedModel }
$cached = Test-ModelCached $displayModel
$localModels = @(Get-ChildItem -LiteralPath $modelsPath -Filter '*.gguf' -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike 'mmproj*' } | Sort-Object FullName)
$defaultChoice = if ($cached) { '1' } else { '4' }

Write-Host ''
Write-Host 'Model setup' -ForegroundColor Cyan
Write-Host 'Model files can take significant time and disk space to download.' -ForegroundColor Yellow
Write-Host 'Downloads are stored in .\cache and remain there for later starts.' -ForegroundColor DarkGray
if ($cached) { Write-Host "Configured model: $displayModel [cached locally]" -ForegroundColor Green }
else { Write-Host "Configured model: $displayModel [not cached; selecting it downloads model files]" -ForegroundColor Yellow }
Write-Host '  1. Use this model'
Write-Host '  2. Choose a different Hugging Face model'
if ($localModels.Count -gt 0) { Write-Host '  3. Use a local GGUF file' -ForegroundColor Green }
else { Write-Host '  3. Use a local GGUF file [none found in .\models]' -ForegroundColor DarkGray }
Write-Host '  4. Defer model setup and exit without starting'
$choice = Read-Host "Choose [1/2/3/4] (default $defaultChoice)"
if ([string]::IsNullOrWhiteSpace($choice)) { $choice = $defaultChoice }

switch ($choice) {
    '1' {
        $selectedModel = if ($configuredModel) { $configuredModel } else { $suggestedModel }
    }
    '2' {
        $selectedModel = Read-Host 'Hugging Face model repo (for example user/model or user/model:Q4_K_M)'
        if ($selectedModel -notmatch '^[^/\s]+/[^/\s]+(?::[^/\s]+)?$') {
            Write-Host 'Enter a repo in the form user/model or user/model:quantization.' -ForegroundColor Red
            exit 2
        }
    }
    '3' {
        if ($localModels.Count -eq 0) {
            Write-Host 'No local GGUF files were found. Add one to .\models or choose another option.' -ForegroundColor Yellow
            exit 2
        }
        for ($index = 0; $index -lt $localModels.Count; $index++) {
            Write-Host ('  {0}. {1}' -f ($index + 1), $localModels[$index].Name)
        }
        $localChoice = Read-Host 'Select a local model number'
        $modelIndex = 0
        if (-not [int]::TryParse($localChoice, [ref]$modelIndex) -or $modelIndex -lt 1 -or $modelIndex -gt $localModels.Count) {
            Write-Host 'That model number is not in the list.' -ForegroundColor Red
            exit 2
        }
        $relativeModel = $localModels[$modelIndex - 1].FullName.Substring($modelsPath.Length).TrimStart('\', '/') -replace '\\', '/'
        $selectedModel = 'models/' + $relativeModel
    }
    '4' {
        Write-Host 'Model setup deferred. No model will be downloaded and no server was started.' -ForegroundColor Yellow
        Write-Host 'Run the start script again when you are ready to choose a model.'
        exit 10
    }
    default {
        Write-Host 'Choose 1, 2, 3, or 4.' -ForegroundColor Red
        exit 2
    }
}

Save-ConfiguredModel $selectedModel
$env:LLAMA_MODEL = $selectedModel
if (Test-ModelCached $selectedModel) {
    Write-Host "Using cached model: $selectedModel" -ForegroundColor Green
} else {
    Write-Host "Selected model: $selectedModel" -ForegroundColor Cyan
    Write-Host 'Model files will download during the first server start.' -ForegroundColor Yellow
}
