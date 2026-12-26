#Requires -Version 5.1
param(
    [string]$BindHost = "127.0.0.1",
    [int]   $Port = 8000
)

<#
.SYNOPSIS
  Entry point for the always-on OmniTrader API (Windows scheduled task).

.DESCRIPTION
  Runs the Python supervisor in backend\scripts\supervisor.py. The supervisor
  launches uvicorn, appends its output to logs\api.log (rotating at 5 MB),
  restarts it after any exit, and also health-checks /api/health so a process
  whose accept loop has died (e.g. WinError 64) is killed and restarted even
  if the process is still alive.

  Stop it with: Stop-ScheduledTask -TaskName OmniTrader-API
#>
$ErrorActionPreference = "Continue"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Backend  = Join-Path $RepoRoot "backend"
$Py       = Join-Path $Backend ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

$env:PYTHONPATH = $Backend
Set-Location $Backend

& $Py -m scripts.supervisor --bind-host $BindHost --port $Port
