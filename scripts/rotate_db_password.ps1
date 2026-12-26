#Requires -Version 5.1
<#
.SYNOPSIS
  Rotate the OmniTrader AI PostgreSQL application password.

.DESCRIPTION
  Generates a cryptographically strong password, rotates the app role's password
  in PostgreSQL, updates backend/.env and .env atomically, verifies the new
  credentials, and (by default) restarts the local API so new connections use
  the new password. Rolls the role back to the old password if anything fails.

  The role rotates its own password, so no superuser password is required.
  Pass -SuperPassword only if you want an extra fallback during rollback.

  Passwords are alphanumeric (A-Z a-z 0-9), so they need no URL encoding and
  cannot break a DATABASE_URL. Default length is 40 chars (~238 bits).

.PARAMETER NoRestart
  Do not stop/restart the API even if it is listening on the port.

.PARAMETER DryRun
  Show what would happen without changing the role or files.

.PARAMETER CheckOnly
  Run the preflight checks (credentials, API ownership/restartability) and exit
  without rotating anything. Exits 2 if the API could not be restarted.

.PARAMETER InstallTask
  Register a Windows scheduled task that rotates every -EveryDays days.

.PARAMETER UninstallTask
  Remove the scheduled task.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\rotate_db_password.ps1

.EXAMPLE
  .\scripts\rotate_db_password.ps1 -InstallTask -EveryDays 30

.EXAMPLE
  .\scripts\rotate_db_password.ps1 -DryRun
#>
param(
    [string]$PgHost = "",
    [int]   $Port = 0,
    [string]$AppUser = "",
    [string]$AppDb = "",
    [int]   $Length = 40,
    [switch]$NoRestart,
    [switch]$DryRun,
    [switch]$Quiet,
    [switch]$InstallTask,
    [switch]$UninstallTask,
    [int]   $EveryDays = 30,
    [string]$TaskName = "OmniTrader-DB-Password-Rotation",
    [string]$ApiTaskName = "OmniTrader-API",
    [switch]$CheckOnly,
    [string]$SuperPassword = ""
)

$ErrorActionPreference = "Stop"
$script:Quiet = [bool]$Quiet

function Info($m) { if (-not $script:Quiet) { Write-Host "[*] $m" -ForegroundColor Cyan } }
function Ok($m)   { if (-not $script:Quiet) { Write-Host "[ok] $m" -ForegroundColor Green } }
function Warn($m) { Write-Host "[!] $m" -ForegroundColor Yellow }

# --------------------------------------------------------------------------- #
# 0. Paths
# --------------------------------------------------------------------------- #
$RepoRoot  = Split-Path -Parent $PSScriptRoot
$Backend   = Join-Path $RepoRoot "backend"
$BackendEnv = Join-Path $Backend ".env"
$RootEnv    = Join-Path $RepoRoot ".env"
$LogsDir    = Join-Path $RepoRoot "logs"
$Py         = Join-Path $Backend ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

if (-not (Test-Path $Backend)) { throw "backend folder not found at $Backend" }
if (-not (Test-Path $LogsDir)) { [void][IO.Directory]::CreateDirectory($LogsDir) }
$LogFile = Join-Path $LogsDir "db-rotation.log"

function Write-Log([string]$Message) {
    $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
    if (-not $script:Quiet) { Write-Host "    $Message" -ForegroundColor DarkGray }
}

# --------------------------------------------------------------------------- #
# 1. Read the current connection settings from backend/.env
# --------------------------------------------------------------------------- #
function Get-EnvMap([string]$Path) {
    $map = @{}
    if (-not (Test-Path $Path)) { return $map }
    foreach ($line in Get-Content -Path $Path) {
        if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
        $k, $v = $line -split '=', 2
        $map[$k.Trim()] = $v.Trim()
    }
    return $map
}

function Set-EnvValue([string]$Path, [string]$Key, [string]$Value) {
    $lines = @()
    if (Test-Path $Path) { $lines = @(Get-Content -Path $Path) }
    $rx = "^\s*" + [regex]::Escape($Key) + "="
    $found = $false
    $out = foreach ($l in $lines) {
        if ($l -match $rx) { $found = $true; "$Key=$Value" } else { $l }
    }
    if (-not $found) { $out = @($out) + "$Key=$Value" }
    $tmp = "$Path.tmp"
    # No BOM: a BOM can corrupt the first key when the file is parsed by dotenv.
    [IO.File]::WriteAllLines($tmp, [string[]]$out, (New-Object System.Text.UTF8Encoding($false)))
    Move-Item -Path $tmp -Destination $Path -Force
}

