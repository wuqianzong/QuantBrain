"""Operator notifications: transactions, warnings and security events.

Messages are delivered on a background thread so the trading loop never waits
on, or fails because of, a notification channel. Delivery failures are logged
and dropped. Messages never contain account IDs, API tokens or balances.

Channels (any combination; with none configured, nothing is sent):
  QB_NOTIFY_NTFY_URL          an ntfy topic URL, e.g. https://ntfy.sh/<long-random-topic>
  QB_NOTIFY_NTFY_TOKEN        optional ntfy access token (for protected topics)
  QB_NOTIFY_TELEGRAM_BOT_TOKEN and QB_NOTIFY_TELEGRAM_CHAT_ID
  QB_NOTIFY_WEBHOOK_URL       any URL that accepts a JSON POST
Filtering:
  QB_NOTIFY_CATEGORIES        comma list from transaction,warning,security,info
                              (default: all four)
  QB_NOTIFY_DEDUPE_SECONDS    suppress repeats of the same warning (default 1800)
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from quantbrain.observability import log_event

LOGGER = logging.getLogger(__name__)
CATEGORIES = ("transaction", "warning", "security", "info")
SEVERITY_PRIORITY = {"info": "default", "warning": "high", "critical": "urgent"}


@dataclass(frozen=True)
class Notification:
    category: str
    severity: str
    title: str
    body: str
    dedupe_key: str | None = None


Sender = Callable[[Notification, str], None]


def _post(url: str, data: bytes, headers: Mapping[str, str], timeout: float = 10.0) -> None:
    request = urllib.request.Request(url, data=data, method="POST", headers=dict(headers))
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def ntfy_sender(url: str, token: str | None = None) -> Sender:
    def send(note: Notification, prefix: str) -> None:
        headers = {
            "Title": f"{prefix} {note.title}".encode("ascii", "replace").decode("ascii"),
            "Priority": SEVERITY_PRIORITY.get(note.severity, "default"),
            "Tags": note.category,
            "Content-Type": "text/plain; charset=utf-8",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        _post(url, note.body.encode("utf-8"), headers)

    return send


def telegram_sender(bot_token: str, chat_id: str) -> Sender:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"

    def send(note: Notification, prefix: str) -> None:
        payload = {"chat_id": chat_id, "text": f"{prefix} {note.title}\n{note.body}", "disable_web_page_preview": True}
        _post(url, json.dumps(payload).encode("utf-8"), {"Content-Type": "application/json"})

    return send


def webhook_sender(url: str) -> Sender:
    def send(note: Notification, prefix: str) -> None:
        payload = {"source": prefix, "category": note.category, "severity": note.severity,
                   "title": note.title, "message": note.body}
        _post(url, json.dumps(payload).encode("utf-8"), {"Content-Type": "application/json"})

    return send


@dataclass
class Notifier:
    """Queue notifications and deliver them on a background thread."""

    senders: Sequence[tuple[str, Sender]] = ()
    prefix: str = "[QuantBrain]"
    categories: frozenset[str] = frozenset(CATEGORIES)
    dedupe_seconds: float = 1800.0
    max_queue: int = 200
    clock: Callable[[], float] = time.monotonic
    _queue: "queue.Queue[Notification]" = field(init=False, repr=False)
    _last_sent: dict[str, float] = field(default_factory=dict, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _thread: threading.Thread | None = field(default=None, init=False, repr=False)
    delivered: int = field(default=0, init=False)
    failed: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self._queue = queue.Queue(maxsize=self.max_queue)

    @property
    def enabled(self) -> bool:
        return bool(self.senders)

    @property
    def channel_names(self) -> list[str]:
        return [name for name, _ in self.senders]

    def notify(self, category: str, severity: str, title: str, body: str = "",
               dedupe_key: str | None = None) -> bool:
        """Queue a message. Returns False if it was filtered, deduplicated or dropped."""
        if not self.enabled or category not in self.categories:
            return False
        if dedupe_key is not None:
            with self._lock:
                now = self.clock()
                last = self._last_sent.get(dedupe_key)
                if last is not None and now - last < self.dedupe_seconds:
                    return False
                self._last_sent[dedupe_key] = now
        try:
            self._queue.put_nowait(Notification(category, severity, title, body, dedupe_key))
        except queue.Full:
            log_event(LOGGER, logging.WARNING, "notification.dropped", reason="queue full", title=title)
            return False
        self._ensure_worker()
        return True

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="quantbrain-notifier", daemon=True)
                self._thread.start()

    def _run(self) -> None:
        while True:
            note = self._queue.get()
            for name, sender in self.senders:
                self._deliver(name, sender, note)
            self._queue.task_done()

    def _deliver(self, name: str, sender: Sender, note: Notification) -> None:
        for attempt in range(3):
            try:
                sender(note, self.prefix)
                log_event(LOGGER, logging.INFO, "notification.sent", channel=name,
                          category=note.category, severity=note.severity, title=note.title)
                self.delivered += 1
                return
            except Exception as exc:  # noqa: BLE001 - a channel must never break trading
                error = f"{type(exc).__name__}"
                if attempt < 2:
                    time.sleep(2 ** attempt)
        self.failed += 1
        log_event(LOGGER, logging.WARNING, "notification.failed", channel=name,
                  category=note.category, title=note.title, error_type=error)

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until queued messages are delivered (for tests and the CLI)."""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.05)
        return not self._queue.unfinished_tasks


