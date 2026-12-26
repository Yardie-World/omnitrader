$side = Split-Path -Parent $MyInvocation.MyCommand.Path
$logs = Join-Path $side "logs"
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"
while ($true) {
  $p = Start-Process -FilePath (Join-Path $side "openbb-venv\Scripts\openbb-api.exe") -ArgumentList @("--host","127.0.0.1","--port","6900") -WorkingDirectory $side -PassThru -RedirectStandardOutput (Join-Path $logs "openbb-out.log") -RedirectStandardError (Join-Path $logs "openbb-err.log") -WindowStyle Hidden
  Set-Content -Path (Join-Path $logs "openbb.pid") -Value $p.Id
  $p.WaitForExit()
  Start-Sleep -Seconds 2
}
