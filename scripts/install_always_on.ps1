#Requires -Version 5.1
<#
.SYNOPSIS
  Install OmniTrader AI as an always-on Windows service (Task Scheduler).

.DESCRIPTION
  Registers two tasks that run as SYSTEM, whether or not anyone is logged on:

    OmniTrader-API                  starts at boot, restarts on exit and when /api/health stops answering
    OmniTrader-DB-Password-Rotation rotates the DB password every N days

  The API process also serves the built frontend (frontend/dist), so one
  process is the whole application. Requires an elevated PowerShell.

.PARAMETER BindHost
  127.0.0.1 (default, local only) or 0.0.0.0 to expose on the LAN.
  When exposing on the LAN a Private-profile firewall rule is added.

.PARAMETER BuildFrontend
  Run `npm run build` before registering tasks (needs Node.js).

.PARAMETER Uninstall
  Stop and remove both tasks (and the firewall rule).

.EXAMPLE
  # Elevated PowerShell, local only:
  powershell -ExecutionPolicy Bypass -File .\scripts\install_always_on.ps1

.EXAMPLE
  # Expose on the LAN, port 8000:
  .\scripts\install_always_on.ps1 -BindHost 0.0.0.0

.EXAMPLE
  .\scripts\install_always_on.ps1 -Uninstall
#>
param(
    [string]$BindHost = "127.0.0.1",
    [int]   $Port = 8000,
    [int]   $RotateEveryDays = 30,
    [string]$ApiTaskName = "OmniTrader-API",
    [string]$RotateTaskName = "OmniTrader-DB-Password-Rotation",
    [switch]$BuildFrontend,
    [switch]$NoFirewall,
    [switch]$NoPowerTuning,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

function Info($m) { Write-Host "[*] $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[ok] $m" -ForegroundColor Green }
function Warn($m) { Write-Host "[!] $m" -ForegroundColor Yellow }

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Backend  = Join-Path $RepoRoot "backend"
$Py       = Join-Path $Backend ".venv\Scripts\python.exe"
$StartApi = Join-Path $PSScriptRoot "start_api.ps1"
$Rotate   = Join-Path $PSScriptRoot "rotate_db_password.ps1"
$Dist     = Join-Path $RepoRoot "frontend\dist"
$FirewallName = "OmniTrader API ($Port)"

# --------------------------------------------------------------------------- #
# Preconditions
# --------------------------------------------------------------------------- #
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    Warn "This script must run elevated (Task Scheduler SYSTEM tasks)."
    Write-Host ""
    Write-Host "Open PowerShell as Administrator, then run:" -ForegroundColor White
    Write-Host "  cd `"$RepoRoot`"" -ForegroundColor Gray
    if ($Uninstall) { Write-Host "  .\scripts\install_always_on.ps1 -Uninstall" -ForegroundColor Gray }
    elseif ($BindHost -eq "127.0.0.1") { Write-Host "  .\scripts\install_always_on.ps1" -ForegroundColor Gray }
    else { Write-Host "  .\scripts\install_always_on.ps1 -BindHost $BindHost -Port $Port" -ForegroundColor Gray }
    exit 2
}

if (-not (Test-Path $Py)) { throw "Backend venv not found at $Py. Run .\run.ps1 once to create it." }
if (-not (Test-Path $StartApi)) { throw "Missing launcher: $StartApi" }
if (-not (Test-Path $Rotate)) { throw "Missing rotation script: $Rotate" }

# --------------------------------------------------------------------------- #
# Uninstall
# --------------------------------------------------------------------------- #
if ($Uninstall) {
    foreach ($name in @($ApiTaskName, $RotateTaskName)) {
        $t = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        if ($t) {
            try { Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue } catch { }
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Ok "Removed task '$name'."
        }
    }
    $rule = Get-NetFirewallRule -DisplayName $FirewallName -ErrorAction SilentlyContinue
    if ($rule) { Remove-NetFirewallRule -DisplayName $FirewallName; Ok "Removed firewall rule '$FirewallName'." }
    Ok "OmniTrader is no longer always-on."
    exit 0
}

# --------------------------------------------------------------------------- #
# Optional frontend build
# --------------------------------------------------------------------------- #
if ($BuildFrontend) {
    $npm = Get-Command npm -ErrorAction SilentlyContinue
    if (-not $npm) { throw "-BuildFrontend requires Node.js/npm on PATH." }
    Info "Building frontend ..."
    Push-Location (Join-Path $RepoRoot "frontend")
    & npm run build
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Frontend build failed." }
    Pop-Location
    Ok "Frontend built."
}

if (-not (Test-Path (Join-Path $Dist "index.html"))) {
    Warn "frontend\dist is missing; the API will run but the web UI will 404."
    Warn "Build it with: cd frontend; npm run build   (or re-run with -BuildFrontend)"
}
else {
    Ok "Serving the built UI from $Dist"
}

# --------------------------------------------------------------------------- #
# API task (boot + crash restart)
# --------------------------------------------------------------------------- #
$apiAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument (
    "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$StartApi`" -BindHost $BindHost -Port $Port"
)
$apiTrigger = New-ScheduledTaskTrigger -AtStartup
$apiPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$apiSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $ApiTaskName -Action $apiAction -Trigger $apiTrigger `
    -Principal $apiPrincipal -Settings $apiSettings `
    -Description "OmniTrader AI API + web UI on port $Port (starts at boot; supervisor restarts on exit or failed health checks)." `
    -Force | Out-Null
Ok "Registered '$ApiTaskName' (runs as SYSTEM at boot)."

# --------------------------------------------------------------------------- #
# Password rotation task
# --------------------------------------------------------------------------- #
$rotAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument (
    "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Rotate`" -Quiet"
)
$rotTrigger = New-ScheduledTaskTrigger -Daily -At "03:30"
$rotTrigger.DaysInterval = [uint32]$RotateEveryDays
$rotPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$rotSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $RotateTaskName -Action $rotAction -Trigger $rotTrigger `
    -Principal $rotPrincipal -Settings $rotSettings `
    -Description "Rotate the OmniTrader PostgreSQL application password every $RotateEveryDays day(s)." `
    -Force | Out-Null
Ok "Registered '$RotateTaskName' (every $RotateEveryDays day(s) at 03:30, runs as SYSTEM)."

# --------------------------------------------------------------------------- #
# Firewall (only when exposed beyond loopback)
# --------------------------------------------------------------------------- #
if ($BindHost -ne "127.0.0.1" -and $BindHost -ne "localhost" -and -not $NoFirewall) {
    if (-not (Get-NetFirewallRule -DisplayName $FirewallName -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName $FirewallName -Direction Inbound -Action Allow `
            -Protocol TCP -LocalPort $Port -Profile Private | Out-Null
        Ok "Firewall rule added for TCP $Port (Private profile)."
    }
}

