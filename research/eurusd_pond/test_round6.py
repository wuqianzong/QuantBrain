import unittest
import numpy as np
from .round6 import classify


class PatternTests(unittest.TestCase):
    def path(self):
        p = np.empty((1, 16, 4))
        p[:] = [10, 10.1, 9.9, 10]
        return p

    def test_pierce_reclaim_and_separate_followthrough(self):
        p = self.path()
        p[0, 0, 1] = 11.2
        p[0, 3, 3] = 10.5
        p[0, 7, 3] = 10.6
        p[0, 15, 3] = 10.3
        r = classify(p, 10, 1, 11, 9, 0, 0, 1)
        self.assertTrue(r['failed'][0])
        self.assertFalse(r['failed_next1_in'][0])
        self.assertTrue(r['failed_next1_out'][0])
        self.assertTrue(r['failed_next3_in'][0])

    def test_touch_bounce_without_piercing(self):
        p = self.path()
        p[0, 0, 1] = 10.99
        p[0, 3, 3] = 9.8
        r = classify(p, 10, 1, 11, 9, 0, 0, 1)
        self.assertTrue(r['bounce'][0])
        self.assertFalse(r['pierce'][0])

    def test_extreme_time_uncertainty_conservative(self):
        p = self.path()
        p[0, 0, 1] = 10.8
        p[0, 1:, 1] = 9
        r = classify(p, 10, 1, 11, 5, -2, 0, 1)
        self.assertTrue(r['possible_pierce'][0])
        self.assertFalse(r['pierce'][0])

    def test_collapse_cannot_be_reclaim(self):
        p = self.path()
        p[0, 0, 1] = 12
        r = classify(p, 10, 1, 11, 9, -2, 2, 1)
        self.assertTrue(r['pierce'][0])
        self.assertFalse(r['failed'][0])

    def test_mirror_symmetry(self):
        p = self.path()
        p[0, 0, 1] = 11.2
        p[0, 3, 3] = 9.8
        q = 30 - p
        q[:, :, 1], q[:, :, 2] = 30 - p[:, :, 2], 30 - p[:, :, 1]
        a = classify(p, 10, 1, 11, 9, -.1, .05, 1)
        b = classify(q, 20, 1, 21, 19, -.05, .1, -1)
        for key in a:
            np.testing.assert_allclose(a[key], b[key], atol=1e-12)


if __name__ == '__main__':
    unittest.main()
