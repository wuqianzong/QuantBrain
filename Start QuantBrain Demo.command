#!/bin/zsh

set -euo pipefail
PROJECT_DIR="${0:A:h}"
cd "$PROJECT_DIR"

ENV_FILE=".env.demo"
[[ -f "$ENV_FILE" ]] || ENV_FILE=".env"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "QuantBrain demo cannot start because .env.demo and .env are missing."
  echo "Create .env.demo from config/quantbrain-demo.env.example."
  read -r "?Press Return to close..."
  exit 1
fi

set -a
source "$ENV_FILE"
set +a
export OANDA_ENVIRONMENT="practice"
export QB_INSTANCE_ID="${QB_INSTANCE_ID:-demo}"
export QB_CONSOLE_HOST="${QB_CONSOLE_HOST:-127.0.0.1}"
export QB_CONSOLE_PORT="${QB_CONSOLE_PORT:-8765}"
export QB_LOG_CONSOLE="true"
CONSOLE_URL="http://${QB_CONSOLE_HOST}:${QB_CONSOLE_PORT}"
LOG_FILE="${QB_LOG_DIR:-logs}/quantbrain.jsonl"

# Keep this window identifiable even when several QuantBrain terminals are open.
printf '\033]0;QuantBrain DEMO · %s · %s\007' "$QB_INSTANCE_ID" "$QB_CONSOLE_PORT"

follow_existing_console() {
  echo
  echo "============================================================"
  echo " QuantBrain DEMO — LIVE BACKEND LOG"
  echo " The trading service is already running in another process."
  echo " This window shows its real-time work from: $LOG_FILE"
  echo " Press Control-C to close this viewer; trading keeps running."
  echo "============================================================"
  echo
  open "$CONSOLE_URL"
  exec tail -n 80 -F "$LOG_FILE"
}

echo "Starting QuantBrain DEMO console (${QB_INSTANCE_ID})..."
echo "Open: $CONSOLE_URL"
echo "This Terminal will continuously display the real backend log."
echo "Keep it open. Press Control-C here to stop this instance."

EXISTING_STATUS="$(curl --silent --fail --max-time 2 "$CONSOLE_URL/api/identity" 2>/dev/null || \
  curl --silent --fail --max-time 10 "$CONSOLE_URL/api/status" 2>/dev/null || true)"
if [[ "$EXISTING_STATUS" == *'"environment":"practice"'* ]]; then
  follow_existing_console
fi
if [[ -n "$EXISTING_STATUS" ]]; then
  echo "Port ${QB_CONSOLE_PORT} is occupied by a different console instance."
  exit 1
fi
RUNTIME_DIR="${QB_RUNTIME_DIR:-${QB_LOG_DIR:-logs}}"
LOCK_FILE="${QB_INSTANCE_LOCK_PATH:-${RUNTIME_DIR}/control_console.lock}"
if [[ -f "$LOCK_FILE" ]] && command -v lsof >/dev/null && lsof "$LOCK_FILE" >/dev/null 2>&1; then
  follow_existing_console
fi

(sleep 1.5; open "$CONSOLE_URL") &
exec python3 -m quantbrain.services.control_console \
  --host "$QB_CONSOLE_HOST" \
  --port "$QB_CONSOLE_PORT"
