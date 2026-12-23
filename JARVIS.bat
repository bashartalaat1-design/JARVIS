@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%CD%\backend"

if not exist ".venv\Scripts\python.exe" (
  echo .venv not found. Run scripts\setup.ps1 first.
  pause
  exit /b 1
)
if not exist "frontend\node_modules" (
  echo frontend\node_modules not found. Run scripts\setup.ps1 first.
  pause
  exit /b 1
)

echo Starting JARVIS backend on http://127.0.0.1:8765 ...
start "JARVIS backend" /d "%~dp0" cmd /k ".venv\Scripts\python.exe -m uvicorn jarvis.main:app --app-dir backend --host 127.0.0.1 --port 8765 --reload --reload-dir backend"

timeout /t 3 /nobreak >nul

echo Starting JARVIS frontend ...
start "JARVIS frontend" /d "%~dp0frontend" cmd /k "npm run dev"

timeout /t 6 /nobreak >nul

start "" http://localhost:5173
exit /b 0
