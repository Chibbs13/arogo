@echo off
setlocal
cd /d "%~dp0.."
if errorlevel 1 exit /b 1

rem Reuse this checkout's native Windows environment and offline model.
set "AROGO_PYTHON=%CD%\.local\windows-check\Scripts\python.exe"
set "AROGO_DB_PATH=%CD%\data\arogo.sqlite3"
set "AROGO_VOSK_MODEL=%CD%\.local\phase31\vosk-model-small-en-us-0.15"
set "AROGO_OLLAMA_URL=http://127.0.0.1:11434"
rem Personal settings such as AROGO_SUBSCRIPTIONS stay in this untracked file.
if exist ".local\local-settings.cmd" call ".local\local-settings.cmd"

if not exist "%AROGO_PYTHON%" (
    echo The existing Windows Python environment is missing: "%AROGO_PYTHON%"
    exit /b 1
)
if not exist "%AROGO_VOSK_MODEL%\am\final.mdl" (
    echo The existing offline speech model is missing: "%AROGO_VOSK_MODEL%"
    exit /b 1
)
if not exist "src\arogo\web\index.html" (
    echo Build the interface with npm --prefix frontend run build first.
    exit /b 1
)
"%AROGO_PYTHON%" -c "import vosk"
if errorlevel 1 exit /b 1

echo Database: "%AROGO_DB_PATH%"
echo Offline dictation: "%AROGO_VOSK_MODEL%"
(
    "%AROGO_PYTHON%" -m arogo --model qwen3.5:9b-q4_K_M --port 8000
    call exit /b %%errorlevel%%
)
rem cmd rereads this file after each command. The block above is read whole before Arogo
rem starts, so an update to this file while Arogo runs cannot start it again.
