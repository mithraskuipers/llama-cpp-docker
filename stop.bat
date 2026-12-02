@echo off
setlocal
cd /d "%~dp0"
where docker >nul 2>nul || (echo ERROR: Docker CLI is missing.& exit /b 1)
docker info >nul 2>nul || (echo ERROR: Docker daemon is unavailable. Start Docker Desktop, then retry.& exit /b 1)
docker compose version >nul 2>nul || (echo ERROR: Docker Compose v2 is missing.& exit /b 1)
for /f %%S in ('docker inspect --format "{{.State.Status}}" llama-cpp 2^>nul') do set "SERVICE_STATE=%%S"
if not defined SERVICE_STATE (echo llama.cpp is not installed; nothing to stop.& exit /b 0)
if /i not "%SERVICE_STATE%"=="running" (echo llama.cpp is already stopped. Its container and image are preserved.& exit /b 0)
docker stop llama-cpp
if errorlevel 1 (echo ERROR: Could not stop llama.cpp.& exit /b 1)
echo llama.cpp stopped. Run start.bat and choose 1 to start it again. Downloaded and local models were preserved.
