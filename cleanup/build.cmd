@echo off
setlocal
cd /d "%~dp0.."
set "compiler=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%compiler%" set "compiler=%SystemRoot%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%compiler%" (
  echo The .NET Framework 4 compiler is unavailable.
  exit /b 1
)
"%compiler%" /nologo /target:winexe /codepage:65001 /optimize+ /out:Cleanup.exe /win32icon:web\traffic-meter.ico /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /resource:locales\en.json,en.json /resource:locales\zh-CN.json,zh-CN.json cleanup\Locale.cs cleanup\Program.cs cleanup\Storage.cs cleanup\Monitor.cs
if errorlevel 1 exit /b 1
echo Built Cleanup.exe
