@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if /i "%~1"=="--help" goto :help
if /i "%~1"=="-h" goto :help
where docker >nul 2>nul || (echo ERROR: Docker CLI is missing. Install Docker Desktop with Linux containers enabled.& exit /b 1)
docker info >nul 2>nul || (echo ERROR: Docker daemon is unavailable. Start Docker Desktop and wait until it reports Running.& exit /b 1)
docker compose version >nul 2>nul || (echo ERROR: Docker Compose v2 is missing or disabled. Update Docker Desktop.& exit /b 1)
set MODE=auto
if /i "%~1"=="--cpu" set MODE=cpu
if /i "%~1"=="--cuda" set MODE=cuda
if not "%~1"=="" if /i not "%~1"=="--cpu" if /i not "%~1"=="--cuda" (echo ERROR: Unknown option %~1. Use --cpu, --cuda, or --help.& exit /b 1)
if "%MODE%"=="cpu" goto :choosecpu
if "%MODE%"=="cuda" goto :checkcuda
where nvidia-smi >nul 2>nul
if errorlevel 1 (
  set REASON=No NVIDIA GPU driver was detected.
  goto :askcpu
)
nvidia-smi >nul 2>nul
if errorlevel 1 (
  set REASON=The NVIDIA driver is installed but is not responding.
  goto :askcpu
)
docker compose -f docker-compose.yml -f docker-compose.cuda.yml config -q >nul 2>nul
if errorlevel 1 (
  set REASON=Your Docker Compose does not support the CUDA GPU setting.
  goto :askcpu
)
docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi >nul 2>nul
if errorlevel 1 (
  set REASON=The NVIDIA GPU is visible to Windows, but Docker cannot access it.
  goto :askcpu
)
set PROFILE=cuda
set COMPOSE=docker compose -f docker-compose.yml -f docker-compose.cuda.yml
goto :ready
:checkcuda
where nvidia-smi >nul 2>nul || (echo ERROR: CUDA requested, but NVIDIA driver tools are missing. Install a current NVIDIA driver.& exit /b 1)
nvidia-smi >nul 2>nul || (echo ERROR: NVIDIA driver is not responding. Update the driver and restart Windows.& exit /b 1)
docker compose -f docker-compose.yml -f docker-compose.cuda.yml config -q >nul 2>nul || (echo ERROR: Compose does not support the CUDA GPU setting. Update Docker Desktop.& exit /b 1)
docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi >nul 2>nul || (echo ERROR: Docker cannot access the GPU. Enable WSL2 GPU support in Docker Desktop and update the NVIDIA driver.& exit /b 1)
set PROFILE=cuda
set COMPOSE=docker compose -f docker-compose.yml -f docker-compose.cuda.yml
goto :ready
:askcpu
echo %REASON%
echo CUDA cannot be used on this setup.
choice /C YN /N /M "Start the CPU version instead? [Y/N] "
if errorlevel 2 (echo No changes made. You can install or configure NVIDIA GPU support and run start.bat again.& exit /b 0)
:choosecpu
set PROFILE=cpu
set COMPOSE=docker compose
goto :ready
:ready
%COMPOSE% config -q || (echo ERROR: Compose configuration is invalid. Check the project files and .env.& exit /b 1)
if not exist .env copy .env.example .env >nul || (echo ERROR: Could not create .env.& exit /b 1)
if not exist models mkdir models
if not exist cache\huggingface mkdir cache\huggingface
echo Starting llama.cpp (%PROFILE%). The first start builds the image and may take several minutes.
%COMPOSE% up -d --build || (echo ERROR: Startup failed. Check Docker output, network access and free disk space.& exit /b 1)
echo %PROFILE%>.backend
echo Ready at http://localhost:8080. View logs with: %COMPOSE% logs -f llama
echo Stop with stop.bat
exit /b 0
:help
echo Usage: start.bat [--cpu ^| --cuda]
echo Default: detect usable NVIDIA GPU; otherwise ask before starting CPU.
exit /b 0
