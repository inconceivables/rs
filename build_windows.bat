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

echo Python version:
python -c "import sys;print(sys.version)"
echo.

echo [1/5] Installing build dependencies via pip ...
python -m pip install --disable-pip-version-check -i https://pypi.tuna.tsinghua.edu.cn/simple pyinstaller pillow questionary==2.0.1 requests==2.31.0 qrcode==7.4.2 toml==0.10.2 tinydb pycryptodome==3.19.0 certifi python-dotenv==1.0.0
if errorlevel 1 goto :failed

echo [2/5] Generating icon.ico ...
python -c "from PIL import Image; Image.open('icon.png').save('icon.ico')"
if errorlevel 1 goto :failed

echo [3/5] Building main.exe ...
python -m PyInstaller --clean main.spec
if errorlevel 1 goto :failed

echo [4/5] Building config_console.exe ...
python -m PyInstaller -F -n config_console --hidden-import toml --hidden-import wx_video_sdk --hidden-import wx_video_sdk.api_fields --hidden-import wx_video_sdk.cache --hidden-import qrcode config_server.py
if errorlevel 1 goto :failed

echo [5/5] Assembling WindowsRelease ...
if not exist "WindowsRelease" mkdir "WindowsRelease"
copy /Y "dist\main.exe" "WindowsRelease\" >nul
copy /Y "dist\config_console.exe" "WindowsRelease\" >nul
copy /Y "config.toml" "WindowsRelease\" >nul
copy /Y "icon.png" "WindowsRelease\" >nul
copy /Y "start.bat" "WindowsRelease\" >nul
copy /Y "config_console.bat" "WindowsRelease\" >nul
copy /Y "*.html" "WindowsRelease\" >nul

echo.
echo [DONE] Output folder: WindowsRelease\
echo   start.bat           launch entry, double click this to run
echo   main.exe            main program
echo   config_console.bat  config console launcher, keeps the window open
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
