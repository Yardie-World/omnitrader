# Database (PostgreSQL)

OmniTrader runs on SQLite by default (`backend/data/*.db`) and switches to
PostgreSQL purely through `DATABASE_URL`. This guide covers the native Windows
setup and password rotation.

## 1. First-time setup

```powershell
# From the repo root. Prompts once for the postgres superuser password.
powershell -ExecutionPolicy Bypass -File .\scripts\setup_postgres.ps1
```

What it does (idempotent - safe to re-run):

1. Confirms the `postgresql*` service is running.
2. Creates role `omnitrader` and database `omnitrader`, fixes `public` schema
   ownership (required on PostgreSQL 15+).
3. Generates a **40-char cryptographic** application password if none is
   supplied and none already exists in `backend/.env`.
4. Installs `asyncpg` + `psycopg2-binary` into the backend venv.
5. Seeds `backend/.env` from `.env.example` (first run only), then writes
   `DATABASE_URL`, `DB_USER`, `DB_PASSWORD`, `DB_NAME` to `backend/.env`
   (local runs) and `.env` (Docker Compose).
6. Runs `alembic upgrade head`.
7. Connects through the async driver to prove the exact app URL works.

Useful flags:

| Flag | Meaning |
|---|---|
| `-SuperPassword "<pw>"` | Non-interactive superuser password |
| `-AppPassword "<pw>"` | Force a specific app password |
| `-AppUser`, `-AppDb`, `-PgHost`, `-Port` | Override defaults |
| `-SkipDrivers` | Do not touch the venv |
| `-SkipMigrate` | Do not run Alembic |

The application password is written to `backend/.env` and never printed.
`backend/.env` is gitignored.

## 2. Rotating the password

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\rotate_db_password.ps1
```

The script:

1. Reads `DATABASE_URL` / `DB_PASSWORD` from `backend/.env`.
2. Verifies the current password still works.
3. Generates a new 40-char alphanumeric password (CSPRNG).
4. Runs `ALTER ROLE omnitrader PASSWORD ...` **as the app role itself**, so no
   superuser password is needed.
5. Rewrites `DATABASE_URL` and `DB_PASSWORD` in `backend/.env` and `.env`
   atomically (temp file + move).
6. Verifies the new password.
7. Rolls the role back to the old password if step 5 or 6 fails.
8. Restarts the API if it is listening on port 8000 and waits for
   `/api/health` from a **different** process ID (a 200 from the old process is
   not accepted as success). When the always-on task owns the API it restarts
   through the task; otherwise it stops and relaunches `scripts/start_api.ps1`.
9. Appends an audit line to `logs/db-rotation.log` (never the password), e.g.
   `ROTATED user=omnitrader ... restart=ok`.

The restart uses `scripts/start_api.ps1`, which launches uvicorn detached and
appends to `logs/api.log` (rolled to `api.log.1` at 5 MB). If you started the
API some other way and prefer to control it yourself, pass `-NoRestart` and
restart it manually **before** serving new traffic.

If you installed the always-on service ([`docs/DEPLOYMENT.md`](DEPLOYMENT.md)),
the API runs as SYSTEM and a normal user cannot stop it. The script checks the
owner of the listening process and **refuses before changing the password**
(exit code 2), because rotating without a restart leaves the app holding
pre-rotation pool connections that fail on the next new connection. Run it from
an elevated PowerShell, or let the scheduled rotation task handle it. Use
`-CheckOnly` to run that preflight without changing anything:

```powershell
.\scripts\rotate_db_password.ps1 -CheckOnly   # exit 0 = can rotate, 2 = needs elevation
```

Flags:

| Flag | Meaning |
|---|---|
| `-NoRestart` | Leave the API running (it keeps old-password connections) |
| `-CheckOnly` | Preflight only: verify credentials and that the API can be restarted; exits 2 if it cannot |
| `-DryRun` | Print the plan without changing anything |
| `-Length 48` | Password length (default 40) |
| `-InstallTask -EveryDays 30` | Register a Windows scheduled task at 03:30 |
| `-UninstallTask` | Remove the scheduled task |
| `-Quiet` | Silent mode for scheduled runs |
| `-SuperPassword "<pw>"` | Extra rollback path if self-rollback fails |

The scheduled task runs as your Windows user and therefore only fires while you
are logged on (that is deliberate: it keeps the rotation password-free). For a
server, register it under a service account instead, or call the script from
your own scheduler.

### Why alphanumeric?

`DATABASE_URL` is a URI, so `@ : / ? # %` in a password must be percent-encoded.
Restricting the generated password to `A-Z a-z 0-9` removes that whole class of
breakage (and 40 chars is ~238 bits of entropy).

