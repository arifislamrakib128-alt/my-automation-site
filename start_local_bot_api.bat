@echo off
setlocal
cd /d "%~dp0"

set "API_ID=31237645"
set "API_HASH=35786994cdf489e75d776ef28ae49af2"
set "HTTP_PORT=8081"
set "BIN_DIR=%~dp0bin"
set "WORK_DIR=%~dp0data"
set "TEMP_DIR=%~dp0temp"
set "LOG_DIR=%~dp0logs"

if not exist "%WORK_DIR%" mkdir "%WORK_DIR%"
if not exist "%TEMP_DIR%" mkdir "%TEMP_DIR%"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

set "RUNPID="
for /f "tokens=5" %%i in ('netstat -ano ^| findstr /R /C:":%HTTP_PORT% .*LISTENING"') do (
    set "RUNPID=%%i"
    goto :port_ready
)

:port_ready
if defined RUNPID (
    echo Local Bot API already cholche. PID: %RUNPID%
    exit /b 0
)

start "" /b "%BIN_DIR%\telegram-bot-api.exe" --local --api-id=%API_ID% --api-hash=%API_HASH% --http-port=%HTTP_PORT% --dir="%WORK_DIR%" --temp-dir="%TEMP_DIR%" --log="%LOG_DIR%\telegram-bot-api.log" --verbosity=2
for /l %%n in (1,1,15) do (
    timeout /t 1 /nobreak >nul
    set "RUNPID="
    for /f "tokens=5" %%i in ('netstat -ano ^| findstr /R /C:":%HTTP_PORT% .*LISTENING"') do (
        set "RUNPID=%%i"
        goto :started
    )
)

:started
if defined RUNPID (
    echo Local Bot API start hoyeche. PID: %RUNPID%
    exit /b 0
)

echo Local Bot API start hoyni. Log dekho: %LOG_DIR%\telegram-bot-api.log
exit /b 1