def notifier_from_environment(instance_id: str, environment: str,
                              environ: Mapping[str, str] = os.environ) -> Notifier:
    senders: list[tuple[str, Sender]] = []
    ntfy = environ.get("QB_NOTIFY_NTFY_URL", "").strip()
    if ntfy:
        senders.append(("ntfy", ntfy_sender(ntfy, environ.get("QB_NOTIFY_NTFY_TOKEN", "").strip() or None)))
    bot, chat = environ.get("QB_NOTIFY_TELEGRAM_BOT_TOKEN", "").strip(), environ.get("QB_NOTIFY_TELEGRAM_CHAT_ID", "").strip()
    if bot and chat:
        senders.append(("telegram", telegram_sender(bot, chat)))
    webhook = environ.get("QB_NOTIFY_WEBHOOK_URL", "").strip()
    if webhook:
        senders.append(("webhook", webhook_sender(webhook)))
    configured = {item.strip() for item in environ.get("QB_NOTIFY_CATEGORIES", "").split(",") if item.strip()}
    categories = frozenset(configured & set(CATEGORIES)) if configured else frozenset(CATEGORIES)
    label = "LIVE" if environment == "live" else "DEMO"
    return Notifier(
        senders=senders,
        prefix=f"[{label} {instance_id}]",
        categories=categories,
        dedupe_seconds=float(environ.get("QB_NOTIFY_DEDUPE_SECONDS", "1800") or 1800),
    )


# --- transaction messages -------------------------------------------------

QUANTBRAIN_CLIENT_PREFIX = "qb-"
_CLOSE_REASONS = {
    "STOP_LOSS_ORDER": "stop-loss hit",
    "TAKE_PROFIT_ORDER": "take-profit hit",
    "TRAILING_STOP_LOSS_ORDER": "trailing stop hit",
    "MARKET_ORDER_TRADE_CLOSE": "closed by exit strategy",
    "MARKET_ORDER_POSITION_CLOSEOUT": "position closed",
    "MARKET_ORDER_MARGIN_CLOSEOUT": "MARGIN CLOSEOUT",
    "MARKET_ORDER_DELAYED_TRADE_CLOSE": "delayed close",
}


def _fmt(value: Any, digits: int = 5) -> str:
    try:
        return f"{float(value):.{digits}f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return "?"


def transaction_notifications(record: Mapping[str, Any], currency: str | None = None) -> list[tuple[str, str, str, str]]:
    """Turn one recorded OANDA transaction into (category, severity, title, body) messages."""
    kind = str(record.get("transaction_type") or "")
    instrument = str(record.get("instrument") or "").replace("_", "/")
    profile = record.get("profile")
    tag = f" P{profile}" if profile in {1, 2} else ""
    cur = f" {currency}" if currency else ""
    messages: list[tuple[str, str, str, str]] = []
    if kind == "ORDER_FILL":
        opened = record.get("trade_opened") or None
        client = str(record.get("client_order_id") or "")
        if opened:
            units = float(opened.get("units") or record.get("units") or 0)
            side = "BUY" if units > 0 else "SELL"
            body = f"{instrument} {side} {abs(units):g} units @ {_fmt(opened.get('price') or record.get('price'))}"
            if client.startswith(QUANTBRAIN_CLIENT_PREFIX):
                messages.append(("transaction", "info", f"Opened {instrument}{tag} {side}", body))
            else:
                messages.append(("security", "critical", "Trade opened NOT by QuantBrain",
                                 body + ". If you did not place it yourself, check your OANDA token and account now."))
        for item in record.get("trades_closed") or []:
            pl = float(item.get("realized_pl") or 0)
            reason = _CLOSE_REASONS.get(str(record.get("reason") or ""), str(record.get("reason") or "closed").lower())
            severity = "critical" if "MARGIN" in reason else "info"
            messages.append(("transaction", severity, f"Closed {instrument}{tag} {pl:+.2f}{cur}",
                             f"Trade {item.get('trade_id')} {reason} @ {_fmt(record.get('price'))}, P/L {pl:+.2f}{cur}"))
        reduced = record.get("trade_reduced")
        if reduced:
            pl = float(reduced.get("realized_pl") or 0)
            messages.append(("transaction", "info", f"Reduced {instrument}{tag} {pl:+.2f}{cur}",
                             f"Trade {reduced.get('trade_id')} partly closed @ {_fmt(record.get('price'))}, P/L {pl:+.2f}{cur}"))
    elif kind.endswith("_REJECT"):
        messages.append(("warning", "warning", f"Order rejected {instrument}".strip(),
                         f"{kind}: {record.get('reason') or 'no reason given'}"))
    elif kind == "TRANSFER_FUNDS":
        messages.append(("security", "warning", "Funds transfer on the account",
                         "A deposit, withdrawal or transfer was recorded. Check it was yours."))
    elif kind == "MARGIN_CALL_ENTER":
        messages.append(("warning", "critical", "MARGIN CALL", "The account entered margin call."))
    return messages



