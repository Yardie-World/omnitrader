# ---------------------------------------------------------------------------
# Restart the always-on OmniTrader API.
#
# Preferred (no UAC): when an admin password is available (via
# -AdminPassword or $env:OMNITRADER_ADMIN_PASSWORD) the script calls the
# supervisor-aware API self-restart endpoint. The supervised API exits and the
# always-on scheduled-task supervisor respawns it - no elevation prompt.
#
# Fallback (needs elevation once): if the API is not supervisor-managed or no
# admin password was supplied, the script relaunches itself elevated (UAC) and
# stops/clears-orchestrates/restarts the scheduled task as before.
#
#   $env:OMNITRADER_ADMIN_PASSWORD = "..."   # optional, enables UAC-free path
#   powershell -ExecutionPolicy Bypass -File scripts\restart_api.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\restart_api.ps1 -ForceElevated
#
# Exits 0 only after /api/health answers (and, on the API path, the API PID
# changed so a real restart is confirmed).
# ---------------------------------------------------------------------------
param(
    [string]$TaskName = "OmniTrader-API",
    [int]$Port = 8000,
    [int]$TimeoutSeconds = 90,
    [string]$AdminUser = $(if ($env:OMNITRADER_ADMIN_USERNAME) { $env:OMNITRADER_ADMIN_USERNAME } else { "admin" }),
    [string]$AdminPassword = $env:OMNITRADER_ADMIN_PASSWORD,
    [switch]$ForceElevated
)

$ErrorActionPreference = "Stop"

$baseUrl = "http://127.0.0.1:$Port"
$healthUrl = "$baseUrl/api/health"

function Test-IsAdmin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-ApiSelfRestart {
    # Returns "success", "fallback" (try scheduled task / elevation) or "failed".
    if ([string]::IsNullOrWhiteSpace($AdminPassword)) {
        return "fallback"
    }
    Write-Host "Trying UAC-free API self-restart via $baseUrl ..." -ForegroundColor Cyan

    try {
        $loginBody = @{ username = $AdminUser; password = $AdminPassword } | ConvertTo-Json -Compress
        $login = Invoke-RestMethod -Uri "$baseUrl/api/auth/login" -Method Post `
            -ContentType "application/json" -Body $loginBody -TimeoutSec 10
        $token = $login.access_token
        if (-not $token) { return "fallback" }
    } catch {
        Write-Host "API login failed for self-restart; falling back to scheduled task." -ForegroundColor Yellow
        return "fallback"
    }

    $headers = @{ Authorization = "Bearer $token" }
    try {
        $status = Invoke-RestMethod -Uri "$baseUrl/api/settings/system" -Headers $headers -TimeoutSec 10
    } catch {
        Write-Host "Could not read /api/settings/system; falling back to scheduled task." -ForegroundColor Yellow
        return "fallback"
    }

    if (-not $status.supervised) {
        Write-Host "API is not supervisor-managed yet (one-time elevated restart needed to load the patched supervisor)." -ForegroundColor Yellow
        return "fallback"
    }

    $oldPid = [int]$status.api_pid
    try {
        $body = @{ confirm = $true } | ConvertTo-Json -Compress
        $restart = Invoke-RestMethod -Uri "$baseUrl/api/settings/system/restart" -Method Post `
            -Headers $headers -ContentType "application/json" -Body $body -TimeoutSec 10
    } catch {
        $resp = $_.Exception.Response
        $code = $null
        if ($resp) { try { $code = [int]$resp.StatusCode } catch { } }
        if ($code -eq 429) {
            Write-Host "A restart was requested recently; wait a few seconds and retry." -ForegroundColor Yellow
            return "failed"
        }
        Write-Host "API self-restart request failed; falling back to scheduled task." -ForegroundColor Yellow
        return "fallback"
    }

    $exitIn = if ($null -ne $restart.exit_in_seconds) { $restart.exit_in_seconds } else { "?" }
    Write-Host "Self-restart scheduled (old API pid $oldPid, exits in ${exitIn}s); waiting for supervisor respawn..." -ForegroundColor Cyan

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 1
        try {
            $healthResp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 3
            if ($healthResp.StatusCode -ne 200) { continue }
            $newStatus = Invoke-RestMethod -Uri "$baseUrl/api/settings/system" -Headers $headers -TimeoutSec 5
            if ([int]$newStatus.api_pid -ne $oldPid) {
                Write-Host "API healthy after UAC-free self-restart (pid $($newStatus.api_pid))." -ForegroundColor Green
                return "success"
            }
        } catch { }
    }
    Write-Host "API self-restart did not complete within $TimeoutSeconds s. Check logs\api.log." -ForegroundColor Red
    return "failed"
}

function Restart-ViaScheduledTask {
    Write-Host "Restarting scheduled task $TaskName ..." -ForegroundColor Cyan
    try {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction Stop
    } catch {
        Write-Host "Stop-ScheduledTask failed: $($_.Exception.Message)" -ForegroundColor Yellow
    }
    Start-Sleep -Seconds 2

    # Task Scheduler normally kills the whole tree; clear any uvicorn that outlived it.
    $leftovers = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -match 'uvicorn\s+app\.main:app' }
    foreach ($proc in $leftovers) {
        Write-Host "Stopping orphaned uvicorn PID $($proc.ProcessId)" -ForegroundColor Yellow
        try { Stop-Process -Id $proc.ProcessId -Force -ErrorAction Stop } catch { }
    }
    Start-Sleep -Seconds 2

    Write-Host "Starting scheduled task $TaskName ..." -ForegroundColor Cyan
    Start-ScheduledTask -TaskName $TaskName -ErrorAction Stop

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 2
        try {
            $resp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 5
            if ($resp.StatusCode -eq 200) {
                $body = $resp.Content
                Write-Host "API healthy after restart: $body" -ForegroundColor Green
                exit 0
            }
        } catch { }
    }
    Write-Host "API did not become healthy within $TimeoutSeconds s. Check logs\api.log." -ForegroundColor Red
    exit 1
}

if ($ForceElevated) {
    if (-not (Test-IsAdmin)) {
        Write-Host "Requesting elevation (UAC prompt)..." -ForegroundColor Yellow
        $elevatedArgs = @(
            "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", "`"$PSCommandPath`"",
            "-ForceElevated",
            "-TaskName", "`"$TaskName`"",
            "-Port", $Port,
            "-TimeoutSeconds", $TimeoutSeconds
        )
        $proc = Start-Process -FilePath "powershell.exe" -ArgumentList $elevatedArgs -Verb RunAs -Wait -PassThru
        exit $proc.ExitCode
    }
    Restart-ViaScheduledTask
    exit 0
}

$apiResult = Invoke-ApiSelfRestart
if ($apiResult -eq "success") { exit 0 }
if ($apiResult -eq "failed") { exit 1 }

# Fallback: scheduled task restart (elevates only if not already admin).
if (-not (Test-IsAdmin)) {
    Write-Host "Requesting elevation (UAC prompt) for scheduled-task restart..." -ForegroundColor Yellow
    $elevatedArgs = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", "`"$PSCommandPath`"",
        "-ForceElevated",
        "-TaskName", "`"$TaskName`"",
        "-Port", $Port,
        "-TimeoutSeconds", $TimeoutSeconds
    )
    $proc = Start-Process -FilePath "powershell.exe" -ArgumentList $elevatedArgs -Verb RunAs -Wait -PassThru
    exit $proc.ExitCode
}
Restart-ViaScheduledTask
exit 0
