@echo off
rem Starts the Z-ICP alignment server by hand (the plugin normally does this itself).
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
set "PY=server\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -I "server\icp_server.py" --port 8765 --workdir "%CD%\work"
pause
