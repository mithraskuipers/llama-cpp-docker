@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set RESULT=0
if /i "%~1"=="--help" goto :help
if /i "%~1"=="-h" goto :help
where docker >nul 2>nul || (echo ERROR: Docker CLI is missing. Install Docker Desktop with Linux containers enabled.& goto :failed)
docker info >nul 2>nul || (echo ERROR: Docker daemon is unavailable. Start Docker Desktop and wait until it reports Running.& goto :failed)
docker compose version >nul 2>nul || (echo ERROR: Docker Compose v2 is missing or disabled. Update Docker Desktop.& goto :failed)
set MODE=auto
if /i "%~1"=="--cpu" set MODE=cpu
if /i "%~1"=="--cuda" set MODE=cuda
if not "%~1"=="" if /i not "%~1"=="--cpu" if /i not "%~1"=="--cuda" (echo ERROR: Unknown option %~1. Use --cpu, --cuda, or --help.& goto :failed)
if "%MODE%"=="cpu" goto :choosecpu
if "%MODE%"=="cuda" goto :checkcuda
where nvidia-smi >nul 2>nul
if errorlevel 1 (
  set REASON=No NVIDIA GPU driver was detected.
  goto :askcpu
)
echo.
echo  ============================================================
echo   NVIDIA GPU detection
echo  ============================================================
nvidia-smi -L
if errorlevel 1 (
  set REASON=The NVIDIA driver is installed but is not responding.
  goto :askcpu
)
docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml config -q >nul 2>nul
if errorlevel 1 (
  set REASON=Your Docker Compose does not support the CUDA GPU setting.
  goto :askcpu
)
docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi >nul 2>nul
if errorlevel 1 (
  goto :dockerGpuSetup
)
set PROFILE=cuda
set COMPOSE=docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml
goto :ready
:checkcuda
where nvidia-smi >nul 2>nul || (echo ERROR: NVIDIA driver tools are missing. Install a driver from https://www.nvidia.com/en-us/drivers/ and restart Windows.& goto :failed)
nvidia-smi -L || (echo ERROR: NVIDIA driver is not responding. Update the driver and restart Windows.& goto :failed)
docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml config -q >nul 2>nul || (echo ERROR: Compose does not support the CUDA GPU setting. Update Docker Desktop.& goto :failed)
docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi >nul 2>nul
if errorlevel 1 goto :dockerGpuSetup
set PROFILE=cuda
set COMPOSE=docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml
goto :ready
:dockerGpuSetup
echo.
echo Docker Desktop GPU access is not enabled. To turn on WSL 2 GPU support:
echo   1. Start Docker Desktop from the Windows Start menu.
echo   2. Open Settings, then select General.
echo   3. Select "Use WSL 2 based engine".
echo   4. Select Apply ^& restart and wait for Docker Desktop to start.
echo Make sure the Windows NVIDIA driver is installed and current:
echo   https://www.nvidia.com/en-us/drivers/
echo Docker Desktop GPU guidance:
echo   https://docs.docker.com/desktop/features/gpu/
set REASON=Windows sees the NVIDIA GPU, but Docker cannot access it.
if /i "%MODE%"=="cuda" goto :failed
goto :askcpu
:askcpu
echo.
echo  ============================================================
echo   NVIDIA GPU setup
echo  ============================================================
echo   GPU detection details are shown above when available.
if defined REASON echo   %REASON%
if defined REASON echo.
if defined REASON echo   NVIDIA driver downloads: https://www.nvidia.com/en-us/drivers/
if defined REASON echo   Windows requires Docker Desktop with the WSL 2 backend.
if defined REASON echo   After installing or updating the driver, restart Windows
if defined REASON echo   and Docker Desktop, then run start.bat again.
echo  ============================================================
echo.
if not defined REASON goto :choosecpu
echo CUDA cannot be used on this setup.
choice /C YN /N /M "Start the CPU version instead? [Y/N] "
if errorlevel 2 goto :declined
:choosecpu
set PROFILE=cpu
set COMPOSE=docker compose -f docker/docker-compose.yml
goto :ready
:ready
%COMPOSE% config -q || (echo ERROR: Compose configuration is invalid. Check the project files and .env.& goto :failed)
if not exist .env copy .env.example .env >nul || (echo ERROR: Could not create .env.& goto :failed)
if not exist models mkdir models
if not exist cache\huggingface mkdir cache\huggingface
echo Starting llama.cpp (%PROFILE%). The first start builds the image and may take several minutes.
%COMPOSE% up -d --build || (echo ERROR: Startup failed. Check Docker output, network access and free disk space.& goto :failed)
echo %PROFILE%>.backend
echo Ready at http://localhost:8080. View logs with: %COMPOSE% logs -f llama
echo Stop with stop.bat
goto :finish
:help
echo Usage: start.bat [--cpu ^| --cuda]
echo Default: detect usable NVIDIA GPU; otherwise ask before starting CPU.
goto :finish
:declined
echo.
echo No changes made. To enable CUDA:
echo   1. Install/update your NVIDIA driver: https://www.nvidia.com/en-us/drivers/
echo   2. Use Docker Desktop with the WSL 2 backend and GPU support enabled.
echo   3. Restart Windows and Docker Desktop, then run start.bat again.
echo   Docker Desktop GPU guidance: https://docs.docker.com/desktop/features/gpu/
echo For CPU mode later, run: start.bat --cpu
goto :finish
:failed
set RESULT=1
:finish
echo.
echo Press any key to close this window . . .
pause >nul
exit /b %RESULT%
