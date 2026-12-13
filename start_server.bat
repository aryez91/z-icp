@echo off
rem Starts the Z-ICP alignment server by hand (the plugin normally does this itself).
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
set "PY=server\.venv\Scripts\python.exe"
rem never another Python on the PC: it would lack numpy, scipy and open3d
if not exist "%PY%" (
    echo Z-ICP is not installed in this folder yet: run install.bat first.
    pause
    exit /b 1
)
"%PY%" -I "server\icp_server.py" --port 8765 --workdir "%CD%\work"
pause
