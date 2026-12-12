@echo off
rem Z-ICP installer, for every ZBrush version: creates the server's Python environment,
rem registers the plugin for ZBrush 2026+ and writes the Z-ICP Legacy ZScript for 2021-2025.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
set "ROOT=%CD%"

rem ---- 1. find a Python to build the virtual environment with ----------------------------
rem open3d (Pick In 3D View, Merge) has builds for Python 3.10 to 3.14 only, so prefer those
rem through the py launcher, newest well-tested first; fall back to any Python 3.
set "PY="
for %%V in (3.12 3.11 3.13 3.10 3.14) do (
    if not defined PY py -%%V -c "import venv" >nul 2>&1 && set "PY=py -%%V"
)
if not defined PY py -3 -c "import venv" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import venv" >nul 2>&1 && set "PY=python"
if not defined PY if exist "%USERPROFILE%\miniconda3\python.exe" set PY="%USERPROFILE%\miniconda3\python.exe"
if not defined PY (
    echo.
    echo No Python found. Install 64-bit Python 3.12 from python.org and run this again.
    pause
    exit /b 1
)
set "PYVER=?"
%PY% -c "import sys,struct;print('%%d.%%d, %%d-bit' %% (sys.version_info[0],sys.version_info[1],struct.calcsize('P')*8))" > "%TEMP%\zicp_pyver.txt" 2>nul
set /p PYVER=<"%TEMP%\zicp_pyver.txt"
del "%TEMP%\zicp_pyver.txt" >nul 2>&1
echo Using Python %PYVER%: %PY%
set "OKVER=import sys,struct;sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,14) and struct.calcsize('P')==8 else 1)"
set "PYOK=1"
%PY% -c "%OKVER%" >nul 2>&1 || set "PYOK=0"

rem ---- 2. virtual environment with numpy, scipy (needed) and open3d (optional) ----------
rem an environment left by an earlier run on a Python open3d cannot use is rebuilt
if not exist "server\.venv\Scripts\python.exe" goto :makevenv
if "%PYOK%"=="0" goto :havevenv
"server\.venv\Scripts\python.exe" -c "%OKVER%" >nul 2>&1 && goto :havevenv
echo Rebuilding server\.venv with Python %PYVER% (the old one has no open3d builds)...
rmdir /s /q "server\.venv"
if exist "server\.venv\Scripts\python.exe" (
    echo Could not delete server\.venv: close ZBrush, run stop_server.bat, then run this again.
    goto :fail
)
:makevenv
%PY% -m venv "server\.venv"
if errorlevel 1 goto :fail
:havevenv
"server\.venv\Scripts\python.exe" -m pip install --upgrade pip
"server\.venv\Scripts\python.exe" -m pip install -r "server\requirements.txt"
if errorlevel 1 goto :fail
echo.
echo Installing open3d (optional: Pick In 3D View and Merge)...
set "O3D=1"
"server\.venv\Scripts\python.exe" -m pip install "open3d>=0.19"
if errorlevel 1 set "O3D=0"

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
if "!O3D!"=="0" (
    echo.
    echo   NOTE: open3d could not be installed for Python !PYVER!, so Pick In 3D View and
    echo   Merge will not work. Everything else does. To get them: install 64-bit Python 3.12
    echo   from python.org, then run install.bat again.
    echo.
)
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