# --------------------------------------------------------------------------- #
# Power tuning: do not sleep while plugged in
# --------------------------------------------------------------------------- #
if (-not $NoPowerTuning) {
    try {
        powercfg /change standby-timeout-ac 0 | Out-Null
        powercfg /change hibernate-timeout-ac 0 | Out-Null
        Ok "Disabled standby/hibernate on AC power."
    } catch {
        Warn "Could not change power settings: $_"
    }
}

# --------------------------------------------------------------------------- #
# Start now and verify
# --------------------------------------------------------------------------- #
Info "Starting the API task ..."
Start-ScheduledTask -TaskName $ApiTaskName

$probeHost = if ($BindHost -eq "0.0.0.0" -or $BindHost -eq "::") { "127.0.0.1" } else { $BindHost }
$url = "http://${probeHost}:$Port/api/health"
$up = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 750
    try {
        $r = Invoke-RestMethod $url -TimeoutSec 2
        if ($r.status -eq "ok") { $up = $true; break }
    } catch { }
}

if ($up) { Ok "Healthy: $url" } else { Warn "No health response yet; check logs\api.log and Task Scheduler history." }

$uiUrl = "http://${probeHost}:$Port/"
Write-Host ""
Ok "OmniTrader AI is always-on."
Write-Host "   Web UI  : $uiUrl" -ForegroundColor Gray
Write-Host "   API docs: ${uiUrl}api/docs" -ForegroundColor Gray
Write-Host "   Logs    : $(Join-Path $RepoRoot 'logs\api.log')" -ForegroundColor Gray
Write-Host "   Remove  : .\scripts\install_always_on.ps1 -Uninstall  (elevated)" -ForegroundColor Gray
