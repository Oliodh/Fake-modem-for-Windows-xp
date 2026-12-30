@echo off
setlocal
title FakeModem 56K - uninstall
cd /d "%~dp0"
set PY=C:\Python34\python.exe
echo.
echo  This removes the FakeModem dial-up connection and the virtual
echo  COM-port cable. Close FakeModem first. Press a key to continue.
pause >nul
rasdial "FakeModem 56K" /disconnect >nul 2>nul
if exist "%PY%" "%PY%" "%~dp0setup\wholepc.py" off
if exist "%PY%" "%PY%" "%~dp0setup\xp_setup.py" uninstall
if exist "%ProgramFiles%\com0com\setupc.exe" (
  pushd "%ProgramFiles%\com0com"
  setupc.exe --silent remove 0
  popd
)
if exist "%ProgramFiles%\com0com\uninstall.exe" "%ProgramFiles%\com0com\uninstall.exe" /S
echo.
echo  Last step by hand: Control Panel - Phone and Modem Options - Modems,
echo  select "Standard 56000 bps Modem" on COM8 and click Remove.
echo  (Python 3.4 can be removed in Add or Remove Programs if you like.)
echo.
pause
endlocal
