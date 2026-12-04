@echo off
rem Close the two windows opened by start_dev.bat (and the servers inside them)
taskkill /FI "WINDOWTITLE eq MOSCO backend :8000*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq MOSCO frontend :5173*" /T /F >nul 2>&1
echo MOSCO dev servers stopped.
timeout /t 2 /nobreak >nul
