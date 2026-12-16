@echo off
setlocal
cd /d "%~dp0"
rem Prefer the bundled runtime when launching the portable package.
if exist "%~dp0runtime\pythonw.exe" (
  start "" "%~dp0runtime\pythonw.exe" -B "%~dp0app.pyw"
  exit /b 0
)
where.exe pythonw.exe >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.11 or later for Windows and add pythonw.exe to PATH, or use the portable package.
  pause
  exit /b 1
)
start "" pythonw.exe -B "%~dp0app.pyw"
