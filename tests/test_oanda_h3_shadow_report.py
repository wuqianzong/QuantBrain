from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from quantbrain.services.oanda_h3_shadow_report import (
    _checkpoint_parity,
    _align_coverage_to_audit,
    _coverage_status,
    _historical_research_gate,
    _mark_to_market,
    _metrics,
    _opened_in_window,
    _verify_state_audit,
    cost_trade,
)
from quantbrain.services.oanda_h3_shadow import ShadowStateStore


class OandaH3ShadowReportTests(unittest.TestCase):
    def test_failed_historical_holdout_blocks_research_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "holdout.json"
            path.write_text(
                json.dumps({"status": "FAILED", "success_checks": {"pf": False}}),
                encoding="utf-8",
            )
            result = _historical_research_gate(path)
        self.assertFalse(result["passed"])
        self.assertEqual(result["reason"], "PREREGISTERED_HISTORICAL_HOLDOUT_FAILED")

    def test_passing_historical_holdout_requires_all_checks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "holdout.json"
            path.write_text(
                json.dumps({"status": "PASSED", "success_checks": {"pf": True}}),
                encoding="utf-8",
            )
            result = _historical_research_gate(path)
        self.assertTrue(result["passed"])

    def test_unaudited_coverage_is_excluded(self) -> None:
        coverage = {
            "continuous_since": "2026-01-01T00:00:00Z",
            "last_success_at": "2026-01-02T00:00:00Z",
            "continuous_days": 1.0,
        }
        audit = {"passed": True, "first_observed_at": "2026-01-01T12:00:00Z"}
        result = _align_coverage_to_audit(coverage, audit)
        self.assertEqual(result["continuous_since"], "2026-01-01T12:00:00Z")
        self.assertEqual(result["continuous_days"], 0.5)
        self.assertTrue(result["adjusted_to_audit_start"])

    def test_audit_journal_detects_state_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            store = ShadowStateStore(path)
            state = store.load()
            store.save(state)
            self.assertTrue(_verify_state_audit(path)["passed"])
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["closed_trades"].append({"tampered": True})
            path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
            result = _verify_state_audit(path)
            self.assertFalse(result["passed"])
            self.assertIn("STATE_DOES_NOT_MATCH_AUDIT_HEAD", result["issues"])

    def test_coverage_reset_excludes_old_trades(self) -> None:
        trades = [
            {"opened_at": "2026-01-01T00:00:00Z", "id": "old"},
            {"opened_at": "2026-02-01T00:00:00Z", "id": "current"},
        ]
        result = _opened_in_window(trades, "2026-01-15T00:00:00Z")
        self.assertEqual([item["id"] for item in result], ["current"])

    def test_forward_time_requires_fresh_continuous_cycles(self) -> None:
        state = {
            "monitor": {
                "continuous_since": "2026-01-01T00:00:00Z",
                "last_success_at": "2026-01-02T00:00:00Z",
                "maximum_allowed_gap_seconds": 900.0,
                "cycle_count": 289,
                "coverage_interruptions": [],
            }
        }
        current = _coverage_status(state, pd.Timestamp("2026-01-02T00:10:00Z"))
        stale = _coverage_status(state, pd.Timestamp("2026-01-02T01:00:00Z"))
        self.assertEqual(current["continuous_days"], 1.0)
        self.assertTrue(current["fresh"])
        self.assertFalse(stale["fresh"])

    def test_empty_metrics_are_explicit(self) -> None:
        result = _metrics([])
        self.assertEqual(result["trades"], 0)
        self.assertIsNone(result["profit_factor"])
        self.assertEqual(result["net_atr"], 0.0)

    def test_checkpoint_parity_replays_production_decision(self) -> None:
        result = _checkpoint_parity(
            [
                {
                    "side": "BUY",
                    "entry_price": 1.0,
                    "entry_atr": 0.01,
                    "executable_close": 1.005,
                    "previous_highest_checkpoint": 0,
                    "raw_rsi_window": [50.0] * 30,
                    "checkpoint_atr": 0.5,
                    "directional_rsi_mean": 50.0,
                    "directional_rsi_upper_bound": 50.00000031025743,
                    "action": "EXIT_RSI",
                }
            ]
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["matched"], 1)

    def test_mark_to_market_drawdown_uses_open_positions(self) -> None:
        snapshots = [
            {
                "observed_at": "2026-01-01T00:00:00Z",
                "instruments": {
                    "EUR_USD": {
                        "pip_location": -4,
                        "long_rate": 0.0,
                        "short_rate": 0.0,
                        "financing_days_of_week": [],
                    }
                },
            }
        ]
        state = {
            "portfolio_marks": [
                {
                    "observed_at": "2026-01-01T01:00:00Z",
                    "closed_trade_count": 0,
                    "instruments": {
                        "EUR_USD": {
                            "side": "BUY",
                            "opened_at": "2026-01-01T00:30:00Z",
                            "entry_price": 1.0,
                            "entry_atr": 0.01,
                            "pnl_atr_gross": -1.0,
                        }
                    },
                }
            ]
        }
        result = _mark_to_market(state, snapshots, [])
        self.assertEqual(result["observations"], 1)
        self.assertGreater(result["maximum_drawdown_percent"], 0.0)

    def test_costing_uses_captured_monday_financing_and_instrument_pip(self) -> None:
        trade = {
            "instrument": "EUR_USD",
            "side": "BUY",
            "opened_at": "2026-09-07T20:00:00Z",
            "closed_at": "2026-09-07T22:00:00Z",
            "entry_price": 1.0,
            "entry_atr": 0.01,
            "pnl_atr_gross": 0.0,
        }
        snapshots = [
            {
                "observed_at": "2026-09-07T18:00:00Z",
                "instruments": {
                    "EUR_USD": {
                        "pip_location": -4,
                        "long_rate": -0.0365,
                        "short_rate": 0.0,
                        "financing_days_of_week": [
                            {"dayOfWeek": "MONDAY", "daysCharged": 1}
                        ],
                    }
                },
            }
        ]
        result = cost_trade(trade, snapshots)
        self.assertTrue(result["cost_metadata_complete"])
        self.assertAlmostEqual(result["estimated_financing_price"], -0.0001)
        self.assertAlmostEqual(result["modeled_slippage_price"], 0.00002)
        self.assertAlmostEqual(result["pnl_atr_after_estimated_costs"], -0.012)


if __name__ == "__main__":
    unittest.main()
