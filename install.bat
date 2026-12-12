@echo off
rem Z-ICP installer, for every ZBrush version: creates the server's Python environment,
rem registers the plugin for ZBrush 2026+ and writes the Z-ICP Legacy ZScript for 2021-2025.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
set "ROOT=%CD%"

rem ---- 1. find a Python (3.10+) to build the virtual environment with -------------------
set "PY="
py -3 -c "import venv" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import venv" >nul 2>&1 && set "PY=python"
if not defined PY if exist "%USERPROFILE%\miniconda3\python.exe" set PY="%USERPROFILE%\miniconda3\python.exe"
if not defined PY (
    echo.
    echo No Python found. Install 64-bit Python 3.10 to 3.13 from python.org and run this again.
    pause
    exit /b 1
)
echo Using Python: %PY%

rem ---- 2. virtual environment with numpy, scipy, open3d --------------------------------------
if not exist "server\.venv\Scripts\python.exe" (
    %PY% -m venv "server\.venv"
    if errorlevel 1 goto :fail
)
"server\.venv\Scripts\python.exe" -m pip install --upgrade pip
"server\.venv\Scripts\python.exe" -m pip install -r "server\requirements.txt"
if errorlevel 1 goto :fail

rem ---- 3. config.json (which Python the plugin starts the server with) ------------------
"server\.venv\Scripts\python.exe" -c "import json,os;json.dump({'python':os.path.abspath(r'server\.venv\Scripts\python.exe'),'port':8765},open('config.json','w'),indent=1)"
if errorlevel 1 goto :fail

rem ---- 4. quick self check of the alignment code --------------------------------------
"server\.venv\Scripts\python.exe" -c "import sys;sys.path.insert(0,r'server');import icp_core,numpy,scipy;print('Server environment OK: numpy',numpy.__version__,'scipy',scipy.__version__)"
if errorlevel 1 goto :fail

rem ---- 5. Z-ICP Legacy ZScript with this folder's paths (ZBrush 2021 to 2025) ----------
set "LEGACY=1"
"server\.venv\Scripts\python.exe" -I "legacy\make_plugin.py"
if errorlevel 1 set "LEGACY=0"
rem (an old install_legacy.bat calls "install.bat legacy" and prints its own steps)
if /i "%~1"=="legacy" exit /b 0

rem ---- 6. ZBrush 2026 and newer: load the Python plugin at startup -------------------
echo.
call "%~dp0enable_autoload.bat" nopause
echo.
echo Done.
echo   ZBrush 2026 and newer: restart ZBrush. The tools are under ZPlugin ^> Z-ICP.
if "!LEGACY!"=="1" (
    echo   ZBrush 2021 to 2025: in ZBrush use ZScript ^> Load on legacy\build\ZIcpLegacy.txt,
    echo     then run legacy\copy_to_zbrush.bat so it loads at every start.
) else (
    echo   ZBrush 2021 to 2025: the Legacy script could not be written, see above.
)
pause
exit /b 0

:fail
echo.
echo Installation failed - see the messages above.
pause
exit /b 1
