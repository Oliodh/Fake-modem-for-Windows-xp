@echo off
title FakeModem - whole PC on the modem: OFF
cd /d "%~dp0"
call "%~dp0setup\findpy.bat"
"%PY%" "%~dp0setup\wholepc.py" off
echo.
pause
