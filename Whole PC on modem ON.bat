@echo off
title FakeModem - whole PC on the modem: ON
cd /d "%~dp0"
set PY=C:\Python34\python.exe
if not exist "%PY%" set PY=python
echo.
echo  This makes EVERY program on this computer go online through
echo  FakeModem: modem speed and FakeModem's safety rules for everything.
echo  Without dialling in, there is no internet at all (like 1999).
echo  Undo it any time with "Whole PC on modem OFF.bat".
echo.
echo  Press a key to turn it ON, or close this window to cancel.
pause >nul
"%PY%" "%~dp0setup\wholepc.py" on
echo.
pause