$envPath = if (Test-Path $BackendEnv) { $BackendEnv } elseif (Test-Path $RootEnv) { $RootEnv } else { throw "No .env found (expected backend\.env or .env)." }
$envMap  = Get-EnvMap $envPath
$url     = $envMap["DATABASE_URL"]
if (-not $url) { throw "DATABASE_URL is not set in $envPath. Run scripts\setup_postgres.ps1 first." }

if ($url -match '^postgres(?:ql)?(?:\+(?<driver>[A-Za-z0-9_]+))?://(?<user>[^:/@]+)(?::(?<pass>[^@]*))?@(?<host>[^:/]+)(?::(?<port>\d+))?/(?<db>[^?]+)') {
    $uUser = [uri]::UnescapeDataString($Matches['user'])
    $uPass = if ($Matches['pass']) { [uri]::UnescapeDataString($Matches['pass']) } else { "" }
    $uHost = $Matches['host']
    $uPort = if ($Matches['port']) { [int]$Matches['port'] } else { 5432 }
    $uDb   = $Matches['db']
    $driver = if ($Matches['driver']) { $Matches['driver'] } else { "" }
} else {
    throw "DATABASE_URL is not a PostgreSQL URL: $url"
}

if (-not $PgHost) { $PgHost = $uHost }
if (-not $Port)   { $Port   = $uPort }
if (-not $AppUser){ $AppUser= $uUser }
if (-not $AppDb)  { $AppDb  = $uDb }

$oldPass = $envMap["DB_PASSWORD"]
if (-not $oldPass) { $oldPass = $uPass }
if (-not $oldPass) { throw "Cannot determine the current DB password (DB_PASSWORD missing and URL has none)." }

# --------------------------------------------------------------------------- #
# 2. Locate psql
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
# 3. Generate the new password (CSPRNG, alphanumeric)
# --------------------------------------------------------------------------- #
$alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
$bytes = New-Object byte[] $Length
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$sb = New-Object System.Text.StringBuilder
foreach ($b in $bytes) { [void]$sb.Append($alphabet[$b % $alphabet.Length]) }
$newPass = $sb.ToString()

Info "Target: $AppUser@${PgHost}:$Port/$AppDb  (driver: $driver)"
if ($DryRun) {
    Ok "Dry run: would rotate password (length $Length), update $envPath, verify, and restart the API if running."
    exit 0
}

# --------------------------------------------------------------------------- #
# 4. Verify current credentials
# --------------------------------------------------------------------------- #
Info "Verifying current credentials ..."
try {
    [void](Invoke-Psql -User $AppUser -Password $oldPass -Database $AppDb -Sql "SELECT 1;")
} catch {
    throw "Current credentials failed for '$AppUser'. Fix DATABASE_URL/DB_PASSWORD in $envPath first. Details: $_"
}
Ok "Current credentials valid."

# Refuse before changing the password if the API cannot actually be restarted.
# Get-ScheduledTask returns $null (not an error) for a standard user when the
# task was registered by an administrator, so task visibility is unreliable.
# Process ownership is the reliable signal: a SYSTEM-owned listener cannot be
# stopped by this shell, and rotating without a restart would leave the app
# holding pre-rotation pool connections that fail on the next new connection.
$identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdmin   = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$listener  = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1

$apiOwner = $null
if ($listener) {
    $lproc = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)" -ErrorAction SilentlyContinue
    if ($lproc) {
        $lown = Invoke-CimMethod -InputObject $lproc -MethodName GetOwner -ErrorAction SilentlyContinue
        if ($lown -and $lown.User) { $apiOwner = "$($lown.Domain)\$($lown.User)" }
    }
}

$me = "$env:USERDOMAIN\$env:USERNAME"
$foreignApi = $false
if ($listener -and ($apiOwner -ne $me)) { $foreignApi = $true }

if ($foreignApi -and -not $isAdmin -and -not $NoRestart) {
    $who = if ($apiOwner) { $apiOwner } else { "another account (owner not readable, usually SYSTEM)" }
    $msg = "The API on port 8000 (PID $($listener.OwningProcess)) is owned by $who, not you. This shell cannot restart it, and rotating now would break new database connections. Re-run from an elevated PowerShell, or add -NoRestart and restart the service yourself."
    if ($CheckOnly) { Warn $msg; exit 2 }
    throw $msg
}

