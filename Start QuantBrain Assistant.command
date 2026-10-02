#!/bin/zsh
# macOS launcher for the QuantBrain Telegram assistant. Double-click to start.
# Keep this window open; press Control-C here to stop the assistant.

set -euo pipefail
PROJECT_DIR="${0:A:h}"
cd "$PROJECT_DIR"

PYTHON=""
for candidate in "$PROJECT_DIR/.venv/bin/python" "$HOME/miniconda3/envs/QuantBrain/bin/python" \
                 "$HOME/anaconda3/envs/QuantBrain/bin/python" "$(command -v python3 || true)"; do
  if [[ -n "$candidate" && -x "$candidate" ]]; then PYTHON="$candidate"; break; fi
done
if [[ -z "$PYTHON" ]]; then
  echo "Python was not found. Install it or create the QuantBrain conda environment."
  read -r "?Press Return to close..."
  exit 1
fi

if [[ ! -f agent/assistant/.gemini_keys ]]; then
  echo "agent/assistant/.gemini_keys is missing (one Gemini API key per line)."
  read -r "?Press Return to close..."
  exit 1
fi

echo "Starting the QuantBrain Telegram assistant..."
echo "Message @QuantBrainAlertBot in Telegram to talk to it."
echo "Keep this window open. Press Control-C here to stop it."
"$PYTHON" -m agent.assistant quota || true
if ! "$PYTHON" -m agent.assistant run; then
  echo
  echo "The assistant stopped. If it says another assistant is already running, it is fine:"
  echo "only one copy can run at a time."
  read -r "?Press Return to close..."
fi
