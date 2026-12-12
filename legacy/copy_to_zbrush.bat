@echo off
rem Copies the compiled Z-ICP Legacy plugin (legacy\build\ZIcpLegacy.zsc) to where ZBrush
rem loads plugins at startup:
rem   ZBrush 2021 to 2026.0:  <install folder>\ZStartup\ZPlugs64  (Program Files: needs admin)
rem   ZBrush 2026.1 and newer: %APPDATA%\Maxon\ZBrush_<id>\ZStartUp\ZPlugs64  (no admin)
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
set "FOUND=0"
if /i "%~1"=="admin" goto :programfiles

rem ---- ZBrush 2026.1 and newer: per-user folder, no admin needed ----------------------
for /d %%Z in ("%APPDATA%\Maxon\ZBrush_*") do (
    if not exist "%%~Z\ZStartUp\ZPlugs64" mkdir "%%~Z\ZStartUp\ZPlugs64"
    copy /y "%ZSC%" "%%~Z\ZStartUp\ZPlugs64\ZIcpLegacy.zsc" >nul && (
        echo Installed into %%~Z\ZStartUp\ZPlugs64
        set "FOUND=1"
    )
)

rem ---- ZBrush 2021 to 2026.0: install folder in Program Files, needs admin ------------
set "OLD=0"
for /d %%Z in ("%ProgramFiles%\Pixologic\ZBrush 20*" "%ProgramFiles%\Maxon ZBrush 20*" "%ProgramFiles%\ZBrush 20*") do (
    if exist "%%~Z\ZStartup\ZPlugs64" set "OLD=1"
)
if "!OLD!"=="1" (
    net session >nul 2>&1
    if errorlevel 1 (
        echo Asking for administrator rights to install into Program Files...
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList 'admin' -Verb RunAs"
        set "FOUND=1"
        goto :done
    )
    goto :programfiles
)
goto :done

:programfiles
for /d %%Z in ("%ProgramFiles%\Pixologic\ZBrush 20*" "%ProgramFiles%\Maxon ZBrush 20*" "%ProgramFiles%\ZBrush 20*") do (
    if exist "%%~Z\ZStartup\ZPlugs64" (
        copy /y "%ZSC%" "%%~Z\ZStartup\ZPlugs64\ZIcpLegacy.zsc" >nul && (
            echo Installed into %%~Z\ZStartup\ZPlugs64
            set "FOUND=1"
        )
    )
)

:done
if "!FOUND!"=="0" (
    echo.
    echo No ZBrush plugin folder found. Copy
    echo   %ZSC%
    echo by hand into your ZBrush's ZStartup\ZPlugs64 folder. In ZBrush 2026.1 and newer that
    echo folder is under Preferences ^> Asset Directory ^> Open Directory.
)
echo.
echo Restart ZBrush: the tools are under ZPlugin ^> Z-ICP Legacy.
pause
