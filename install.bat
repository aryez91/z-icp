@echo off
rem Z-ICP installer: creates the server's Python environment and registers the plugin.
rem "install.bat legacy" (used by install_legacy.bat) only builds the environment.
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

if /i "%~1"=="legacy" exit /b 0
echo.
call "%~dp0enable_autoload.bat" nopause
echo.
echo Done. Restart ZBrush; the tools are under  ZPlugin ^> Z-ICP.
echo (By hand instead: ZScript ^> Python Scripting ^> Load ^> plugin\z_icp.py)
pause
exit /b 0

:fail
echo.
echo Installation failed - see the messages above.
pause
exit /b 1