# --- strategy actions: orders placed and stop-loss / take-profit changes ------

def action_notifications(action: Mapping[str, Any]) -> list[tuple[str, str, str, str]]:
    """Messages for an ENTRY or PENDING_CANCEL action from a strategy cycle."""
    kind = action.get("kind")
    instrument = str(action.get("instrument") or "").replace("_", "/")
    profile = action.get("profile")
    tag = f" P{profile}" if profile in {1, 2} else ""
    if kind == "ENTRY":
        side, order_type = action.get("side"), action.get("order_type")
        units = action.get("units")
        price = action.get("requested_price") if order_type == "LIMIT" else action.get("signal_price")
        body = (f"{f'{float(units):g} units ' if units else ''}"
                f"{'limit @ ' if order_type == 'LIMIT' else '~'}{_fmt(price)}, "
                f"SL {_fmt(action.get('stop_loss'))}, TP {_fmt(action.get('take_profit'))}")
        if action.get("execution_block_reason"):
            return [("warning", "warning", f"Entry BLOCKED {instrument}{tag} {side}",
                     f"{body}. Blocked by safeguard: {action.get('execution_block_reason')}")]
        if action.get("dry_run"):
            return [("info", "info", f"Entry signal {instrument}{tag} {side} (not placed)",
                     f"{body}. New entries are disabled, so no order was sent.")]
        if action.get("accepted") is False:
            return [("warning", "warning", f"Order REJECTED {instrument}{tag} {side}", body)]
        return [("transaction", "info", f"Order placed {instrument}{tag} {side} {order_type}", body)]
    if kind == "PENDING_CANCEL" and not action.get("dry_run"):
        return [("transaction", "info", f"Pending order cancelled {instrument}{tag}",
                 f"Order {action.get('order_id')} cancelled (profile entries disabled).")]
    return []


def exit_update_message(action: Mapping[str, Any], previous: Mapping[str, Any] | None) -> tuple[str, str]:
    """Title and body for a stop-loss / take-profit change, showing old -> new levels."""
    instrument = str(action.get("instrument") or "").replace("_", "/")

    def level(name: str) -> str:
        new = _fmt(action.get(name))
        old = _fmt(previous.get(name)) if previous else None
        if old is None:
            return new
        return f"{new} (unchanged)" if old == new else f"{old} -> {new}"

    title = f"SL/TP updated {instrument} #{action.get('trade_id')} ({action.get('reason')})"
    return title, f"SL {level('stop_loss')}, TP {level('take_profit')}"


# --- command line: test the channels and find the Telegram chat ID ----------

def _telegram_chat_ids(bot_token: str) -> list[tuple[str, str]]:
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    with urllib.request.urlopen(url, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    chats: dict[str, str] = {}
    for update in payload.get("result", []):
        chat = (update.get("message") or update.get("my_chat_member") or {}).get("chat") or {}
        if chat.get("id") is not None:
            chats[str(chat["id"])] = chat.get("username") or chat.get("title") or chat.get("first_name") or ""
    return list(chats.items())


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    from quantbrain.services.console_launcher import prepare_environment

    parser = argparse.ArgumentParser(description="Test QuantBrain notification channels.")
    parser.add_argument("command", choices=["test", "telegram-chat-id"])
    parser.add_argument("instance", choices=["demo", "live"])
    args = parser.parse_args(argv)
    prepare_environment(args.instance)
    if args.command == "telegram-chat-id":
        token = os.environ.get("QB_NOTIFY_TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            print("Set QB_NOTIFY_TELEGRAM_BOT_TOKEN in the env file first.")
            return 1
        chats = _telegram_chat_ids(token)
        if not chats:
            print("No chats found. Open your bot in Telegram, send it any message, then run this again.")
            return 1
        for chat_id, name in chats:
            print(f"QB_NOTIFY_TELEGRAM_CHAT_ID={chat_id}    ({name})")
        return 0
    notifier = notifier_from_environment(os.environ.get("QB_INSTANCE_ID", args.instance), os.environ["OANDA_ENVIRONMENT"])
    if not notifier.enabled:
        print("No notification channel is configured in the env file.")
        return 1
    notifier.notify("info", "info", "Test message", "QuantBrain can reach you on this channel.")
    finished = notifier.flush(timeout=30)
    if not finished:
        print("Still sending after 30 seconds; check the network.")
        return 1
    if notifier.failed:
        print(f"Delivered on {notifier.delivered} channel(s), FAILED on {notifier.failed}. "
              "Check the bot token, chat ID or URL in the env file.")
        return 1
    print(f"Test message delivered via {', '.join(notifier.channel_names)}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
