"""Start one QuantBrain console instance the same way on macOS and Windows.

    python -m quantbrain.services.console_launcher demo
    python -m quantbrain.services.console_launcher live --supervise --no-browser

The launcher loads the instance's env file, refuses to start a second copy, opens
the browser, and runs the console. ``--supervise`` restarts the console after a
crash or a failed start, which is how an always-on host runs it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Mapping, MutableMapping, Sequence

PROJECT_DIR = Path(__file__).resolve().parents[2]

@dataclass(frozen=True)
class InstanceSpec:
    environment: str
    env_files: tuple[str, ...]
    missing_hint: str
    defaults: Mapping[str, str]


INSTANCES: dict[str, InstanceSpec] = {
    "demo": InstanceSpec(
        environment="practice",
        env_files=(".env.demo", ".env"),
        missing_hint="Create .env.demo from config/quantbrain-demo.env.example.",
        defaults={
            "QB_INSTANCE_ID": "demo",
            "QB_CONSOLE_HOST": "127.0.0.1",
            "QB_CONSOLE_PORT": "8765",
        },
    ),
    "live": InstanceSpec(
        environment="live",
        env_files=(".env.live",),
        missing_hint=(
            "Copy config/quantbrain-live.env.example to .env.live, "
            "then add the live credentials."
        ),
        defaults={
            "QB_INSTANCE_ID": "live",
            "QB_CONSOLE_HOST": "127.0.0.1",
            "QB_CONSOLE_PORT": "8766",
            "QB_RUNTIME_DIR": "runtime/live",
            "QB_LOG_DIR": "runtime/live",
        },
    ),
}

RESTART_MIN_SECONDS = 10.0
RESTART_MAX_SECONDS = 300.0
HEALTHY_RUN_SECONDS = 600.0


def parse_env_file(path: Path) -> dict[str, str]:
    """Read ``KEY=VALUE`` lines the way the macOS launchers ``source`` them."""

    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key.isidentifier():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[key] = value
    return values


def prepare_environment(
    instance: str,
    project_dir: Path = PROJECT_DIR,
    environ: MutableMapping[str, str] = os.environ,
) -> Path:
    """Load the instance env file into ``environ`` and apply its fixed settings."""

    spec = INSTANCES[instance]
    env_file = next(
        (project_dir / name for name in spec.env_files if (project_dir / name).is_file()),
        None,
    )
    if env_file is None:
        raise FileNotFoundError(
            f"QuantBrain {instance} cannot start because "
            f"{' and '.join(spec.env_files)} "
            f"{'is' if len(spec.env_files) == 1 else 'are'} missing. "
            f"{spec.missing_hint}"
        )
    environ.update(parse_env_file(env_file))
    environ["OANDA_ENVIRONMENT"] = spec.environment
    # The foreground console is an operational display for both instances.
    # File logging remains enabled independently.
    environ["QB_LOG_CONSOLE"] = "true"
    for key, value in spec.defaults.items():
        if not environ.get(key, "").strip():
            environ[key] = value
    return env_file


def console_url(environ: Mapping[str, str] = os.environ) -> str:
    return f"http://{environ['QB_CONSOLE_HOST']}:{environ['QB_CONSOLE_PORT']}"


def running_environment(url: str) -> str | None:
    """Return the environment of a console already answering at ``url``.

    Returns ``None`` when nothing answers, and ``"unknown"`` when something else
    holds the port.
    """

    payload: object | None = None
    for endpoint, timeout in (("/api/identity", 2), ("/api/status", 10)):
        try:
            with urllib.request.urlopen(f"{url}{endpoint}", timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            if endpoint == "/api/identity" and exc.code == 404:
                continue
            return "unknown"
        except (urllib.error.URLError, OSError):
            if endpoint == "/api/identity":
                continue
            return None
        except ValueError:
            return "unknown"
    instance = payload.get("instance") if isinstance(payload, dict) else None
    if isinstance(instance, dict) and isinstance(instance.get("environment"), str):
        return instance["environment"]
    return "unknown"


def _say(message: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)


def _run_console(host: str, port: str) -> int:
    from quantbrain.services import control_console

    return control_console.main(["--host", host, "--port", port])


def supervise(host: str, port: str) -> int:
    """Run the console, restarting it after a crash until Control-C."""

    delay = RESTART_MIN_SECONDS
    while True:
        started = time.monotonic()
        try:
            code = _run_console(host, port)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:  # noqa: BLE001 - keep an always-on host alive
            code = 1
            _say(f"Console crashed: {type(exc).__name__}: {exc}")
        if code == 0:
            return 0
        if time.monotonic() - started >= HEALTHY_RUN_SECONDS:
            delay = RESTART_MIN_SECONDS
        _say(f"Console exited with code {code}. Restarting in {delay:.0f} seconds.")
        try:
            time.sleep(delay)
        except KeyboardInterrupt:
            return 0
        delay = min(delay * 2, RESTART_MAX_SECONDS)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("instance", choices=sorted(INSTANCES))
    parser.add_argument(
        "--supervise",
        action="store_true",
        help="restart the console after a crash (for an always-on host)",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open the console page"
    )
    args = parser.parse_args(argv)

    os.chdir(PROJECT_DIR)
    if str(PROJECT_DIR) not in sys.path:
        sys.path.insert(0, str(PROJECT_DIR))
    try:
        prepare_environment(args.instance)
    except FileNotFoundError as exc:
        print(exc)
        return 1

    environment = os.environ["OANDA_ENVIRONMENT"]
    url = console_url()
    label = "DEMO" if args.instance == "demo" else "LIVE"
    if os.name == "nt":
        os.system(f"title QuantBrain {label}")
    else:
        print(
            f"\033]0;QuantBrain {label} · {os.environ['QB_INSTANCE_ID']} · "
            f"{os.environ['QB_CONSOLE_PORT']}\007",
            end="",
            flush=True,
        )
    print(f"Starting QuantBrain {label} console ({os.environ['QB_INSTANCE_ID']})...")
    print(f"Open: {url}")
    if args.instance == "live":
        print("New entries begin disabled. Protective exits remain active.")
    if not args.supervise:
        print("Keep this window open. Press Control-C here to stop this instance.")

    existing = running_environment(url)
    if existing == environment:
        print(f"The {args.instance} console is already running.")
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    if existing is not None:
        print(
            f"Port {os.environ['QB_CONSOLE_PORT']} is occupied by a different "
            "console instance."
        )
        return 1

    if not args.no_browser:
        opener = threading.Timer(1.5, webbrowser.open, args=(url,))
        opener.daemon = True
        opener.start()

    host, port = os.environ["QB_CONSOLE_HOST"], os.environ["QB_CONSOLE_PORT"]
    if args.supervise:
        return supervise(host, port)
    try:
        return _run_console(host, port)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
