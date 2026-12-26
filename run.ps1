# OmniTrader AI — one-command local launcher (Windows PowerShell)
# Starts the backend (SQLite, self-contained) and the frontend dev server.
#
#   powershell -ExecutionPolicy Bypass -File .\run.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $root "backend\.venv\Scripts\python.exe"

if (-not (Test-Path $py)) {
    Write-Host "Backend venv not found. Creating it and installing dependencies..."
    Push-Location (Join-Path $root "backend")
    python -m venv .venv
    & $py -m pip install -U pip
    & $py -m pip install -r requirements.txt -r requirements-dev.txt
    Pop-Location
}

if (-not (Test-Path (Join-Path $root "frontend\node_modules"))) {
    Write-Host "Installing frontend dependencies..."
    Push-Location (Join-Path $root "frontend")
    npm install
    Pop-Location
}

Write-Host "Starting backend on http://localhost:8000 (docs: /api/docs)"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\backend'; `$env:PYTHONPATH='$root\backend'; & '$py' -m uvicorn app.main:app --reload --port 8000"

Write-Host "Starting frontend on http://localhost:5173"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\frontend'; npm run dev"

Write-Host "Done. Two terminals launched."
