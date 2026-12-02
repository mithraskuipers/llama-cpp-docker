param([switch]$RouterMode)

$ErrorActionPreference = 'Stop'

$suggestedModel = 'mradermacher/DeepSeek-R1-Distill-Qwen-1.5B-abliterated-GGUF'
$suggestedVisionModel = 'noctrex/Huihui-Qwen3-VL-8B-Instruct-abliterated-GGUF:Q4_K_M'
$envPath = Join-Path (Get-Location) '.env'
$modelsPath = Join-Path (Get-Location) 'models'
$manualModelsPath = Join-Path $modelsPath 'manual'
$llamaCachePath = Join-Path $modelsPath 'downloaded/llama.cpp'
$hubPath = Join-Path $modelsPath 'downloaded/huggingface/hub'
$legacyLlamaCachePath = Join-Path (Get-Location) 'cache/llama.cpp'
$legacyHubPath = Join-Path (Get-Location) 'cache/huggingface/hub'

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
    foreach ($cachePath in @($llamaCachePath, $legacyLlamaCachePath)) {
        if (Test-Path -LiteralPath $cachePath -PathType Container) {
            $cachedModel = Get-ChildItem -LiteralPath $cachePath -Filter ($cachePrefix + '*.gguf') -File -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($cachedModel) { return $true }
        }
    }
    $cacheName = 'models--' + ($repo -replace '/', '--')
    foreach ($hubRoot in @($hubPath, $legacyHubPath)) {
        $snapshotPath = Join-Path (Join-Path $hubRoot $cacheName) 'snapshots'
        if (Test-Path -LiteralPath $snapshotPath -PathType Container) {
            if (Get-ChildItem -LiteralPath $snapshotPath -Filter '*.gguf' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1) { return $true }
        }
    }
    return $false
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

function Save-HfFile([string]$File) {
    $lines = @(); if (Test-Path -LiteralPath $envPath) { $lines = [System.IO.File]::ReadAllLines($envPath) }
    $out = New-Object 'System.Collections.Generic.List[string]'; $written = $false
    foreach ($line in $lines) {
        if ($line -match '^\s*LLAMA_ARG_HF_FILE\s*=') { if (-not $written) { $out.Add("LLAMA_ARG_HF_FILE=$File"); $written=$true } }
        else { $out.Add($line) }
    }
    if (-not $written) { $out.Add("LLAMA_ARG_HF_FILE=$File") }
    [System.IO.File]::WriteAllLines($envPath,$out.ToArray(),[System.Text.UTF8Encoding]::new($false))
}

