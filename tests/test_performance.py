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

    def test_forward_ledger_links_entry_and_close_to_pair_profile_parameters(self) -> None:
        class ForwardBroker:
            name = "oanda"

            def get_account_summary(self):
                return {
                    "currency": "USD",
                    "balance": "10005",
                    "NAV": "10005",
                    "lastTransactionID": "12",
                    "openTradeCount": 0,
                }

            def get_transactions_since(self, transaction_id):
                self.since_id = transaction_id
                return {
                    "lastTransactionID": "12",
                    "transactions": [
                        {
                            "id": "11",
                            "type": "ORDER_FILL",
                            "time": "2026-01-01T00:00:00Z",
                            "clientOrderID": "qb-rbt-usdjpy-p2-202601010000",
                            "instrument": "USD_JPY",
                            "units": "-1000",
                            "price": "156.01",
                            "tradeOpened": {
                                "tradeID": "21",
                                "units": "-1000",
                                "price": "156.01",
                            },
                        },
                        {
                            "id": "12",
                            "type": "ORDER_FILL",
                            "time": "2026-01-02T00:00:00Z",
                            "instrument": "USD_JPY",
                            "price": "155.00",
                            "pl": "6.50",
                            "financing": "-0.25",
                            "tradesClosed": [
                                {"tradeID": "21", "realizedPL": "6.50", "price": "155.00"}
                            ],
                        },
                    ],
                }

        with tempfile.TemporaryDirectory() as directory:
            log_path = configure_logging(log_dir=directory, console=False)
            ledger_path = Path(directory) / "forward.jsonl"
            broker = ForwardBroker()
            monitor = OandaPerformanceMonitor(
                broker,
                state_path=Path(directory) / "state.json",
                ledger_path=ledger_path,
                account_key="account-abc",
                instance_id="demo",
                environment="practice",
                bootstrap_transaction_id="1",
            )
            context = {
                "control_revision": 7,
                "parameter_hash": "frozen-hash",
                "pair_profiles": {
                    "USD_JPY": {
                        "profile_2": {
                            "enabled": True,
                            "parameters": {"units": 1000, "exit_threshold_scale": 1.0},
                        }
                    }
                },
            }
            monitor.register_actions(
                [
                    {
                        "kind": "ENTRY",
                        "instrument": "USD_JPY",
                        "profile": 2,
                        "side": "SELL",
                        "client_order_id": "qb-rbt-usdjpy-p2-202601010000",
                        "signal_price": 156.00,
                        "signal_stop_distance": 1.5,
                        "signal_target_distance": 3.0,
                    }
                ],
                context,
            )
            monitor.capture(force=True, strategy_context=context)
            for handler in logging.getLogger().handlers:
                handler.flush()
            ledger = [json.loads(line) for line in ledger_path.read_text().splitlines()]
            records = [
                item for item in ledger if item["event"] == "performance.transaction.recorded"
            ]
            state = json.loads((Path(directory) / "state.json").read_text())

        self.assertEqual(broker.since_id, "1")
        self.assertEqual(records[0]["profile"], 2)
        self.assertEqual(records[0]["instance_id"], "demo")
        self.assertEqual(records[0]["environment"], "practice")
        self.assertEqual(records[0]["side"], "SELL")
        self.assertEqual(records[0]["entry_time"], "2026-01-01T00:00:00Z")
        self.assertEqual(records[0]["entry_price"], 156.01)
        self.assertAlmostEqual(records[0]["slippage_price"], -0.01)
        self.assertEqual(records[1]["profile"], 2)
        self.assertEqual(records[1]["entry_client_order_id"], records[0]["client_order_id"])
        self.assertEqual(records[1]["parameter_hash"], "frozen-hash")
        self.assertEqual(records[1]["parameter_snapshot"]["parameters"]["units"], 1000)
        self.assertEqual(records[1]["net_after_costs"], 6.25)
        self.assertEqual(state["last_transaction_id"], "12")
        self.assertEqual(state["trade_contexts"], {})


if __name__ == "__main__":
    unittest.main()
