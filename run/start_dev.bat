@echo off
rem MOSCO dev servers: backend (uvicorn main:app :8000) + frontend (npm run dev :5173)
setlocal
set "ROOT=%~dp0.."

start "MOSCO backend :8000" /d "%ROOT%\backend" cmd /k python -m uvicorn main:app
start "MOSCO frontend :5173" /d "%ROOT%\frontend" cmd /k npm run dev

rem open the browser after the servers have had a few seconds to start
timeout /t 5 /nobreak >nul
start "" http://localhost:5173
exit /b 0
