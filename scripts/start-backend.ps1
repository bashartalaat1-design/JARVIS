$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $Python)) { throw 'Run .\scripts\setup.ps1 first.' }
$env:PYTHONPATH = Join-Path $Root 'backend'
& $Python -m uvicorn jarvis.main:app --app-dir backend --host 127.0.0.1 --port 8765 --reload --reload-dir backend
