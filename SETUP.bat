@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Setup Tap Hoa MMO - TaiKhoan Bot

echo [1/4] Kiem tra Python...
python --version || (
    echo [LOI] Khong tim thay Python trong PATH.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [2/4] Tao .venv...
    python -m venv .venv
) else (
    echo [2/4] .venv da ton tai.
)

echo [3/4] Cai dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt

if not exist ".env" (
    copy /Y ".env.example" ".env" >nul
    echo [4/4] Da tao .env. Hay mo .env va dien key.
) else (
    echo [4/4] .env da ton tai - giu nguyen.
)

echo.
echo HOAN TAT.
echo 1. Mo .env dien TELEGRAM_BOT_TOKEN, TAIKHOAN_API_KEY, SEPAY_API_KEY, BANK...
echo 2. Chay run_BOT.bat
pause
