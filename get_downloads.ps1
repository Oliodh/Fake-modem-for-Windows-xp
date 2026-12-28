# Run this ONCE on your modern PC (Windows 10/11, it has internet) before
# copying the FakeModem folder to the USB stick. It fetches the two things
# Windows XP can't easily download itself:
#   - Python 3.4.4 for Windows (the last Python that runs on XP), python.org
#   - com0com 2.2.2.0, the free (GPL) virtual COM-port cable driver, SourceForge
#
#   powershell -ExecutionPolicy Bypass -File get_downloads.ps1

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$dl = Join-Path $here "downloads"
New-Item -ItemType Directory -Force $dl | Out-Null

$py = Join-Path $dl "python-3.4.4.msi"
if (-not (Test-Path $py)) {
    Write-Host "Downloading Python 3.4.4 (about 24 MB)..."
    Invoke-WebRequest "https://www.python.org/ftp/python/3.4.4/python-3.4.4.msi" -OutFile $py -UseBasicParsing
}
Write-Host ("Python:  {0}  SHA256 {1}" -f $py, (Get-FileHash $py).Hash)

$zip = Join-Path $dl "com0com-2.2.2.0-i386-fre.zip"
if (-not (Test-Path $zip)) {
    Write-Host "Downloading com0com 2.2.2.0 (32-bit i386, for Windows XP)..."
    Invoke-WebRequest "https://sourceforge.net/projects/com0com/files/com0com/2.2.2.0/com0com-2.2.2.0-i386-fre.zip/download" `
        -OutFile $zip -UserAgent "Wget" -UseBasicParsing
}
Write-Host ("com0com: {0}  SHA256 {1}" -f $zip, (Get-FileHash $zip).Hash)

$c0c = Join-Path $dl "com0com"
New-Item -ItemType Directory -Force $c0c | Out-Null
Expand-Archive -Force $zip $c0c
# INSTALL.bat looks for the installer (or setupc.exe) directly in downloads\com0com
Get-ChildItem $c0c -Recurse -File | Where-Object { $_.DirectoryName -ne $c0c } |
    ForEach-Object { Copy-Item $_.FullName $c0c -Force }
Get-ChildItem $c0c -Directory | Remove-Item -Recurse -Force
Write-Host ""
Write-Host "Done. Files in downloads\com0com:"
Get-ChildItem $c0c | ForEach-Object { Write-Host ("   " + $_.Name) }
Write-Host ""
Write-Host "Now copy this whole folder to your USB stick, plug it into the XP"
Write-Host "computer and double-click INSTALL.bat."
