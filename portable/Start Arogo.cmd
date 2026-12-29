@echo off
setlocal
title Arogo
if not exist "%~dp0python\python.exe" (
    echo Part of Arogo is missing. Run Install Arogo again.
    pause
    exit /b 1
)
set "AROGO_PYTHON=%~dp0python\python.exe"
rem Your agents and history live here, apart from the program, so an update keeps them.
set "AROGO_DB_PATH=%LOCALAPPDATA%\Arogo\arogo.sqlite3"
set AROGO_COMMAND="%~f0"
echo Keep this window open while you use Arogo. Close it to stop Arogo.
"%AROGO_PYTHON%" -m arogo --open %*
if errorlevel 1 (
    pause
    exit /b 1
)
