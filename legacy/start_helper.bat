@echo off
rem Starts the Z-ICP Legacy helper in the background. The ZBrush plugin runs this by itself;
rem run it by hand only if the plugin says the helper did not start.
cd /d "%~dp0.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYW=server\.venv\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
start "Z-ICP helper" "%PYW%" -I "server\legacy_bridge.py" --workdir "%CD%\work"
