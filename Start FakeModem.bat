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
rem After dialling: make sure 172.31.x.x goes over the modem line and forget
rem DNS answers from before dialling (needed for "Whole PC on modem" mode).
route add 172.31.0.0 mask 255.255.0.0 172.31.233.2 metric 1 >nul 2>nul
ipconfig /flushdns >nul 2>nul
