@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Tap Hoa MMO - TaiKhoan Server

if not exist ".venv\Scripts\python.exe" (
    echo [LOI] Chua co .venv. Hay chay SETUP.bat truoc.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [LOI] Chua co .env. Copy .env.example thanh .env va dien key.
    pause
    exit /b 1
)

echo Server local: http://127.0.0.1:8001
echo Web quan ly gia: http://127.0.0.1:8001/
echo Webhook: /webhook/sepay-taikhoan
echo.
".venv\Scripts\python.exe" "price_server.py"

pause
