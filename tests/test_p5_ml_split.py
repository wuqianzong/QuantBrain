from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from research.p5_ml.split import (
    TEST_START,
    LeakageError,
    is_development,
    is_test,
    require_bars_before_test,
    require_development,
    to_utc,
)


class TestBoundaryTests(unittest.TestCase):
    def test_boundary_is_frozen(self) -> None:
        self.assertEqual(TEST_START, datetime(2024, 5, 2, 13, 0, tzinfo=timezone.utc))

    def test_oanda_timestamps_parse(self) -> None:
        self.assertEqual(to_utc("2024-05-02T13:00:00.000000000Z"), TEST_START)
        self.assertEqual(to_utc("2024-05-02T21:00:00+08:00"), TEST_START)
        with self.assertRaises(ValueError):
            to_utc(datetime(2024, 5, 2, 13))

    def test_first_test_candidate_is_test(self) -> None:
        self.assertTrue(is_test("2024-05-02T13:00:00Z"))
        self.assertFalse(is_test("2024-05-02T12:00:00Z"))

    def test_window_crossing_boundary_is_purged(self) -> None:
        signal = TEST_START - timedelta(hours=10)
        self.assertFalse(is_development(signal, signal + timedelta(hours=49)))
        early = TEST_START - timedelta(hours=60)
        self.assertTrue(is_development(early, early + timedelta(hours=49)))

    def test_guards_raise_on_leakage(self) -> None:
        dev = TEST_START - timedelta(days=30)
        require_development([dev], [dev + timedelta(hours=49)])
        with self.assertRaises(LeakageError):
            require_development([dev, TEST_START])
        require_development([dev], [TEST_START])  # last bar closes exactly at the cutoff
        with self.assertRaises(LeakageError):
            require_development([dev], [TEST_START + timedelta(seconds=1)])
        require_bars_before_test([TEST_START])
        with self.assertRaises(LeakageError):
            require_bars_before_test([TEST_START + timedelta(hours=1)])


if __name__ == "__main__":
    unittest.main()
