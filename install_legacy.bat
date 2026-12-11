@echo off
rem Z-ICP Legacy installer, for ZBrush 2021 to 2025 (ZScript). For ZBrush 2026 and later
rem use install.bat instead.
cd /d "%~dp0"
call "%~dp0install.bat" legacy
if errorlevel 1 exit /b 1
"server\.venv\Scripts\python.exe" -I "legacy\make_plugin.py"
if errorlevel 1 (
    echo.
    echo Installation failed - see the messages above.
    pause
    exit /b 1
)
echo.
echo Done. Now, in ZBrush 2021 to 2025:
echo   1. ZScript ^> Load, pick  %~dp0legacy\build\ZIcpLegacy.txt
echo      The palette appears under ZPlugin ^> Z-ICP Legacy, and ZBrush writes
echo      ZIcpLegacy.zsc next to the .txt.
echo   2. To have it at every start, run legacy\copy_to_zbrush.bat once.
pause
