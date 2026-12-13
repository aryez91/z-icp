@echo off
rem Writes diagnose.txt: which Python Z-ICP uses and whether numpy, scipy and open3d load in it.
rem Send that file along with a problem report.
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
if not exist "server\.venv\Scripts\python.exe" (
    echo server\.venv does not exist: install.bat has not finished in this folder.> diagnose.txt
    echo Folder: %CD%>> diagnose.txt
) else (
    "server\.venv\Scripts\python.exe" -I "server\diagnose.py" "%CD%\diagnose.txt" > nul 2>&1
    if errorlevel 1 echo The diagnosis script itself failed.>> diagnose.txt
)
start "" notepad.exe "%CD%\diagnose.txt"
