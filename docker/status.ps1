$rows = @(
    @{ Check = 'Docker Engine'; Status = $env:APP_DOCKER_ENGINE; Details = 'Docker daemon connection' },
    @{ Check = 'Docker Compose v2'; Status = $env:APP_DOCKER_COMPOSE; Details = 'Compose plugin' },
    @{ Check = 'NVIDIA GPU'; Status = $env:APP_GPU_STATUS; Details = $env:APP_GPU_DETAILS },
    @{ Check = 'Docker GPU access'; Status = $env:APP_CUDA_STATUS; Details = $env:APP_CUDA_DETAILS },
    @{ Check = 'llama.cpp service'; Status = $env:APP_SERVICE_STATUS; Details = $env:APP_SERVICE_DETAILS },
    @{ Check = 'Backend'; Status = $env:APP_BACKEND; Details = $env:APP_BACKEND_DETAILS },
    @{ Check = 'Source image'; Status = $env:APP_SOURCE_IMAGE; Details = 'Installed local image for selected backend' },
    @{ Check = 'Prebuilt image'; Status = $env:APP_PREBUILT_IMAGE; Details = 'Installed local image for selected backend' },
    @{ Check = 'Prebuilt CUDA driver'; Status = $env:APP_CUDA_COMPAT; Details = $env:APP_CUDA_COMPAT_DETAILS }
)

Write-Host ''
Write-Host '+------------------------+------------------+------------------------------------------------------------------------+' -ForegroundColor Cyan
Write-Host '| Startup check          | Status           | Details                                                                |' -ForegroundColor Cyan
Write-Host '+------------------------+------------------+------------------------------------------------------------------------+' -ForegroundColor Cyan
foreach ($row in $rows) {
    $status = [string]$row.Status
    $statusColor = switch -Regex ($status) {
        '^(RUNNING|AVAILABLE|DETECTED|INSTALLED|HEALTHY|COMPATIBLE|CUDA)$' { 'Green'; break }
        '^(ERROR|UNAVAILABLE|MISSING|INCOMPATIBLE|NOT READY|UNHEALTHY|STOPPED)$' { 'Red'; break }
        '^(STARTING|NOT RUNNING)$' { 'Yellow'; break }
        '^NOT APPLICABLE$' { 'DarkGray'; break }
        default { 'Yellow' }
    }
    $details = [string]$row.Details
    if ($details.Length -gt 70) { $details = $details.Substring(0, 67) + '...' }
    $line = '| {0,-22} | {1,-16} | {2,-70} |' -f $row.Check, $status, $details
    Write-Host $line -ForegroundColor $statusColor
}
Write-Host '+------------------------+------------------+------------------------------------------------------------------------+' -ForegroundColor Cyan
Write-Host ''
