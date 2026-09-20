"""Causality, barrier ordering and execution contract regression checks."""
import json
import unittest

import numpy as np
import pandas as pd

from .backtest import HERE, BASE, POND, features, first_cross, labels, trades, wilder_atr


class PondTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((HERE / "round1.json").read_text())

    def bars(self, n=260):
        idx = pd.date_range("2020-01-01", periods=n, freq="4h", tz="UTC")
        c = 1.1 + .001 * np.sin(np.arange(n) / 3)
        return pd.DataFrame({"open": c, "high": c + .002, "low": c - .002,
                             "close": c, "full": True, "spread": .0001,
                             "decision_time": idx + pd.Timedelta(hours=4)}, index=idx)

    def test_future_does_not_change_features(self):
        h = self.bars()
        before = features(h, self.cfg)
        h.loc[h.index[230:], ["open", "high", "low", "close"]] *= 10
        after = features(h, self.cfg)
        pd.testing.assert_frame_equal(before.iloc[:230], after.iloc[:230])

    def test_current_extreme_does_not_move_boundary(self):
        h = self.bars()
        before = features(h, self.cfg)
        h.loc[h.index[225], "high"] = 100
        after = features(h, self.cfg)
        self.assertEqual(before.upper.iloc[225], after.upper.iloc[225])
        self.assertEqual(after.upper.iloc[226], 100)

    def test_atr_seed_and_recurrence(self):
        h = pd.DataFrame({"high": [3., 4., 6., 7.], "low": [1., 1., 2., 2.], "close": [2., 3., 5., 6.]})
        a = wilder_atr(h, 3)
        self.assertTrue(np.isnan(a.iloc[1]))
        self.assertAlmostEqual(a.iloc[2], 3.)
        self.assertAlmostEqual(a.iloc[3], 11 / 3)

    def test_barrier_order_and_ambiguity(self):
        seg = pd.DataFrame({"b_open": [1.5, 1.5], "b_high": [1.9, 2.1], "b_low": [.9, 1.1]})
        self.assertEqual(first_cross(seg, 2, 1), 1)
        seg.loc[0, "b_high"] = 2.1
        self.assertEqual(first_cross(seg, 2, 1), -1)
        seg.loc[0, "b_open"] = 2.05
        self.assertEqual(first_cross(seg, 2, 1), 0)
        seg = pd.DataFrame({"b_open": [1.5], "b_high": [2.], "b_low": [1.]})
        self.assertEqual(first_cross(seg, 2, 1), 2)

    def test_missing_history_excluded(self):
        h = self.bars()
        h.loc[h.index[220], "full"] = False
        f = features(h, self.cfg)
        self.assertFalse(f.eligible.iloc[220:241].any())
        self.assertTrue(np.isfinite(f[BASE + POND].iloc[250:]).all().all())

    def test_censoring_and_missing_future(self):
        h = self.bars(8)
        idx = pd.date_range(h.index[0], periods=8 * 16, freq="15min")
        m = pd.DataFrame({"b_open": 1.5, "b_high": 1.8, "b_low": 1.2, "b_close": 1.5, "a_open": 1.5001, "a_close": 1.5001}, index=idx)
        h["left"], h["right"] = np.arange(8) * 16, (np.arange(8) + 1) * 16
        f = pd.DataFrame({"eligible": True, "upper": 2., "lower": 1.}, index=h.index)
        out = labels(h, m, f, self.cfg)
        self.assertEqual(out.label.iloc[0], 2)
        self.assertEqual(out.reason.iloc[-1], "censored")
        h.loc[h.index[3], "full"] = False
        self.assertEqual(labels(h, m, f, self.cfg).reason.iloc[0], "future_coverage")

    def test_execution_spread_slippage_and_no_overlap(self):
        t = pd.Timestamp("2020-01-01", tz="UTC")
        rows = []
        for k in range(3):
            row = {"decision_time": t + pd.Timedelta(hours=4*k), "entry_time": t + pd.Timedelta(hours=4*k),
                   "exit_time": t + pd.Timedelta(hours=24+4*k), "entry_bid": 1.1, "entry_ask": 1.1001,
                   "exit_bid": 1.101, "exit_ask": 1.1011, "year": 2020}
            for name in ["base", "geometry", "pond"]:
                row.update({f"{name}_0": .7, f"{name}_1": .1, f"{name}_2": .2})
            rows.append(row)
        records, summary = trades(pd.DataFrame(rows), self.cfg)
        self.assertEqual(len(records), 3)
        self.assertEqual(summary["pond"]["trades"], 1)
        self.assertAlmostEqual(summary["pond"]["pips_after_slippage"], 8.8)


if __name__ == "__main__":
    unittest.main()
