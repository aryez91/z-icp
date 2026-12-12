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

rem ---- a folder dropped onto this file, or given as its argument -----------------------
if not "%~1"=="" if exist "%~1\" (
    copy /y "%ZSC%" "%~1\ZIcpLegacy.zsc" && (
        echo Installed into %~1
        set "FOUND=1"
    )
    goto :done
)

rem ---- ZBrush 2026.1 and newer: per-user folder, no admin needed ----------------------
echo Looking for ZBrush plugin folders in %APPDATA%\Maxon ...
if exist "%APPDATA%\Maxon" (
    rem every existing ZPlugs64 folder there
    for /f "delims=" %%D in ('dir /s /b /ad "%APPDATA%\Maxon\ZPlugs64" 2^>nul') do (
        copy /y "%ZSC%" "%%D\ZIcpLegacy.zsc" >nul && (
            echo Installed into %%D
            set "FOUND=1"
        ) || echo Could not copy into %%D
    )
    rem a ZBrush user folder without ZPlugs64 yet
    if "!FOUND!"=="0" for /d %%Z in ("%APPDATA%\Maxon\*ZBrush*") do (
        mkdir "%%~Z\ZStartUp\ZPlugs64" 2>nul
        copy /y "%ZSC%" "%%~Z\ZStartUp\ZPlugs64\ZIcpLegacy.zsc" >nul && (
            echo Installed into %%~Z\ZStartUp\ZPlugs64
            set "FOUND=1"
        ) || echo Could not copy into %%~Z\ZStartUp\ZPlugs64
    )
)
if "!FOUND!"=="0" echo   none found there.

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
    echo by hand into your ZBrush's ZStartup\ZPlugs64 folder, or drag that folder onto this
    echo file. In ZBrush 2026.1 and newer it is under Preferences ^> Asset Directory ^> Open
    echo Directory, then ZStartUp\ZPlugs64.
)
echo.
echo Restart ZBrush: the tools are under ZPlugin ^> Z-ICP Legacy.
pause
