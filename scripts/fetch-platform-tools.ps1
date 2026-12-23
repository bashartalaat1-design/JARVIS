# Downloads the Android platform-tools (adb) that JARVIS uses for the phone.
#
# Why this exists: JARVIS does not use whatever adb happens to be on PATH or in a
# system folder. It carries its own copy in vendor\platform-tools, so the phone
# tools behave the same on a machine that has never installed Android Studio.
#
# Run once. Setup calls it; it is safe to run again (it replaces the folder).

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Vendor = Join-Path $Root 'vendor'
$Target = Join-Path $Vendor 'platform-tools'
$Zip = Join-Path $env:TEMP 'platform-tools-latest-windows.zip'
$Url = 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip'

New-Item -ItemType Directory -Force -Path $Vendor | Out-Null

Write-Host "Downloading platform-tools from $Url ..." -ForegroundColor Cyan
Invoke-WebRequest -Uri $Url -OutFile $Zip -UseBasicParsing

if (Test-Path $Target) { Remove-Item -Recurse -Force $Target }
Expand-Archive -Path $Zip -DestinationPath $Vendor -Force
Remove-Item -Force $Zip

$Adb = Join-Path $Target 'adb.exe'
if (-not (Test-Path $Adb)) {
    throw "adb.exe was not found after extracting; the download may have changed shape."
}

& $Adb version
Write-Host "adb is ready at $Adb" -ForegroundColor Green
Write-Host 'JARVIS finds this copy first; nothing has to be added to PATH.'
