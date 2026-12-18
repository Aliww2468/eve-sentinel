@echo off
setlocal
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -u "%~dp0run.py"
echo.
echo [EVE-Sentinel] Exited with code %ERRORLEVEL%
pause
