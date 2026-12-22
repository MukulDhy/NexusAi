@echo off
rem Starts the database, the API (port 8000) and the web app (port 5173), without Docker for the app.
setlocal
cd /d "%~dp0"
if not exist backend\.venv (echo Run setup.bat first. & exit /b 1)
if not exist frontend\node_modules (echo Run setup.bat first. & exit /b 1)
call scripts\db.bat start || exit /b 1
start "NexusAI API" /d "%~dp0backend" cmd /k uv run uvicorn app.main:app --port 8000
start "NexusAI Web" /d "%~dp0frontend" cmd /k npm run dev
echo.
echo Web app: http://localhost:5173    API: http://localhost:8000
echo Close the two new windows to stop. To stop a private database: scripts\db.bat stop
