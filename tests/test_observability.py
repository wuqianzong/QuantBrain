from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path

from quantbrain.brokers.oanda import OandaBroker, OandaConfig
from quantbrain.observability import JsonLogFormatter, configure_logging, log_event
from test_oanda_broker import FakeTransport


class ObservabilityTests(unittest.TestCase):
    def tearDown(self) -> None:
        root = logging.getLogger()
        for handler in root.handlers:
            handler.close()
        root.handlers.clear()

    def test_json_formatter_redacts_nested_secrets(self) -> None:
        record = logging.makeLogRecord(
            {
                "name": "quantbrain.test",
                "levelno": logging.INFO,
                "levelname": "INFO",
                "msg": "test.event",
                "event": "test.event",
                "context": {
                    "api_token": "do-not-log",
                    "nested": {"Authorization": "Bearer do-not-log"},
                    "probability": 0.75,
                },
            }
        )
        result = JsonLogFormatter().format(record)
        payload = json.loads(result)
        self.assertNotIn("do-not-log", result)
        self.assertEqual(payload["api_token"], "[REDACTED]")
        self.assertEqual(payload["probability"], 0.75)

    def test_oanda_logs_hide_token_and_account_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = configure_logging(log_dir=directory, console=False)
            broker = OandaBroker(
                OandaConfig("sensitive-account", "sensitive-token"),
                FakeTransport(),
            )
            broker.get_quote("EUR_USD")
            for handler in logging.getLogger().handlers:
                handler.flush()
            contents = Path(path).read_text(encoding="utf-8")

        self.assertNotIn("sensitive-token", contents)
        self.assertNotIn("sensitive-account", contents)
        events = [json.loads(line)["event"] for line in contents.splitlines()]
        self.assertIn("broker.request.completed", events)
        self.assertIn("market.quote.received", events)

    def test_log_event_writes_correlation_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = configure_logging(log_dir=directory, console=False)
            log_event(
                logging.getLogger("quantbrain.test"),
                logging.INFO,
                "inference.completed",
                cycle_id="cycle-1",
                correlation_id="order-1",
            )
            for handler in logging.getLogger().handlers:
                handler.flush()
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(payload["cycle_id"], "cycle-1")
        self.assertEqual(payload["correlation_id"], "order-1")


if __name__ == "__main__":
    unittest.main()
