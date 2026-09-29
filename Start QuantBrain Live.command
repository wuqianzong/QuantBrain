#!/bin/zsh

set -euo pipefail
PROJECT_DIR="${0:A:h}"
cd "$PROJECT_DIR"

if [[ ! -f .env.live ]]; then
  echo "QuantBrain live cannot start because .env.live is missing."
  echo "Copy config/quantbrain-live.env.example to .env.live, then add the live credentials."
  read -r "?Press Return to close..."
  exit 1
fi

set -a
source .env.live
set +a
export OANDA_ENVIRONMENT="live"
export QB_INSTANCE_ID="${QB_INSTANCE_ID:-live}"
export QB_CONSOLE_HOST="${QB_CONSOLE_HOST:-127.0.0.1}"
export QB_CONSOLE_PORT="${QB_CONSOLE_PORT:-8766}"
export QB_RUNTIME_DIR="${QB_RUNTIME_DIR:-runtime/live}"
export QB_LOG_DIR="${QB_LOG_DIR:-runtime/live}"
CONSOLE_URL="http://${QB_CONSOLE_HOST}:${QB_CONSOLE_PORT}"

echo "Starting QuantBrain LIVE console (${QB_INSTANCE_ID})..."
echo "Open: $CONSOLE_URL"
echo "New entries begin disabled. Protective exits remain active."
echo "Keep this window open. Press Control-C here to stop this instance."

EXISTING_STATUS="$(curl --silent --fail --max-time 1 "$CONSOLE_URL/api/status" 2>/dev/null || true)"
if [[ "$EXISTING_STATUS" == *'"environment":"live"'* ]]; then
  echo "The live console is already running. Opening it now."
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