function Select-HfVariant([string]$Repo) {
    $headers = @{}
    $tokenLine = Get-Content -LiteralPath $envPath -ErrorAction SilentlyContinue | Where-Object { $_ -match '^\s*HF_TOKEN\s*=' } | Select-Object -Last 1
    if ($tokenLine -match '^\s*HF_TOKEN\s*=\s*(.+)$') { $headers.Authorization = "Bearer $($matches[1].Trim().Trim('"').Trim("'"))" }
    $uri = "https://huggingface.co/api/models/$Repo/tree/main?recursive=true&expand=true"
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $uri -Headers $headers -TimeoutSec 30 -ErrorAction Stop
        $tree = ConvertFrom-Json -InputObject $response.Content
    }
    catch {
        Write-Host 'Could not retrieve the Hugging Face file list. Enter a quantization tag, or cancel and try again later.' -ForegroundColor Yellow
        $tag = (Read-Host 'Quantization tag (for example Q4_K_M), or Enter to cancel').Trim()
        if ($tag) { return ':' + $tag.TrimStart(':') }
        return $null
    }

    # Windows PowerShell can expose a JSON object's repeated properties as arrays.
    # Normalize each path/size pair before filtering so the whole tree is never
    # accidentally displayed as one long model name.
    $files = New-Object 'System.Collections.Generic.List[object]'
    foreach ($entry in @($tree)) {
        $paths = @($entry.path)
        $sizes = @($entry.size)
        for ($i = 0; $i -lt $paths.Count; $i++) {
            $path = [string]$paths[$i]
            if ([string]::IsNullOrWhiteSpace($path)) { continue }
            $size = [long]0
            $sizeIndex = if ($sizes.Count -eq $paths.Count) { $i } else { 0 }
            if ($sizes.Count -gt 0) { [void][long]::TryParse([string]$sizes[$sizeIndex], [ref]$size) }
            $files.Add([pscustomobject]@{ Path=$path; Size=$size })
        }
    }
    $isDeepseekRepo = $Repo -match '^huihui-ai/Huihui-DeepSeek-V4\.1-Flash-1017-abliterated-GGUF$'
    $ggufFiles = @($files | Where-Object {
        $parts = $_.Path -split '/'
        $_.Path -match '\.gguf$' -and $_.Path -notmatch 'mmproj' -and
        -not ($parts | Where-Object { $_ -match '^(?i:Maya|Strata|unsloth|patch.*)$' }) -and
        (-not $isDeepseekRepo -or ($parts.Count -gt 1 -and $parts[0] -match '^UD-IQ1_[MS]$'))
    })

    $variantsByName = @{}
    foreach ($file in $ggufFiles) {
        $path = [string]$file.Path
        $leaf = [IO.Path]::GetFileName($path)
        $variantName = [IO.Path]::GetFileNameWithoutExtension($leaf)
        if ($path -match '^(.*)-(\d{5})-of-(\d{5})\.gguf$') {
            if ($matches[2] -ne '00001') { continue }
            $base = $matches[1]; $totalParts = [int]$matches[3]
            $variantName = if ($isDeepseekRepo) { ($path -split '/')[0] } else { [IO.Path]::GetFileName($base) }
            $totalSize = [long]0
            $partCount = 0
            foreach ($part in $ggufFiles) {
                if ([string]$part.Path -match (('^{0}-\d{{5}}-of-{1}\.gguf$' -f [regex]::Escape($base),$totalParts))) {
                    $totalSize += [long]$part.Size
                    $partCount++
                }
            }
            if ($partCount -ne $totalParts) {
                Write-Host "Skipping incomplete split model $variantName ($partCount of $totalParts files found)." -ForegroundColor Yellow
                continue
            }
        } else { $totalSize = [long]$file.Size; $partCount = 1 }
        $variantsByName[$variantName] = [pscustomobject]@{ Name=$variantName; Path=$path; Size=$totalSize; Parts=$partCount }
    }
    if ($isDeepseekRepo) {
        $variants = @()
        foreach ($variantName in @('UD-IQ1_S','UD-IQ1_M')) {
            if ($variantsByName.ContainsKey($variantName)) { $variants += $variantsByName[$variantName] }
        }
    } else { $variants = @($variantsByName.Values | Sort-Object Name) }
    if ($variants.Count -eq 0) {
        Write-Host 'No complete, standalone GGUF models were found in this repository.' -ForegroundColor Red
        Write-Host 'Patch folders, projector files, and incomplete split models are excluded because they cannot be started as a model on their own.' -ForegroundColor Yellow
        return $null
    }
    Write-Host "`nMODEL VARIANTS" -ForegroundColor Cyan
    Write-Host "Repository: $Repo" -ForegroundColor DarkGray
    Write-Host 'Complete models only. Patch files and auxiliary projectors are hidden.' -ForegroundColor DarkGray
    Write-Host ''
    Write-Host ('  {0,3}  {1,-34} {2,13} {3,8}' -f 'No.','MODEL VARIANT','DOWNLOAD SIZE','FILES') -ForegroundColor Cyan
    Write-Host ('  {0,3}  {1,-34} {2,13} {3,8}' -f '---','----------------------------------','-------------','-----') -ForegroundColor DarkGray
    $shown = @($variants | Select-Object -First 80)
    for ($i=0; $i -lt $shown.Count; $i++) {
        $size = if ($shown[$i].Size -ge 1GB) { '{0:N1} GB' -f ($shown[$i].Size / 1GB) } elseif ($shown[$i].Size -ge 1MB) { '{0:N0} MB' -f ($shown[$i].Size / 1MB) } else { 'unknown' }
        $parts = if ($shown[$i].Parts -gt 1) { "$($shown[$i].Parts) parts" } else { '1 file' }
        Write-Host ('  {0,3}. {1,-34} {2,13} {3,8}' -f ($i+1),$shown[$i].Name,$size,$parts) -ForegroundColor Green
    }
    if ($isDeepseekRepo) {
        Write-Host ''
        Write-Host 'These are quantization choices for the same model, not different parameter counts.' -ForegroundColor Yellow
        Write-Host 'UD-IQ1_S is smaller; UD-IQ1_M is larger. Both require hundreds of GB of disk space.' -ForegroundColor Yellow
        Write-Host 'Choose a different repository for a different model size. Patch variants need separate manual steps and are not listed.' -ForegroundColor Yellow
    }
    Write-Host ''
    Write-Host '  0. Cancel and return to model setup' -ForegroundColor DarkGray
    $answer = Read-Host 'Choose a model number, enter another quantization tag, or enter 0 to cancel'
    if ([string]::IsNullOrWhiteSpace($answer) -or $answer -eq '0') { return $null }
    $index = 0
    if ([int]::TryParse($answer,[ref]$index)) {
        if ($index -lt 1 -or $index -gt $shown.Count) { Write-Host 'That file number is not in the list.' -ForegroundColor Red; return $null }
        $selected = $shown[$index-1]
        $selectedSize = if ($selected.Size -ge 1GB) { '{0:N1} GB' -f ($selected.Size / 1GB) } else { '{0:N0} MB' -f ($selected.Size / 1MB) }
        $selectedFiles = if ($selected.Parts -gt 1) { "$($selected.Parts) files" } else { '1 file' }
        Write-Host "Selected: $($selected.Name), $selectedSize total across $selectedFiles." -ForegroundColor Green
        return [string]$selected.Path
    }
    return ':' + $answer.Trim().TrimStart(':')
}

