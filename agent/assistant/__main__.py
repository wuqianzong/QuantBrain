"""QuantBrain Telegram assistant.

    python -m agent.assistant run          listen on Telegram and answer the operator
    python -m agent.assistant ask "..."    answer one question locally (no Telegram)
    python -m agent.assistant quota        show how many free keys are left per model

Configuration (environment, or agent/assistant/.env):
    ASSISTANT_TELEGRAM_ENV_FILE  file holding QB_NOTIFY_TELEGRAM_BOT_TOKEN and
                                 QB_NOTIFY_TELEGRAM_CHAT_ID (default: .env.live)
    ASSISTANT_GEMINI_KEYS_FILE   one Gemini API key per line (default agent/assistant/.gemini_keys)
    ASSISTANT_MODELS             comma list, tried in order (default gemini-3.5-flash-lite,gemini-3.1-flash-lite)
    ASSISTANT_CONSOLES           e.g. demo=http://127.0.0.1:8765,live=http://127.0.0.1:8766
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
STATE = HERE / "state"


def _env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_file():
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = raw.strip().partition("=")
            if sep and key and not key.startswith("#"):
                values[key.strip()] = value.strip().strip("'\"")
    return values


def _settings() -> dict[str, str]:
    settings = {**_env_file(HERE / ".env"), **{k: v for k, v in os.environ.items() if k.startswith("ASSISTANT_")}}
    telegram_file = Path(settings.get("ASSISTANT_TELEGRAM_ENV_FILE", str(PROJECT / ".env.live")))
    telegram = _env_file(telegram_file)
    settings.setdefault("TELEGRAM_TOKEN", telegram.get("QB_NOTIFY_TELEGRAM_BOT_TOKEN", ""))
    settings.setdefault("TELEGRAM_CHAT_ID", telegram.get("QB_NOTIFY_TELEGRAM_CHAT_ID", ""))
    return settings


class _SingleInstance:
    """Only one assistant may poll Telegram at a time."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = path.open("a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.handle.seek(1 << 20)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SystemExit("another assistant is already running") from error


def build_assistant(settings: dict[str, str]):
    from agent.assistant.agent import Assistant
    from agent.assistant.console_tools import ConsoleTools
    from agent.assistant.llm_pool import GeminiPool

    keys = Path(settings.get("ASSISTANT_GEMINI_KEYS_FILE", str(HERE / ".gemini_keys")))
    models = [m.strip() for m in settings.get("ASSISTANT_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",") if m.strip()]
    consoles = dict(item.split("=", 1) for item in settings.get(
        "ASSISTANT_CONSOLES", "demo=http://127.0.0.1:8765,live=http://127.0.0.1:8766").split(",") if "=" in item)
    pool = GeminiPool.from_key_file(keys, models=models, state_path=STATE / "llm_pool.json")
    return Assistant(model=pool, tools=ConsoleTools(consoles)), pool


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m agent.assistant", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["run", "ask", "quota"])
    parser.add_argument("question", nargs="*")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = _settings()
    assistant, pool = build_assistant(settings)
    if args.command == "quota":
        for model, left in pool.remaining().items():
            print(f"{model}: {left}/{len(pool.keys)} keys with quota left today")
        return 0
    if args.command == "ask":
        print(assistant.answer(" ".join(args.question) or "Give me an overview of both consoles.", "cli"))
        print(f"\n[{pool.last_used}]", file=sys.stderr)
        return 0
    token, chat = settings.get("TELEGRAM_TOKEN"), settings.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("Telegram bot token or chat ID missing (see ASSISTANT_TELEGRAM_ENV_FILE).")
        return 1
    lock = _SingleInstance(STATE / "assistant.lock")  # noqa: F841 - held for the process lifetime
    from agent.assistant.telegram_bot import TelegramAssistant
    TelegramAssistant(token=token, allowed_chat_id=chat, answer=assistant.answer, reset=assistant.reset,
                      state_path=STATE / "telegram_offset.json").run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
