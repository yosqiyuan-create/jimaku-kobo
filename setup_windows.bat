@echo off
rem Setup for Jimaku Kobo (Windows)
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 install.py %*
) else (
  python install.py %*
)
pause
