#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="$HOME/.saptha-local/processor.pid"
LOG_FILE="$HOME/.saptha-local/processor.log"

mkdir -p "$HOME/.saptha-local"
chmod 700 "$HOME/.saptha-local"

if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "Saptha Local Processor is already running (PID $OLD_PID)."
    if [[ -f "$HOME/.saptha-local/session.json" ]]; then
      "$DIR/.venv/bin/python" -c "import json; print('Current Pairing Token:', json.load(open('$HOME/.saptha-local/session.json'))['pairing_token'])"
    fi
    exit 0
  fi
fi

cd "$DIR"
if [[ ! -x "$DIR/.venv/bin/uvicorn" ]]; then
  echo "ERROR: $DIR/.venv is missing. Run: cd $DIR && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
  exit 1
fi

echo "Starting Saptha AI Local Processor on 127.0.0.1:8765..."
nohup "$DIR/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8765 --workers 1 > "$LOG_FILE" 2>&1 &
NEW_PID=$!
echo "$NEW_PID" > "$PID_FILE"

for _ in {1..20}; do
  if curl -fsS http://127.0.0.1:8765/local/health >/dev/null 2>&1; then
    echo "Running cleanly (PID $NEW_PID). Log: $LOG_FILE"
    "$DIR/.venv/bin/python" -c "import json; print('Pairing Token:', json.load(open('$HOME/.saptha-local/session.json'))['pairing_token'])"
    exit 0
  fi
  sleep 0.5
done

echo "Processor failed to respond on 127.0.0.1:8765. Check $LOG_FILE:"
tail -n 20 "$LOG_FILE" || true
exit 1
