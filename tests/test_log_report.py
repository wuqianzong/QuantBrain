from __future__ import annotations

import unittest

from quantbrain.services.log_report import analyze_forward_ledger, analyze_records


class LogReportTests(unittest.TestCase):
    def test_summarizes_decisions_performance_and_errors(self) -> None:
        report = analyze_records(
            [
                {
                    "timestamp": "2026-01-01T00:00:00Z",
                    "level": "INFO",
                    "event": "inference.completed",
                    "verdict": True,
                    "duration_ms": 4,
                },
                {
                    "timestamp": "2026-01-01T00:01:00Z",
                    "level": "INFO",
                    "event": "performance.transaction.recorded",
                    "realized_pl": -10,
                    "financing": -1,
                    "commission": -0.5,
                },
                {
                    "timestamp": "2026-01-01T00:02:00Z",
                    "level": "ERROR",
                    "event": "broker.request.failed",
                },
            ]
        )
        self.assertEqual(report["inference"]["approval_rate"], 1.0)
        self.assertEqual(report["transactions"]["net_after_costs"], -11.5)
        self.assertEqual(report["errors"]["count"], 1)

    def test_forward_ledger_groups_outcomes_by_account_pair_and_profile(self) -> None:
        report = analyze_forward_ledger(
            [
                {
                    "event": "performance.account.snapshot",
                    "timestamp": "2026-01-01T23:55:00Z",
                    "account_key": "account-a",
                    "instance_id": "live",
                    "environment": "live",
                    "currency": "USD",
                    "nav": 10000.0,
                },
                {
                    "event": "performance.account.snapshot",
                    "timestamp": "2026-01-02T00:00:00Z",
                    "account_key": "account-a",
                    "instance_id": "live",
                    "environment": "live",
                    "currency": "USD",
                    "nav": 10006.0,
                    "nav_drawdown_percent": 0.2,
                },
                {
                    "event": "performance.trade.snapshot",
                    "timestamp": "2026-01-01T23:56:00Z",
                    "account_key": "account-a",
                    "instance_id": "live",
                    "environment": "live",
                    "trade_id": "21",
                    "instrument": "USD_JPY",
                    "profile": 2,
                    "strategy_trade": True,
                    "unrealized_pl": -2.0,
                },
                {
                    "event": "performance.trade.snapshot",
                    "timestamp": "2026-01-01T23:59:00Z",
                    "account_key": "account-a",
                    "instance_id": "live",
                    "environment": "live",
                    "trade_id": "21",
                    "instrument": "USD_JPY",
                    "profile": 2,
                    "strategy_trade": True,
                    "unrealized_pl": 8.0,
                },
                {
                    "event": "performance.transaction.recorded",
                    "account_key": "account-a",
                    "instance_id": "live",
                    "environment": "live",
                    "transaction_id": "11",
                    "instrument": "USD_JPY",
                    "profile": 2,
                    "strategy_transaction": True,
                    "trade_opened": {"trade_id": "21"},
                    "slippage_price": 0.01,
                    "parameter_hash": "hash-a",
                },
                {
                    "event": "performance.transaction.recorded",
                    "account_key": "account-a",
                    "instance_id": "live",
                    "environment": "live",
                    "transaction_id": "12",
                    "instrument": "USD_JPY",
                    "profile": 2,
                    "strategy_transaction": True,
                    "trades_closed": [{"trade_id": "21"}],
                    "entry_time": "2026-01-01T00:00:00Z",
                    "transaction_time": "2026-01-02T00:00:00Z",
                    "realized_pl": 7.0,
                    "financing": -0.5,
                    "commission": -0.25,
                    "net_after_costs": 6.25,
                    "parameter_hash": "hash-a",
                },
                # Re-reading an append-only ledger must not double count a transaction.
                {
                    "event": "performance.transaction.recorded",
                    "account_key": "account-a",
                    "instance_id": "live",
                    "environment": "live",
                    "transaction_id": "12",
                    "instrument": "USD_JPY",
                    "profile": 2,
                    "strategy_transaction": True,
                    "trades_closed": [{"trade_id": "21"}],
                    "entry_time": "2026-01-01T00:00:00Z",
                    "transaction_time": "2026-01-02T00:00:00Z",
                    "realized_pl": 7.0,
                    "financing": -0.5,
                    "commission": -0.25,
                    "net_after_costs": 6.25,
                    "parameter_hash": "hash-a",
                },
            ]
        )

        group = report["by_pair_profile"][0]
        self.assertEqual(report["unique_transactions"], 2)
        self.assertEqual(group["instrument"], "USD_JPY")
        self.assertEqual(group["instance_id"], "live")
        self.assertEqual(group["environment"], "live")
        self.assertEqual(group["profile"], 2)
        self.assertEqual(group["resolved_trades"], 1)
        self.assertEqual(group["net_after_costs"], 6.25)
        self.assertEqual(group["average_entry_slippage_price"], 0.01)
        self.assertEqual(group["average_holding_hours"], 24.0)
        self.assertEqual(group["largest_winner"], 6.25)
        self.assertEqual(group["net_without_largest_winner"], 0.0)
        self.assertEqual(group["observed_max_adverse_unrealized_pl"], -2.0)
        self.assertEqual(group["observed_max_favorable_unrealized_pl"], 8.0)
        self.assertEqual(report["open_trade_marks"], 2)
        self.assertEqual(report["coverage"]["account-a"]["maximum_gap_seconds"], 300.0)


if __name__ == "__main__":
    unittest.main()
