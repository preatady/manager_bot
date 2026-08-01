@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Tap Hoa MMO - Ngrok 8001

echo Dang mo ngrok cho bot taikhoan.app...
echo Sau khi online, webhook SePay = HTTPS_URL/webhook/sepay-taikhoan
echo.
ngrok http 8001 --region=ap
pause
