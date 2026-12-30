@echo off
title FakeModem - whole PC on the modem: OFF
cd /d "%~dp0"
set PY=C:\Python34\python.exe
if not exist "%PY%" set PY=python
"%PY%" "%~dp0setup\wholepc.py" off
echo.
pause
