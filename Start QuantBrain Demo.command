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
CONSOLE_URL="http://${QB_CONSOLE_HOST}:${QB_CONSOLE_PORT}"

echo "Starting QuantBrain DEMO console (${QB_INSTANCE_ID})..."
echo "Open: $CONSOLE_URL"
echo "Keep this window open. Press Control-C here to stop this instance."

EXISTING_STATUS="$(curl --silent --fail --max-time 1 "$CONSOLE_URL/api/status" 2>/dev/null || true)"
if [[ "$EXISTING_STATUS" == *'"environment":"practice"'* ]]; then
  echo "The demo console is already running. Opening it now."
  open "$CONSOLE_URL"
  exit 0
fi
if [[ -n "$EXISTING_STATUS" ]]; then
  echo "Port ${QB_CONSOLE_PORT} is occupied by a different console instance."
  exit 1
fi

(sleep 1.5; open "$CONSOLE_URL") &
exec python3 -m quantbrain.services.control_console \
  --host "$QB_CONSOLE_HOST" \
  --port "$QB_CONSOLE_PORT"
