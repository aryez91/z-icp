@echo off
rem Runs the test suite (maths + plugin end to end with a fake ZBrush).
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
set "PY=server\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "tests\run_tests.py"
pause
