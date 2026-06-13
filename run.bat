@echo off
chcp 65001 >nul
echo ================================================
echo   iPhone SSH Manager
echo ================================================
echo.

:: Kiểm tra Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [LOI] Python chua duoc cai dat!
    echo Tai tai: https://www.python.org/downloads/
    pause
    exit /b 1
)

:: Cài thư viện nếu chưa có
pip show PyQt6 >nul 2>&1
if errorlevel 1 (
    echo [*] Cai thu vien lan dau...
    pip install -r requirements.txt
)

:: Chạy ứng dụng
echo [*] Khoi dong iPhone SSH Manager...
python main.py
if errorlevel 1 (
    echo.
    echo [LOI] Ung dung gap loi. Xem logs\tool.log de biet them.
    pause
)
