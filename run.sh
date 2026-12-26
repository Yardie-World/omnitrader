#!/usr/bin/env bash
# OmniTrader AI — one-command local launcher (macOS / Linux)
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -x "$root/backend/.venv/bin/python" ]; then
  echo "Creating backend venv and installing dependencies..."
  python3 -m venv "$root/backend/.venv"
  "$root/backend/.venv/bin/python" -m pip install -U pip
  (cd "$root/backend" && .venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt)
fi

if [ ! -d "$root/frontend/node_modules" ]; then
  echo "Installing frontend dependencies..."
  (cd "$root/frontend" && npm install)
fi

echo "Backend: http://localhost:8000/api/docs"
(cd "$root/backend" && PYTHONPATH="$root/backend" .venv/bin/python -m uvicorn app.main:app --reload --port 8000) &
BACKEND_PID=$!

echo "Frontend: http://localhost:5173"
(cd "$root/frontend" && npm run dev) &
FRONTEND_PID=$!

trap "kill $BACKEND_PID $FRONTEND_PID 2>/dev/null || true" EXIT
wait
