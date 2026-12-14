@echo off
rem Makes ZBrush load the Z-ICP plugin at startup by adding the plugin folder to the
rem user environment variable ZBRUSH_PLUGIN_PATH. Undo with disable_autoload.bat.
rem Other Z-ICP copies in the variable (an older version unzipped elsewhere) are taken
rem out, so ZBrush loads this one; folders of other plugins are kept.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "PLUG=%CD%\plugin"
set "OLD="
for /f "tokens=2,*" %%a in ('reg query HKCU\Environment /v ZBRUSH_PLUGIN_PATH 2^>nul ^| find "ZBRUSH_PLUGIN_PATH"') do set "OLD=%%b"
set "NEW=%PLUG%"
set "DROPPED="
if defined OLD (
    for %%E in ("!OLD:;=" "!") do (
        set "E=%%~E"
        if defined E (
            if "!E:~-1!"=="\" set "E=!E:~0,-1!"
            set "SKIP=0"
            if /i "!E!"=="!PLUG!" set "SKIP=1"
            rem another Z-ICP (or the older ZBrush ICP) plugin folder
            if exist "!E!\z_icp.py" if /i not "!E!"=="!PLUG!" (
                set "SKIP=1"
                set "DROPPED=!DROPPED! !E!"
            )
            if exist "!E!\zbrush_icp.py" (
                set "SKIP=1"
                set "DROPPED=!DROPPED! !E!"
            )
            if "!SKIP!"=="0" set "NEW=!NEW!;%%~E"
        )
    )
)
if defined DROPPED echo Removed older Z-ICP copies from ZBRUSH_PLUGIN_PATH:!DROPPED!
if /i "!NEW!"=="!OLD!" (
    echo ZBRUSH_PLUGIN_PATH already loads %PLUG%
) else (
    setx ZBRUSH_PLUGIN_PATH "!NEW!" >nul
    echo ZBRUSH_PLUGIN_PATH now loads %PLUG%
)
echo.
echo Close ZBrush completely and start it again. The tools are under ZPlugin ^> Z-ICP.
if "%~1"=="" pause
