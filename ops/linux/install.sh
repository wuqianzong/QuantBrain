#!/usr/bin/env bash
# Install or update QuantBrain as systemd services on Ubuntu (a VPS or WSL2).
# Idempotent: re-run with a newer --ref to deploy an update.
#
#   sudo bash install.sh --ref <git tag or commit> [--repo <url>] [--source-dir <path>] [--run-tests]
#
# Layout:
#   /opt/quantbrain/app        code (read-only to the service)
#   /opt/quantbrain/venv       Python virtual environment
#   /etc/quantbrain/*.env      credentials and settings (root:quantbrain 640)
#   /var/lib/quantbrain/<inst> runtime state and logs (quantbrain 700)
# Services are enabled only for instances whose /etc/quantbrain/<inst>.env exists.
set -euo pipefail

REPO="https://github.com/wuqianzong/QuantBrain.git"
REF=""
SOURCE_DIR=""
RUN_TESTS=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ref) REF="$2"; shift 2 ;;
    --repo) REPO="$2"; shift 2 ;;
    --source-dir) SOURCE_DIR="$2"; shift 2 ;;
    --run-tests) RUN_TESTS=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
[[ -n "$REF" || -n "$SOURCE_DIR" ]] || { echo "give --ref <tag/commit> or --source-dir <path>" >&2; exit 2; }

APP=/opt/quantbrain/app
VENV=/opt/quantbrain/venv

echo "== packages"
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip git curl ca-certificates rsync >/dev/null

echo "== user and directories"
id quantbrain >/dev/null 2>&1 || useradd --system --home-dir /var/lib/quantbrain --shell /usr/sbin/nologin quantbrain
install -d -o root -g root -m 755 /opt/quantbrain
install -d -o root -g quantbrain -m 750 /etc/quantbrain
install -d -o quantbrain -g quantbrain -m 750 /var/lib/quantbrain
for dir in demo live health; do install -d -o quantbrain -g quantbrain -m 700 "/var/lib/quantbrain/$dir"; done

echo "== code"
if [[ -n "$SOURCE_DIR" ]]; then
  rsync -a --delete --exclude '.git' --exclude '.env*' --exclude 'artifacts/' --exclude 'logs/' \
    --exclude 'runtime/' --exclude '__pycache__/' "$SOURCE_DIR/" "$APP/"
else
  [[ -d "$APP/.git" ]] || git clone --quiet "$REPO" "$APP"
  git -C "$APP" fetch --quiet --tags origin
  git -C "$APP" checkout --quiet --detach "$REF"
fi
echo "deployed: $( [[ -d $APP/.git ]] && git -C "$APP" describe --always --tags || echo "$SOURCE_DIR" )"
chown -R root:root "$APP"
find "$APP" -name '.env*' -delete

echo "== python environment"
[[ -x "$VENV/bin/python" ]] || python3 -m venv "$VENV"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet -e "$APP"
if [[ $RUN_TESTS -eq 1 ]]; then
  echo "== tests"
  (cd "$APP" && PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" -m unittest discover -s tests -p "test_*.py")
fi

echo "== services"
install -m 644 "$APP/ops/linux/systemd/quantbrain@.service" /etc/systemd/system/
install -m 644 "$APP/ops/linux/systemd/quantbrain-health.service" /etc/systemd/system/
install -m 644 "$APP/ops/linux/systemd/quantbrain-health.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now quantbrain-health.timer
for inst in demo live; do
  if [[ -f "/etc/quantbrain/$inst.env" ]]; then
    chown root:quantbrain "/etc/quantbrain/$inst.env"; chmod 640 "/etc/quantbrain/$inst.env"
    systemctl enable "quantbrain@$inst" >/dev/null
    systemctl restart "quantbrain@$inst"
    echo "quantbrain@$inst restarted"
  else
    echo "quantbrain@$inst not started: create /etc/quantbrain/$inst.env from $APP/ops/linux/env/$inst.env.example"
  fi
done
echo "done. Check: systemctl status 'quantbrain@*'   logs: journalctl -u quantbrain@live -f"