### Zero-downtime caveat

PostgreSQL allows one password per role, so there is no "both passwords valid"
window. Connections already open keep working (authentication happens once),
but **new** connections need the new password. That is why the script restarts
the API by default. If you run multiple API workers or containers, restart all
of them (or use the two-role pattern below).

### Two-role pattern (multi-node, optional)

If you cannot tolerate a restart window, run two roles and switch:

```sql
CREATE ROLE omnitrader_b WITH LOGIN PASSWORD '...';
GRANT omnitrader TO omnitrader_b;   -- inherits privileges
```

Point `DATABASE_URL` at `omnitrader_b`, restart one node at a time, then rotate
`omnitrader_a` and repeat. Most single-host setups do not need this.

## 3. Verify

```powershell
cd backend
$env:PYTHONPATH=(Get-Location).Path
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

```
GET http://localhost:8000/api/health
GET http://localhost:8000/api/settings/capabilities   -> "database": "postgres"
```

## 4. Backup and restore

```powershell
# Logical backup (custom format, compressed)
& "C:\Program Files\PostgreSQL\19\bin\pg_dump.exe" -U omnitrader -h localhost -F c -f omnitrader.dump omnitrader

# Restore into an empty database
& "C:\Program Files\PostgreSQL\19\bin\pg_restore.exe" -U omnitrader -h localhost -d omnitrader --clean --if-exists omnitrader.dump
```

`pg_dump` prompts for the password; use the value in `backend/.env`
(`DB_PASSWORD`) or set `PGPASSWORD` for the single command.

Docker users can use `scripts/backup_db.sh` / `scripts/restore_db.sh`.

## 5. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `password authentication failed` | `.env` password out of sync; re-run `rotate_db_password.ps1 -NoRestart` or edit `backend/.env` |
| API works, new connections fail after rotation | API not restarted; re-run with default restart or restart it manually |
| `asyncpg` will not install | Run `setup_postgres.ps1` - it falls back to `psycopg[binary]` and the `postgresql+psycopg` scheme |
| `permission denied for schema public` | Re-run `setup_postgres.ps1` (it applies `ALTER SCHEMA public OWNER TO omnitrader`) |
| Port 5432 already in use | Do not run Docker Compose Postgres alongside the native service |
| PG 19 is too new for a tool | Everything here is version-agnostic; `alembic`, `asyncpg` and `psql` are verified on 19.0 |

## 6. Security notes

- Passwords are never printed or logged; the rotation log records only
  user/db/host/port/length.
- `backend/.env` and `.env` are gitignored.
- The app role owns only its own database and schema; it is not a superuser.
- Rotate the postgres **superuser** password separately (it is only needed for
  first-time setup).

## 7. Rotating the superuser password

The application never uses the `postgres` superuser; it is only for pgAdmin and
psql administration.

```powershell
# Prompts for the current postgres password, generates a 40-char replacement
powershell -ExecutionPolicy Bypass -File .\scripts\rotate_superuser_password.ps1

# Also print it once (to copy into a password manager)
.\scripts\rotate_superuser_password.ps1 -ShowPassword

# Do not write %APPDATA%\postgresql\pgpass.conf
.\scripts\rotate_superuser_password.ps1 -NoStore
```

It verifies the current password, applies `ALTER ROLE postgres`, verifies the
new one, and rolls back if verification fails. By default the new password is
stored in `%APPDATA%\postgresql\pgpass.conf` with an ACL restricted to your
Windows user, so `psql` and `pg_dump` keep working without prompts. The password
is never logged; it is only printed with `-ShowPassword`.

pgAdmin keeps its own credential store - update the saved password there too.

