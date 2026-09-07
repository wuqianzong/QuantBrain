from __future__ import annotations

import unittest

from quantbrain.services.log_report import analyze_records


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


if __name__ == "__main__":
    unittest.main()
