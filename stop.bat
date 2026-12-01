@echo off
setlocal
cd /d "%~dp0"
where docker >nul 2>nul || (echo ERROR: Docker CLI is missing.& exit /b 1)
docker info >nul 2>nul || (echo ERROR: Docker daemon is unavailable. Start Docker Desktop, then retry.& exit /b 1)
docker compose version >nul 2>nul || (echo ERROR: Docker Compose v2 is missing.& exit /b 1)
if not exist .env (echo Project has not been configured; nothing to stop.& exit /b 0)
set BACKEND=cpu-source
if exist .backend set /p BACKEND=<.backend
set PROFILE=cpu
set IMAGE_MODE=source
if /i "%BACKEND%"=="cuda" set PROFILE=cuda
if /i "%BACKEND%"=="cuda-source" set PROFILE=cuda
if /i "%BACKEND%"=="cpu-prebuilt" set IMAGE_MODE=prebuilt
if /i "%BACKEND%"=="cuda-prebuilt" set PROFILE=cuda
if /i "%BACKEND%"=="cuda-prebuilt" set IMAGE_MODE=prebuilt
if /i "%~1"=="--cuda" set PROFILE=cuda
set COMPOSE=docker compose -f docker/docker-compose.yml
if /i "%PROFILE%"=="cuda" set COMPOSE=%COMPOSE% -f docker/docker-compose.cuda.yml
if /i "%IMAGE_MODE%"=="prebuilt" if /i "%PROFILE%"=="cpu" set COMPOSE=%COMPOSE% -f docker/docker-compose.prebuilt.yml
if /i "%IMAGE_MODE%"=="prebuilt" if /i "%PROFILE%"=="cuda" set COMPOSE=%COMPOSE% -f docker/docker-compose.prebuilt.cuda.yml
%COMPOSE% down
if errorlevel 1 (echo ERROR: Could not stop the Compose project.& exit /b 1)
if exist .backend del .backend
echo llama.cpp stopped. Models and cache were preserved.
