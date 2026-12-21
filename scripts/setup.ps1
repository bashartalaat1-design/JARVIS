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

Write-Host 'Setup complete. No Ollama model was downloaded.' -ForegroundColor Green
Write-Host 'Start backend: .\scripts\start-backend.ps1'
Write-Host 'Start frontend: .\scripts\start-frontend.ps1'
