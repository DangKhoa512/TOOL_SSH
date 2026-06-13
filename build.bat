@echo off
chcp 65001 >nul
title iPhone SSH Manager - Build EXE

echo.
echo  ╔══════════════════════════════════════════════════╗
echo  ║        iPhone SSH Manager — BUILD EXE           ║
echo  ║  Output: dist\iPhone_SSH_Manager\               ║
echo  ╚══════════════════════════════════════════════════╝
echo.

:: ── 1. Kiểm tra Python ────────────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo [LOI] Python chua duoc cai dat!
    echo.
    echo   Tai Python tai: https://www.python.org/downloads/
    echo   Nho tich 'Add Python to PATH' khi cai dat.
    echo.
    pause
    exit /b 1
)
echo [OK] Python:
python --version
echo.

:: ── 2. Nâng cấp pip ───────────────────────────────────────────────
echo [*] Nang cap pip...
python -m pip install --upgrade pip --quiet
echo [OK] pip OK
echo.

:: ── 3. Cài thư viện ứng dụng ─────────────────────────────────────
echo [*] Dang cai thu vien (PyQt6, paramiko, cryptography...)
pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo [LOI] Cai thu vien that bai! Kiem tra ket noi internet.
    pause
    exit /b 1
)
echo [OK] Thu vien cai xong!
echo.

:: ── 4. Cài PyInstaller >= 6.0 ────────────────────────────────────
echo [*] Cai / cap nhat PyInstaller...
pip install "pyinstaller>=6.0" --quiet
if errorlevel 1 (
    echo [LOI] Khong cai duoc PyInstaller!
    pause
    exit /b 1
)
echo [OK] PyInstaller OK
echo.

:: ── 4b. Tạo icon ─────────────────────────────────────────────────
echo [*] Tao icon.ico...
pip install Pillow --quiet
python create_icon.py
echo [OK] Icon xong
echo.

:: ── 5. Tạo thư mục cần thiết ─────────────────────────────────────
if not exist "data" mkdir data
if not exist "logs" mkdir logs

:: Tạo devices.json trống nếu chưa có (để bundle vào exe)
if not exist "data\devices.json" echo [] > "data\devices.json"
if not exist "data\favorite_repos.json" echo [] > "data\favorite_repos.json"

:: ── 6. Dọn build cũ ──────────────────────────────────────────────
echo [*] Don dep build cu...
if exist "build"  rmdir /s /q build
if exist "dist"   rmdir /s /q dist
if exist "__pycache__" rmdir /s /q __pycache__
echo [OK] Sach!
echo.

:: ── 7. Build EXE ─────────────────────────────────────────────────
echo [*] Bat dau BUILD — Co the mat 3-10 phut...
echo     (Dung dong cua so nay trong khi build!)
echo.
echo ──────────────────────────────────────────────────────────────
python -m PyInstaller build.spec --noconfirm
echo ──────────────────────────────────────────────────────────────

if errorlevel 1 (
    echo.
    echo  ╔══════════════════════════════════════════╗
    echo  ║  [LOI] BUILD THAT BAI!                  ║
    echo  ║  Xem log phia tren de tim nguyen nhan.  ║
    echo  ╚══════════════════════════════════════════╝
    pause
    exit /b 1
)

:: ── 8. Copy data + icon + tạo logs trong dist ───────────────────
:: data\ phải nằm cạnh exe để read/write đúng khi chạy
if not exist "dist\iPhone_SSH_Manager\data" mkdir "dist\iPhone_SSH_Manager\data"
if exist "data\devices.json"        copy /y "data\devices.json"        "dist\iPhone_SSH_Manager\data\" >nul
if exist "data\favorite_repos.json" copy /y "data\favorite_repos.json" "dist\iPhone_SSH_Manager\data\" >nul
if exist "icon.ico"                 copy /y "icon.ico"                 "dist\iPhone_SSH_Manager\" >nul
if exist "update_config.json"        copy /y "update_config.json"        "dist\iPhone_SSH_Manager\" >nul
if not exist "dist\iPhone_SSH_Manager\logs" mkdir "dist\iPhone_SSH_Manager\logs"
echo. > "dist\iPhone_SSH_Manager\logs\.gitkeep" 2>nul

:: ── 9. Thông báo kết quả ─────────────────────────────────────────
echo.
echo  ╔══════════════════════════════════════════════════╗
echo  ║           BUILD THANH CONG!                     ║
echo  ╠══════════════════════════════════════════════════╣
echo  ║                                                  ║
echo  ║  Thu muc:  dist\iPhone_SSH_Manager\             ║
echo  ║  File exe: dist\iPhone_SSH_Manager\             ║
echo  ║            iPhone_SSH_Manager.exe               ║
echo  ║                                                  ║
echo  ║  De dung tren may khac:                         ║
echo  ║  → Copy NGUYEN CA THU MUC dist\iPhone_SSH_Manager\ ║
echo  ║  → Chay iPhone_SSH_Manager.exe trong do         ║
echo  ║                                                  ║
echo  ║  Luu y: data\devices.json se duoc luu           ║
echo  ║  canh file .exe (khong bi mat khi cap nhat)     ║
echo  ║                                                  ║
echo  ╚══════════════════════════════════════════════════╝
echo.

:: Mở thư mục output
explorer "dist\iPhone_SSH_Manager" 2>nul

pause
