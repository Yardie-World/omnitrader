<#
.SYNOPSIS
  Create the OmniTrader AI PostgreSQL database/role, wire .env, install drivers,
  and run the Alembic migration -- all from PowerShell.

.DESCRIPTION
  Steps performed (idempotent -- safe to re-run):
    1. Ensure the PostgreSQL Windows service is running.
    2. Locate psql.exe.
    3. Create/alter the application role and database, fix public schema grants.
    4. Verify the app user can connect.
    5. Install the async + sync Postgres drivers into the backend venv.
    6. Seed backend/.env from .env.example, then write DATABASE_URL into
       backend/.env (local runs) and .env (Docker Compose).
    7. Run `alembic upgrade head` to create the schema.
    8. Connect through the async driver to prove the app URL works.

.EXAMPLE
  # From anywhere, prompts once for the postgres superuser password:
  powershell -ExecutionPolicy Bypass -File .\scripts\setup_postgres.ps1
.EXAMPLE
  # Fully non-interactive:
  .\scripts\setup_postgres.ps1 -SuperPassword "MySuperSecret" -AppPassword "Omni_Strong_123"
#>
param(
    [string]$SuperUser  = "postgres",
    [string]$SuperPassword,
    [string]$AppUser    = "omnitrader",
    # Empty = reuse DB_PASSWORD from backend/.env, else generate a strong random one.
    [string]$AppPassword = "",
    [string]$AppDb      = "omnitrader",
    [string]$PgHost     = "localhost",
    [int]   $Port       = 5432,
    [switch]$SkipDrivers,
    [switch]$SkipMigrate
)

$ErrorActionPreference = "Stop"
function Info($m) { Write-Host "[*] $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[ok] $m" -ForegroundColor Green }
function Warn($m) { Write-Host "[!] $m" -ForegroundColor Yellow }

# --------------------------------------------------------------------------- #
# 0. Resolve paths
# --------------------------------------------------------------------------- #
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Backend  = Join-Path $RepoRoot "backend"
if (-not (Test-Path $Backend)) { throw "backend folder not found at $Backend" }
$Py = Join-Path $Backend ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

if (-not $SuperPassword) {
    $secure = Read-Host "Enter the password for PostgreSQL superuser '$SuperUser'" -AsSecureString
    $SuperPassword = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
        [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    )
    if (-not $SuperPassword) { throw "No superuser password supplied." }
}

# App password: reuse an existing one so re-runs stay idempotent, otherwise
# generate a strong random alphanumeric password (no URL encoding needed).
$backendEnv = Join-Path $Backend ".env"
if (-not $AppPassword -and (Test-Path $backendEnv)) {
    $m = Select-String -Path $backendEnv -Pattern '^\s*DB_PASSWORD=(.+)$' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($m) { $AppPassword = $m.Matches[0].Groups[1].Value.Trim() }
}
$generatedPassword = $false
if (-not $AppPassword) {
    $alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    $bytes = New-Object byte[] 40
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $sb = New-Object System.Text.StringBuilder
    foreach ($b in $bytes) { [void]$sb.Append($alphabet[$b % $alphabet.Length]) }
    $AppPassword = $sb.ToString()
    $generatedPassword = $true
}

# Escape single quotes for SQL string literals (' -> '').
function SqlLit([string]$s) { return $s.Replace("'", "''") }

# --------------------------------------------------------------------------- #
# 1. Ensure the service is running
# --------------------------------------------------------------------------- #
$svc = Get-Service -Name "postgresql*" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($svc) {
    if ($svc.Status -ne "Running") {
        Info "Starting service $($svc.Name) ..."
        Start-Service -Name $svc.Name
        Start-Sleep -Seconds 3
    }
    Ok "PostgreSQL service '$($svc.Name)' is $((Get-Service $svc.Name).Status)."
} else {
    Warn "No 'postgresql*' service found. Assuming PostgreSQL is reachable at ${PgHost}:$Port."
}

# --------------------------------------------------------------------------- #
# 2. Locate psql.exe
# --------------------------------------------------------------------------- #
$psql = (Get-ChildItem "$env:ProgramFiles\PostgreSQL\*\bin\psql.exe" -ErrorAction SilentlyContinue |
         Sort-Object FullName -Descending | Select-Object -First 1).FullName
