param([switch]$Once)
$ErrorActionPreference = "Continue"
$side = Split-Path -Parent $MyInvocation.MyCommand.Path
$logs = Join-Path $side "logs"
New-Item -ItemType Directory -Path $logs -Force | Out-Null
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"

function Test-Http([string]$url) {
  try { $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3; return $r.StatusCode -eq 200 } catch { return $false }
}

function Get-PortOwner([int]$port) {
  try { return [int](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess } catch { return 0 }
}

function Ensure-Svc([string]$name, [string]$exe, [string[]]$argList, [string]$cwd, [string]$healthUrl, [int]$port) {
  $pidFile = Join-Path $logs "$name.pid"
  if (Test-Http $healthUrl) {
    $owner = Get-PortOwner $port
    if ($owner -gt 0 -and (Test-Path $pidFile)) {
      $recorded = [int](Get-Content $pidFile -ErrorAction SilentlyContinue)
      if ($recorded -ne $owner) { Set-Content -Path $pidFile -Value $owner }
    }
    return
  }
  # A previous instance may still be starting (OpenBB cold start can take ~1 min).
  if (Test-Path $pidFile) {
    $old = [int](Get-Content $pidFile -ErrorAction SilentlyContinue)
    if ($old -and (Get-Process -Id $old -ErrorAction SilentlyContinue)) { return }
  }
  try {
    $p = Start-Process -FilePath $exe -ArgumentList $argList -WorkingDirectory $cwd -PassThru `
      -RedirectStandardOutput (Join-Path $logs "$name-out.log") `
      -RedirectStandardError (Join-Path $logs "$name-err.log") -WindowStyle Hidden
    Set-Content -Path $pidFile -Value $p.Id
    Add-Content -Path (Join-Path $logs "supervisor.log") -Value ("{0} started {1} pid={2}" -f (Get-Date -Format o), $name, $p.Id)
  } catch {
    Add-Content -Path (Join-Path $logs "supervisor.log") -Value ("{0} failed {1}: {2}" -f (Get-Date -Format o), $name, $_.Exception.Message)
  }
}

$openbb = Join-Path $side "openbb-venv\Scripts\openbb-api.exe"
$kronosPy = Join-Path $side "kronos-venv\Scripts\python.exe"
$kronosScript = Join-Path $side "kronos_service.py"

Add-Content -Path (Join-Path $logs "supervisor.log") -Value ("{0} supervisor up pid={1}" -f (Get-Date -Format o), $PID)

while ($true) {
  Ensure-Svc "openbb" $openbb @("--host", "127.0.0.1", "--port", "6900") $side "http://127.0.0.1:6900/openapi.json" 6900
  Ensure-Svc "kronos" $kronosPy @("`"$kronosScript`"") $side "http://127.0.0.1:6910/health" 6910
  if ($Once) { break }
  Start-Sleep -Seconds 15
}
