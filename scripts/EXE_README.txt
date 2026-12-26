OmniTrader AI - Desktop Executable
==================================

OmniTrader.exe is the complete system in one file: FastAPI API, WebSocket,
trading engines, Telegram watcher and the built React dashboard. It needs no
Python installation.

QUICK START
-----------
1. Keep OmniTrader.exe and the .env file together in this folder.
2. Double-click OmniTrader.exe.
   - A console window opens and shows server logs.
   - The dashboard opens in your default browser at http://127.0.0.1:8000/
   - Press Ctrl+C in the console (or close the window) to stop it.
3. If OmniTrader is already running (for example the always-on Windows task),
   double-clicking simply opens the browser to the running instance and exits.

WHAT IT NEEDS
-------------
- The PostgreSQL service used by backend\.env (DATABASE_URL) must be running.
  If you point DATABASE_URL at SQLite instead, no database service is needed.
- Internet access for live market data, LLM providers and Telegram.
- The .env file is copied next to the exe during the build. It contains your
  API keys, database password and Telegram bot token - keep it private and do
  not share this folder.

FILES IT CREATES
----------------
data\cache, data\logs and data\models are created next to the exe on first
start. Configuration is always read from the .env file in the same folder as
OmniTrader.exe (environment variables override it).

OPTIONS
-------
  OmniTrader.exe --port 8000          Port to listen on (default 8000)
  OmniTrader.exe --host 127.0.0.1     Bind address (use 0.0.0.0 for LAN access)
  OmniTrader.exe --no-browser         Do not open the browser automatically
  OmniTrader.exe --no-pause           Never wait for Enter after a fatal error

Environment variables OMNITRADER_PORT, OMNITRADER_HOST and
OMNITRADER_NO_BROWSER work as defaults too.

SAFETY LOCKS
------------
The executable ships with the same paper-only safety defaults: BROKER=paper,
PAPER_ONLY=True, LIVE_TRADING_ENABLED=False, EXECUTION_DRY_RUN=True.

REBUILD
-------
From the repository root:
  powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
