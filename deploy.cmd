@echo off
setlocal EnableExtensions

rem Prism deployment entry point: first-run provisioning, then start services.
rem Real logic lives in start.bat; this wrapper only picks the mode and never
rem stops for keyboard input.

cd /d "%~dp0"

if "%~1"=="" goto deploy

call "%~dp0start.bat" %* nopause
exit /b %ERRORLEVEL%

:deploy
echo [Prism] Deploy mode: provisioning runtime, then starting services.
echo [Prism] Use "deploy.cmd start" next time to skip provisioning.
call "%~dp0start.bat" bootstrap nopause
exit /b %ERRORLEVEL%
