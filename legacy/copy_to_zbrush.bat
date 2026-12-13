@echo off
rem Copies the compiled Z-ICP Legacy plugin (legacy\build\ZIcpLegacy.zsc) to where ZBrush
rem loads plugins at startup. It lists every ZBrush 2021 or newer it finds and lets you
rem pick which ones get it:
rem   ZBrush 2021 to 2026.0:  <install folder>\ZStartup\ZPlugs64  (Program Files: needs admin)
rem   ZBrush 2026.1 and newer: %APPDATA%\Maxon\<ZBrush folder>\ZStartup\ZPlugs64  (no admin)
rem A folder dragged onto this file (or given as its argument) is used instead of the list.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "ZSC=%~dp0build\ZIcpLegacy.zsc"
set "LIST=%~dp0build\admin_targets.txt"
if not exist "%ZSC%" (
    echo.
    echo %ZSC% does not exist yet.
    echo In ZBrush use ZScript ^> Load and pick legacy\build\ZIcpLegacy.txt once:
    echo ZBrush then writes ZIcpLegacy.zsc next to it. Then run this again.
    pause
    exit /b 1
)
set "FOUND=0"
set "ISADMIN=0"
net session >nul 2>&1 && set "ISADMIN=1"
set "N=0"

rem ---- second run with administrator rights: copy into the folders the first run chose --
if /i "%~1"=="admin" goto :admin

rem ---- a folder dropped onto this file, or given as its argument -----------------------
if not "%~1"=="" if exist "%~1\" (
    call :add "%~1" "dropped folder"
    set "S[1]=1"
    goto :install
)

rem ---- ZBrush 2026.1 and newer: per-user folders, no admin needed ---------------------
echo Looking for ZBrush 2021 and newer...
if exist "%APPDATA%\Maxon\" (
    for /f "delims=" %%D in ('dir /s /b /ad "%APPDATA%\Maxon\ZPlugs64" 2^>nul') do call :adduser "%%D"
    rem a ZBrush user folder without ZPlugs64 yet: it is created on install
    for /d %%Z in ("%APPDATA%\Maxon\*ZBrush*") do (
        if not exist "%%~Z\ZStartUp\ZPlugs64\" call :adduser "%%~Z\ZStartUp\ZPlugs64"
    )
)

rem ---- ZBrush 2021 to 2026.0: install folders in Program Files, need admin ------------
for /d %%Z in ("%ProgramFiles%\Pixologic\ZBrush 20*" "%ProgramFiles%\Maxon ZBrush 20*" "%ProgramFiles%\ZBrush 20*") do (
    if exist "%%~Z\ZStartup\ZPlugs64\" call :addpf "%%~Z"
)

if "%N%"=="0" goto :done

echo.
echo Found these ZBrush plugin folders:
for /l %%I in (1,1,%N%) do (
    echo   [%%I] !L[%%I]!
    echo       !T[%%I]!
)

:ask
echo.
echo Type the numbers to install into (for example: 1 3), A for all, or Q to quit.
echo Not listed? Paste the path of your ZBrush's ZStartup\ZPlugs64 folder instead.
set "CHOICE="
set /p "CHOICE=Your choice [A]: "
if not defined CHOICE set "CHOICE=A"
set "CHOICE=!CHOICE:"=!"
if /i "!CHOICE!"=="Q" exit /b 0
if /i "!CHOICE!"=="A" (
    for /l %%I in (1,1,%N%) do set "S[%%I]=1"
    goto :install
)
rem a pasted folder path
if not "!CHOICE:\=!"=="!CHOICE!" (
    call :add "!CHOICE!" "typed folder"
    set "S[!N!]=1"
    goto :install
)
set "ANY=0"
for %%C in (!CHOICE!) do (
    if defined T[%%C] (
        set "S[%%C]=1"
        set "ANY=1"
    ) else echo   Ignoring "%%C": not a number from the list.
)
if "!ANY!"=="0" goto :ask

:install
set "NEEDADMIN=0"
if exist "%LIST%" del "%LIST%"
echo.
for /l %%I in (1,1,%N%) do if "!S[%%I]!"=="1" call :copyto "!T[%%I]!"
if "!NEEDADMIN!"=="0" goto :done
echo.
echo Asking for administrator rights to install into the remaining folders...
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList 'admin' -Verb RunAs"
if errorlevel 1 (
    echo Administrator rights were not given. Run this file again and pick only the
    echo user folders, or right-click it and choose Run as administrator.
) else (
    echo A second window does those folders.
    set "FOUND=1"
)
goto :done

:admin
if exist "!LIST!" (
    for /f "usebackq delims=" %%P in ("%LIST%") do call :copyto "%%P"
    del "%LIST%"
)
goto :done

rem ---- subroutines ---------------------------------------------------------------------
:add
rem %1 = ZPlugs64 folder, %2 = label
set /a N+=1
set "T[%N%]=%~1"
set "L[%N%]=%~2"
exit /b

:adduser
rem label it with the ZBrush user folder name, two levels up from ZPlugs64
for %%P in ("%~1\..\..") do set "UN=%%~nxP"
call :add "%~1" "!UN!  (user folder, used by ZBrush 2026.1 and newer)"
exit /b

:addpf
rem %1 = install folder such as C:\Program Files\Maxon ZBrush 2023
set "NM=%~nx1"
set "YR=!NM:*ZBrush =!"
set "YR=!YR:~0,4!"
if !YR! LSS 2021 (
    echo   Skipping !NM!: Z-ICP Legacy needs ZBrush 2021 or newer.
    exit /b
)
call :add "%~1\ZStartup\ZPlugs64" "!NM!  (install folder, needs admin)"
exit /b

:copyto
set "P=%~1"
if not exist "!P!\" mkdir "!P!" 2>nul
copy /y "%ZSC%" "!P!\ZIcpLegacy.zsc" >nul 2>&1 || goto :copyfail
rem ZBrush 2025 can build a .zsc that only runs with its .txt beside it, under the same name
rem (ZBrush loads only .zsc files from ZPlugs64, so the .txt does nothing anywhere else)
copy /y "%~dp0build\ZIcpLegacy.txt" "!P!\ZIcpLegacy.txt" >nul 2>&1
echo Installed into !P!
set "FOUND=1"
exit /b
:copyfail
if "!ISADMIN!"=="1" (
    echo Could not copy into !P!
    exit /b
)
>>"%LIST%" echo !P!
set "NEEDADMIN=1"
exit /b

:done
if "!FOUND!"=="0" (
    echo.
    echo Nothing was installed. Copy
    echo   !ZSC!
    echo by hand into your ZBrush's ZStartup\ZPlugs64 folder, or drag that folder onto this
    echo file. In ZBrush 2026.1 and newer it is under Preferences ^> Asset Directory ^> Open
    echo Directory, then ZStartUp\ZPlugs64.
) else (
    echo.
    echo Restart ZBrush: the tools are under ZPlugin ^> Z-ICP Legacy.
)
pause
