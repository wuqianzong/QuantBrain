"""Structured, secret-safe logging for QuantBrain services."""

from __future__ import annotations

import json
import logging
import math
import os
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Mapping


_RESERVED_RECORD_FIELDS = set(logging.makeLogRecord({}).__dict__)
_SENSITIVE_FRAGMENTS = ("authorization", "password", "secret", "token", "api_key", "apikey")
_LOG_CONTEXT: ContextVar[dict[str, Any]] = ContextVar("quantbrain_log_context", default={})
_STATIC_LOG_CONTEXT: dict[str, Any] = {}


class JsonLogFormatter(logging.Formatter):
    """Emit one machine-readable JSON object per log record."""

    def format(self, record: logging.LogRecord) -> str:
        event = getattr(record, "event", record.getMessage())
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "event": event,
        }
        payload.update(_sanitize(_STATIC_LOG_CONTEXT))
        message = record.getMessage()
        if message and message != event:
            payload["message"] = message
        context = getattr(record, "context", None)
        if isinstance(context, Mapping):
            payload.update(_sanitize(dict(context)))
        for key, value in record.__dict__.items():
            if key not in _RESERVED_RECORD_FIELDS and key not in {"event", "context"}:
                payload[key] = _sanitize(value, key)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=_json_default, separators=(",", ":"), sort_keys=True)


def configure_logging(
    *,
    log_dir: str | Path = "logs",
    level: str = "INFO",
    console: bool = True,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 10,
) -> Path:
    """Configure console output plus a rotating ``quantbrain.jsonl`` file."""

    directory = Path(log_dir).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / "quantbrain.jsonl"
    numeric_level = getattr(logging, level.upper(), None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"invalid log level: {level}")

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(numeric_level)

    formatter = JsonLogFormatter()
    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        root.addHandler(console_handler)
    return log_path


def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    exc_info: bool = False,
    **context: Any,
) -> None:
    merged_context = {**_LOG_CONTEXT.get(), **context}
    logger.log(
        level,
        event,
        extra={"event": event, "context": merged_context},
        exc_info=exc_info,
    )


def set_log_context(**context: Any) -> Token[dict[str, Any]]:
    """Add fields inherited by every log event in the current execution context."""

    return _LOG_CONTEXT.set({**_LOG_CONTEXT.get(), **context})


def reset_log_context(token: Token[dict[str, Any]]) -> None:
    _LOG_CONTEXT.reset(token)


def set_static_log_context(**context: Any) -> None:
    """Add process-wide fields to records emitted from every worker thread."""

    _STATIC_LOG_CONTEXT.clear()
    _STATIC_LOG_CONTEXT.update(context)


def logging_settings_from_environment() -> dict[str, Any]:
    return {
        "log_dir": os.getenv("QB_LOG_DIR", "logs"),
        "level": os.getenv("QB_LOG_LEVEL", "INFO"),
        "console": os.getenv("QB_LOG_CONSOLE", "true").strip().lower()
        not in {"0", "false", "no", "off"},
        "max_bytes": int(os.getenv("QB_LOG_MAX_BYTES", str(10 * 1024 * 1024))),
        "backup_count": int(os.getenv("QB_LOG_BACKUP_COUNT", "10")),
    }


def _sanitize(value: Any, key: str = "") -> Any:
    lowered = key.lower()
    if any(fragment in lowered for fragment in _SENSITIVE_FRAGMENTS):
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {str(item_key): _sanitize(item_value, str(item_key)) for item_key, item_value in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _json_default(value: Any) -> Any:
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    return repr(value)
