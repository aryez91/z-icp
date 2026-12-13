@echo off
rem Starts the Z-ICP Legacy helper in the background. The ZBrush plugin runs this by itself;
rem run it by hand only if the plugin says the helper did not start.
cd /d "%~dp0.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYW=server\.venv\Scripts\pythonw.exe"
rem never fall back to another Python on the PATH: it would lack numpy, scipy and open3d
if not exist "%PYW%" (
    echo Z-ICP is not installed in this folder yet: run install.bat in %CD% first.
    pause
    exit /b 1
)
start "Z-ICP helper" "%PYW%" -I "server\legacy_bridge.py" --workdir "%CD%\work"