$configuredModel = Get-ConfiguredModel
$displayModel = if ($configuredModel) { $configuredModel } else { $suggestedModel }
$cached = Test-ModelCached $displayModel
$suggestedCached = Test-ModelCached ($suggestedModel + ':Q4_K_M')
$visionCached = Test-ModelCached $suggestedVisionModel
$manualTopLevel = @(Get-ChildItem -LiteralPath $modelsPath -Filter '*.gguf' -File -ErrorAction SilentlyContinue)
$manualSubfolder = @(Get-ChildItem -LiteralPath $manualModelsPath -Filter '*.gguf' -File -Recurse -ErrorAction SilentlyContinue)
$localModels = @($manualTopLevel + $manualSubfolder | Where-Object { $_.Name -notlike 'mmproj*' } | Sort-Object FullName)
$configuredChoice = if ($configuredModel) { '3' } else { '' }
$customChoice = if ($configuredModel) { '4' } else { '3' }
$localChoiceNumber = if ($configuredModel) { '5' } else { '4' }
$deferChoice = if ($configuredModel) { '6' } else { '5' }
$defaultChoice = if ($configuredModel -and $cached) { $configuredChoice } elseif (-not $configuredModel -and $suggestedCached) { '1' } else { $deferChoice }

Write-Host ''
Write-Host 'Model setup' -ForegroundColor Cyan
Write-Host 'Model files can take significant time and disk space to download.' -ForegroundColor Yellow
Write-Host 'Downloaded models: .\models\downloaded    |    Add your own GGUF files: .\models\manual' -ForegroundColor DarkGray
if ($RouterMode) { Write-Host 'Router mode will stay enabled. The selected model will download into the router cache and become available automatically.' -ForegroundColor Cyan }
Write-Host 'Suggested models:' -ForegroundColor Cyan
$deepseekStatus = if ($suggestedCached) { 'cached locally' } else { 'download required, about 1.2 GB' }
$visionStatus = if ($visionCached) { 'cached locally' } else { 'download required, about 5.8 GB including vision projector' }
Write-Host "  1. DeepSeek R1 Distill Qwen 1.5B Abliterated, text, Q4_K_M [$deepseekStatus]"
Write-Host "     $suggestedModel`:Q4_K_M"
Write-Host "  2. Huihui Qwen3 VL 8B Abliterated, image + text, Q4_K_M [$visionStatus]"
Write-Host "     $suggestedVisionModel"
if ($configuredModel) {
    if ($cached) { Write-Host "Configured model: $displayModel [cached locally]" -ForegroundColor Green }
    else { Write-Host "Configured model: $displayModel [not cached; selecting it downloads model files]" -ForegroundColor Yellow }
    Write-Host "  $configuredChoice. Use the currently configured model"
}
Write-Host "  $customChoice. Enter a different Hugging Face model"
if ($localModels.Count -gt 0) { Write-Host "  $localChoiceNumber. Use a local GGUF file" -ForegroundColor Green }
else { Write-Host "  $localChoiceNumber. Use a local GGUF file [none found in .\models\manual]" -ForegroundColor DarkGray }
Write-Host "  $deferChoice. Defer model setup and exit without starting"
$choice = Read-Host "Choose [1-$deferChoice] (default $defaultChoice)"
if ([string]::IsNullOrWhiteSpace($choice)) { $choice = $defaultChoice }

