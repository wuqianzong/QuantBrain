from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from research.oanda_profile5.h3_financing_stress import (
    adverse_rates,
    load_observed_rates,
    observed_adverse_rates,
)


class OandaProfile5H3FinancingStressTests(unittest.TestCase):
    def test_flat_adverse_rate_charges_both_sides(self) -> None:
        self.assertEqual(
            adverse_rates(0.03),
            {"BUY": -0.03, "SELL": -0.03},
        )

    def test_flat_adverse_rate_rejects_negative_charge(self) -> None:
        with self.assertRaises(ValueError):
            adverse_rates(-0.01)

    def test_observed_adverse_removes_favorable_carry(self) -> None:
        self.assertEqual(
            observed_adverse_rates({"BUY": 0.02, "SELL": -0.04}),
            {"BUY": -0.02, "SELL": -0.04},
        )

    def test_latest_shadow_snapshot_supplies_observed_rates(self) -> None:
        payload = {
            "financing_snapshots": [
                {
                    "observed_at": "2026-09-07T00:00:00Z",
                    "observed_date_utc": "2026-09-07",
                    "instruments": {
                        "EUR_USD": {"long_rate": -0.01, "short_rate": 0.02},
                        "USD_JPY": {"long_rate": 0.03, "short_rate": -0.04},
                    },
                }
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            rates, source = load_observed_rates(path)
        self.assertEqual(rates["EUR_USD"], {"BUY": -0.01, "SELL": 0.02})
        self.assertEqual(rates["USD_JPY"], {"BUY": 0.03, "SELL": -0.04})
        self.assertEqual(source["kind"], "shadow_collector_daily_snapshot")


if __name__ == "__main__":
    unittest.main()
