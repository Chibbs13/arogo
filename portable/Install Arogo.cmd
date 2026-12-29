@echo off
setlocal
title Install Arogo
if not exist "%~dp0python\python.exe" (
    echo Part of Arogo is missing. Right-click the zip, choose Extract All, then run this again
    echo from the extracted folder.
    pause
    exit /b 1
)
"%~dp0python\python.exe" -m arogo.install
if errorlevel 1 (
    pause
    exit /b 1
)
if not "%~1"=="--no-start" start "" "%LOCALAPPDATA%\Programs\Arogo\Start Arogo.cmd"
