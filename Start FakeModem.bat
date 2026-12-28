@echo off
cd /d "%~dp0"
set PY=C:\Python34\python.exe
if not exist "%PY%" set PY=python
rem FakeModem runs in its own window; close that window to "unplug" the modem.
rem cmd /k keeps the window open if FakeModem stops, so any error stays readable.
start "FakeModem 56K" cmd /k ""%PY%" -m fakemodem -c "%~dp0fakemodem.ini""
rem Give it a moment, then open the dial-up window.
ping -n 3 127.0.0.1 >nul
rasphone -d "FakeModem 56K"