if ($CheckOnly) {
    if ($listener) {
        Ok "Preflight OK: API PID $($listener.OwningProcess) (owner: $(if ($apiOwner) { $apiOwner } else { 'this shell' })) can be restarted."
    } else {
        Ok "Preflight OK: no API is listening on port 8000; the next start uses the new password."
    }
    Ok "Preflight OK: credentials for '$AppUser@$PgHost`:$Port/$AppDb' are valid."
    Info "No changes made (-CheckOnly)."
    exit 0
}

# --------------------------------------------------------------------------- #
# 5. Rotate the role password (role rotates itself)
# --------------------------------------------------------------------------- #
Info "Rotating password for role '$AppUser' ..."
try {
    [void](Invoke-Psql -User $AppUser -Password $oldPass -Database $AppDb -Sql "ALTER ROLE `"$AppUser`" WITH PASSWORD '$newPass';")
} catch {
    throw "ALTER ROLE failed: $_"
}
Ok "Role password rotated."

# --------------------------------------------------------------------------- #
# 6. Update env files atomically; roll back if that fails
# --------------------------------------------------------------------------- #
function Rollback([string]$reason) {
    Warn "Rotation failed after ALTER: $reason"
    $rolled = $false
    try {
        [void](Invoke-Psql -User $AppUser -Password $newPass -Database $AppDb -Sql "ALTER ROLE `"$AppUser`" WITH PASSWORD '$oldPass';")
        $rolled = $true
        Warn "Role password restored to the previous value."
    } catch {
        if ($SuperPassword) {
            try {
                [void](Invoke-Psql -User "postgres" -Password $SuperPassword -Database "postgres" -Sql "ALTER ROLE `"$AppUser`" WITH PASSWORD '$oldPass';")
                $rolled = $true
                Warn "Role password restored via superuser."
            } catch { Warn "Superuser rollback failed: $_" }
        }
    }
    Write-Log "ROTATION FAILED ($reason). rolled_back=$rolled"
    if (-not $rolled) { Warn "Manual fix: ALTER ROLE $AppUser PASSWORD '<old>'; then update $envPath" }
    exit 1
}

$encPass = [uri]::EscapeDataString($newPass)
$newUrl = "postgresql+${driver}://$($AppUser):${encPass}@${PgHost}:$Port/$AppDb"

try {
    Set-EnvValue $envPath "DATABASE_URL" $newUrl
    Set-EnvValue $envPath "DB_PASSWORD" $newPass
    if ((Resolve-Path $envPath).Path -ne (Join-Path $RepoRoot ".env") -and (Test-Path $RootEnv)) {
        Set-EnvValue $RootEnv "DATABASE_URL" $newUrl
        Set-EnvValue $RootEnv "DB_PASSWORD" $newPass
    }
} catch {
    Rollback "could not write env files: $_"
}
Ok "Updated $envPath (and root .env if present)."

# --------------------------------------------------------------------------- #
# 7. Verify the new credentials
# --------------------------------------------------------------------------- #
Info "Verifying new credentials ..."
try {
    $who = Invoke-Psql -User $AppUser -Password $newPass -Database $AppDb -Sql "SELECT current_user || '@' || current_database();"
} catch {
    Rollback "new credentials failed: $_"
}
Ok "New credentials work: $who"

# --------------------------------------------------------------------------- #
# 8. Restart the API if it is listening (new connections need the new password)
# --------------------------------------------------------------------------- #
$listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
$apiLog = Join-Path $LogsDir "api.log"
$restartOutcome = "no-api"

function Get-ApiPid {
    $l = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($l) { return [int]$l.OwningProcess }
    return 0
}

if ($listener -and -not $NoRestart) {
    $oldPid = [int]$listener.OwningProcess

    $healthHost = switch ($listener.LocalAddress) {
        "0.0.0.0" { "127.0.0.1" }
        "::"      { "127.0.0.1" }
        default   { $listener.LocalAddress }
    }
    $healthUrl = "http://${healthHost}:8000/api/health"

    $managedTask = Get-ScheduledTask -TaskName $ApiTaskName -ErrorAction SilentlyContinue
    $restarted = $false

    if ($managedTask) {
        try {
            Info "Restarting API via scheduled task '$ApiTaskName' ..."
            Stop-ScheduledTask -TaskName $ApiTaskName -ErrorAction Stop
            for ($i = 0; $i -lt 60; $i++) {
                if ((Get-ApiPid) -eq 0) { break }
                Start-Sleep -Milliseconds 500
            }
            Start-ScheduledTask -TaskName $ApiTaskName -ErrorAction Stop
            $restarted = $true
        } catch {
            Warn "Could not restart through '$ApiTaskName' ($_). Trying a direct restart."
        }
    }

    if (-not $restarted) {
        # A direct restart is only valid if this shell can actually stop the
        # process. Stop-Process -ErrorAction SilentlyContinue "succeeds" against
        # a SYSTEM process without killing it, after which a health check would
        # pass against the old server - a silent failure we must not repeat.
        if ($foreignApi -and -not $isAdmin) {
            Warn "API (PID $oldPid) belongs to $apiOwner; this shell cannot restart it. Rotate from an elevated shell or restart the task yourself."
        } else {
            Info "Restarting API (PID $oldPid) so new DB connections use the new password ..."
            try {
                $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$oldPid" -ErrorAction SilentlyContinue
                foreach ($c in $children) { Stop-Process -Id $c.ProcessId -Force -ErrorAction SilentlyContinue }
                Stop-Process -Id $oldPid -Force -ErrorAction Stop
                for ($i = 0; $i -lt 60; $i++) {
                    if ((Get-ApiPid) -eq 0) { break }
                    Start-Sleep -Milliseconds 500
                }

                # Launch without redirection: -RedirectStandard* forces handle
                # inheritance, which keeps the caller's stdout pipe open and makes
                # automated runs hang. start_api.ps1 logs to logs\api.log itself.
                Start-Process -FilePath "powershell.exe" -WindowStyle Hidden -ArgumentList @(
                    "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                    "-File", "`"$PSScriptRoot\start_api.ps1`"",
                    "-BindHost", $listener.LocalAddress, "-Port", "8000"
                )
            } catch {
                Warn "Could not restart the API automatically: $_"
            }
        }
    }

    # Success means a DIFFERENT process answers - not merely that /api/health
    # returns 200, which the old process would also do.
    $up = $false
    $newPid = 0
    for ($i = 0; $i -lt 80; $i++) {
        Start-Sleep -Milliseconds 750
        $newPid = Get-ApiPid
        if ($newPid -ne 0 -and $newPid -ne $oldPid) {
            try {
                $r = Invoke-WebRequest $healthUrl -UseBasicParsing -TimeoutSec 2
                if ($r.StatusCode -eq 200) { $up = $true; break }
            } catch { }
        }
    }

    if ($up) {
        $restartOutcome = "ok"
        Ok "API restarted (PID $oldPid -> $newPid) and healthy on $healthUrl"
    } elseif ($newPid -eq $oldPid) {
        $restartOutcome = "failed-still-running"
        Warn "API was NOT restarted (still PID $oldPid). New database connections will fail until it is restarted."
    } else {
        $restartOutcome = "failed-down"
        Warn "API did not answer $healthUrl within 60s. Check $apiLog"
    }
} elseif ($listener -and $NoRestart) {
    $restartOutcome = "skipped"
    Warn "API is still running with the old password in memory. Restart it before opening new DB connections."
} else {
    Info "API is not running; it will use the new password on next start."
}

# --------------------------------------------------------------------------- #
# 9. Optional scheduled task
# --------------------------------------------------------------------------- #
if ($UninstallTask) {
    try {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
        Ok "Scheduled task '$TaskName' removed."
    } catch {
        Warn "Scheduled task '$TaskName' was not registered (or could not be removed): $_"
    }
}
if ($InstallTask) {
    try {
        $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument (
            "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -Quiet"
        )
        $trigger = New-ScheduledTaskTrigger -Daily -At "03:30"
        $trigger.DaysInterval = [uint32]$EveryDays
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
            -Description "Rotate the OmniTrader PostgreSQL application password." -Force | Out-Null
        Ok "Scheduled task '$TaskName' installed: every $EveryDays day(s) at 03:30."
    } catch {
        Warn "Could not install scheduled task: $_"
    }
}

Write-Log "ROTATED user=$AppUser db=$AppDb host=$PgHost port=$Port length=$Length restart=$restartOutcome"
if (-not $script:Quiet) {
    Write-Host ""
    Ok "Database password rotated successfully."
    Write-Host "   New password is stored in: $envPath" -ForegroundColor DarkGray
    Write-Host "   It is never printed or logged." -ForegroundColor DarkGray
}
