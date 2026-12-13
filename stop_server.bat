@echo off
rem Stops every running Z-ICP alignment server and Z-ICP Legacy helper (also stale ones from
rem earlier versions). "stop_server.bat nopause" is used by install.bat.
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*icp_server.py*' -or $_.CommandLine -like '*legacy_bridge.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host ('stopped PID ' + $_.ProcessId) }"
del /q "%~dp0work\ipc\heartbeat.json" 2>nul
echo Done.
if /i not "%~1"=="nopause" pause
