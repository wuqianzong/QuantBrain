import json
import unittest

import pandas as pd

from .backtest import HERE
from .effective_trendlines import inside, structures, triangle
from .round3 import value


class EffectiveLineTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((HERE / "round3.json").read_text())

    def candles(self):
        # Candle 3 escapes candle 2 but remains inside A=1: must still skip it.
        pairs = [(10, 4), (12, 5), (10, 7), (11, 6), (11, 4), (10.5, 6)]
        return pd.DataFrame({"high": [p[0] for p in pairs], "low": [p[1] for p in pairs],
                             "open": [sum(p) / 2 for p in pairs], "close": [sum(p) / 2 for p in pairs],
                             "full": True, "decision_time": pd.date_range("2024-01-01", periods=len(pairs), freq="4h", tz="UTC")})

    def test_skip_against_original_A_and_wick_anchors(self):
        h = self.candles()
        snaps, lines = structures(h, self.cfg)
        self.assertFalse(any(x["kind"] == "trend" for x in snaps[3][1]))
        line = next(x for x in lines if x["side"] == 1)
        self.assertEqual((line["pivot_bar"], line["born_bar"], line["skipped_inside_bars"]), (1, 4, 2))
        self.assertEqual((line["pivot_price"], line["anchor_price"]), (12, 11))
        self.assertAlmostEqual(line["slope"], -1 / 12)
        self.assertAlmostEqual(value(line, h.decision_time.iloc[1]), 12)

    def test_up_is_exact_mirror(self):
        h = self.candles()
        h["high"], h["low"] = 30 - h.low, 30 - h.high
        h["open"], h["close"] = 30 - h.open, 30 - h.close
        _, lines = structures(h, self.cfg)
        line = next(x for x in lines if x["side"] == -1)
        self.assertEqual((line["pivot_price"], line["anchor_price"]), (18, 19))
        self.assertAlmostEqual(line["slope"], 1 / 12)

    def test_equality_not_strict_inside_and_flat_not_down(self):
        h = self.candles()
        h.loc[2, "high"] = 12
        self.assertFalse(inside(h.iloc[1], h.iloc[2]))
        _, lines = structures(h, self.cfg)
        self.assertFalse(any(x["side"] == 1 and x["pivot_bar"] == 1 for x in lines))

    def test_outside_bar_does_not_make_wrong_direction(self):
        h = self.candles()
        h.loc[4, ["high", "low"]] = [13, 4]
        _, lines = structures(h, self.cfg)
        self.assertFalse(any(x["side"] == 1 and x["pivot_bar"] == 1 for x in lines))

    def test_future_does_not_repaint(self):
        h = self.candles()
        before, _ = structures(h, self.cfg)
        h.loc[4:, ["open", "high", "low", "close"]] *= 2
        after, _ = structures(h, self.cfg)
        self.assertEqual(before[:4], after[:4])

    def test_incomplete_candle_cancels_pending_anchor(self):
        h = self.candles()
        h.loc[2, "full"] = False
        _, lines = structures(h, self.cfg)
        self.assertFalse(any(x["pivot_bar"] == 1 for x in lines))

    def test_two_sides_coexist_with_positive_triangle_width(self):
        h = self.candles()
        h.loc[5, "high"] = 11.5  # Valid upward B; wick alone does not kill down line.
        snaps, _ = structures(h, self.cfg)
        tri = triangle(snaps[5], h.decision_time.iloc[5], h.close.iloc[5])
        self.assertIsNotNone(tri)
        self.assertTrue(tri["has_space"])
        self.assertTrue(tri["price_inside"])
        self.assertGreater(tri["hours_to_apex"], 0)


if __name__ == "__main__":
    unittest.main()
