@echo off
setlocal
title Applio Cover Studio
cd /d "%~dp0"

set "APPLIO_PY=..\data\runtime\.venv\Scripts\python.exe"
if exist "%APPLIO_PY%" (
  "%APPLIO_PY%" server.py
  goto :done
)

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found.
  echo Install Python 3.10+ or run this from inside the Applio install folder.
  pause
  exit /b 1
)
python server.py

:done
echo.
echo Cover Studio stopped.
pause
