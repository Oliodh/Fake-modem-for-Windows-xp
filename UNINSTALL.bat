@echo off
setlocal
title FakeModem 56K - uninstall
cd /d "%~dp0"
call "%~dp0setup\findpy.bat"
echo.
echo  This removes the FakeModem dial-up connection and the virtual
echo  COM-port cable. Close FakeModem first. Press a key to continue.
pause >nul
rasdial "FakeModem 56K" /disconnect >nul 2>nul
"%PY%" "%~dp0setup\wholepc.py" off
"%PY%" "%~dp0setup\xp_setup.py" uninstall
rem The cable: only on Windows XP, where INSTALL.bat put com0com in itself.
rem On Windows 10/11 your cable is your own; remove it in its own uninstaller.
ver | find " 5." >nul
if errorlevel 1 goto skipcable
if exist "%ProgramFiles%\com0com\setupc.exe" (
  pushd "%ProgramFiles%\com0com"
  setupc.exe --silent remove 0
  popd
)
if exist "%ProgramFiles%\com0com\uninstall.exe" "%ProgramFiles%\com0com\uninstall.exe" /S
:skipcable
echo.
echo  Last step by hand: Device Manager - Modems, right-click
echo  "Standard 56000 bps Modem" and choose Uninstall / Remove.
echo  (Python can be removed in Add or Remove Programs if you like.)
echo.
pause
endlocal
