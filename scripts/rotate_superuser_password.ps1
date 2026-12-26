#Requires -Version 5.1
<#
.SYNOPSIS
  Rotate the PostgreSQL *superuser* (postgres) password.

.DESCRIPTION
  The application never uses the superuser account. This script is for the
  account you use with pgAdmin / psql for administration.

  It verifies the current password, generates a strong new one, applies
  ALTER ROLE, verifies the new password, and (by default) stores it in
  %APPDATA%\postgresql\pgpass.conf with an ACL restricted to your Windows
  user, so psql/pg_dump keep working without prompts.

  The password is never printed unless you pass -ShowPassword, and never
  written to the log.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\rotate_superuser_password.ps1

.EXAMPLE
  # Print the new password once (to copy into a password manager):
  .\scripts\rotate_superuser_password.ps1 -ShowPassword

.EXAMPLE
  # Do not touch pgpass.conf:
  .\scripts\rotate_superuser_password.ps1 -NoStore
#>
param(
    [string]$CurrentPassword,
    [string]$NewPassword,
    [string]$SuperUser = "postgres",
    [string]$PgHost = "localhost",
    [int]   $Port = 5432,
    [int]   $Length = 40,
    [switch]$ShowPassword,
    [switch]$NoStore
)

$ErrorActionPreference = "Stop"

function Info($m) { Write-Host "[*] $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[ok] $m" -ForegroundColor Green }
function Warn($m) { Write-Host "[!] $m" -ForegroundColor Yellow }

$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogsDir  = Join-Path $RepoRoot "logs"
if (-not (Test-Path $LogsDir)) { [void][IO.Directory]::CreateDirectory($LogsDir) }
$LogFile  = Join-Path $LogsDir "superuser-rotation.log"

function Write-Log([string]$Message) {
    Add-Content -Path $LogFile -Encoding UTF8 -Value ("{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message)
}

# --------------------------------------------------------------------------- #
# Locate psql
# --------------------------------------------------------------------------- #
$psql = (Get-ChildItem "$env:ProgramFiles\PostgreSQL\*\bin\psql.exe" -ErrorAction SilentlyContinue |
         Sort-Object FullName -Descending | Select-Object -First 1).FullName
if (-not $psql) {
    $cmd = Get-Command psql -ErrorAction SilentlyContinue
    if ($cmd) { $psql = $cmd.Source }
}
if (-not $psql) { throw "psql.exe not found. Add PostgreSQL's bin folder to PATH." }

function Invoke-Psql([string]$User, [string]$Password, [string]$Database, [string]$Sql) {
    $old = $env:PGPASSWORD
    $env:PGPASSWORD = $Password
    try {
        $out = & $psql "-U" $User "-h" $PgHost "-p" $Port "-d" $Database "-X" "-q" "-w" "-tA" "-v" "ON_ERROR_STOP=1" "-c" $Sql 2>&1
        if ($LASTEXITCODE -ne 0) { throw (($out | Out-String).Trim()) }
        return (($out | Out-String).Trim())
    } finally {
        $env:PGPASSWORD = $old
    }
}

# --------------------------------------------------------------------------- #
# Current password
# --------------------------------------------------------------------------- #
if (-not $CurrentPassword) {
    $secure = Read-Host "Current password for superuser '$SuperUser'" -AsSecureString
    $CurrentPassword = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
        [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    )
    if (-not $CurrentPassword) { throw "No current password supplied." }
}

Info "Verifying current superuser credentials ..."
try {
    [void](Invoke-Psql -User $SuperUser -Password $CurrentPassword -Database "postgres" -Sql "SELECT 1;")
} catch {
    throw "Current superuser password is wrong: $_"
}
Ok "Current superuser password valid."

# --------------------------------------------------------------------------- #
# New password (CSPRNG, alphanumeric, no URL/SQL quoting hazards)
# --------------------------------------------------------------------------- #
$alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
if (-not $NewPassword) {
    $bytes = New-Object byte[] $Length
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $sb = New-Object System.Text.StringBuilder
    foreach ($b in $bytes) { [void]$sb.Append($alphabet[$b % $alphabet.Length]) }
    $NewPassword = $sb.ToString()
}
if ($NewPassword -notmatch '^[A-Za-z0-9]+$') {
    Warn "Custom new password contains non-alphanumeric characters; it will be escaped for pgpass."
}

Info "Rotating superuser password ..."
[void](Invoke-Psql -User $SuperUser -Password $CurrentPassword -Database "postgres" -Sql "ALTER ROLE `"$SuperUser`" WITH PASSWORD '$NewPassword';")

Info "Verifying new superuser password ..."
try {
    $ver = Invoke-Psql -User $SuperUser -Password $NewPassword -Database "postgres" -Sql "SELECT current_user || '@' || current_database();"
} catch {
    # Best-effort rollback with the old password.
    try {
        [void](Invoke-Psql -User $SuperUser -Password $CurrentPassword -Database "postgres" -Sql "ALTER ROLE `"$SuperUser`" WITH PASSWORD '$CurrentPassword';")
        Warn "New password failed; rolled back to the previous one."
    } catch {
        Warn "New password failed AND rollback failed. Fix manually as another superuser or via single-user mode."
    }
    Write-Log "SUPERUSER ROTATION FAILED user=$SuperUser host=$PgHost port=$Port"
    exit 1
}
Ok "New superuser password works ($ver)."

