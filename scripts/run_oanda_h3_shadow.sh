#!/bin/zsh
set -eu

PROJECT_ROOT="/Users/bensonwu/Projects/QuantBrain"
PYTHON_BIN="/Users/bensonwu/miniconda3/envs/QuantBrain/bin/python"

cd "$PROJECT_ROOT"
if [[ ! -r "$PROJECT_ROOT/.env" ]]; then
  print -u2 "QuantBrain shadow service requires $PROJECT_ROOT/.env"
  exit 2
fi
if [[ ! -x "$PYTHON_BIN" ]]; then
  print -u2 "QuantBrain Python environment is unavailable: $PYTHON_BIN"
  exit 2
fi

set -a
source "$PROJECT_ROOT/.env"
set +a

exec "$PYTHON_BIN" -m quantbrain.services.oanda_h3_shadow --no-console
