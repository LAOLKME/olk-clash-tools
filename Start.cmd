@echo off
setlocal
cd /d "%~dp0"
where.exe pythonw.exe >nul 2>nul
if errorlevel 1 (
  echo Please install Python 3.11 or newer for Windows and add it to PATH.
  pause
  exit /b 1
)
start "" pythonw.exe "%~dp0app.pyw"