switch ($choice) {
    '1' {
        $selectedModel = $suggestedModel + ':Q4_K_M'
    }
    '2' {
        $selectedModel = $suggestedVisionModel
    }
    $configuredChoice {
        if (-not $configuredModel) { Write-Host 'Choose one of the listed options.' -ForegroundColor Red; exit 2 }
        $selectedModel = $configuredModel
    }
    $customChoice {
        $selectedModel = Read-Host 'Hugging Face model repo (for example user/model or user/model:Q4_K_M)'
        if ($selectedModel -notmatch '^[^/\s]+/[^/\s]+(?::[^/\s]+)?$') {
            Write-Host 'Enter a repo in the form user/model or user/model:quantization.' -ForegroundColor Red
            exit 2
        }
        if ($RouterMode -and $selectedModel -notmatch ':') {
            $quant = Read-Host 'Router download quantization tag (default Q4_K_M)'
            if ([string]::IsNullOrWhiteSpace($quant)) { $quant = 'Q4_K_M' }
            $selectedModel += ':' + $quant.Trim().TrimStart(':')
        }
    }
    $localChoiceNumber {
        if ($localModels.Count -eq 0) {
            Write-Host 'No local GGUF files were found. Add one to .\models\manual or choose another option.' -ForegroundColor Yellow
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
    $deferChoice {
        Write-Host 'Model setup deferred. No model will be downloaded and no server was started.' -ForegroundColor Yellow
        Write-Host 'Run the start script again when you are ready to choose a model.'
        exit 10
    }
    default {
        Write-Host "Choose a number from 1 to $deferChoice." -ForegroundColor Red
        exit 2
    }
}

$selectedHfFile = ''
if ($selectedModel -notmatch '\.gguf$') {
    if (-not $RouterMode -and $selectedModel -match '^huihui-ai/Huihui-DeepSeek-V4\.1-Flash-1017-abliterated-GGUF(?::.*)?$') {
        Write-Host ''
        Write-Host 'This repository mixes complete model files with patch data that cannot be loaded directly.' -ForegroundColor Yellow
        Write-Host 'Choose a complete model below. The table shows total size before any download starts.' -ForegroundColor Yellow
        $repoBase = ($selectedModel -split ':',2)[0]
        $previousTag = if ($selectedModel -match ':([^:]+)$') { $matches[1] } else { '' }
        $variant = Select-HfVariant $repoBase
        if ($null -eq $variant) { Write-Host 'Model selection cancelled. No model was changed or started.' -ForegroundColor Yellow; exit 10 }
        $selectedModel = $repoBase
        if ($variant.StartsWith(':')) { $selectedModel += $variant } elseif ($variant) { $selectedHfFile = $variant } elseif ($previousTag) { $selectedModel += ":$previousTag" }
    } elseif ($choice -eq $customChoice -and $selectedModel -notmatch ':' -and -not $RouterMode) {
        $variant = Select-HfVariant $selectedModel
        if ($null -eq $variant) { Write-Host 'Model selection cancelled. No model was changed or started.' -ForegroundColor Yellow; exit 10 }
        if ($variant.StartsWith(':')) { $selectedModel += $variant } elseif ($variant) { $selectedHfFile = $variant }
    }
}

Save-ConfiguredModel $selectedModel
if ($RouterMode) { $selectedHfFile = '' }
Save-HfFile $selectedHfFile
$env:LLAMA_MODEL = $selectedModel
if (Test-ModelCached $selectedModel) {
    Write-Host "Using cached model: $selectedModel" -ForegroundColor Green
} else {
    Write-Host "Selected model: $selectedModel" -ForegroundColor Cyan
    if ($RouterMode) { Write-Host 'The selected model will download into .\models\downloaded now, then appear in the router model list.' -ForegroundColor Yellow }
    else { Write-Host 'Model files will download into .\models\downloaded during the first server start.' -ForegroundColor Yellow }
}
