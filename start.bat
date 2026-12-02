@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
set RESULT=0
set MODE=auto
set IMAGE_MODE=source
set IMAGE_MODE_SELECTED=0
set GPU_STATUS=NOT DETECTED
set CUDA_STATUS=NOT CHECKED
set CUDA_DETAILS=GPU container test has not run
set GPU_NAMES=No NVIDIA GPU detected
set GPU_DRIVER=
set STATUS_SHOWN=0
set HAS_ARGS=0
:parseArgs
if "%~1"=="" goto :argsDone
set HAS_ARGS=1
if /i "%~1"=="--help" goto :help
if /i "%~1"=="-h" goto :help
if /i "%~1"=="--cpu" (set MODE=cpu& shift & goto :parseArgs)
if /i "%~1"=="--cuda" (set MODE=cuda& shift & goto :parseArgs)
if /i "%~1"=="--prebuilt" (set IMAGE_MODE=prebuilt& set IMAGE_MODE_SELECTED=1& shift & goto :parseArgs)
if /i "%~1"=="--source" (set IMAGE_MODE=source& set IMAGE_MODE_SELECTED=1& shift & goto :parseArgs)
echo ERROR: Unknown option %~1. Use --cpu, --cuda, --prebuilt, --source, or --help.
goto :failed
:argsDone
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\update-check.ps1"
set "UPDATE_CHECK_RESULT=!ERRORLEVEL!"
if "!UPDATE_CHECK_RESULT!"=="10" goto :updateApplied
if not "!UPDATE_CHECK_RESULT!"=="0" echo Update check could not complete. Continuing with the current version.
where docker >nul 2>nul || (echo ERROR: Docker CLI is missing. Install Docker Desktop with Linux containers enabled.& goto :failed)
docker info >nul 2>nul || (echo ERROR: Docker daemon is unavailable. Start Docker Desktop and wait until it reports Running.& goto :failed)
docker compose version >nul 2>nul || (echo ERROR: Docker Compose v2 is missing or disabled. Update Docker Desktop.& goto :failed)
set "SERVICE_STATUS=NOT RUNNING"
set "SERVICE_DETAILS=No existing container; an installed image can be started"
set "SERVICE_PORT="
set "EXISTING_SERVICE_STATE="
set "EXISTING_SERVICE_HEALTH="
set "EXISTING_SERVICE_IMAGE="
for /f %%S in ('docker inspect --format "{{.State.Status}}" llama-cpp 2^>nul') do set "EXISTING_SERVICE_STATE=%%S"
if defined EXISTING_SERVICE_STATE (
  for /f %%H in ('docker inspect --format "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}" llama-cpp 2^>nul') do set "EXISTING_SERVICE_HEALTH=%%H"
  for /f "delims=" %%I in ('docker inspect --format "{{.Config.Image}}" llama-cpp 2^>nul') do set "EXISTING_SERVICE_IMAGE=%%I"
  for /f "delims=" %%P in ('docker inspect --format "{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}" llama-cpp 2^>nul') do if not defined SERVICE_PORT set "SERVICE_PORT=%%P"
  if not defined SERVICE_PORT set "SERVICE_PORT=not published"
  if /i "!EXISTING_SERVICE_STATE!"=="running" (
    if /i "!EXISTING_SERVICE_HEALTH!"=="healthy" (set "SERVICE_STATUS=RUNNING"& set "SERVICE_DETAILS=Healthy on host port !SERVICE_PORT!") else if /i "!EXISTING_SERVICE_HEALTH!"=="starting" (set "SERVICE_STATUS=STARTING"& set "SERVICE_DETAILS=Model is loading on host port !SERVICE_PORT!") else (set "SERVICE_STATUS=UNHEALTHY"& set "SERVICE_DETAILS=Container is running but health is !EXISTING_SERVICE_HEALTH!")
  ) else (
    set "SERVICE_STATUS=STOPPED"
    set "SERVICE_DETAILS=Installed container is stopped; start script can launch it"
  )
)
:mainMenu
if not "%HAS_ARGS%"=="0" goto :installationFlow
set "EXISTING_SERVICE_STATE="
set "EXISTING_SERVICE_HEALTH="
set "EXISTING_SERVICE_IMAGE="
set "SERVICE_PORT=not published"
for /f %%S in ('docker inspect --format "{{.State.Status}}" llama-cpp 2^>nul') do set "EXISTING_SERVICE_STATE=%%S"
if defined EXISTING_SERVICE_STATE (
  for /f %%H in ('docker inspect --format "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}" llama-cpp 2^>nul') do set "EXISTING_SERVICE_HEALTH=%%H"
  for /f "delims=" %%I in ('docker inspect --format "{{.Config.Image}}" llama-cpp 2^>nul') do set "EXISTING_SERVICE_IMAGE=%%I"
  for /f "delims=" %%P in ('docker inspect --format "{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}" llama-cpp 2^>nul') do set "SERVICE_PORT=%%P"
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\manager-menu.ps1"
set "MENU_ACTION=!ERRORLEVEL!"
if "!MENU_ACTION!"=="21" goto :menuStart
if "!MENU_ACTION!"=="22" goto :menuStop
if "!MENU_ACTION!"=="23" goto :menuRestart
if "!MENU_ACTION!"=="24" goto :menuStatus
if "!MENU_ACTION!"=="25" goto :installationFlow
if "!MENU_ACTION!"=="26" goto :menuUninstall
if "!MENU_ACTION!"=="27" goto :finish
if "!MENU_ACTION!"=="28" goto :menuModels
if "!MENU_ACTION!"=="29" goto :menuConfigure
if "!MENU_ACTION!"=="30" goto :menuCache
if "!MENU_ACTION!"=="31" goto :menuHfToken
if "!MENU_ACTION!"=="32" goto :menuOpenCode
if "!MENU_ACTION!"=="33" goto :menuWebSearch
echo ERROR: The main menu could not read your selection.
goto :failed
:installationFlow
where nvidia-smi >nul 2>nul
if not errorlevel 1 (
  set "GPU_NAMES="
  for /f "delims=" %%G in ('nvidia-smi --query-gpu^=name --format^=csv^,noheader 2^>nul') do (if defined GPU_NAMES (set "GPU_NAMES=!GPU_NAMES!; %%G") else set "GPU_NAMES=%%G")
  for /f "delims=" %%D in ('nvidia-smi --query-gpu^=driver_version --format^=csv^,noheader 2^>nul') do if not defined GPU_DRIVER set "GPU_DRIVER=%%D"
  if defined GPU_NAMES (set GPU_STATUS=DETECTED) else set GPU_NAMES=NVIDIA tools found, but no GPU was reported
)
if "%MODE%"=="cpu" goto :choosecpu
if "%MODE%"=="cuda" goto :checkcuda
if /i not "%GPU_STATUS%"=="DETECTED" (
  set REASON=No NVIDIA GPU driver was detected.
  goto :askcpu
)
nvidia-smi >nul 2>nul
if errorlevel 1 (
  set REASON=The NVIDIA driver is installed but is not responding.
  set CUDA_STATUS=ERROR
  goto :askcpu
)
docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml config -q >nul 2>nul
if errorlevel 1 (
  set REASON=Your Docker Compose does not support the CUDA GPU setting.
  goto :askcpu
)
echo Checking Docker GPU access. The first check may download an NVIDIA test image.
docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L >nul
if errorlevel 1 (
  goto :dockerGpuSetup
)
set CUDA_STATUS=AVAILABLE
set CUDA_DETAILS=CUDA test container detected the GPU
set PROFILE=cuda
set BACKEND_DETAILS=GPU detected and passed through to Docker
goto :ready
:checkcuda
if /i not "%GPU_STATUS%"=="DETECTED" (set REASON=NVIDIA driver tools or GPU were not found.& set CUDA_STATUS=NOT DETECTED& goto :dockerGpuSetup)
nvidia-smi >nul 2>nul || (set REASON=NVIDIA driver is not responding.& set CUDA_STATUS=ERROR& goto :dockerGpuSetup)
docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml config -q >nul 2>nul || (set REASON=Docker Compose does not support the CUDA GPU setting. Update Docker Desktop.& set CUDA_STATUS=UNAVAILABLE& set CUDA_DETAILS=Update Docker Desktop or Docker Compose v2& goto :dockerGpuSetup)
echo Checking Docker GPU access. The first check may download an NVIDIA test image.
docker run --rm --pull=missing --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi -L >nul
if errorlevel 1 (set REASON=Windows sees the NVIDIA GPU, but Docker cannot access it.& set CUDA_STATUS=UNAVAILABLE& goto :dockerGpuSetup)
set CUDA_STATUS=AVAILABLE
set CUDA_DETAILS=CUDA test container detected the GPU
set PROFILE=cuda
set BACKEND_DETAILS=CUDA required by --cuda; GPU passed through
goto :ready
:dockerGpuSetup
if not defined REASON set REASON=Windows sees the NVIDIA GPU, but Docker cannot access it.
if not defined CUDA_DETAILS set CUDA_DETAILS=Check Docker Desktop WSL 2 GPU support
if /i "%MODE%"=="cuda" (set PROFILE=cuda& set BACKEND_DETAILS=CUDA required by --cuda& call :showDashboard& call :printGpuHelp& goto :failed)
goto :askcpu
:askcpu
set PROFILE=cpu
set BACKEND_DETAILS=CPU fallback because CUDA is unavailable
call :showDashboard
call :printGpuHelp
echo CUDA cannot be used on this setup.
choice /C YN /N /M "Start the CPU version instead? [Y/N] "
if errorlevel 2 goto :declined
:choosecpu
set PROFILE=cpu
set BACKEND_DETAILS=CPU selected
goto :ready
:ready
if not "%STATUS_SHOWN%"=="1" call :showDashboard
if not "%IMAGE_MODE_SELECTED%"=="1" if exist .image-mode set /p IMAGE_MODE=<.image-mode
if not "%IMAGE_MODE_SELECTED%"=="1" if /i not "%IMAGE_MODE%"=="prebuilt" if /i not "%IMAGE_MODE%"=="source" goto :chooseInstall
if not "%IMAGE_MODE_SELECTED%"=="1" goto :chooseInstall
goto :installModeReady
:chooseInstall
echo.
echo How would you like to install llama.cpp?
if /i "%APP_PREBUILT_IMAGE%"=="INSTALLED" (
  powershell -NoProfile -Command "Write-Host '  1. Use the official prebuilt image (recommended) [already installed]' -ForegroundColor Green"
) else (
  powershell -NoProfile -Command "Write-Host '  1. Use the official prebuilt image (recommended) [will download]' -ForegroundColor Yellow"
)
if /i "%APP_SOURCE_IMAGE%"=="INSTALLED" (
  powershell -NoProfile -Command "Write-Host '  2. Build llama.cpp from source [already installed; rebuilds from source]' -ForegroundColor Green"
) else (
  powershell -NoProfile -Command "Write-Host '  2. Build llama.cpp from source [will build locally; supports LLAMA_CPP_REF]' -ForegroundColor Yellow"
)
echo   3. Exit without starting
echo Selecting either option again is allowed. Compose rebuilds/recreates the selected service as needed.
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
if /i "%PROFILE%"=="cuda" if /i "%IMAGE_MODE%"=="prebuilt" if /i not "%APP_CUDA_COMPAT%"=="COMPATIBLE" (
  echo ERROR: The prebuilt CUDA image needs NVIDIA driver 572.61 or newer on Windows.
  echo Your reported driver is %GPU_DRIVER%. Update it or choose source mode with: start.bat --cuda --source
  echo NVIDIA CUDA 12.8.1 release notes: https://docs.nvidia.com/cuda/archive/12.8.1/cuda-toolkit-release-notes/index.html
  goto :failed
)
set COMPOSE=docker compose -f docker/docker-compose.yml
if /i "%PROFILE%"=="cuda" set COMPOSE=%COMPOSE% -f docker/docker-compose.cuda.yml
if /i "%IMAGE_MODE%"=="prebuilt" if /i "%PROFILE%"=="cpu" set COMPOSE=%COMPOSE% -f docker/docker-compose.prebuilt.yml
if /i "%IMAGE_MODE%"=="prebuilt" if /i "%PROFILE%"=="cuda" set COMPOSE=%COMPOSE% -f docker/docker-compose.prebuilt.cuda.yml
%COMPOSE% config -q || (echo ERROR: Compose configuration is invalid. Check the project files and .env.& goto :failed)
if not exist .env copy .env.example .env >nul || (echo ERROR: Could not create .env.& goto :failed)
if not exist models\manual mkdir models\manual
if not exist models\downloaded\llama.cpp mkdir models\downloaded\llama.cpp
if not exist models\downloaded\huggingface mkdir models\downloaded\huggingface
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\model-choice.ps1"
set "MODEL_SETUP_RESULT=!ERRORLEVEL!"
if "!MODEL_SETUP_RESULT!"=="10" goto :modelDeferred
if not "!MODEL_SETUP_RESULT!"=="0" (echo ERROR: Model setup could not be completed.& goto :failed)
set "LLAMA_MODEL="
echo %IMAGE_MODE%>.image-mode
echo Starting llama.cpp (%PROFILE%, %IMAGE_MODE% image). The first source build may take several minutes; prebuilt mode downloads the upstream image instead.
if /i "%SERVICE_STATUS%"=="STOPPED" echo The installed llama.cpp container is stopped. Starting it now.
if /i "%SERVICE_STATUS%"=="NOT RUNNING" if /i "%APP_SOURCE_IMAGE%"=="INSTALLED" echo An installed llama.cpp image is available. Starting it now.
if /i "%SERVICE_STATUS%"=="NOT RUNNING" if /i "%APP_PREBUILT_IMAGE%"=="INSTALLED" echo An installed llama.cpp image is available. Starting it now.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\compose-start.ps1" -Profile "%PROFILE%" -ImageMode "%IMAGE_MODE%"
if errorlevel 1 (echo ERROR: Docker could not start llama.cpp. Review the Docker output above.& goto :failed)
echo %PROFILE%-%IMAGE_MODE%>.backend
call :waitForReady
if errorlevel 2 goto :startupCancelled
if errorlevel 1 (
  if "!HAS_ARGS!"=="0" (
    set RESULT=0
    echo Returning to the main menu so you can change the model or Hugging Face token.
    goto :mainMenu
  )
  goto :failed
)
set /a WAIT_SECONDS=WAIT_COUNT*2
set "APP_READY_BACKEND=%PROFILE%"
set "APP_READY_IMAGE=%IMAGE_MODE%"
set "APP_READY_PORT=not published"
for /f "delims=" %%P in ('docker inspect --format "{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}" llama-cpp 2^>nul') do set "APP_READY_PORT=%%P"
set "APP_READY_LOG_COMMAND=%COMPOSE% logs -f llama"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\startup-progress.ps1" -ElapsedSeconds !WAIT_SECONDS! -Ready
if errorlevel 1 (
  echo LLAMA.CPP IS READY at http://localhost:!APP_READY_PORT!
  echo Backend: %PROFILE% (%IMAGE_MODE% image)
  echo Logs: %COMPOSE% logs -f llama
  echo Stop: stop.bat
)
if "%HAS_ARGS%"=="0" goto :mainMenu
goto :finish
:menuStart
if /i "!EXISTING_SERVICE_STATE!"=="running" if /i not "!EXISTING_SERVICE_HEALTH!"=="unhealthy" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\startup-progress.ps1" -Existing
  goto :mainMenu
)
set "START_BACKEND="
if exist .backend set /p START_BACKEND=<.backend
if /i "!START_BACKEND!"=="cuda" set "START_BACKEND=cuda-source"
if /i "!START_BACKEND!"=="cpu" set "START_BACKEND=cpu-source"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cuda-prebuilt" set "START_BACKEND=cuda-prebuilt"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cpu-prebuilt" set "START_BACKEND=cpu-prebuilt"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cuda" set "START_BACKEND=cuda-source"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cpu" set "START_BACKEND=cpu-source"
set "FORCE_RECREATE=1"
goto :startSavedConfiguration
:menuStop
if not defined EXISTING_SERVICE_STATE (
  echo llama.cpp is not installed yet. Choose 5 to install or reinstall.
  goto :mainMenu
)
if /i "!EXISTING_SERVICE_STATE!"=="exited" (
  echo llama.cpp is already stopped. Its container and installed image are preserved.
  goto :mainMenu
)
if /i "!EXISTING_SERVICE_STATE!"=="created" (
  echo llama.cpp is already stopped. Its container and installed image are preserved.
  goto :mainMenu
)
docker stop llama-cpp
if errorlevel 1 (echo ERROR: Could not stop llama.cpp.& goto :failed)
echo llama.cpp is stopped. Choose 1 to start it again.
goto :mainMenu
:menuRestart
if not defined EXISTING_SERVICE_STATE if not exist .backend if not exist .image-mode (
  echo llama.cpp is not installed yet. Choose 5 to install or reinstall.
  goto :mainMenu
)
if not defined EXISTING_SERVICE_STATE goto :menuStart
set "START_PROFILE=cpu"
set "START_IMAGE_MODE=source"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cuda-prebuilt" (set "START_PROFILE=cuda"& set "START_IMAGE_MODE=prebuilt")
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cpu-prebuilt" set "START_IMAGE_MODE=prebuilt"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cuda" set "START_PROFILE=cuda"
set COMPOSE=docker compose -f docker/docker-compose.yml
if /i "!START_PROFILE!"=="cuda" set COMPOSE=!COMPOSE! -f docker/docker-compose.cuda.yml
if /i "!START_IMAGE_MODE!"=="prebuilt" if /i "!START_PROFILE!"=="cpu" set COMPOSE=!COMPOSE! -f docker/docker-compose.prebuilt.yml
if /i "!START_IMAGE_MODE!"=="prebuilt" if /i "!START_PROFILE!"=="cuda" set COMPOSE=!COMPOSE! -f docker/docker-compose.prebuilt.cuda.yml
echo Restarting the existing llama.cpp container. Downloaded model files remain in models\downloaded.
if /i "!SERVICE_PORT!"=="not published" (
  echo The container has no host port. Recreating it from the saved Compose settings...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\compose-start.ps1" -Profile "!START_PROFILE!" -ImageMode "!START_IMAGE_MODE!" -StartInstalled
  if errorlevel 1 goto :mainMenu
  del "%TEMP%\llama-restart-output.txt" >nul 2>nul
  goto :menuWaitReady
)
docker restart --time 10 llama-cpp >"%TEMP%\llama-restart-output.txt" 2>&1
if errorlevel 1 (
  type "%TEMP%\llama-restart-output.txt"
  echo The existing container could not restart. Recreating it with the installed image and saved model files...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\compose-start.ps1" -Profile "!START_PROFILE!" -ImageMode "!START_IMAGE_MODE!" -StartInstalled
  if errorlevel 1 goto :failed
) else (
  type "%TEMP%\llama-restart-output.txt"
)
del "%TEMP%\llama-restart-output.txt" >nul 2>nul
goto :menuWaitReady
:menuStatus
if not defined EXISTING_SERVICE_STATE (
  echo No llama.cpp container is installed. Choose 5 to install it.
  goto :mainMenu
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\startup-progress.ps1" -Existing
goto :mainMenu
:menuUninstall
echo This removes the llama.cpp container and project images.
echo Your .env settings and all files under models\ will be kept.
choice /C YN /N /M "Uninstall llama.cpp? [Y/N] "
if errorlevel 2 goto :mainMenu
docker rm -f llama-cpp >nul 2>nul
docker image rm -f local/llama-cpp:cpu local/llama-cpp:cuda local/llama-cpp:cpu-prebuilt local/llama-cpp:cuda-prebuilt >nul 2>nul
if exist .backend del .backend
if exist .image-mode del .image-mode
echo llama.cpp container and project images removed. Downloaded and local models were kept under models\.
goto :mainMenu
:menuModels
if not defined EXISTING_SERVICE_STATE if not exist .backend if not exist .image-mode (
  echo Install llama.cpp first, then use this option to add or switch models.
  goto :mainMenu
)
if not exist .env copy .env.example .env >nul
findstr /i /r /c:"^[ ]*LLAMA_ROUTER_MODE[ ]*=[ ]*true[ ]*$" .env >nul
if not errorlevel 1 (
  if not exist models\manual mkdir models\manual
  if not exist models\downloaded\llama.cpp mkdir models\downloaded\llama.cpp
  if not exist models\downloaded\huggingface mkdir models\downloaded\huggingface
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\model-choice.ps1" -RouterMode
  if errorlevel 1 goto :mainMenu
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\model-router-download.ps1"
  goto :mainMenu
)
if not exist models\manual mkdir models\manual
if not exist models\downloaded\llama.cpp mkdir models\downloaded\llama.cpp
if not exist models\downloaded\huggingface mkdir models\downloaded\huggingface
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\model-choice.ps1"
if errorlevel 1 goto :mainMenu
set "FORCE_RECREATE=1"
goto :startSavedConfiguration
:menuConfigure
if not exist .env copy .env.example .env >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\configure.ps1"
if errorlevel 1 goto :mainMenu
if /i "!EXISTING_SERVICE_STATE!"=="running" (
  choice /C YN /N /M "Restart the running service now to apply settings? [Y/N] "
  if errorlevel 2 (
    echo Settings saved. Stop, then start the service to apply them.
    goto :mainMenu
  )
  set "FORCE_RECREATE=1"
  goto :startSavedConfiguration
)
echo Settings saved. They will apply the next time you start the service.
goto :mainMenu
:menuCache
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\model-cache.ps1"
goto :mainMenu
:menuHfToken
if not exist .env copy .env.example .env >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\hf-token.ps1"
goto :mainMenu
:menuOpenCode
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\opencode-configure.ps1"
goto :mainMenu
:menuWebSearch
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\web-search.ps1"
goto :mainMenu
:startSavedConfiguration
if not defined EXISTING_SERVICE_STATE if not exist .backend if not exist .image-mode (
  echo No saved installation configuration was found.
  echo Choose 5 in the main menu to install or reinstall llama.cpp.
  goto :mainMenu
)
if not exist .env copy .env.example .env >nul
findstr /i /r /c:"^[ ]*LLAMA_ROUTER_MODE[ ]*=[ ]*true[ ]*$" .env >nul
if errorlevel 1 (
  findstr /r /c:"^[ ]*LLAMA_MODEL[ ]*=[ ]*[^ ]" .env >nul
  if errorlevel 1 (
  echo No model is configured. Choose one before starting the service.
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\model-choice.ps1"
  set "MODEL_SETUP_RESULT=!ERRORLEVEL!"
  if "!MODEL_SETUP_RESULT!"=="10" goto :mainMenu
  if not "!MODEL_SETUP_RESULT!"=="0" goto :failed
  set "FORCE_RECREATE=1"
  )
)
set "START_BACKEND="
if exist .backend set /p START_BACKEND=<.backend
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cuda-prebuilt" set "START_BACKEND=cuda-prebuilt"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cpu-prebuilt" set "START_BACKEND=cpu-prebuilt"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cuda" set "START_BACKEND=cuda-source"
if /i "!EXISTING_SERVICE_IMAGE!"=="local/llama-cpp:cpu" set "START_BACKEND=cpu-source"
if /i "!START_BACKEND!"=="cuda" set "START_BACKEND=cuda-source"
if /i "!START_BACKEND!"=="cpu" set "START_BACKEND=cpu-source"
set "START_PROFILE=cpu"
set "START_IMAGE_MODE=source"
if /i "!START_BACKEND!"=="cuda-prebuilt" (set "START_PROFILE=cuda"& set "START_IMAGE_MODE=prebuilt")
if /i "!START_BACKEND!"=="cpu-prebuilt" set "START_IMAGE_MODE=prebuilt"
if /i "!START_BACKEND!"=="cuda-source" set "START_PROFILE=cuda"
if not defined EXISTING_SERVICE_STATE (
  if exist .backend goto :startSavedCompose
  if exist .image-mode set /p START_IMAGE_MODE=<.image-mode
  if /i "!START_IMAGE_MODE!"=="prebuilt" (
    docker image inspect local/llama-cpp:cuda-prebuilt >nul 2>nul && set "START_PROFILE=cuda"
  ) else (
    docker image inspect local/llama-cpp:cuda >nul 2>nul && set "START_PROFILE=cuda"
  )
)
:startSavedCompose
set "BACKEND_VALID="
for %%B in (cuda-prebuilt cpu-prebuilt cuda-source cpu-source cuda cpu) do if /i "!START_BACKEND!"=="%%B" set "BACKEND_VALID=1"
if not defined BACKEND_VALID set "START_BACKEND="
if /i "!START_BACKEND!"=="cuda-prebuilt" (
  docker image inspect local/llama-cpp:cuda-prebuilt >nul 2>nul
  if errorlevel 1 set "START_BACKEND="
)
if /i "!START_BACKEND!"=="cpu-prebuilt" (
  docker image inspect local/llama-cpp:cpu-prebuilt >nul 2>nul
  if errorlevel 1 set "START_BACKEND="
)
if /i "!START_BACKEND!"=="cuda-source" (
  docker image inspect local/llama-cpp:cuda >nul 2>nul
  if errorlevel 1 set "START_BACKEND="
)
if /i "!START_BACKEND!"=="cpu-source" (
  docker image inspect local/llama-cpp:cpu >nul 2>nul
  if errorlevel 1 set "START_BACKEND="
)
if not defined START_BACKEND (
  if exist .image-mode (set /p START_IMAGE_MODE=<.image-mode) else set "START_IMAGE_MODE=prebuilt"
  if /i not "!START_IMAGE_MODE!"=="prebuilt" if /i not "!START_IMAGE_MODE!"=="source" set "START_IMAGE_MODE=prebuilt"
  if /i "!START_IMAGE_MODE!"=="prebuilt" (
    docker image inspect local/llama-cpp:cuda-prebuilt >nul 2>nul && set "START_BACKEND=cuda-prebuilt"
    if not defined START_BACKEND docker image inspect local/llama-cpp:cpu-prebuilt >nul 2>nul && set "START_BACKEND=cpu-prebuilt"
  ) else (
    docker image inspect local/llama-cpp:cuda >nul 2>nul && set "START_BACKEND=cuda-source"
    if not defined START_BACKEND docker image inspect local/llama-cpp:cpu >nul 2>nul && set "START_BACKEND=cpu-source"
  )
  if not defined START_BACKEND docker image inspect local/llama-cpp:cuda-prebuilt >nul 2>nul && set "START_BACKEND=cuda-prebuilt"
  if not defined START_BACKEND docker image inspect local/llama-cpp:cpu-prebuilt >nul 2>nul && set "START_BACKEND=cpu-prebuilt"
  if not defined START_BACKEND docker image inspect local/llama-cpp:cuda >nul 2>nul && set "START_BACKEND=cuda-source"
  if not defined START_BACKEND docker image inspect local/llama-cpp:cpu >nul 2>nul && set "START_BACKEND=cpu-source"
)
if not defined START_BACKEND (
  echo No installed llama.cpp image was found. Choose Install or reinstall from the main menu.
  goto :mainMenu
)
set "START_PROFILE=cpu"
set "START_IMAGE_MODE=source"
if /i "!START_BACKEND!"=="cuda-prebuilt" (set "START_PROFILE=cuda"& set "START_IMAGE_MODE=prebuilt")
if /i "!START_BACKEND!"=="cpu-prebuilt" set "START_IMAGE_MODE=prebuilt"
if /i "!START_BACKEND!"=="cuda-source" set "START_PROFILE=cuda"
echo !START_BACKEND!>.backend
echo !START_IMAGE_MODE!>.image-mode
set COMPOSE=docker compose -f docker/docker-compose.yml
if /i "!START_PROFILE!"=="cuda" set COMPOSE=!COMPOSE! -f docker/docker-compose.cuda.yml
if /i "!START_IMAGE_MODE!"=="prebuilt" if /i "!START_PROFILE!"=="cpu" set COMPOSE=!COMPOSE! -f docker/docker-compose.prebuilt.yml
if /i "!START_IMAGE_MODE!"=="prebuilt" if /i "!START_PROFILE!"=="cuda" set COMPOSE=!COMPOSE! -f docker/docker-compose.prebuilt.cuda.yml
if /i "!SERVICE_PORT!"=="not published" (
  echo The installed container has no host port. Recreating it from the saved Compose settings...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\compose-start.ps1" -Profile "!START_PROFILE!" -ImageMode "!START_IMAGE_MODE!" -StartInstalled
  if errorlevel 1 (
    if "!HAS_ARGS!"=="0" goto :mainMenu
    goto :failed
  )
  goto :menuWaitReady
)
if "!FORCE_RECREATE!"=="1" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\compose-start.ps1" -Profile "!START_PROFILE!" -ImageMode "!START_IMAGE_MODE!" -StartInstalled
  if errorlevel 1 (
    if "!HAS_ARGS!"=="0" goto :mainMenu
    goto :failed
  )
  set "FORCE_RECREATE=0"
  goto :menuWaitReady
)
if defined EXISTING_SERVICE_STATE if /i not "!EXISTING_SERVICE_STATE!"=="running" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\compose-start.ps1" -Profile "!START_PROFILE!" -ImageMode "!START_IMAGE_MODE!" -StartInstalled
  if errorlevel 1 (
    if "!HAS_ARGS!"=="0" goto :mainMenu
    goto :failed
  )
  goto :menuWaitReady
)
if not defined EXISTING_SERVICE_STATE goto :startNewFromInstalledImage
if /i "!EXISTING_SERVICE_STATE!"=="running" (
  docker restart llama-cpp >nul
) else (
  docker start llama-cpp >nul 2>"%TEMP%\llama-start-error.txt"
)
if errorlevel 1 (
  echo The saved container could not bind its configured port. Selecting an available port and reusing the installed image...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\compose-start.ps1" -Profile "!START_PROFILE!" -ImageMode "!START_IMAGE_MODE!" -StartInstalled
  if errorlevel 1 goto :failed
)
goto :menuWaitReady
:startNewFromInstalledImage
if not exist .env copy .env.example .env >nul
if not exist models\manual mkdir models\manual
if not exist models\downloaded\llama.cpp mkdir models\downloaded\llama.cpp
if not exist models\downloaded\huggingface mkdir models\downloaded\huggingface
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\model-choice.ps1"
set "MODEL_SETUP_RESULT=!ERRORLEVEL!"
if "!MODEL_SETUP_RESULT!"=="10" goto :mainMenu
if not "!MODEL_SETUP_RESULT!"=="0" goto :failed
set "LLAMA_MODEL="
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\compose-start.ps1" -Profile "!START_PROFILE!" -ImageMode "!START_IMAGE_MODE!" -StartInstalled
if errorlevel 1 (
  echo The installed image could not start the service. Choose Install or reinstall to rebuild the image.
  goto :failed
)
goto :menuWaitReady
:menuWaitReady
set "PROFILE=!START_PROFILE!"
set "IMAGE_MODE=!START_IMAGE_MODE!"
call :waitForReady
if errorlevel 2 goto :startupCancelled
if errorlevel 1 goto :failed
set /a WAIT_SECONDS=WAIT_COUNT*2
set "APP_READY_BACKEND=!PROFILE!"
set "APP_READY_IMAGE=!IMAGE_MODE!"
set "APP_READY_PORT=not published"
for /f "delims=" %%P in ('docker inspect --format "{{range .NetworkSettings.Ports}}{{range .}}{{.HostPort}}{{end}}{{end}}" llama-cpp 2^>nul') do set "APP_READY_PORT=%%P"
set "APP_READY_LOG_COMMAND=docker logs -f llama-cpp"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\startup-progress.ps1" -ElapsedSeconds !WAIT_SECONDS! -Ready
goto :mainMenu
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
:startupCancelled
set RESULT=0
echo.
echo [CANCELLED] Stopping llama.cpp startup and the active model download...
docker stop --time 10 llama-cpp >nul 2>nul
echo Downloaded files are kept in .\models\downloaded. Incomplete files can resume on the next start.
if "%HAS_ARGS%"=="0" goto :mainMenu
goto :finish
:modelDeferred
set RESULT=0
if "%HAS_ARGS%"=="0" goto :mainMenu
goto :finish
:showDashboard
set "APP_DOCKER_ENGINE=RUNNING"
set "APP_DOCKER_COMPOSE=AVAILABLE"
set "APP_GPU_STATUS=%GPU_STATUS%"
set "APP_GPU_DETAILS=%GPU_NAMES%"
if defined GPU_DRIVER set "APP_GPU_DETAILS=%APP_GPU_DETAILS%; driver %GPU_DRIVER%"
set "APP_CUDA_STATUS=%CUDA_STATUS%"
set "APP_CUDA_DETAILS=%CUDA_DETAILS%"
set "APP_SERVICE_STATUS=%SERVICE_STATUS%"
set "APP_SERVICE_DETAILS=%SERVICE_DETAILS%"
set "APP_BACKEND=%PROFILE%"
set "APP_BACKEND_DETAILS=%BACKEND_DETAILS%"
set "APP_CUDA_COMPAT=UNKNOWN"
set "APP_CUDA_COMPAT_DETAILS=Upstream prebuilt CUDA image uses CUDA 12.8.1"
if /i "%PROFILE%"=="cuda" if defined GPU_DRIVER (
  powershell -NoProfile -Command "if ([version]'%GPU_DRIVER%' -ge [version]'572.61') { exit 0 } else { exit 1 }" >nul 2>nul
  if errorlevel 1 (set "APP_CUDA_COMPAT=INCOMPATIBLE"& set "APP_CUDA_COMPAT_DETAILS=Windows CUDA 12.8.1 needs driver 572.61 or newer") else (set "APP_CUDA_COMPAT=COMPATIBLE"& set "APP_CUDA_COMPAT_DETAILS=Driver %GPU_DRIVER% meets CUDA 12.8.1 minimum 572.61")
)
if /i not "%PROFILE%"=="cuda" (
  set "APP_CUDA_COMPAT=NOT APPLICABLE"
  set "APP_CUDA_COMPAT_DETAILS=CPU backend does not need an NVIDIA driver"
)
if /i "%PROFILE%"=="cuda" (
  docker image inspect local/llama-cpp:cuda >nul 2>nul && set "APP_SOURCE_IMAGE=INSTALLED" || set "APP_SOURCE_IMAGE=NOT INSTALLED"
  docker image inspect local/llama-cpp:cuda-prebuilt >nul 2>nul && set "APP_PREBUILT_IMAGE=INSTALLED" || set "APP_PREBUILT_IMAGE=NOT INSTALLED"
) else (
  docker image inspect local/llama-cpp:cpu >nul 2>nul && set "APP_SOURCE_IMAGE=INSTALLED" || set "APP_SOURCE_IMAGE=NOT INSTALLED"
  docker image inspect local/llama-cpp:cpu-prebuilt >nul 2>nul && set "APP_PREBUILT_IMAGE=INSTALLED" || set "APP_PREBUILT_IMAGE=NOT INSTALLED"
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\status.ps1"
if errorlevel 1 (
  echo.
  echo Startup status: Docker Engine RUNNING, Compose AVAILABLE, GPU %GPU_STATUS%, CUDA %CUDA_STATUS%.
  echo GPU: %GPU_NAMES%  Driver: %GPU_DRIVER%
  echo Source image: %APP_SOURCE_IMAGE%  Prebuilt image: %APP_PREBUILT_IMAGE%
)
set STATUS_SHOWN=1
exit /b 0
:printGpuHelp
echo.
echo CUDA unavailable: %REASON%
echo NVIDIA driver downloads: https://www.nvidia.com/en-us/drivers/
echo Windows requires Docker Desktop with the WSL 2 backend.
echo Docker Desktop GPU guidance: https://docs.docker.com/desktop/features/gpu/
echo To enable WSL 2 GPU support:
echo   1. Start Docker Desktop from the Windows Start menu.
echo   2. Open Settings, then select General.
echo   3. Select "Use WSL 2 based engine".
echo   4. Select Apply ^& restart and wait for Docker Desktop to start.
exit /b 0
:waitForReady
set /a WAIT_COUNT=0
powershell -NoProfile -Command "Write-Host '[ STARTING ]' -ForegroundColor Yellow; Write-Host 'llama.cpp reuses cached model files and downloads only files that are missing. Press X at any time to cancel startup.'"
echo Status and accurate download progress are refreshed every 10 seconds when supported by llama.cpp.
:waitForReadyLoop
set "CONTAINER_ID="
set "CONTAINER_STATE=waiting"
set "CONTAINER_HEALTH=starting"
for /f %%I in ('%COMPOSE% ps -aq llama 2^>nul') do set "CONTAINER_ID=%%I"
if defined CONTAINER_ID (
  for /f %%S in ('docker inspect --format "{{.State.Status}}" !CONTAINER_ID! 2^>nul') do set "CONTAINER_STATE=%%S"
  if /i "!CONTAINER_STATE!"=="exited" goto :waitForReadyFailed
  if /i "!CONTAINER_STATE!"=="dead" goto :waitForReadyFailed
  if /i "!CONTAINER_STATE!"=="restarting" goto :waitForReadyFailed
  if /i "!CONTAINER_STATE!"=="running" (
    for /f %%H in ('docker inspect --format "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}" !CONTAINER_ID! 2^>nul') do set "CONTAINER_HEALTH=%%H"
    if /i "!CONTAINER_HEALTH!"=="healthy" exit /b 0
  )
)
set /a WAIT_COUNT+=1
if !WAIT_COUNT! GEQ 300 goto :waitForReadyTimeout
set /a WAIT_REMAINDER=WAIT_COUNT %% 5
if !WAIT_REMAINDER! EQU 0 (
  set /a WAIT_SECONDS=WAIT_COUNT*2
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker\startup-progress.ps1" -ContainerId "!CONTAINER_ID!" -ContainerState "!CONTAINER_STATE!" -HealthStatus "!CONTAINER_HEALTH!" -ElapsedSeconds !WAIT_SECONDS!
)
choice /C XN /N /T 2 /D N >nul
if errorlevel 2 goto :waitForReadyContinue
if errorlevel 1 goto :waitForReadyCancelled
:waitForReadyContinue
goto :waitForReadyLoop
:waitForReadyCancelled
exit /b 2
:waitForReadyFailed
echo.
echo ERROR: The container stopped or failed its health check before llama-server was ready.
goto :waitForReadyDiagnostics
:waitForReadyTimeout
echo.
echo ERROR: llama-server did not pass its health check within 10 minutes.
echo The model may still be downloading or loading. Recent status and logs:
:waitForReadyDiagnostics
%COMPOSE% ps -a
%COMPOSE% logs --tail=100 llama
%COMPOSE% logs --tail=100 llama 2>&1 | findstr /i /c:"403" /c:"401" /c:"restricted" /c:"authorized list" /c:"gated" >nul
if not errorlevel 1 (
  echo.
  powershell -NoProfile -Command "Write-Host 'HUGGING FACE ACCESS REQUIRED' -ForegroundColor Red"
  echo This model is restricted or requires an authorized Hugging Face account.
  echo Open the model URL shown in the server logs, sign in, and request or accept access.
  echo After access is granted, choose option 10 to save an authorized Hugging Face token.
  echo Then choose option 7 to select the model again and option 1 to start the service.
  echo If you do not want to request access, choose another model in option 7.
)
%COMPOSE% logs --tail=100 llama 2>&1 | findstr /i /c:"/Maya/" >nul
if not errorlevel 1 (
  echo.
  powershell -NoProfile -Command "Write-Host 'MODEL SELECTION NEEDS ATTENTION' -ForegroundColor Red"
  echo Hugging Face selected a Maya patch file. Maya files are not standalone GGUF models.
  echo Choose option 7 and select a standalone GGUF variant from the listed files.
  echo If the repository contains only Maya patch files, choose another repository or install its patch using that repository's instructions.
) else (
  %COMPOSE% logs --tail=100 llama 2>&1 | findstr /i /c:"invalid split file name" >nul
  if not errorlevel 1 echo The selected GGUF split is not a valid entry point. Choose the first shard, usually *00001-of-*, or another complete GGUF.
)
exit /b 1
:updateApplied
echo.
echo Restarting start.bat with the updated project files...
call "%~f0" %*
exit /b 0
:failed
set RESULT=1
:finish
echo.
echo Press any key to close this window . . .
pause >nul
exit /b %RESULT%
