param([switch]$Restart)
$ErrorActionPreference = "Continue"
$side = Split-Path -Parent $MyInvocation.MyCommand.Path
$logs = Join-Path $side "logs"
New-Item -ItemType Directory -Path $logs -Force | Out-Null
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"

function Test-Http([string]$url) {
  try { $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2; return $r.StatusCode -eq 200 } catch { return $false }
}
function Stop-PidFile([string]$file) {
  if (Test-Path $file) {
    $old = [int](Get-Content $file -ErrorAction SilentlyContinue)
    if ($old) { & taskkill /PID $old /T /F 2>$null | Out-Null }
  }
}
function Start-Svc([string]$name, [string]$exe, [string[]]$argList, [string]$cwd, [string]$healthUrl) {
  $pidFile = Join-Path $logs "$name.pid"
  if (-not $Restart -and (Test-Http $healthUrl)) { Write-Output "$name already healthy"; return }
  if ($Restart) { Stop-PidFile $pidFile; Start-Sleep -Seconds 1 }
  $p = Start-Process -FilePath $exe -ArgumentList $argList -WorkingDirectory $cwd -PassThru -RedirectStandardOutput (Join-Path $logs "$name-out.log") -RedirectStandardError (Join-Path $logs "$name-err.log") -WindowStyle Hidden
  Set-Content -Path $pidFile -Value $p.Id
  Write-Output "$name started pid=$($p.Id)"
}

# --- Windows sidecars ---
Start-Svc "openbb" (Join-Path $side "openbb-venv\Scripts\openbb-api.exe") @("--host","127.0.0.1","--port","6900") $side "http://127.0.0.1:6900/openapi.json"
$kronosPy = Join-Path $side "kronos-venv\Scripts\python.exe"
Start-Svc "kronos" $kronosPy @("`"$(Join-Path $side 'kronos_service.py')`"") $side "http://127.0.0.1:6910/health"
$dsaRepo = Join-Path (Split-Path -Parent $side) "upstream\daily_stock_analysis"
Start-Svc "dsa" (Join-Path $side "dsa-venv\Scripts\python.exe") @("-m","uvicorn","server:app","--host","127.0.0.1","--port","6920") $dsaRepo "http://127.0.0.1:6920/"

$engineScript = Join-Path $side "engine_sidecar.py"
Start-Svc "qlib" (Join-Path $side "qlib-venv\Scripts\python.exe") @("`"$engineScript`"","--engine","qlib","--port","6930") $side "http://127.0.0.1:6930/health"
Start-Svc "freqtrade" (Join-Path $side "freqtrade-venv\Scripts\python.exe") @("`"$engineScript`"","--engine","freqtrade","--port","6931") $side "http://127.0.0.1:6931/health"
Start-Svc "aihf" (Join-Path $side "aihf-venv\Scripts\python.exe") @("`"$engineScript`"","--engine","ai-hedge-fund","--port","6932") $side "http://127.0.0.1:6932/health"

# --- WSL Linux sidecars (TradingAgents, RD-Agent, NautilusTrader, Hummingbot) ---
$wslScript = "/mnt/c/" + ((Join-Path $side "start_wsl_sidecars.sh") -replace "\\","/").Substring(3)
& wsl.exe -d Ubuntu -- bash $wslScript
Write-Output "WSL sidecars started (ports 6933-6936)"