# --------------------------------------------------------------------------- #
# Store in pgpass.conf (current user only)
# --------------------------------------------------------------------------- #
function ConvertTo-PgpassField([string]$s) {
    return $s.Replace('\', '\\').Replace(':', '\:')
}

if (-not $NoStore) {
    $pgpassDir = Join-Path $env:APPDATA "postgresql"
    if (-not (Test-Path $pgpassDir)) { [void][IO.Directory]::CreateDirectory($pgpassDir) }
    $pgpass = Join-Path $pgpassDir "pgpass.conf"

    $fieldHost = if ($PgHost) { ConvertTo-PgpassField $PgHost } else { "*" }
    $entry = "{0}:{1}:*:{2}:{3}" -f $fieldHost, $Port, (ConvertTo-PgpassField $SuperUser), (ConvertTo-PgpassField $NewPassword)

    $kept = @()
    if (Test-Path $pgpass) {
        $kept = @(Get-Content -Path $pgpass | Where-Object {
            $line = $_.Trim()
            if (-not $line -or $line.StartsWith("#")) { return $true }
            $parts = $line -split '(?<!\\):'
            if ($parts.Count -lt 5) { return $true }
            # Drop entries for this user (any host/port) so only one is active.
            return ($parts[3] -ne (ConvertTo-PgpassField $SuperUser))
        })
    }
    $kept = @($kept) + $entry
    [IO.File]::WriteAllLines($pgpass, [string[]]$kept, (New-Object System.Text.UTF8Encoding($false)))

    try {
        $aclUser = "$env:USERDOMAIN\$env:USERNAME"
        & icacls $pgpass /inheritance:r /grant:r "${aclUser}:F" 2>&1 | Out-Null
        Ok "Stored the new password in $pgpass (ACL: $aclUser only)."
    } catch {
        Warn "Wrote $pgpass but could not tighten its ACL: $_"
    }
}

Write-Log "ROTATED SUPERUSER user=$SuperUser host=$PgHost port=$Port length=$($NewPassword.Length) stored=$(-not $NoStore)"

# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
Write-Host ""
Ok "Superuser password rotated."
if ($ShowPassword) {
    Write-Host "   New password: $NewPassword" -ForegroundColor Yellow
    Write-Host "   Copy it into your password manager, then clear this terminal." -ForegroundColor DarkGray
} elseif (-not $NoStore) {
    Write-Host "   Saved to: $pgpass" -ForegroundColor DarkGray
    Write-Host "   View it:  Get-Content `"$pgpass`"    (or re-run with -ShowPassword)" -ForegroundColor DarkGray
} else {
    Warn "Password not stored and not printed. Re-run with -ShowPassword if you need it."
}
Write-Host "   Update any saved credentials in pgAdmin (it keeps its own store)." -ForegroundColor DarkGray
