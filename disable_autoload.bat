@echo off
rem Removes this Z-ICP's plugin folder from the user environment variable
rem ZBRUSH_PLUGIN_PATH (added by enable_autoload.bat), so ZBrush no longer loads it at
rem startup. Other folders in the variable are kept.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "PLUG=%CD%\plugin"
set "OLD="
for /f "tokens=2,*" %%a in ('reg query HKCU\Environment /v ZBRUSH_PLUGIN_PATH 2^>nul ^| find "ZBRUSH_PLUGIN_PATH"') do set "OLD=%%b"
if not defined OLD (
    echo ZBRUSH_PLUGIN_PATH is not set: nothing to remove.
    goto :end
)
set "NEW="
set "HIT=0"
for %%E in ("%OLD:;=" "%") do (
    set "E=%%~E"
    if defined E (
        if "!E:~-1!"=="\" set "E=!E:~0,-1!"
        if /i "!E!"=="!PLUG!" (
            set "HIT=1"
        ) else (
            if defined NEW (set "NEW=!NEW!;%%~E") else set "NEW=%%~E"
        )
    )
)
if "!HIT!"=="0" (
    echo ZBRUSH_PLUGIN_PATH does not contain !PLUG!: nothing to remove.
    goto :end
)
if defined NEW (
    setx ZBRUSH_PLUGIN_PATH "!NEW!" >nul
    echo Removed !PLUG! from ZBRUSH_PLUGIN_PATH. Still in it: !NEW!
) else (
    reg delete HKCU\Environment /v ZBRUSH_PLUGIN_PATH /f >nul
    rem let running programs see the change
    setx ZICP_REFRESH 1 >nul
    reg delete HKCU\Environment /v ZICP_REFRESH /f >nul 2>&1
    echo Removed ZBRUSH_PLUGIN_PATH: Z-ICP was the only folder in it.
)
echo.
echo Auto-load removed. Close ZBrush completely, then start it again.
:end
pause
