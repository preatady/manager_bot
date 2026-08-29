@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
title Tap Hoa MMO - Multi Provider

set "PORT=8001"
set "PYTHON=.venv\Scripts\python.exe"
set "SERVER_LOG=%TEMP%\taphoa_mmo_server.log"
set "NGROK_LOG=%TEMP%\taphoa_mmo_ngrok.log"
set "WEBHOOK_PATH=/webhook/sepay-taikhoan"
set "SEPAY_STATUS_FILE=%TEMP%\taphoa_mmo_sepay_reconcile_status.txt"

if not exist "%PYTHON%" (
    echo [LOI] Khong tim thay %PYTHON%
    echo Hay chay SETUP.bat truoc.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [LOI] Chua co .env.
    echo Hay copy .env.example thanh .env va dien key.
    pause
    exit /b 1
)

echo.
echo [CHECK] Project dang chay: %CD%
"%PYTHON%" -c "from pathlib import Path; from app.config import settings; p=Path('templates/prices.html'); t=p.read_text(encoding='utf-8') if p.exists() else ''; print('[CHECK] CanBoSo code :', 'OK' if Path('app/services/canboso_service.py').exists() else 'MISSING'); print('[CHECK] CanBoSo filter:', 'OK' if 'value=\"canboso\"' in t else 'MISSING'); print('[CHECK] CanBoSo key   :', 'CONFIGURED' if settings.canboso_configured else 'NOT CONFIGURED')"
echo.

where ngrok >nul 2>&1
if errorlevel 1 (
    echo [LOI] Khong tim thay ngrok trong PATH.
    pause
    exit /b 1
)

cls
echo ============================================================
echo                 TAP HOA MMO - STARTING
echo ============================================================
echo.
echo [0/3] Don process cu...

taskkill /F /IM ngrok.exe >nul 2>&1
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":%PORT%" ^| findstr "LISTENING"') do (
    taskkill /F /T /PID %%P >nul 2>&1
)
del /q "%SERVER_LOG%" >nul 2>&1
del /q "%NGROK_LOG%" >nul 2>&1
del /q "%SEPAY_STATUS_FILE%" >nul 2>&1
timeout /t 1 /nobreak >nul

echo [1/3] Khoi dong Web + Webhook Server...
start "" /B "%PYTHON%" price_server.py >"%SERVER_LOG%" 2>&1
set "SERVER_READY="
for /l %%I in (1,1,10) do (
    if not defined SERVER_READY (
        curl.exe -fsS "http://127.0.0.1:%PORT%/health" >nul 2>&1
        if not errorlevel 1 set "SERVER_READY=1"
        if not defined SERVER_READY timeout /t 1 /nobreak >nul
    )
)

if not defined SERVER_READY (
    echo.
    echo [LOI] Server khong phan hoi sau 10 giay:
    if exist "%SERVER_LOG%" (
        echo.
        echo ----- Server log -----
        type "%SERVER_LOG%"
        echo ----- End server log -----
    ) else (
        echo Khong tao duoc server log: %SERVER_LOG%
    )
    echo.
    echo [GOI Y] Kiem tra cong %PORT% co dang bi tien trinh khac su dung khong.
    echo.
    pause
    goto CLEANUP
)

echo [2/3] Khoi dong ngrok...
start "" /B ngrok http %PORT% --region=ap >"%NGROK_LOG%" 2>&1
timeout /t 4 /nobreak >nul

set "PUBLIC_URL="
for /f "usebackq delims=" %%U in (`powershell -NoProfile -Command "$ErrorActionPreference='SilentlyContinue'; $r=Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 3; $u=($r.tunnels ^| Where-Object {$_.proto -eq 'https'} ^| Select-Object -First 1).public_url; if($u){Write-Output $u}"`) do set "PUBLIC_URL=%%U"

cls
echo ============================================================
echo                  TAP HOA MMO SYSTEM
echo ============================================================
echo.
echo  [OK] Web Server : http://127.0.0.1:%PORT%
echo  [OK] Dashboard  : http://127.0.0.1:%PORT%/
echo.
if defined PUBLIC_URL (
    echo  [OK] Ngrok      : !PUBLIC_URL!
    echo  [OK] SePay Hook : !PUBLIC_URL!%WEBHOOK_PATH%
    >"%TEMP%\taphoa_mmo_current_webhook.txt" echo !PUBLIC_URL!%WEBHOOK_PATH%

    set "SEPAY_RECONCILE=MISSING"
    "%PYTHON%" -c "from app.config import settings; print('READY' if settings.sepay_api_token else 'MISSING')" >"%SEPAY_STATUS_FILE%" 2>nul
    if exist "%SEPAY_STATUS_FILE%" set /p "SEPAY_RECONCILE="<"%SEPAY_STATUS_FILE%"
    del /q "%SEPAY_STATUS_FILE%" >nul 2>&1

    if "!SEPAY_RECONCILE!"=="MISSING" echo  [WARN] SEPAY_API_TOKEN chua co: giao dich bi lo webhook se khong tu doi soat.
    echo  [NOTE] URL ngrok dong co the doi moi lan chay. SePay phai tro dung URL hook hien tai.
) else (
    echo  [WARN] Chua lay duoc URL ngrok. Xem: %NGROK_LOG%
)
echo.
echo  Server + ngrok dang chay ngam trong terminal nay.
echo  Dong terminal hoac Ctrl+C = tat toan bo.
echo ============================================================
echo.
echo [3/3] Telegram Bot dang chay...
echo.

"%PYTHON%" bot.py
set "BOT_EXIT=%ERRORLEVEL%"

echo.
echo Bot da dung. Exit code: %BOT_EXIT%

:CLEANUP
echo Dang tat Server + Ngrok...
taskkill /F /IM ngrok.exe >nul 2>&1
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":%PORT%" ^| findstr "LISTENING"') do (
    taskkill /F /T /PID %%P >nul 2>&1
)
del /q "%SEPAY_STATUS_FILE%" >nul 2>&1
echo Da tat toan bo.
timeout /t 1 /nobreak >nul
endlocal
exit /b
