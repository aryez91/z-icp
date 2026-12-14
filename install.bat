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

rem ---- 1. Z-ICP's own Python ----------------------------------------------------------
rem Z-ICP never uses a Python installed on the PC (whatever its version, or none at all). It
rem keeps its own pinned copy in server\python, from python.org's official NuGet package:
rem nothing is installed for Windows, PATH and other Pythons are not touched, and deleting
rem the Z-ICP folder removes it. Offline PC: download PYURL by hand and put the file next to
rem this install.bat.
set "PYVER=3.12.10"
set "PYPKG=python.%PYVER%.nupkg"
set "PYURL=https://api.nuget.org/v3-flatcontainer/python/%PYVER%/%PYPKG%"
set "PYSHA=0EB85C2DFCCCCF1B17352DE4C397F69194035B7D37149EACC16F1147D93DE3B8"
set "PYDIR=%ROOT%\server\python"
set "PY=%PYDIR%\python.exe"
set "ISPY=import sys,struct;sys.exit(0 if sys.version.split()[0]=='%PYVER%' and struct.calcsize('P')==8 else 1)"
if exist "%PY%" "%PY%" -I -c "%ISPY%" >nul 2>&1 && goto :pyok
call :getpy
if errorlevel 1 goto :nopy
"%PY%" -I -c "%ISPY%" >nul 2>&1 && goto :pyok
echo Z-ICP's Python was unpacked but does not run.
:nopy
echo.
echo Z-ICP could not set up its own Python %PYVER%. It needs an internet connection once.
echo Without one, download this file on another PC:
echo   %PYURL%
echo put it next to install.bat ^(%ROOT%^) and run install.bat again.
goto :fail
:pyok
echo Using Z-ICP's own Python %PYVER%: %PY%

rem ---- 2. virtual environment with numpy, scipy, open3d ---------------------------------
rem rebuilt if it was made by another Python (any Z-ICP before 1.4 used the PC's Python)
set "ZICP_PYDIR=%PYDIR%"
set "OKVENV=import sys,os;n=lambda p:os.path.normcase(os.path.realpath(p));sys.exit(0 if n(sys.base_prefix)==n(os.environ['ZICP_PYDIR']) and sys.version.split()[0]=='%PYVER%' else 1)"
rem pip settings meant for the user's own Python projects must not leak in here
set "PIP_CONFIG_FILE=nul"
set "PIP_USER="
set "PIP_TARGET="
set "PIP_PREFIX="
set "PIP_NO_BINARY="
set "PIP_REQUIRE_VIRTUALENV="
set "PIPI=-m pip install --disable-pip-version-check --no-warn-script-location --only-binary=:all:"
if not exist "server\.venv\Scripts\python.exe" goto :makevenv
"server\.venv\Scripts\python.exe" -I -c "%OKVENV%" >nul 2>&1 && goto :havevenv
echo Rebuilding server\.venv with Z-ICP's own Python %PYVER%.
rmdir /s /q "server\.venv"
if exist "server\.venv\Scripts\python.exe" (
    echo Could not delete server\.venv: close ZBrush, run stop_server.bat, then run this again.
    goto :fail
)
:makevenv
"%PY%" -I -m venv "server\.venv"
if errorlevel 1 goto :fail
:havevenv
"server\.venv\Scripts\python.exe" -I %PIPI% -r "server\requirements.txt" -c "server\constraints.txt"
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
"server\.venv\Scripts\python.exe" -I %PIPI% "open3d==0.19.0"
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
:getpy
rem puts Python %PYVER% into server\python: from %PYPKG% next to install.bat if there is
rem one, else downloaded from nuget.org. Checked against PYSHA before anything is unpacked.
set "PYTMP=%ROOT%\server\_python_download"
set "PYFILE=%PYTMP%\%PYPKG%"
if exist "%PYTMP%" rmdir /s /q "%PYTMP%"
if exist "%PYDIR%" rmdir /s /q "%PYDIR%"
if exist "%PYDIR%" (
    echo Could not replace server\python: close ZBrush, run stop_server.bat, then run this again.
    exit /b 1
)
mkdir "%PYTMP%"
if exist "%ROOT%\%PYPKG%" goto :getpy_local
echo Downloading Python %PYVER% for Z-ICP ^(about 15 MB, once^) ...
curl.exe -L -f -s -S -o "%PYFILE%" "%PYURL%"
if not exist "%PYFILE%" powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -UseBasicParsing -Uri $env:PYURL -OutFile $env:PYFILE"
goto :getpy_check
:getpy_local
echo Using %PYPKG% from the Z-ICP folder.
copy /y "%ROOT%\%PYPKG%" "%PYFILE%" >nul
:getpy_check
if not exist "%PYFILE%" (
    echo The download failed.
    exit /b 1
)
powershell -NoProfile -Command "if ((Get-FileHash -Algorithm SHA256 -LiteralPath $env:PYFILE).Hash -ne $env:PYSHA) { exit 1 }"
if errorlevel 1 (
    echo %PYPKG% is damaged or not the expected file ^(checksum mismatch^). Delete it if it
    echo is next to install.bat, then run install.bat again.
    rmdir /s /q "%PYTMP%"
    exit /b 1
)
echo Unpacking Python %PYVER% into server\python ...
rem Windows' own tar reads zip files (Git's tar on the PATH does not, so call it by path);
rem older Windows without it unzip with .NET instead
if exist "%SystemRoot%\System32\tar.exe" "%SystemRoot%\System32\tar.exe" -xf "%PYFILE%" -C "%PYTMP%" tools >nul 2>&1
if not exist "%PYTMP%\tools\python.exe" powershell -NoProfile -Command "Add-Type -AssemblyName System.IO.Compression.FileSystem; [IO.Compression.ZipFile]::ExtractToDirectory($env:PYFILE, $env:PYTMP)"
if not exist "%PYTMP%\tools\python.exe" (
    echo Could not unpack %PYPKG%.
    exit /b 1
)
move "%PYTMP%\tools" "%PYDIR%" >nul
rmdir /s /q "%PYTMP%"
if not exist "%PY%" (
    echo Could not move Python into server\python.
    exit /b 1
)
exit /b 0
