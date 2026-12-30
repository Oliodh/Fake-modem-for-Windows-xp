@echo off
rem Opens Chrome (or Edge) in its own window that surfs ONLY through
rem FakeModem: 56k speed and FakeModem's safety rules. Your normal browser
rem keeps using your normal internet. Windows 10/11. Dial in first.
set "B="
for %%p in ("%ProgramFiles%\Google\Chrome\Application\chrome.exe" "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" "%LocalAppData%\Google\Chrome\Application\chrome.exe" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe") do (
  if not defined B if exist "%%~p" set "B=%%~p"
)
if not defined B goto nobrowser
rem A separate profile, so this window can't share the fast normal one.
start "" "%B%" --user-data-dir="%LocalAppData%\FakeModem\browser" --proxy-server="http://172.31.233.1:8080" --no-first-run --no-default-browser-check "https://www.google.com"
exit /b 0
:nobrowser
echo  Chrome or Edge was not found. Set your browser's proxy to
echo  172.31.233.1 port 8080 by hand instead.
pause
