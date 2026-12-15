@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem Prism launcher. Delegates the real work to scripts\start-background.ps1.
rem Every run leaves a diagnosable trace in logs\startup.log / startup-error.log.

rem ---- Argument handling -------------------------------------------------
rem nopause : launcher-only flag, never forwarded to bootstrap.py
rem --check : passed through, but must not pause and must not open the browser
set "PAUSE_AT_END=1"
set "FORWARD="
:parse
if "%~1"=="" goto parsed
if /i "%~1"=="nopause" (
  set "PAUSE_AT_END=0"
  shift
  goto parse
)
if /i "%~1"=="--check" set "PAUSE_AT_END=0"
set "FORWARD=%FORWARD% %1"
shift
goto parse
:parsed

echo [Prism] Starting. Please wait...

set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS%" set "PS=powershell.exe"

"%PS%" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0scripts\start-background.ps1"%FORWARD%
set "RC=%ERRORLEVEL%"

echo.
echo [Prism] ----- logs\startup.log -----
if exist "%~dp0logs\startup.log" (
  type "%~dp0logs\startup.log"
) else (
  echo [Prism] WARNING: logs\startup.log was not created - the launcher never reached PowerShell.
)

if not "%RC%"=="0" goto failed

echo [Prism] Startup finished successfully.
echo [Prism] Frontend http://localhost:3000
goto done

:failed
echo.
echo [Prism] Startup failed with exit code %RC%.
echo [Prism] ----- logs\startup-error.log -----
if exist "%~dp0logs\startup-error.log" (
  type "%~dp0logs\startup-error.log"
) else (
  echo [Prism] WARNING: logs\startup-error.log was not created.
)
echo.
echo [Prism] Next steps:
echo   - Logs:                 logs\startup.log  and  logs\startup-error.log
echo   - Install log:          runtime-data\installation.log
echo   - Retry without setup:  start.bat start
echo   - Environment check:    start.bat --check

:done
if "%PAUSE_AT_END%"=="1" pause
exit /b %RC%
