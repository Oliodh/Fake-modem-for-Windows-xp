@echo off
rem Sets PY (python.exe) and PYW (pythonw.exe, no black window) for the
rem FakeModem .bat files. Windows XP: C:\Python34. Windows 10/11: the
rem Python from python.org, found with the "py" launcher or on PATH.
set PY=C:\Python34\python.exe
if exist "%PY%" goto found
set PY=
for /f "delims=" %%p in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%p"
if not defined PY for /f "delims=" %%p in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%p"
if not defined PY set PY=python
:found
set "PYW=%PY:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PY%"
