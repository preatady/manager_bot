@echo off
setlocal EnableExtensions EnableDelayedExpansion

chcp 65001 >nul
cd /d "%~dp0"

title Tap Hoa MMO - All In One

REM ============================================================
REM CONFIG
REM ============================================================

set "PORT=8001"
set "PYTHON=.venv\Scripts\python.exe"

set "SERVER_LOG=%TEMP%\taphoa_mmo_server.log"
set "NGROK_LOG=%TEMP%\taphoa_mmo_ngrok.log"

set "WEBHOOK_PATH=/webhook/sepay-taikhoan"

REM ============================================================
REM CHECK FILE
REM ============================================================

if not exist "%PYTHON%" (
    cls
    echo ===============================================
    echo [ERROR] Khong tim thay Python trong .venv
    echo ===============================================
    echo.
    echo %PYTHON%
    echo.
    echo Hay chay SETUP.bat truoc.
    pause
    exit /b 1
)

if not exist ".env" (
    cls
    echo ===============================================
    echo [ERROR] Khong tim thay .env
    echo ===============================================
    echo.
    pause
    exit /b 1
)

if not exist "price_server.py" (
    echo [ERROR] Khong tim thay price_server.py
    pause
    exit /b 1
)

if not exist "bot.py" (
    echo [ERROR] Khong tim thay bot.py
    pause
    exit /b 1
)

where ngrok >nul 2>&1

if errorlevel 1 (
    echo [ERROR] Khong tim thay ngrok trong PATH.
    pause
    exit /b 1
)

REM ============================================================
REM CLEAN OLD PROCESSES
REM ============================================================

cls

echo ============================================================
echo               TAP HOA MMO - STARTING
echo ============================================================
echo.

echo [0/3] Don process cu...

REM Tat ngrok cu
taskkill /F /IM ngrok.exe >nul 2>&1

REM Tat process dang chiem port 8001
for /f "tokens=5" %%P in (
    'netstat -ano ^| findstr ":%PORT%" ^| findstr "LISTENING"'
) do (
    taskkill /F /T /PID %%P >nul 2>&1
)

REM Xoa log cu trong TEMP
del /q "%SERVER_LOG%" >nul 2>&1
del /q "%NGROK_LOG%" >nul 2>&1

timeout /t 1 /nobreak >nul

REM ============================================================
REM START SERVER - SAME TERMINAL / BACKGROUND
REM ============================================================

echo [1/3] Khoi dong Web + Webhook Server...

start "" /B "%PYTHON%" price_server.py >"%SERVER_LOG%" 2>&1

REM Doi server khoi dong
timeout /t 3 /nobreak >nul

REM Check server
curl -fsS "http://127.0.0.1:%PORT%/health" >nul 2>&1

if errorlevel 1 (
    echo.
    echo ============================================================
    echo [ERROR] SERVER KHONG KHOI DONG DUOC
    echo ============================================================
    echo.
    type "%SERVER_LOG%"
    echo.
    pause
    goto CLEANUP
)

REM ============================================================
REM START NGROK - SAME TERMINAL / BACKGROUND
REM ============================================================

echo [2/3] Khoi dong ngrok...

start "" /B ngrok http %PORT% --region=ap >"%NGROK_LOG%" 2>&1

timeout /t 3 /nobreak >nul

REM ============================================================
REM GET NGROK URL
REM ============================================================

set "PUBLIC_URL="

for /f "usebackq delims=" %%U in (`powershell -NoProfile -Command "$ErrorActionPreference='SilentlyContinue'; $r=Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 3; $u=($r.tunnels ^| Where-Object {$_.proto -eq 'https'} ^| Select-Object -First 1).public_url; if($u){Write-Output $u}"`) do (
    set "PUBLIC_URL=%%U"
)

if not defined PUBLIC_URL (
    echo.
    echo [WARN] Khong lay duoc URL ngrok.
    echo        Kiem tra log:
    echo        %NGROK_LOG%
    echo.
)

REM ============================================================
REM DASHBOARD
REM ============================================================

cls

echo ============================================================
echo.
echo                  TAP HOA MMO SYSTEM
echo.
echo ============================================================
echo.
echo  [OK] Telegram Bot
echo.
echo  [OK] Web Server
echo       http://127.0.0.1:%PORT%
echo.
echo  [OK] Health
echo       http://127.0.0.1:%PORT%/health
echo.

if defined PUBLIC_URL (
    echo  [OK] Ngrok
    echo       !PUBLIC_URL!
    echo.
    echo  [OK] SePay Webhook
    echo       !PUBLIC_URL!%WEBHOOK_PATH%
    echo.
) else (
    echo  [WARN] Ngrok URL chua lay duoc
    echo.
)

echo ============================================================
echo.
echo  Server + ngrok dang chay NGAM trong terminal nay.
echo.
echo  Dong TAB nay = dung toan bo he thong.
echo  Ctrl+C        = dung he thong.
echo.
echo ============================================================
echo.

REM ============================================================
REM BOT - FOREGROUND
REM ============================================================

echo [3/3] Telegram Bot dang chay...
echo.

"%PYTHON%" bot.py

set "BOT_EXIT=%ERRORLEVEL%"

REM ============================================================
REM BOT STOPPED
REM ============================================================

echo.
echo ============================================================
echo Bot da dung.
echo Exit code: %BOT_EXIT%
echo ============================================================
echo.

goto CLEANUP


REM ============================================================
REM CLEANUP
REM ============================================================

:CLEANUP

echo Dang tat Server + Ngrok...

REM Tat ngrok
taskkill /F /IM ngrok.exe >nul 2>&1

REM Tat server tren port 8001
for /f "tokens=5" %%P in (
    'netstat -ano ^| findstr ":%PORT%" ^| findstr "LISTENING"'
) do (
    taskkill /F /T /PID %%P >nul 2>&1
)

echo Da tat toan bo.
echo.

timeout /t 1 /nobreak >nul

endlocal
exit /b