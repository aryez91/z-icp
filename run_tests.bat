@echo off
rem Runs the test suite (maths + plugin end to end with a fake ZBrush).
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
set "PY=server\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo Run install.bat first: the tests use Z-ICP's own Python in server\.venv.
    pause
    exit /b 1
)
"%PY%" "tests\run_tests.py"
pause
