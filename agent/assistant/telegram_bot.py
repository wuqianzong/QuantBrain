"""Telegram long-polling loop for the assistant.

Outbound HTTPS only: the bot asks Telegram for new messages, so no port is
opened on the trading machine. Only the configured chat ID is answered; every
other sender is ignored and logged (enforced here, in code).
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from agent.assistant.llm_pool import ModelCallFailed, PoolExhausted

LOGGER = logging.getLogger("quantbrain.assistant.telegram")
HELP = ("Ask me about the QuantBrain consoles in plain language, for example:\n"
        "- How is live doing today?\n- Any open positions on demo?\n- Last 5 closed trades and P/L\n"
        "- Any warnings in the last hours?\n- Is the strategy drifting?\n"
        "I can only read; I cannot trade or change settings.\n/new starts a fresh conversation.")


def _api(token: str, method: str, params: Mapping[str, Any], timeout: float = 40.0) -> Mapping[str, Any]:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(params).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


@dataclass
class TelegramAssistant:
    token: str
    allowed_chat_id: str
    answer: Callable[[str, str], str]
    reset: Callable[[str], None]
    state_path: Path
    api: Callable[..., Mapping[str, Any]] = _api
    _offset: int = field(default=0, init=False)
    started_at: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        try:
            self._offset = int(json.loads(self.state_path.read_text()).get("offset", 0))
        except (OSError, ValueError):
            self._offset = 0

    def _save_offset(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps({"offset": self._offset}))

    def send(self, chat_id: str, text: str) -> None:
        for start in range(0, max(len(text), 1), 3900):
            self.api(self.token, "sendMessage", {"chat_id": chat_id, "text": text[start:start + 3900],
                                                 "disable_web_page_preview": True})

    def handle(self, update: Mapping[str, Any]) -> None:
        message = update.get("message") or update.get("edited_message")
        if not message or "text" not in message:
            return
        if float(message.get("date", 0)) < self.started_at - 120:
            return  # backlog from before this process started; do not answer stale messages
        chat_id = str(message.get("chat", {}).get("id"))
        if chat_id != str(self.allowed_chat_id):
            LOGGER.warning("ignored message from chat %s", chat_id)
            return
        text = message["text"].strip()
        if text in {"/start", "/help"}:
            self.send(chat_id, HELP)
            return
        if text == "/new":
            self.reset(chat_id)
            self.send(chat_id, "Started a fresh conversation.")
            return
        try:
            self.api(self.token, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
        except (urllib.error.URLError, OSError):
            pass
        try:
            reply = self.answer(text, chat_id)
        except PoolExhausted:
            reply = "All free Gemini quota is used up for today; it resets at midnight Pacific time."
        except ModelCallFailed as error:
            LOGGER.error("model call failed: %s", error)
            reply = "The language model failed to answer just now. Please try again in a minute."
        except Exception as error:  # noqa: BLE001 - never let one message kill the loop
            LOGGER.exception("assistant error")
            reply = f"Sorry, something went wrong ({type(error).__name__})."
        self.send(chat_id, reply)

    def poll_once(self, timeout: int = 30) -> int:
        result = self.api(self.token, "getUpdates", {"offset": self._offset, "timeout": timeout,
                                                     "allowed_updates": ["message", "edited_message"]},
                          timeout=timeout + 10)
        updates = result.get("result", [])
        for update in updates:
            self._offset = max(self._offset, int(update["update_id"]) + 1)
            self._save_offset()
            self.handle(update)
        return len(updates)

    def run_forever(self) -> None:
        LOGGER.info("assistant listening for chat %s", self.allowed_chat_id)
        delay = 5.0
        while True:
            try:
                self.poll_once()
                delay = 5.0
            except KeyboardInterrupt:
                return
            except (urllib.error.URLError, OSError, ValueError) as error:
                LOGGER.warning("telegram polling failed (%s); retrying in %.0fs", type(error).__name__, delay)
                time.sleep(delay)
                delay = min(delay * 2, 300.0)