if (-not $psql) {
    $cmd = Get-Command psql -ErrorAction SilentlyContinue
    if ($cmd) { $psql = $cmd.Source }
}
if (-not $psql) { throw "psql.exe not found. Add PostgreSQL's bin folder to PATH or install PostgreSQL." }
Ok "Using psql: $psql"

# -w = never prompt for a password; fail fast instead of hanging a script.
function Invoke-Psql([string]$Database, [string]$Sql, [switch]$Tuple, [string]$User = $SuperUser) {
    $a = @("-U", $User, "-h", $PgHost, "-p", $Port, "-d", $Database, "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1")
    if ($Tuple) { $a += @("-tA", "-c", $Sql) } else { $a += @("-c", $Sql) }
    $out = & $psql @a 2>&1
    if ($LASTEXITCODE -ne 0) { throw "psql failed ($Database): $out" }
    return ($out | Out-String).Trim()
}

# --------------------------------------------------------------------------- #
# 3. Create role / database / grants
# --------------------------------------------------------------------------- #
$env:PGPASSWORD = $SuperPassword

Info "Checking role '$AppUser' ..."
$roleExists = Invoke-Psql -Database "postgres" -Tuple -Sql "SELECT 1 FROM pg_roles WHERE rolname='$(SqlLit $AppUser)'"
if ($roleExists -eq "1") {
    Invoke-Psql -Database "postgres" -Sql "ALTER ROLE $AppUser WITH LOGIN PASSWORD '$(SqlLit $AppPassword)';" | Out-Null
    Ok "Role '$AppUser' exists -- password updated."
} else {
    Invoke-Psql -Database "postgres" -Sql "CREATE ROLE $AppUser WITH LOGIN PASSWORD '$(SqlLit $AppPassword)';" | Out-Null
    Ok "Role '$AppUser' created."
}

Info "Checking database '$AppDb' ..."
$dbExists = Invoke-Psql -Database "postgres" -Tuple -Sql "SELECT 1 FROM pg_database WHERE datname='$(SqlLit $AppDb)'"
if ($dbExists -eq "1") {
    Ok "Database '$AppDb' exists."
} else {
    Invoke-Psql -Database "postgres" -Sql "CREATE DATABASE $AppDb OWNER $AppUser;" | Out-Null
    Ok "Database '$AppDb' created (owner $AppUser)."
}

Info "Fixing public schema grants (PostgreSQL 15+) ..."
Invoke-Psql -Database $AppDb -Sql "ALTER SCHEMA public OWNER TO $AppUser; GRANT ALL ON SCHEMA public TO $AppUser;" | Out-Null
Ok "Schema grants applied."

# --------------------------------------------------------------------------- #
# 4. Verify the app user can connect
# --------------------------------------------------------------------------- #
Info "Verifying '$AppUser' can connect to '$AppDb' ..."
$env:PGPASSWORD = $AppPassword
$who = Invoke-Psql -Database $AppDb -User $AppUser -Tuple -Sql "SELECT current_user || '@' || current_database();"
Ok "Connected as: $who"
$env:PGPASSWORD = $null

# --------------------------------------------------------------------------- #
# 5. Install drivers
# --------------------------------------------------------------------------- #
$scheme = "postgresql+asyncpg"
if (-not $SkipDrivers) {
    Info "Installing Postgres drivers into the backend venv ..."
    Push-Location $Backend
    & $Py -m pip install --disable-pip-version-check -q -r requirements-postgres.txt
    if ($LASTEXITCODE -ne 0) {
        Warn "asyncpg wheel unavailable -- falling back to psycopg3 async."
        & $Py -m pip install --disable-pip-version-check -q "psycopg[binary]>=3.2" "psycopg2-binary>=2.9"
        if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Could not install any Postgres driver." }
        $scheme = "postgresql+psycopg"
    }
    Pop-Location
    Ok "Drivers installed (scheme: $scheme)."
}

