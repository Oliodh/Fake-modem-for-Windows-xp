@echo off
setlocal
title FakeModem 56K - installer
cd /d "%~dp0"
set HERE=%~dp0
set PY=C:\Python34\python.exe
set MODEMPORT=COM8
set FAKEPORT=COM9

echo.
echo  =========================================================
echo     FakeModem 56K  -  installer for Windows XP
echo  =========================================================
echo.
echo  This will:
echo    1. install Python 3.4 (runs FakeModem)
echo    2. install the virtual COM-port cable  %MODEMPORT% ^<-^> %FAKEPORT%
echo    3. help you add the "Standard 56000 bps Modem" on %MODEMPORT%
echo    4. create the "FakeModem 56K" dial-up connection
echo    5. (optional) lock down Windows XP's network settings
echo.
echo  Run this as an Administrator. Press a key to start, or close
echo  this window to cancel.
pause >nul

rem ---------------------------------------------------------------- 1
echo.
echo  [1/5] Python 3.4
if exist "%PY%" goto havepy
if not exist "downloads\python-3.4.4.msi" goto nopy
echo        installing... (a small progress window appears)
msiexec /i "%HERE%downloads\python-3.4.4.msi" /qb ALLUSERS=1 TARGETDIR=C:\Python34
if not exist "%PY%" goto nopy
:havepy
echo        OK - %PY%

rem ---------------------------------------------------------------- 2
echo.
echo  [2/5] Virtual COM-port cable
set SETUPC=%ProgramFiles%\com0com\setupc.exe
if exist "%SETUPC%" goto havecable
set SETUPC=%HERE%downloads\com0com\setupc.exe
if exist "%SETUPC%" goto havecable
set SETUPC=%ProgramFiles%\com0com\setupc.exe
set CABLEEXE=
for %%f in ("%HERE%downloads\com0com\*.exe") do set CABLEEXE=%%f
if "%CABLEEXE%"=="" goto nocable
echo        installing the cable driver...
echo        If Windows says the software "has not passed Windows Logo
echo        testing", click  Continue Anyway.
"%CABLEEXE%" /S
if not exist "%SETUPC%" goto nocable
:havecable
for %%d in ("%SETUPC%") do pushd "%%~dpd"
echo        creating the port pair %MODEMPORT% ^<-^> %FAKEPORT% (can take a minute)...
echo        If "Found New Hardware" windows pop up: choose "No, not this time",
echo        then "Install the software automatically", then Continue Anyway.
setupc.exe --silent remove 0 >nul 2>nul
setupc.exe --silent install PortName=%MODEMPORT% PortName=%FAKEPORT%
if errorlevel 1 setupc.exe install PortName=%MODEMPORT% PortName=%FAKEPORT%
popd
echo        OK - %MODEMPORT% (for Windows' modem) is wired to %FAKEPORT% (for FakeModem)

rem ---------------------------------------------------------------- 3
echo.
echo  [3/5] The modem
echo        A window "Install New Modem" opens now. In it:
echo          a) tick  "Don't detect my modem; I will select it from a list"
echo          b) Next, pick  (Standard Modem Types)  then  Standard 56000 bps Modem
echo          c) Next, choose  %MODEMPORT%  ("Selected ports"), Next, Finish
echo        If it asks for your location / area code, type any area code.
echo.
echo        Press a key to open the modem wizard...
pause >nul
rundll32.exe shell32.dll,Control_RunDLL modem.cpl,,add
echo.
echo        Press a key when the modem wizard has finished.
pause >nul

rem ---------------------------------------------------------------- 4
echo.
echo  [4/5] Dial-up connection and password
"%PY%" "%HERE%setup\xp_setup.py" install %MODEMPORT%
if errorlevel 1 goto fail

rem ---------------------------------------------------------------- 5
echo.
echo  [5/5] Safety lock-down (recommended)
echo        Windows XP gets no security updates any more. This step:
echo          - turns on the Windows Firewall with NO exceptions
echo          - turns off NetBIOS (old Windows file-sharing over the network)
echo          - turns off Remote Desktop / Remote Assistance
echo          - turns off UPnP device discovery
echo        FakeModem works fine with all of that turned off.
set /p HARDEN=       Do it now? (Y/N)
if /i not "%HARDEN%"=="Y" goto skipharden
netsh firewall set opmode mode=ENABLE exceptions=DISABLE profile=ALL
wmic nicconfig where IPEnabled=TRUE call SetTcpipNetbios 2 >nul 2>nul
reg add "HKLM\SYSTEM\CurrentControlSet\Control\Terminal Server" /v fDenyTSConnections /t REG_DWORD /d 1 /f >nul
reg add "HKLM\SYSTEM\CurrentControlSet\Control\Remote Assistance" /v fAllowToGetHelp /t REG_DWORD /d 0 /f >nul
sc stop SSDPSRV >nul 2>nul
sc config SSDPSRV start= disabled >nul 2>nul
sc stop upnphost >nul 2>nul
sc config upnphost start= disabled >nul 2>nul
echo        Done.
:skipharden

echo.
echo  =========================================================
echo   All done!  To surf at 56k:
echo     1. double-click  "Start FakeModem.bat"  (on the desktop)
echo     2. it opens the "FakeModem 56K" dial window - click Dial
echo     3. listen to the modem sing, then browse with Internet Explorer
echo  =========================================================
echo.
set /p STARTNOW= Start FakeModem now? (Y/N)
if /i "%STARTNOW%"=="Y" call "%HERE%Start FakeModem.bat"
goto end

:nopy
echo.
echo  !! Python 3.4 is missing. Put python-3.4.4.msi in the "downloads"
echo     folder (see READ ME FIRST.txt) and run INSTALL.bat again.
goto fail
:nocable
echo.
echo  !! The virtual COM-port cable could not be installed. Put the cable
echo     driver installer in "downloads\com0com" (see READ ME FIRST.txt)
echo     and run INSTALL.bat again as an Administrator.
goto fail
:fail
echo.
echo  Installation stopped.
pause
exit /b 1
:end
endlocal
