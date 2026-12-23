$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host 'JARVIS setup: checking prerequisites...' -ForegroundColor Cyan
foreach ($name in @('python', 'node', 'npm')) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) {
        throw "Required command '$name' was not found in PATH."
    }
}

if (-not (Test-Path '.venv')) {
    python -m venv .venv
}
$Python = Join-Path $Root '.venv\Scripts\python.exe'
& $Python -m pip install --upgrade pip
& $Python -m pip install -r backend\requirements.txt

Push-Location frontend
try { npm install } finally { Pop-Location }

# The phone tools use JARVIS's own adb, not whatever is on PATH. It ships in
# vendor\platform-tools, so setup does not download anything: this only says
# whether the copy is there, and fetches it only if a tree arrived without it.
$Adb = Join-Path $Root 'vendor\platform-tools\adb.exe'
if (Test-Path $Adb) {
    Write-Host 'Android platform-tools are bundled with the app.' -ForegroundColor Green
} else {
    Write-Host 'vendor\platform-tools\adb.exe is missing from this tree; fetching it once.' -ForegroundColor Yellow
    try { & (Join-Path $PSScriptRoot 'fetch-platform-tools.ps1') }
    catch { Write-Host "platform-tools was not downloaded: $($_.Exception.Message)" -ForegroundColor Yellow
            Write-Host 'The TV tools work without it; the phone tools will say adb is missing until it runs.' }
}

Write-Host 'Setup complete. No Ollama model was downloaded.' -ForegroundColor Green
Write-Host 'Start backend: .\scripts\start-backend.ps1'
Write-Host 'Start frontend: .\scripts\start-frontend.ps1'
