@echo off
setlocal
cd /d "%~dp0"
echo ============================================
echo   SmartOps Product Safe Edit Hotfix v18.1.7
echo ============================================
echo.
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" APPLY_PRODUCT_SAFE_EDIT_V1817.py
) else (
  python APPLY_PRODUCT_SAFE_EDIT_V1817.py
)
echo.
pause
