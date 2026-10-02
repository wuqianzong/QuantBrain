"""Health check and alerts for QuantBrain console instances (run by a systemd timer).

Checks each instance's /api/status on localhost and its systemd service, and
sends an alert on a change of state:
  * an instance becomes unreachable for two consecutive checks, or recovers;
  * a service restarts (its start timestamp changes);
  * new-entry execution switches between enabled and disabled. After a live
    restart entries are always disabled by design, so this alert is the
    prompt to re-enable them deliberately in the console;
  * the performance monitor reports an error.

Configuration (environment, usually /etc/quantbrain/health.env on Linux):
  QB_HEALTH_INSTANCES  "demo:8765,live:8766"
  QB_ALERT_WEBHOOK_URL a URL that accepts a POST with a plain-text body (for
                       example an ntfy.sh topic URL). If unset, alerts are only
                       written to the journal.
  QB_HEALTH_STATE      state file (default /var/lib/quantbrain/health/state.json)
  QB_HEALTH_ENV_FILE   optional env file (e.g. .env.live) to read Telegram settings
                       from: QB_NOTIFY_TELEGRAM_BOT_TOKEN, QB_NOTIFY_TELEGRAM_CHAT_ID
                       (these can also be set directly in the environment)
  QB_HEALTH_LOCK_FILES optional "demo=logs/control_console.lock,live=runtime/live/control_console.lock".
                       Restarts are detected from the process ID the console
                       writes into its lock file. This works on Windows and
                       macOS, where systemd is not available; on Linux the
                       systemd start timestamp is used when no lock file is
                       configured.

Runs on Linux (systemd timer), Windows (scheduled task) and macOS.

Alerts never include account IDs, balances or credentials.
"""
from __future__ import annotations

import json
import os
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

INSTANCES = [item.split(":") for item in os.getenv("QB_HEALTH_INSTANCES", "demo:8765,live:8766").split(",") if item]
WEBHOOK = os.getenv("QB_ALERT_WEBHOOK_URL", "").strip()
STATE_PATH = Path(os.getenv("QB_HEALTH_STATE", "/var/lib/quantbrain/health/state.json"))


def _env_file_values(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = raw.strip().partition("=")
            if sep and key.startswith("QB_NOTIFY_TELEGRAM_"):
                values[key.strip()] = value.strip().strip("'\"")
    except OSError:
        pass
    return values


_TELEGRAM = {**_env_file_values(os.getenv("QB_HEALTH_ENV_FILE", "")), **{
    key: value for key, value in os.environ.items() if key.startswith("QB_NOTIFY_TELEGRAM_") and value}}
LOCK_FILES = dict(item.split("=", 1) for item in os.getenv("QB_HEALTH_LOCK_FILES", "").split(",") if "=" in item)


def fetch_status(port: str) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - any failure counts as unreachable
        return None


def service_started(name: str) -> str | None:
    """An identifier that changes whenever the instance restarts."""
    if name in LOCK_FILES:
        try:
            pid = Path(LOCK_FILES[name]).read_text(encoding="utf-8").strip()
            return f"process {pid}" if pid else None
        except OSError:
            return None
    try:
        result = subprocess.run(["systemctl", "show", f"quantbrain@{name}", "-p", "ActiveEnterTimestamp", "--value"],
                                capture_output=True, text=True, timeout=10)
        return result.stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


def alert(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    text = f"QuantBrain {stamp}: {message}"
    print(text, flush=True)
    bot, chat = _TELEGRAM.get("QB_NOTIFY_TELEGRAM_BOT_TOKEN"), _TELEGRAM.get("QB_NOTIFY_TELEGRAM_CHAT_ID")
    if bot and chat:
        try:
            body = json.dumps({"chat_id": chat, "text": text}).encode("utf-8")
            request = urllib.request.Request(f"https://api.telegram.org/bot{bot}/sendMessage", data=body,
                                             method="POST", headers={"Content-Type": "application/json"})
            urllib.request.urlopen(request, timeout=10).read()
        except Exception as exc:  # noqa: BLE001
            print(f"telegram delivery failed: {type(exc).__name__}", flush=True)
    if not WEBHOOK:
        return
    try:
        request = urllib.request.Request(WEBHOOK, data=text.encode("utf-8"), method="POST",
                                         headers={"Content-Type": "text/plain; charset=utf-8", "Title": "QuantBrain"})
        urllib.request.urlopen(request, timeout=10).read()
    except Exception as exc:  # noqa: BLE001
        print(f"alert delivery failed: {type(exc).__name__}", flush=True)


def main() -> None:
    try:
        state = json.loads(STATE_PATH.read_text())
    except Exception:  # noqa: BLE001
        state = {}
    for name, port in INSTANCES:
        previous = state.get(name, {})
        current = dict(previous)
        status = fetch_status(port)
        started = service_started(name)
        if status is None:
            current["failures"] = previous.get("failures", 0) + 1
            if current["failures"] == 2:
                alert(f"{name} console is UNREACHABLE (port {port}). Check its service or scheduled task on the host.")
        else:
            if previous.get("failures", 0) >= 2:
                alert(f"{name} console is reachable again")
            current["failures"] = 0
            environment = status.get("instance", {}).get("environment")
            expected = "live" if name == "live" else "practice"
            if environment and environment != expected:
                alert(f"{name} instance reports environment '{environment}', expected '{expected}'")
            enabled = bool(status.get("safety", {}).get("entry_execution_enabled"))
            if "entries_enabled" in previous and enabled != previous["entries_enabled"]:
                alert(f"{name} new entries are now {'ENABLED' if enabled else 'DISABLED'}"
                      + ("" if enabled else ". Exits and stop management continue. Re-enable in the console when ready."))
            current["entries_enabled"] = enabled
            monitor_ok = bool(status.get("performance_monitor", {}).get("healthy", True))
            if previous.get("monitor_ok", True) and not monitor_ok:
                alert(f"{name} performance monitor reports an error; see the console")
            current["monitor_ok"] = monitor_ok
        if started and previous.get("started") and started != previous["started"]:
            alert(f"{name} console restarted ({started})"
                  + (". Live entries start DISABLED after a restart." if name == "live" else ""))
        if started:
            current["started"] = started
        state[name] = current
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=1))


if __name__ == "__main__":
    main()
