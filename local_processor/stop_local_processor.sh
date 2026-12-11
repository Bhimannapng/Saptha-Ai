#!/usr/bin/env bash
set -euo pipefail

PID_FILE="$HOME/.saptha-local/processor.pid"
SESSION_FILE="$HOME/.saptha-local/session.json"

if [[ ! -f "$PID_FILE" ]]; then
  echo "Saptha Local Processor is not running."
  exit 0
fi

PID="$(cat "$PID_FILE" || true)"
if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
  kill "$PID"
  sleep 0.5
  if kill -0 "$PID" 2>/dev/null; then
    kill -9 "$PID"
  fi
  echo "Stopped Saptha Local Processor (PID $PID)."
else
  echo "Process $PID was already stopped."
fi

rm -f "$PID_FILE" "$SESSION_FILE"
