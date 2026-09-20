import json
import unittest

import numpy as np
import pandas as pd

from .backtest import HERE
from .round2 import event_label, match_controls, chronological_train


class RoundTwoTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((HERE / "round2.json").read_text())

    def path(self):
        return np.full(160, 9.9), np.full(160, 9.0), np.full(160, 9.8)

    def test_no_touch_and_touch_outside_horizon(self):
        hi, lo, cl = self.path()
        hi[96:] = 11
        self.assertEqual(event_label(hi, lo, cl, 10, 1, 1, self.cfg), (0, -1, False))

    def test_rejection_uses_close_not_intrabar_extremes(self):
        hi, lo, cl = self.path()
        hi[3] = 11
        lo[3] = 8
        cl[4] = 9.4
        cl[5] = 10.6
        self.assertEqual(event_label(hi, lo, cl, 10, 1, 1, self.cfg), (2, 3, False))

    def test_continuation_and_immediate_flag(self):
        hi, lo, cl = self.path()
        hi[3] = 11
        cl[3] = 10.6
        self.assertEqual(event_label(hi, lo, cl, 10, 1, 1, self.cfg), (1, 3, True))

    def test_response_window_and_unresolved(self):
        hi, lo, cl = self.path()
        hi[3] = 10
        cl[67] = 10.6  # first excluded close: 3 + 64
        self.assertEqual(event_label(hi, lo, cl, 10, 1, 1, self.cfg), (3, 3, False))
        cl[66] = 10.6
        self.assertEqual(event_label(hi, lo, cl, 10, 1, 1, self.cfg), (1, 3, False))

    def test_side_reflection(self):
        hi, lo, cl = self.path()
        hi[2] = 10.2
        cl[8] = 10.6
        a = event_label(hi, lo, cl, 10, 1, 1, self.cfg)
        b = event_label(20 - lo, 20 - hi, 20 - cl, 10, -1, 1, self.cfg)
        self.assertEqual(a, b)

    def test_matching_ignores_outcomes_and_respects_calipers(self):
        rows = []
        for i, (kind, distance, block) in enumerate([("real", 1., 40), ("control", 1.05, 40), ("control", 1., 41), ("real", 2., 40)]):
            rows.append({"event_id": i, "kind": kind, "distance": distance, "year": 2018,
                         "block": block, "side": 1, "direction_ret1": 0., "direction_ret3": 0., "log_atr_relative": -7., "label": i})
        d = pd.DataFrame(rows)
        before = match_controls(d, self.cfg)
        d["label"] = [3, 2, 1, 0]
        after = match_controls(d, self.cfg)
        pd.testing.assert_frame_equal(before, after)
        self.assertEqual(before.real_id.tolist(), [0])
        self.assertEqual(before.control_id.tolist(), [1])

    def test_purge_label_end_not_just_decision(self):
        d = pd.DataFrame({"decision_time": pd.to_datetime(["2017-12-29", "2017-12-31", "2018-01-01"], utc=True),
                          "label_end": pd.to_datetime(["2017-12-31", "2018-01-01", "2018-01-03"], utc=True)})
        self.assertEqual(chronological_train(d, 2018).index.tolist(), [0])


if __name__ == "__main__":
    unittest.main()
