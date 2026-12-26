# Always-on deployment (Windows)

`scripts/install_always_on.ps1` registers OmniTrader AI to start at boot and
restart if it crashes, using Task Scheduler and the SYSTEM account (so it runs
whether or not anyone is logged on).

One process serves the whole application: FastAPI on `/api` and the built React
app from `frontend/dist` on `/`. No Node.js or Nginx is needed at runtime.

## Prerequisites

1. Backend venv exists (`.\run.ps1` creates it on first run).
2. `frontend/dist` exists (`cd frontend; npm run build`).
3. PostgreSQL is set up (`.\scripts\setup_postgres.ps1`) - optional, SQLite works.
4. **An elevated PowerShell** (the installer creates SYSTEM tasks).

## Install

```powershell
# Open PowerShell as Administrator
cd "C:\Users\OnlineHacks\Documents\Default Project\omnitrader"

# Local only (recommended): http://localhost:8000
powershell -ExecutionPolicy Bypass -File .\scripts\install_always_on.ps1

# Or expose on the LAN (adds a Private-profile firewall rule):
.\scripts\install_always_on.ps1 -BindHost 0.0.0.0

# Build the UI first if you have changed the frontend:
.\scripts\install_always_on.ps1 -BuildFrontend
```

What it registers:

| Task | Trigger | Runs as | Purpose |
|---|---|---|---|
| `OmniTrader-API` | At startup | SYSTEM | Runs `scripts\start_api.ps1` → `backend\scripts\supervisor.py`, which restarts uvicorn ~5 s after any exit **and** actively probes `/api/health`, killing/restarting a process that stops answering (for example a zombie accept loop after `WinError 64`). Task Scheduler also restarts the task if the supervisor dies. No execution time limit |
| `OmniTrader-DB-Password-Rotation` | Daily, every N days at 03:30 | SYSTEM | Rotates the Postgres app password, restarts the API task, and verifies a new PID answers `/api/health` |

It also:

- starts the API immediately and waits for `/api/health`;
- disables standby/hibernate on AC power (so a desktop stays up);
- adds the firewall rule only when binding beyond loopback.

## Verify

```powershell
Get-ScheduledTask -TaskName OmniTrader-API | Select-Object TaskName,State
(Get-ScheduledTaskInfo -TaskName OmniTrader-API).LastTaskResult   # 0 = OK
Invoke-RestMethod http://localhost:8000/api/health
Start-Process http://localhost:8000/
```

Logs: `logs\api.log` (rolled to `api.log.1` at 5 MB). Task history:
Task Scheduler -> Task Scheduler Library -> `OmniTrader-API` -> History.

Crash recovery is handled inside `scripts\start_api.ps1`, which runs the Python
supervisor in `backend\scripts\supervisor.py`:

- **Exit recovery:** when uvicorn exits for any reason it is restarted after 5
  seconds (verified by killing the process — the API was healthy again in about
  10 seconds).
- **Health watchdog:** after startup succeeds, `/api/health` is probed every 5
  seconds (3 s timeout). Three consecutive failures (~15–25 s) mark the process
  as hung/zombie, it is force-killed (`taskkill /F /T`) and restarted. Startup
  itself gets a 90 s grace period before a never-healthy process is killed.
  Supervisor events are logged to `logs\api.log` as `=== supervisor ... ===`
  lines. Covered by `backend/tests/test_supervisor.py`.

The rotation task was verified the same way it will run in production: started
as SYSTEM, it rotated the password, restarted the API task (PID changed),
answered `/api/health`, and logged `restart=ok` with task result `0`. A normal
user cannot rotate while the SYSTEM task owns the port - `rotate_db_password.ps1`
detects the process owner and exits with code 2.

The tasks are registered by an administrator and are ACL-restricted: a normal
PowerShell session gets `Access is denied` from `schtasks /Query`. Use an
elevated terminal to inspect or control them.

## Operate

```powershell
Stop-ScheduledTask   -TaskName OmniTrader-API     # stop
Start-ScheduledTask  -TaskName OmniTrader-API     # start
Restart-ScheduledTask -TaskName OmniTrader-API    # restart (or Stop + Start)
```

Task Scheduler also restarts it after a reboot, a crash, or if the task is
ended.

## Uninstall

```powershell
.\scripts\install_always_on.ps1 -Uninstall    # elevated
```

Removes both tasks and the firewall rule. Your `.env`, database and logs stay.

## Exposing beyond localhost

`-BindHost 0.0.0.0` opens port 8000 on private networks. Before exposing it to
the internet:

- Put it behind a TLS reverse proxy (Nginx/Caddy) - the app speaks plain HTTP.
- Keep `PAPER_ONLY=true` and `LIVE_TRADING_ENABLED=false` until you have read
  `docs/SAFETY.md` and completed the pre-live checklist.
- Restrict `CORS_ORIGINS` to your real origin(s).
- Use a VPN (WireGuard/Tailscale) instead of a public port when possible.

## Why SYSTEM instead of a Windows service?

A Windows service needs a service wrapper (NSSM, WinSW) around `python.exe`.
Task Scheduler gives the same boot-time start, crash restart and no-logon
behavior without shipping an extra binary. The app already logs to a file and
handles its own restarts, so the wrapper adds nothing here.

If you outgrow this, run the container stack (`docker compose up -d`) behind a
reverse proxy - it is the better long-term production shape.
