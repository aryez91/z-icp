@echo off
rem Makes ZBrush load the Z-ICP plugin at startup by adding the plugin folder to the
rem user environment variable ZBRUSH_PLUGIN_PATH. Undo with disable_autoload.bat.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "PLUG=%CD%\plugin"
set "OLD="
for /f "tokens=2,*" %%a in ('reg query HKCU\Environment /v ZBRUSH_PLUGIN_PATH 2^>nul ^| find "ZBRUSH_PLUGIN_PATH"') do set "OLD=%%b"
if not defined OLD (
    setx ZBRUSH_PLUGIN_PATH "%PLUG%" >nul
    echo ZBRUSH_PLUGIN_PATH set to %PLUG%
) else (
    echo !OLD! | find /i "%PLUG%" >nul
    if errorlevel 1 (
        setx ZBRUSH_PLUGIN_PATH "!OLD!;%PLUG%" >nul
        echo Added %PLUG% to ZBRUSH_PLUGIN_PATH
    ) else (
        echo ZBRUSH_PLUGIN_PATH already contains %PLUG%
    )
)
echo.
echo Close ZBrush completely and start it again. The tools are under ZPlugin ^> Z-ICP.
if "%~1"=="" pause
