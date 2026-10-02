from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from quantbrain.strategy_drift import POOLED_KEY, DriftMonitor, DriftReference, trade_r


# 40% winners at +2R, 60% losers at -1R: mean +0.2R, like a trend follower.
REFERENCE = [2.0, -1.0, -1.0, 2.0, -1.0] * 40


class StrategyDriftTests(unittest.TestCase):
    def test_trade_r_uses_initial_stop_distance(self) -> None:
        self.assertAlmostEqual(trade_r("SELL", 1.14524, 1.13896, 1.14793), 2.3346, places=4)
        self.assertAlmostEqual(trade_r("BUY", 1.1000, 1.0990, 1.0980), -0.5)
        with self.assertRaises(ValueError):
            trade_r("BUY", 1.1, 1.2, 1.1)

    def test_reference_must_have_an_edge_and_enough_trades(self) -> None:
        with self.assertRaises(ValueError):
            DriftReference.calibrate("X", [1.0, -1.0] * 50)
        with self.assertRaises(ValueError):
            DriftReference.calibrate("X", [2.0, -1.0] * 5)

    def test_thresholds_are_ordered_and_reproducible(self) -> None:
        first = DriftReference.calibrate("EUR_USD", REFERENCE)
        second = DriftReference.calibrate("EUR_USD", REFERENCE)
        self.assertLess(first.cusum_watch, first.cusum_drift)
        self.assertLessEqual(first.streak_watch, first.streak_drift)
        self.assertEqual(first.cusum_drift, second.cusum_drift)
        self.assertIsNotNone(first.median_detection_severe_trades)
        self.assertLess(first.median_detection_severe_trades, first.median_detection_trades or 10_000)

    def test_reference_like_results_stay_ok(self) -> None:
        reference = DriftReference.calibrate("EUR_USD", REFERENCE)
        result = reference.evaluate(REFERENCE[:60])
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["trades"], 60)
        self.assertAlmostEqual(result["live"]["win_rate"], 0.4)

    def test_persistent_losses_raise_drift(self) -> None:
        reference = DriftReference.calibrate("EUR_USD", REFERENCE)
        result = reference.evaluate([-1.0] * 60)
        self.assertEqual(result["status"], "DRIFT")
        statuses = {test["name"]: test["status"] for test in result["tests"]}
        self.assertEqual(statuses["Edge decay (CUSUM)"], "DRIFT")
        self.assertEqual(statuses["Current losing streak"], "DRIFT")

    def test_no_trades_is_not_a_warning(self) -> None:
        reference = DriftReference.calibrate("EUR_USD", REFERENCE)
        self.assertEqual(reference.evaluate([])["status"], "NO_DATA")

    def test_monitor_pools_pairs_and_filters_samples_by_instrument(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reference.json"
            path.write_text(json.dumps({
                "schema_version": 1,
                "references": {
                    "EUR_USD": {"trades": len(REFERENCE), "net_r": REFERENCE},
                    "USD_JPY": {"trades": len(REFERENCE), "net_r": REFERENCE},
                },
            }))
            monitor = DriftMonitor.from_file(path)
        result = monitor.evaluate([
            {"instrument": "EUR_USD", "r": 2.3, "close_time": "2026-09-23T00:00:00Z"},
            {"instrument": "EUR_USD", "r": 1.4, "close_time": "2026-09-29T00:00:00Z"},
        ])
        units = {unit["key"]: unit for unit in result["units"]}
        self.assertEqual(set(units), {POOLED_KEY, "EUR_USD", "USD_JPY"})
        self.assertEqual(units[POOLED_KEY]["trades"], 2)
        self.assertEqual(units["USD_JPY"]["status"], "NO_DATA")
        self.assertEqual(result["status"], "OK")


if __name__ == "__main__":
    unittest.main()
