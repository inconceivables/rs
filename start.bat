@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ======================================
echo   WeChat Channels Assistant - Launch
echo ======================================
echo First run: open login_qrcode.png in this folder, scan with WeChat, confirm on phone.
echo Config page: run config_console.exe FIRST, then its window opens http://127.0.0.1:8765
echo Full guide: open the HTML user manual in this folder with your browser.
echo Press Ctrl+C to stop.
echo.
main.exe
pause
