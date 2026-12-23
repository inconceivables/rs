@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo  wx_video_sdk - Windows build
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found. Install Python 3.12+ and check "Add python.exe to PATH".
  echo Download: https://www.python.org/downloads/
  pause
  exit /b 1
)

where uv >nul 2>nul
if errorlevel 1 (
  echo [1/6] Installing uv ...
  python -m pip install uv -i https://pypi.tuna.tsinghua.edu.cn/simple
) else (
  echo [1/6] uv found
)

echo [2/6] Syncing dependencies ...
uv sync
if errorlevel 1 goto :failed

echo [3/6] Generating icon.ico ...
uv run python -c "from PIL import Image; Image.open('icon.png').save('icon.ico')"
if errorlevel 1 goto :failed

echo [4/6] Building main.exe ...
uv run pyinstaller --clean main.spec
if errorlevel 1 goto :failed

echo [5/6] Building config_console.exe ...
uv run pyinstaller -F -n config_console --hidden-import toml config_server.py
if errorlevel 1 goto :failed

echo [6/6] Assembling WindowsRelease ...
if not exist "WindowsRelease" mkdir "WindowsRelease"
copy /Y "dist\main.exe" "WindowsRelease\" >nul
copy /Y "dist\config_console.exe" "WindowsRelease\" >nul
copy /Y "config.toml" "WindowsRelease\" >nul
copy /Y "icon.png" "WindowsRelease\" >nul
copy /Y "start.bat" "WindowsRelease\" >nul
copy /Y "*.html" "WindowsRelease\" >nul

echo.
echo [DONE] Output folder: WindowsRelease\
echo   start.bat           launch entry, double click this to run
echo   main.exe            main program
echo   config_console.exe  web config console
echo   config.toml         config file, keep it next to the exe
echo   icon.png            image asset
echo   HTML guide          user manual, already included
echo.
echo Zip the whole WindowsRelease folder and send it to users.
echo Do NOT ship caches, logs or the data folder: they contain credentials and private data.
pause
exit /b 0

:failed
echo.
echo [FAILED] Build error, check the log above.
pause
exit /b 1
