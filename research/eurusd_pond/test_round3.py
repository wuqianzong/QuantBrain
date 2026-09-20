import json
import unittest

import numpy as np
import pandas as pd

from .backtest import HERE
from .round3 import structures, value, hours, outcome


class RoundThreeTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((HERE / "round3.json").read_text())

    def candles(self):
        t = pd.date_range("2020-01-01", periods=6, freq="4h", tz="UTC")
        return pd.DataFrame({"open": [9, 10, 10, 9.5, 9, 8], "high": [10, 12, 11, 10.5, 10, 9],
                             "low": [8, 9, 9, 8, 7, 6], "close": [9, 11, 9.5, 9, 8, 7],
                             "full": True, "decision_time": t}, index=t)

    def line(self, price, slope=0):
        return {"anchor_price": price, "anchor_hour": hours(pd.Timestamp("2020-01-01", tz="UTC")), "slope": slope}

    def test_anchor_and_activation(self):
        h = self.candles()
        snapshots, lines = structures(h, self.cfg)
        self.assertFalse(any(x["kind"] == "trend" for x in snapshots[1][1]))
        down = [x for x in snapshots[2][1] if x["kind"] == "trend"][0]
        self.assertEqual(down["pivot_price"], 12)
        self.assertEqual(down["anchor_price"], 10)  # max(open_B, close_B), not high_B
        self.assertAlmostEqual(value(down, h.decision_time.iloc[2] + pd.Timedelta(hours=1)), 9.5)

    def test_future_cannot_change_past_snapshots(self):
        h = self.candles()
        before, _ = structures(h, self.cfg)
        h.loc[h.index[4:], ["open", "high", "low", "close"]] *= 10
        after, _ = structures(h, self.cfg)
        self.assertEqual(before[:4], after[:4])

    def test_mirror_support_rule(self):
        h = self.candles()
        mirrored = h.copy()
        mirrored["open"], mirrored["close"] = 30 - h.open, 30 - h.close
        mirrored["high"], mirrored["low"] = 30 - h.low, 30 - h.high
        snaps, _ = structures(mirrored, self.cfg)
        up = [x for x in snaps[2][-1] if x["kind"] == "trend"][0]
        self.assertEqual(up["pivot_price"], 18)
        self.assertEqual(up["anchor_price"], 20)
        self.assertEqual(up["slope"], .5)

    def test_wick_does_not_invalidate_two_closes_do(self):
        h = self.candles()
        # No new local peaks: highs monotonically decline after A.
        h.loc[h.index[3:], "close"] = [9.5, 8.5, 7.5]
        snap, _ = structures(h, self.cfg)
        self.assertTrue(any(x["kind"] == "trend" for x in snap[3][1]))
        self.assertFalse(any(x["kind"] == "trend" for x in snap[4][1]))

    def test_collapse_not_breakout(self):
        start = pd.Timestamp("2020-01-01", tz="UTC")
        r = outcome(10, 1, start, self.line(11, -.5), self.line(9), [start + pd.Timedelta(hours=4)], [10], self.cfg)
        self.assertEqual(r["label"], "collapse")
        self.assertFalse(r["price_driven"])

    def test_moving_wall_does_not_count_as_price_driven(self):
        start = pd.Timestamp("2020-01-01", tz="UTC")
        times = [start + pd.Timedelta(hours=h) for h in [4, 8]]
        dynamic = outcome(10, 1, start, self.line(10.5, -.2), self.line(5), times, [10, 10], self.cfg)
        frozen = outcome(10, 1, start, self.line(10.5, -.2), self.line(5), times, [10, 10], self.cfg, True)
        self.assertEqual(dynamic["label"], "upper")
        self.assertFalse(dynamic["price_driven"])
        self.assertEqual(frozen["label"], "none")

    def test_confirmation_requires_consecutive_closes(self):
        start = pd.Timestamp("2020-01-01", tz="UTC")
        times = [start + pd.Timedelta(hours=h) for h in [4, 8, 12, 16]]
        r = outcome(10, 1, start, self.line(11), self.line(9), times, [11.5, 10, 11.5, 11.6], self.cfg)
        self.assertEqual(r["step"], 4)
        self.assertTrue(r["price_driven"])


if __name__ == "__main__":
    unittest.main()
