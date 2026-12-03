@echo off
rem Stops every running Z-ICP alignment server (also stale ones from earlier versions).
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*icp_server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host ('stopped PID ' + $_.ProcessId) }"
del /q "%~dp0work\ipc\heartbeat.json" 2>nul
echo Done.
pause
