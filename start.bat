@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set RESULT=0
set MODE=auto
set IMAGE_MODE=source
set IMAGE_MODE_SELECTED=0
set GPU_STATUS=not checked
:parseArgs
if "%~1"=="" goto :argsDone
if /i "%~1"=="--help" goto :help
if /i "%~1"=="-h" goto :help
if /i "%~1"=="--cpu" (set MODE=cpu& shift & goto :parseArgs)
if /i "%~1"=="--cuda" (set MODE=cuda& shift & goto :parseArgs)
if /i "%~1"=="--prebuilt" (set IMAGE_MODE=prebuilt& set IMAGE_MODE_SELECTED=1& shift & goto :parseArgs)
if /i "%~1"=="--source" (set IMAGE_MODE=source& set IMAGE_MODE_SELECTED=1& shift & goto :parseArgs)
echo ERROR: Unknown option %~1. Use --cpu, --cuda, --prebuilt, --source, or --help.
goto :failed
:argsDone
where docker >nul 2>nul || (echo ERROR: Docker CLI is missing. Install Docker Desktop with Linux containers enabled.& goto :failed)
docker info >nul 2>nul || (echo ERROR: Docker daemon is unavailable. Start Docker Desktop and wait until it reports Running.& goto :failed)
docker compose version >nul 2>nul || (echo ERROR: Docker Compose v2 is missing or disabled. Update Docker Desktop.& goto :failed)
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
echo Checking Docker GPU access. The first check may download an NVIDIA test image.
docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L
if errorlevel 1 (
  goto :dockerGpuSetup
)
set GPU_STATUS=available to Docker
set PROFILE=cuda
goto :ready
:checkcuda
where nvidia-smi >nul 2>nul || (echo ERROR: NVIDIA driver tools are missing. Install a driver from https://www.nvidia.com/en-us/drivers/ and restart Windows.& goto :failed)
nvidia-smi -L || (echo ERROR: NVIDIA driver is not responding. Update the driver and restart Windows.& goto :failed)
docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml config -q >nul 2>nul || (echo ERROR: Compose does not support the CUDA GPU setting. Update Docker Desktop.& goto :failed)
echo Checking Docker GPU access. The first check may download an NVIDIA test image.
docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L
if errorlevel 1 goto :dockerGpuSetup
set GPU_STATUS=available to Docker
set PROFILE=cuda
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
set GPU_STATUS=not available to Docker
if /i "%MODE%"=="cuda" goto :failed
goto :askcpu
:askcpu
set GPU_STATUS=unavailable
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
goto :ready
:ready
echo.
echo  ============================================================
echo   Startup status
echo  ============================================================
echo   Docker Engine: running
echo   Docker Compose v2: available
echo   Backend selected: %PROFILE%
echo   NVIDIA GPU access: %GPU_STATUS%
if /i "%PROFILE%"=="cuda" (
  docker image inspect local/llama-cpp:cuda >nul 2>nul && echo   Source-built CUDA image: already installed || echo   Source-built CUDA image: not installed
  docker image inspect local/llama-cpp:cuda-prebuilt >nul 2>nul && echo   Prebuilt CUDA image: already installed || echo   Prebuilt CUDA image: not installed
) else (
  docker image inspect local/llama-cpp:cpu >nul 2>nul && echo   Source-built CPU image: already installed || echo   Source-built CPU image: not installed
  docker image inspect local/llama-cpp:cpu-prebuilt >nul 2>nul && echo   Prebuilt CPU image: already installed || echo   Prebuilt CPU image: not installed
)
if not "%IMAGE_MODE_SELECTED%"=="1" if exist .image-mode set /p IMAGE_MODE=<.image-mode
if not "%IMAGE_MODE_SELECTED%"=="1" if /i not "%IMAGE_MODE%"=="prebuilt" if /i not "%IMAGE_MODE%"=="source" goto :chooseInstall
if not "%IMAGE_MODE_SELECTED%"=="1" goto :chooseInstall
goto :installModeReady
:chooseInstall
echo.
echo How would you like to install llama.cpp?
echo   1. Use the official prebuilt image (recommended, avoids compiling llama.cpp)
echo   2. Build llama.cpp from source (slower, supports LLAMA_CPP_REF)
echo   3. Exit without starting
if exist .image-mode if /i "%IMAGE_MODE%"=="prebuilt" echo   Saved choice: 1 (prebuilt)
if exist .image-mode if /i "%IMAGE_MODE%"=="source" echo   Saved choice: 2 (source build)
if not exist .image-mode echo   Recommended first choice: 1 (prebuilt)
set IMAGE_CHOICE=
set /p IMAGE_CHOICE="Choose [1/2/3], or press Enter to keep the saved choice: "
if not defined IMAGE_CHOICE goto :keepInstallMode
if "%IMAGE_CHOICE%"=="1" set IMAGE_MODE=prebuilt
if "%IMAGE_CHOICE%"=="2" set IMAGE_MODE=source
if "%IMAGE_CHOICE%"=="3" goto :cancelled
if not "%IMAGE_CHOICE%"=="1" if not "%IMAGE_CHOICE%"=="2" (echo ERROR: Choose 1, 2, or 3.& goto :failed)
set IMAGE_MODE_SELECTED=1
goto :installModeReady
:keepInstallMode
if exist .image-mode set /p IMAGE_MODE=<.image-mode
if not exist .image-mode set IMAGE_MODE=prebuilt
if /i not "%IMAGE_MODE%"=="prebuilt" if /i not "%IMAGE_MODE%"=="source" set IMAGE_MODE=source
:installModeReady
echo   Install method selected: %IMAGE_MODE%
set COMPOSE=docker compose -f docker/docker-compose.yml
if /i "%PROFILE%"=="cuda" set COMPOSE=%COMPOSE% -f docker/docker-compose.cuda.yml
if /i "%IMAGE_MODE%"=="prebuilt" if /i "%PROFILE%"=="cpu" set COMPOSE=%COMPOSE% -f docker/docker-compose.prebuilt.yml
if /i "%IMAGE_MODE%"=="prebuilt" if /i "%PROFILE%"=="cuda" set COMPOSE=%COMPOSE% -f docker/docker-compose.prebuilt.cuda.yml
%COMPOSE% config -q || (echo ERROR: Compose configuration is invalid. Check the project files and .env.& goto :failed)
if not exist .env copy .env.example .env >nul || (echo ERROR: Could not create .env.& goto :failed)
if not exist models mkdir models
if not exist cache\huggingface mkdir cache\huggingface
echo %IMAGE_MODE%>.image-mode
echo Starting llama.cpp (%PROFILE%, %IMAGE_MODE% image). The first source build may take several minutes; prebuilt mode downloads the upstream image instead.
%COMPOSE% up -d --build || (echo ERROR: Startup failed. Check Docker output, network access and free disk space.& goto :failed)
echo %PROFILE%-%IMAGE_MODE%>.backend
echo Ready at http://localhost:8080. View logs with: %COMPOSE% logs -f llama
echo Stop with stop.bat
goto :finish
:help
echo Usage: start.bat [--cpu ^| --cuda]
echo        start.bat [--cpu ^| --cuda] [--prebuilt ^| --source]
echo Default: detect usable NVIDIA GPU, then build llama.cpp from source.
echo Use --prebuilt to download an upstream image instead of compiling llama.cpp.
echo Interactive starts scan installed images and offer a numbered choice.
echo The choice is saved in .image-mode; pass --prebuilt or --source to change it.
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
:cancelled
echo No llama.cpp container was started. Run start.bat again when you are ready.
goto :finish
:failed
set RESULT=1
:finish
echo.
echo Press any key to close this window . . .
pause >nul
exit /b %RESULT%
