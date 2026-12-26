#!/bin/bash
SIDE="/mnt/c/Users/OnlineHacks/Documents/Default Project/omnitrader/agents/sidecars"
PY="$SIDE/engine_sidecar.py"
start_one() {
  name="$1"; pypath="$2"; engine="$3"; port="$4"
  pkill -f "engine_sidecar.py --engine $engine " 2>/dev/null || true
  nohup "$pypath" "$PY" --engine "$engine" --port "$port" > "/tmp/ot-$name.log" 2>&1 < /dev/null &
  echo $! > "/tmp/ot-$name.pid"
  echo "$name pid=$(cat /tmp/ot-$name.pid)"
}
start_one tradingagents "/usr/bin/python3" "tradingagents" 6933
start_one rdagent "$HOME/.local/rdagent-venv/bin/python" "rdagent" 6934
start_one nautilus "$HOME/.local/nautilus-venv/bin/python" "nautilus-trader" 6935
start_one hummingbot "$HOME/.local/hummingbot-venv/bin/python" "hummingbot" 6936
