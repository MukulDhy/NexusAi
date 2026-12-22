@echo off
rem NexusAI one-step setup.
rem   setup.bat           install everything and prepare the database (no Docker needed)
rem   setup.bat deps      install backend and frontend packages only
rem   setup.bat docker    build and run the whole stack in Docker
setlocal
cd /d "%~dp0"
set "MODE=%~1"
if "%MODE%"=="" set "MODE=local"
if /i "%MODE%"=="docker" goto docker
if /i "%MODE%"=="local" goto deps
if /i "%MODE%"=="deps" goto deps
echo Usage: setup.bat [local^|deps^|docker]
exit /b 1

:docker
docker info >nul 2>&1 || (echo Docker is not running. Start Docker Desktop, or run setup.bat for the local setup. & exit /b 1)
if not exist .env copy .env.example .env >nul
docker compose --profile full up -d --build || exit /b 1
echo.
echo NexusAI is running at http://localhost:8080
exit /b 0

:deps
where uv >nul 2>&1 || (echo uv is not installed. Run: winget install astral-sh.uv   then open a new terminal. & exit /b 1)
where npm >nul 2>&1 || (echo Node.js 22 is not installed. Run: winget install OpenJS.NodeJS.LTS   then open a new terminal. & exit /b 1)
if not exist .env copy .env.example .env >nul

echo [1/3] Backend packages
pushd backend
uv sync --locked || (popd & exit /b 1)
popd

echo [2/3] Frontend packages
pushd frontend
call npm install --no-audit --no-fund || (popd & exit /b 1)
popd

if /i "%MODE%"=="deps" (echo Packages installed. & exit /b 0)

echo [3/3] Database
call scripts\db.bat start || exit /b 1
pushd backend
uv run alembic upgrade head || (popd & exit /b 1)
uv run python -m app.demo.seed_demo_db --if-missing || (popd & exit /b 1)
popd
echo.
echo Setup finished. Run start.bat
exit /b 0
