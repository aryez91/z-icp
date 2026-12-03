@echo off
rem Removes the ZBRUSH_PLUGIN_PATH user variable (set by enable_autoload.bat), so ZBrush no
rem longer runs the plugin at startup. Note: this clears the whole variable.
reg delete HKCU\Environment /v ZBRUSH_PLUGIN_PATH /f
setx ZICP_REFRESH 1 >nul
reg delete HKCU\Environment /v ZICP_REFRESH /f >nul 2>&1
echo.
echo Auto-load removed. Close ZBrush completely, then start it again.
pause
