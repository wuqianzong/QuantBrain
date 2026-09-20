import json
import unittest

import numpy as np
import pandas as pd

from .backtest import HERE
from .round4 import ReturnLibrary, endpoint_codes, gaussian_inside, path_retention


class RandomPathTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((HERE / "round4.json").read_text())

    def prices(self, n=2000):
        rng = np.random.default_rng(123)
        return pd.DataFrame({"decision_time": pd.date_range("2020-01-01", periods=n, freq="1h", tz="UTC"),
                             "close": 1.1 * np.exp(np.cumsum(rng.normal(0, .001, n))), "full": True})

    def test_donors_end_before_decision_and_match_hour(self):
        h = self.prices()
        lib = ReturnLibrary(h, self.cfg)
        donors = lib.donors(1700)
        self.assertGreater(len(donors), 30)
        self.assertTrue((donors + 4 <= 1700).all())
        self.assertTrue((lib.times[donors].hour == lib.times[1700].hour).all())

    def test_future_prices_do_not_change_null(self):
        h = self.prices()
        before = ReturnLibrary(h, self.cfg)
        ids = before.donors(1700)
        paths = before.paths(1700, ids)
        h.loc[1701:, "close"] *= 3
        after = ReturnLibrary(h, self.cfg)
        np.testing.assert_array_equal(ids, after.donors(1700))
        np.testing.assert_allclose(paths, after.paths(1700, ids), rtol=0, atol=0)

    def test_gaps_are_not_one_hour_returns_or_blocks(self):
        h = self.prices()
        h.loc[1000:, "decision_time"] += pd.Timedelta(hours=48)
        lib = ReturnLibrary(h, self.cfg)
        self.assertTrue(np.isnan(lib.returns[1000]))
        self.assertFalse(lib.valid_start[996:1000].any())

    def test_zero_move_time_alone_crosses(self):
        self.assertEqual(endpoint_codes([10.], 10., 11., 9., 9.8, 9.).tolist(), [2])

    def test_price_only_both_joint_and_touch(self):
        self.assertEqual(endpoint_codes([11.5], 10., 11., 9., 11., 9.).tolist(), [3])
        self.assertEqual(endpoint_codes([11.5], 10., 11., 9., 9.8, 9.).tolist(), [4])
        self.assertEqual(endpoint_codes([10.7], 10., 11., 9., 10.5, 9.).tolist(), [5])
        self.assertEqual(endpoint_codes([10.5], 10., 11., 9., 10.5, 9.).tolist(), [1])

    def test_collapse_separate_from_exit(self):
        self.assertEqual(endpoint_codes([8, 10, 12], 10, 11, 9, 9, 10).tolist(), [6, 6, 6])

    def test_gaussian_probability_and_zero_variance(self):
        self.assertAlmostEqual(gaussian_inside(1, np.exp(-1), np.exp(1), 1), .682689492137, places=10)
        self.assertEqual(gaussian_inside(1, .9, 1.1, 0), 1.)
        self.assertEqual(gaussian_inside(1, 1.1, .9, 1), 0.)

    def test_path_leaves_and_returns_is_not_survival(self):
        paths = np.array([[10., 12., 10., 10.], [10., 11., 10., 10.]])
        survive, end = path_retention(paths, np.full(4, 11.), np.full(4, 9.))
        self.assertEqual(survive.tolist(), [False, True])
        self.assertEqual(end.tolist(), [True, True])


if __name__ == "__main__":
    unittest.main()
