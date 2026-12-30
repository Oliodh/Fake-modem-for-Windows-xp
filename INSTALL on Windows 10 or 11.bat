@echo off
setlocal
title FakeModem 56K - installer for Windows 10 / 11
cd /d "%~dp0"
set HERE=%~dp0
set MODEMPORT=COM8
set FAKEPORT=COM9

echo.
echo  =========================================================
echo     FakeModem 56K  -  installer for Windows 10 and 11
echo  =========================================================
echo.
echo  This will:
echo    1. find Python 3 (runs FakeModem)
echo    2. find the virtual COM-port cable (see READ ME FIRST: you need
echo       one before you start, Windows 10/11 has none built in)
echo    3. help you add the "Standard 56000 bps Modem" to the cable
echo    4. create the "FakeModem 56K" dial-up connection
echo.
echo  Run this as an Administrator. Press a key to start, or close
echo  this window to cancel.
pause >nul

net session >nul 2>nul
if errorlevel 1 goto noadmin

rem ---------------------------------------------------------------- 1
echo.
echo  [1/4] Python 3
set PY=
for /f "delims=" %%p in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%p"
if not defined PY for /f "delims=" %%p in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%p"
if not defined PY goto nopy
echo        OK - %PY%

rem ---------------------------------------------------------------- 2
echo.
echo  [2/4] Virtual COM-port cable
set SETUPC=
if exist "%ProgramFiles%\com0com\setupc.exe" set "SETUPC=%ProgramFiles%\com0com\setupc.exe"
if exist "%ProgramFiles(x86)%\com0com\setupc.exe" set "SETUPC=%ProgramFiles(x86)%\com0com\setupc.exe"
if not defined SETUPC goto owncable
powershell -NoProfile -Command "$p=[System.IO.Ports.SerialPort]::GetPortNames(); if (($p -contains '%MODEMPORT%') -and ($p -contains '%FAKEPORT%')) { exit 0 } else { exit 1 }"
if not errorlevel 1 goto checkcable
echo        com0com found. Creating the port pair %MODEMPORT% ^<-^> %FAKEPORT%...
for %%d in ("%SETUPC%") do pushd "%%~dpd"
setupc.exe --silent install PortName=%MODEMPORT% PortName=%FAKEPORT%
popd
goto checkcable

:owncable
echo        No com0com found. That's fine if you have another cable:
echo          - two USB-to-serial adapters joined by a null-modem cable, or
echo          - a virtual serial port program that makes a "pair" of ports.
echo        These COM ports exist on this computer right now:
powershell -NoProfile -Command "[System.IO.Ports.SerialPort]::GetPortNames() | Sort-Object | ForEach-Object { '            ' + $_ }"
echo.
set MODEMPORT=
set FAKEPORT=
set /p MODEMPORT=       Port for Windows' modem (one end, e.g. COM8):
set /p FAKEPORT=       Port for FakeModem (the other end, e.g. COM9):
if not defined MODEMPORT goto nocable
if not defined FAKEPORT goto nocable

:checkcable
powershell -NoProfile -Command "$p=[System.IO.Ports.SerialPort]::GetPortNames(); if (($p -contains '%MODEMPORT%') -and ($p -contains '%FAKEPORT%')) { exit 0 } else { exit 1 }"
if errorlevel 1 goto nocable
"%PY%" "%HERE%setup\xp_setup.py" setport %FAKEPORT%
if errorlevel 1 goto fail
echo        OK - %MODEMPORT% (for Windows' modem) is wired to %FAKEPORT% (for FakeModem)

rem ---------------------------------------------------------------- 3
echo.
echo  [3/4] The modem
echo        The "Add Hardware" window opens now. In it:
echo          a) Next, then "Install the hardware that I manually select"
echo          b) pick  Modems , Next
echo          c) tick  "Don't detect my modem; I will select it from a list"
echo          d) pick  (Standard Modem Types)  then  Standard 56000 bps Modem
echo          e) choose  %MODEMPORT%  ("Selected ports"), Next, Finish
echo        If it asks for your location / area code, type any area code.
echo.
echo        Press a key to open the Add Hardware window...
pause >nul
hdwwiz.exe
echo.
echo        Press a key when the Add Hardware window has finished.
pause >nul

rem ---------------------------------------------------------------- 4
echo.
echo  [4/4] Dial-up connection and password
"%PY%" "%HERE%setup\xp_setup.py" install %MODEMPORT%
if errorlevel 1 goto fail

echo.
echo  =========================================================
echo   All done!  To surf at 56k:
echo     1. double-click  "Start FakeModem.bat"  (on the desktop)
echo     2. it opens the "FakeModem 56K" dial window - click Connect
echo     3. listen to the modem sing, then browse
echo   Your normal internet keeps working beside it: only programs that
echo   use the FakeModem proxy (or "Whole PC on modem") go over the modem.
echo  =========================================================
echo.
set /p STARTNOW= Start FakeModem now? (Y/N)
if /i "%STARTNOW%"=="Y" call "%HERE%Start FakeModem.bat"
goto end

:noadmin
echo.
echo  !! Right-click this file and choose "Run as administrator".
goto fail
:nopy
echo.
echo  !! Python 3 is missing. Install it from https://www.python.org
echo     (tick "Add python.exe to PATH"), then run this file again.
goto fail
:nocable
echo.
echo  !! The two cable ports were not found. Install a virtual COM-port
echo     cable first (see "Windows 10 and 11" in READ ME FIRST), then run
echo     this file again.
goto fail
:fail
echo.
echo  Installation stopped.
pause
exit /b 1
:end
endlocal
