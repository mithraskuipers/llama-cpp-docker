@echo off
setlocal
cd /d "%~dp0"
where docker >nul 2>nul || (echo ERROR: Docker CLI is missing.& exit /b 1)
docker info >nul 2>nul || (echo ERROR: Docker daemon is unavailable. Start Docker Desktop, then retry.& exit /b 1)
docker compose version >nul 2>nul || (echo ERROR: Docker Compose v2 is missing.& exit /b 1)
if not exist .env (echo Project has not been configured; nothing to stop.& exit /b 0)
set PROFILE=cpu
if exist .backend set /p PROFILE=<.backend
if /i "%~1"=="--cuda" set PROFILE=cuda
if /i "%PROFILE%"=="cuda" (docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml down) else (docker compose -f docker/docker-compose.yml down)
if errorlevel 1 (echo ERROR: Could not stop the Compose project.& exit /b 1)
if exist .backend del .backend
echo llama.cpp stopped. Models and cache were preserved.
