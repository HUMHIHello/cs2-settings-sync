@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Build CS2 Settings Sync EXE

echo ============================================================
echo   CS2 Settings Sync - build single .exe
echo   Requires: Python 3.10+  /  internet on first run
echo ============================================================
echo.

set "PY="
python -c "import sys;sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if not defined PY (
    py -3 -c "import sys;sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=py -3"
)
if not defined PY goto :no_python

%PY% -m pip show pyinstaller >nul 2>nul
if errorlevel 1 (
    echo [1/2] PyInstaller not found, installing...
    %PY% -m pip install --upgrade pyinstaller
    if errorlevel 1 goto :pip_failed
) else (
    echo [1/2] PyInstaller is ready.
)

echo [2/2] Building, this may take a minute...
if not exist "%~dp0build" mkdir "%~dp0build"
%PY% -m PyInstaller --noconfirm --clean --onefile --console ^
  --name CS2SettingsSync ^
  --distpath "%~dp0dist" ^
  --workpath "%~dp0build" ^
  --specpath "%~dp0build" ^
  --hidden-import cs2sync.cli ^
  --collect-submodules cs2sync ^
  "%~dp0main.py"
if errorlevel 1 goto :build_failed

if exist "%~dp0build" rmdir /s /q "%~dp0build"

echo.
echo ============================================================
echo   Done: dist\CS2SettingsSync.exe
echo.
echo   You can move the exe anywhere and run it without Python.
echo   config.json and the 设置数据 folder will be created next
echo   to the exe on first run.
echo ============================================================
echo.
pause
exit /b 0

:no_python
echo [ERROR] Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH".
pause
exit /b 1

:pip_failed
echo [ERROR] Failed to install PyInstaller.
echo Try manually: %PY% -m pip install pyinstaller
echo If you are offline, install the wheel yourself first.
pause
exit /b 1

:build_failed
echo [ERROR] Build failed, see the messages above.
echo You can also try manually:
echo   %PY% -m PyInstaller -F -n CS2SettingsSync main.py
pause
exit /b 1
