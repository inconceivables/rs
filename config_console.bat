@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ======================================
echo   WeChat Channels Assistant - Config Console
echo ======================================
echo Keep this window OPEN, then browse http://127.0.0.1:8765
echo If the page shows ERR_CONNECTION_REFUSED, this window is not running.
echo Press Ctrl+C to stop the config console.
echo.
config_console.exe
pause
