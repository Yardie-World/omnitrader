#Requires -Version 5.1
<#
.SYNOPSIS
  Build the single-file OmniTrader.exe desktop package.

.DESCRIPTION
  1. Builds the React frontend (frontend\dist) unless -SkipFrontend is passed.
  2. Freezes the FastAPI backend + bundled web UI into release\OmniTrader\OmniTrader.exe
     with PyInstaller (one file, console window showing live server logs).
  3. Copies backend\.env next to the executable (the exe reads .env, data\ and
     writes nothing into the binary) and adds README.txt.

  Requirements: backend\.venv with the requirements installed plus PyInstaller:
      backend\.venv\Scripts\python.exe -m pip install pyinstaller==6.11.1
  Node.js/npm on PATH when building the frontend.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1 -SkipFrontend
#>
param(
    [switch]$SkipFrontend
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Backend  = Join-Path $RepoRoot "backend"
$Frontend = Join-Path $RepoRoot "frontend"
$Py       = Join-Path $Backend ".venv\Scripts\python.exe"
$Spec     = Join-Path $Backend "OmniTrader.spec"
$OutDir   = Join-Path $RepoRoot "release\OmniTrader"
$WorkDir  = Join-Path $RepoRoot "build\pyinstaller"

function Info($m) { Write-Host "[*] $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[ok] $m" -ForegroundColor Green }

if (-not (Test-Path $Py)) {
    throw "Backend virtualenv not found at $Py. Run .\run.ps1 first."
}

if (-not $SkipFrontend) {
    $npm = Get-Command npm -ErrorAction SilentlyContinue
    if (-not $npm) { throw "npm was not found on PATH (needed for the frontend build; pass -SkipFrontend to reuse frontend\dist)." }
    Info "Building frontend ..."
    Push-Location $Frontend
    try {
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }
    } finally { Pop-Location }
    Ok "Frontend built."
}

if (-not (Test-Path (Join-Path $Frontend "dist\index.html"))) {
    throw "frontend\dist\index.html is missing; build the frontend first."
}

& $Py -m PyInstaller --version *> $null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed. Run: `"$Py`" -m pip install pyinstaller==6.11.1"
}

Info "Freezing backend + UI with PyInstaller ..."
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
Push-Location $Backend
try {
    & $Py -m PyInstaller --noconfirm --clean --distpath $OutDir --workpath $WorkDir $Spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
} finally { Pop-Location }

$Exe = Join-Path $OutDir "OmniTrader.exe"
if (-not (Test-Path $Exe)) { throw "Build finished without producing $Exe" }

# The exe reads configuration from .env next to itself. Never print its contents.
$EnvFile = Join-Path $Backend ".env"
if (Test-Path $EnvFile) {
    Copy-Item $EnvFile (Join-Path $OutDir ".env") -Force
    Ok "Copied .env next to the executable (keep this file private)."
} else {
    Write-Host "[!] backend\.env not found; the exe will run with defaults (SQLite)." -ForegroundColor Yellow
}

$Readme = Join-Path $PSScriptRoot "EXE_README.txt"
if (Test-Path $Readme) {
    Copy-Item $Readme (Join-Path $OutDir "README.txt") -Force
}

$SizeMb = [math]::Round((Get-Item $Exe).Length / 1MB, 1)
Ok "Built $Exe ($SizeMb MB)"
Write-Host "   Run it: double-click OmniTrader.exe (or: OmniTrader.exe --no-browser --port 8000)" -ForegroundColor Gray
