@echo off
rem Copies the compiled Z-ICP Legacy plugin (legacy\build\ZIcpLegacy.zsc) into ZBrush's
rem ZStartup\ZPlugs64 folder so it loads every time ZBrush starts.
rem Needs administrator rights (ZBrush lives in Program Files); asks for them by itself.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "ZSC=%~dp0build\ZIcpLegacy.zsc"
if not exist "%ZSC%" (
    echo.
    echo %ZSC% does not exist yet.
    echo In ZBrush use ZScript ^> Load and pick legacy\build\ZIcpLegacy.txt once:
    echo ZBrush then writes ZIcpLegacy.zsc next to it. Then run this again.
    pause
    exit /b 1
)
net session >nul 2>&1
if errorlevel 1 (
    echo Asking for administrator rights...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b 0
)
set "FOUND=0"
for /d %%Z in ("%ProgramFiles%\Pixologic\ZBrush 20*" "%ProgramFiles%\Maxon ZBrush 20*" "%ProgramFiles%\ZBrush 20*") do (
    if exist "%%~Z\ZStartup\ZPlugs64" (
        copy /y "%ZSC%" "%%~Z\ZStartup\ZPlugs64\ZIcpLegacy.zsc" >nul && (
            echo Installed into %%~Z
            set "FOUND=1"
        )
    )
)
if "!FOUND!"=="0" (
    echo.
    echo No ZBrush 20xx folder found under %ProgramFiles%.
    echo Copy %ZSC%
    echo into your ZBrush folder's ZStartup\ZPlugs64 by hand.
)
echo.
echo Restart ZBrush: the tools are under ZPlugin ^> Z-ICP Legacy.
pause