# --------------------------------------------------------------------------- #
# 6. Write connection strings
# --------------------------------------------------------------------------- #
$encApp = [uri]::EscapeDataString($AppPassword)
$dbUrl  = "${scheme}://$($AppUser):${encApp}@${PgHost}:$Port/$AppDb"

function Set-EnvVar([string]$Path, [string]$Key, [string]$Value) {
    $lines = @()
    if (Test-Path $Path) { $lines = @(Get-Content -Path $Path) }
    $found = $false
    $rx = "^\s*" + [regex]::Escape($Key) + "="
    $new = foreach ($l in $lines) {
        if ($l -match $rx) { $found = $true; "$Key=$Value" } else { $l }
    }
    if (-not $found) { $new = @($new) + "$Key=$Value" }
    Set-Content -Path $Path -Value $new -Encoding UTF8
}

# backend/.env is what the app loads when run from ./backend (pydantic env_file).
$backendEnv = Join-Path $Backend ".env"
if (-not (Test-Path $backendEnv)) {
    $example = Join-Path $RepoRoot ".env.example"
    if (Test-Path $example) {
        Copy-Item $example $backendEnv
        Ok "Seeded backend/.env from .env.example"
    }
}
Set-EnvVar $backendEnv "DATABASE_URL" $dbUrl
Set-EnvVar $backendEnv "DB_USER" $AppUser
Set-EnvVar $backendEnv "DB_PASSWORD" $AppPassword
Set-EnvVar $backendEnv "DB_NAME" $AppDb
Ok "Wrote local connection to backend/.env"
if ($generatedPassword) { Ok "Generated a strong random app password (40 chars); it is stored in backend/.env and never printed." }

$rootEnv = Join-Path $RepoRoot ".env"
Set-EnvVar $rootEnv "DATABASE_URL" $dbUrl
Set-EnvVar $rootEnv "DB_USER" $AppUser
Set-EnvVar $rootEnv "DB_PASSWORD" $AppPassword
Set-EnvVar $rootEnv "DB_NAME" $AppDb
Ok "Updated .env (used by Docker Compose)"

# --------------------------------------------------------------------------- #
# 7. Run the migration
# --------------------------------------------------------------------------- #
if (-not $SkipMigrate) {
    Info "Running 'alembic upgrade head' ..."
    $env:DATABASE_URL = $dbUrl
    Push-Location $Backend
    & $Py -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Alembic migration failed." }
    Pop-Location
    Ok "Schema created / up to date."
}

# --------------------------------------------------------------------------- #
# 8. Prove the async driver can connect with the exact app URL
# --------------------------------------------------------------------------- #
Info "Proving the app can connect through its async driver ..."
$env:DATABASE_URL = $dbUrl
Push-Location $Backend
& $Py -c @"
import asyncio, os
from urllib.parse import urlsplit
url = os.environ['DATABASE_URL']
scheme = url.split(':', 1)[0]
mod = __import__('asyncpg') if scheme.endswith('asyncpg') else __import__('psycopg')
async def main():
    if scheme.endswith('asyncpg'):
        conn = await mod.connect(url.replace('postgresql+asyncpg://', 'postgresql://', 1))
        v = await conn.fetchval('select version()')
        await conn.close()
    else:
        conn = await mod.AsyncConnection.connect(url.replace('postgresql+psycopg://', 'postgresql://', 1))
        await conn.open()
        v = await (await conn.execute('select version()')).fetchone()[0]
        await conn.close()
    print('driver OK:', v.split(',')[0])
asyncio.run(main())
"@
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Async driver could not connect -- check the .env URL/password." }
Pop-Location
Ok "Async connection verified."

# --------------------------------------------------------------------------- #
# Done
# --------------------------------------------------------------------------- #
Write-Host ""
Ok "PostgreSQL is ready for OmniTrader AI."
Write-Host "   DATABASE_URL = $dbUrl" -ForegroundColor DarkGray
Write-Host ""
Write-Host "Next:" -ForegroundColor White
Write-Host "   cd `"$Backend`""
Write-Host "   .\.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000"
Write-Host "   # GET http://localhost:8000/api/settings/capabilities -> expect `"database`": `"postgres`""
