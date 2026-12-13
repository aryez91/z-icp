@echo off
rem Z-ICP installer, for every ZBrush version: creates the server's Python environment,
rem registers the plugin for ZBrush 2026+ and writes the Z-ICP Legacy ZScript for 2021-2025.
setlocal EnableDelayedExpansion
set "O3DBAD="
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
set "ROOT=%CD%"

rem ---- 0. stop a running server or Legacy helper: it keeps the Python it started with, so an
rem old one (say from before a reinstall) would go on without open3d, and it locks server\.venv
call "%~dp0stop_server.bat" nopause >nul 2>&1

rem ---- 1. find a Python to build the virtual environment with ----------------------------
rem open3d (Pick In 3D View, Merge) has builds for 64-bit Python 3.10 to 3.14 only.
set "OKVER=import sys,struct,venv;sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,14) and struct.calcsize('P')==8 else 1)"
set "PYURL=https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
call :findpy
if defined PY goto :pyok
echo.
echo No Python that Z-ICP can use was found: it needs 64-bit Python 3.10 to 3.14 (for open3d).
echo Python 3.12 can be installed now for your Windows user only. No admin rights needed,
echo and any other Python versions you have stay as they are.
choice /c YN /m "Install Python 3.12 now"
if errorlevel 2 goto :nopy
call :installpy
call :findpy
if defined PY goto :pyok
:nopy
echo.
echo Install 64-bit Python 3.12 yourself, then run install.bat again:
echo   https://www.python.org/downloads/release/python-31210/  ("Windows installer (64-bit)")
pause
exit /b 1
:pyok
set "PYVER=?"
%PY% -c "import sys;print('%%d.%%d' %% sys.version_info[:2])" > "%TEMP%\zicp_pyver.txt" 2>nul
set /p PYVER=<"%TEMP%\zicp_pyver.txt"
del "%TEMP%\zicp_pyver.txt" >nul 2>&1
echo Using Python %PYVER%: %PY%

rem ---- 2. virtual environment with numpy, scipy, open3d ---------------------------------
rem an environment left by an earlier run on a Python open3d cannot use is rebuilt
if not exist "server\.venv\Scripts\python.exe" goto :makevenv
"server\.venv\Scripts\python.exe" -c "%OKVER%" >nul 2>&1 && goto :havevenv
echo Rebuilding server\.venv with Python %PYVER%: the old one used a Python open3d does not support.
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

rem ---- 3. config.json (which Python the plugin starts the server with) ------------------
rem (keeps settings added by hand, such as "picker": "browser")
"server\.venv\Scripts\python.exe" -c "import json,os;p='config.json';c=json.load(open(p)) if os.path.isfile(p) else {};c.update(python=os.path.abspath(r'server\.venv\Scripts\python.exe'),port=8765);json.dump(c,open(p,'w'),indent=1)"
if errorlevel 1 goto :fail

rem ---- 4. quick self check of the alignment code --------------------------------------
"server\.venv\Scripts\python.exe" -c "import sys;sys.path.insert(0,r'server');import icp_core,numpy,scipy;print('Server environment OK: numpy',numpy.__version__,'scipy',scipy.__version__)"
if errorlevel 1 goto :fail
rem open3d (Pick In 3D View, Merge) can install fine and still fail to load, e.g. without the
rem Visual C++ runtime, so load it here instead of finding out in ZBrush
"server\.venv\Scripts\python.exe" -c "import open3d;print('open3d OK:',open3d.__version__)"
if not errorlevel 1 goto :o3dok
rem some PCs cannot load open3d 0.20 ("DLL initialization routine failed"); 0.19 may still work
echo.
echo open3d does not load ^(the error is above^). Trying open3d 0.19.0 instead...
"server\.venv\Scripts\python.exe" -m pip install "open3d==0.19.0"
"server\.venv\Scripts\python.exe" -c "import open3d;print('open3d OK:',open3d.__version__)"
if not errorlevel 1 goto :o3dok
echo.
set "O3DBAD=1"
:o3dok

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
    echo   ZBrush 2021 to 2025: in ZBrush use ZScript ^> Load and open this file
    echo     ^(you can paste the whole line into the file name box^):
    echo       !ROOT!\legacy\build\ZIcpLegacy.txt
    echo     Then run legacy\copy_to_zbrush.bat so it loads at every start.
    echo     Do not load any other .txt file from the Z-ICP folder.
) else (
    echo   ZBrush 2021 to 2025: the Legacy script could not be written, see above.
)
if defined O3DBAD (
    echo.
    echo WARNING: open3d does not load on this PC ^(see the error above^), so Merge will not
    echo work. Pick In 3D View opens in your web browser instead. Everything else works.
    echo   - Install the Microsoft Visual C++ Redistributable ^(x64^) and update your graphics
    echo     driver: https://aka.ms/vs/17/release/vc_redist.x64.exe
    echo   - Then run install.bat again. Still failing? Run diagnose.bat and send diagnose.txt.
)
pause
exit /b 0

:fail
echo.
echo Installation failed - see the messages above.
pause
exit /b 1

rem ---- subroutines ---------------------------------------------------------------------
:findpy
rem sets PY to the first 64-bit Python 3.10 to 3.14 found, 3.12 preferred
set "PY="
for %%V in (3.12 3.11 3.13 3.10 3.14) do if not defined PY call :trypy py -%%V
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" call :trypy "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY call :trypy py -3
if not defined PY call :trypy python
if not defined PY if exist "%USERPROFILE%\miniconda3\python.exe" call :trypy "%USERPROFILE%\miniconda3\python.exe"
exit /b 0

:trypy
%* -c "%OKVER%" >nul 2>&1 && set "PY=%*"
exit /b 0

:installpy
rem per-user Python 3.12: winget if present, else the python.org installer
where winget >nul 2>&1 || goto :installpy_web
echo Installing Python 3.12 with winget...
winget install --id Python.Python.3.12 -e --scope user --silent --accept-package-agreements --accept-source-agreements
call :findpy
if defined PY exit /b 0
echo winget did not finish it; using the python.org installer instead.
:installpy_web
set "PYEXE=%TEMP%\python-3.12.10-amd64.exe"
echo Downloading %PYURL% ...
curl.exe -L -f -s -S -o "%PYEXE%" "%PYURL%"
if not exist "%PYEXE%" powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri '%PYURL%' -OutFile '%PYEXE%'"
if not exist "%PYEXE%" (
    echo The download failed.
    exit /b 1
)
echo Installing Python 3.12 for your user (this takes a minute)...
start "" /wait "%PYEXE%" /quiet InstallAllUsers=0 InstallLauncherAllUsers=0 Include_launcher=1 PrependPath=0 Include_test=0 Include_doc=0
del "%PYEXE%" >nul 2>&1
exit /b 0
