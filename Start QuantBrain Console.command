#!/bin/zsh

set -euo pipefail

PROJECT_DIR="${0:A:h}"
cd "$PROJECT_DIR"

if [[ ! -f .env ]]; then
  echo "QuantBrain cannot start because .env is missing."
  echo "Create it from .env.example and add your OANDA practice credentials."
  read -r "?Press Return to close..."
  exit 1
fi

set -a
source .env
set +a

CONSOLE_HOST="${QB_CONSOLE_HOST:-127.0.0.1}"
CONSOLE_PORT="${QB_CONSOLE_PORT:-8765}"
CONSOLE_URL="http://${CONSOLE_HOST}:${CONSOLE_PORT}"

echo "Starting QuantBrain Practice Console..."
echo "Account environment: ${OANDA_ENVIRONMENT:-practice}"
echo "Open: $CONSOLE_URL"
echo "Keep this window open. Press Control-C here to stop the console."

EXISTING_STATUS="$(curl --silent --fail --max-time 1 "$CONSOLE_URL/api/status" 2>/dev/null || true)"
if [[ "$EXISTING_STATUS" == *'"practice_only":true'* ]]; then
  echo "The QuantBrain console is already running. Opening it now."
  open "$CONSOLE_URL"
  exit 0
fi

(sleep 1.5; open "$CONSOLE_URL") &
exec python3 -m quantbrain.services.control_console \
  --host "$CONSOLE_HOST" \
  --port "$CONSOLE_PORT"
