from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path

from quantbrain.observability import configure_logging
from quantbrain.performance import OandaPerformanceMonitor


class PerformanceBroker:
    name = "oanda"

    def __init__(self) -> None:
        self.capture_number = 0
        self.since_ids = []

    def get_account_summary(self):
        self.capture_number += 1
        if self.capture_number == 1:
            return {
                "currency": "USD",
                "balance": "10000",
                "NAV": "10000",
                "unrealizedPL": "0",
                "pl": "100",
                "lastTransactionID": "10",
                "openTradeCount": 0,
            }
        return {
            "currency": "USD",
            "balance": "9900",
            "NAV": "9900",
            "unrealizedPL": "0",
            "pl": "0",
            "lastTransactionID": "11",
            "openTradeCount": 0,
        }

    def get_transactions_since(self, transaction_id):
        self.since_ids.append(transaction_id)
        return {
            "lastTransactionID": "11",
            "transactions": [
                {
                    "id": "11",
                    "type": "ORDER_FILL",
                    "time": "2026-01-02T00:00:00Z",
                    "clientOrderID": "qb-p5-signal",
                    "instrument": "EUR_USD",
                    "units": "-1000",
                    "price": "1.12",
                    "pl": "-100",
                    "financing": "-1.25",
                    "commission": "-0.50",
                    "tradesClosed": [{"tradeID": "9", "realizedPL": "-100"}],
                }
            ],
        }


class PerformanceMonitorTests(unittest.TestCase):
    def tearDown(self) -> None:
        root = logging.getLogger()
        for handler in root.handlers:
            handler.close()
        root.handlers.clear()

    def test_tracks_drawdown_and_only_new_transactions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            log_path = configure_logging(log_dir=directory, console=False)
            state_path = Path(directory) / "state.json"
            broker = PerformanceBroker()
            monitor = OandaPerformanceMonitor(broker, state_path=state_path)

            monitor.capture(force=True)
            monitor.capture(force=True)
            for handler in logging.getLogger().handlers:
                handler.flush()
            records = [json.loads(line) for line in Path(log_path).read_text().splitlines()]
            state = json.loads(state_path.read_text())

        self.assertEqual(broker.since_ids, ["10"])
        self.assertEqual(state["last_transaction_id"], "11")
        snapshots = [item for item in records if item["event"] == "performance.account.snapshot"]
        self.assertEqual(snapshots[-1]["nav_drawdown"], 100.0)
        self.assertEqual(snapshots[-1]["nav_drawdown_percent"], 1.0)
        transactions = [item for item in records if item["event"] == "performance.transaction.recorded"]
        self.assertEqual(transactions[0]["realized_pl"], -100.0)
        self.assertEqual(transactions[0]["client_order_id"], "qb-p5-signal")


if __name__ == "__main__":
    unittest.main()
