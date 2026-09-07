from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_two_instrument_mtm import (
    simulate_synchronized_mtm,
)


class OandaProfile5H3TwoInstrumentMtmTests(unittest.TestCase):
    def test_two_simultaneous_winners_are_marked_together(self) -> None:
        times = pd.to_datetime(["2025-01-01T00:00Z", "2025-01-01T00:15Z"])
        market = pd.DataFrame(
            {
                "open": [1.0, 1.0],
                "high": [1.02, 1.02],
                "low": [0.99, 0.99],
                "close": [1.005, 1.01],
                "volume": [1.0, 1.0],
            },
            index=times,
        )
        trades = {}
        markets = {}
        costs = {}
        for instrument in ("A_B", "C_D"):
            trades[instrument] = pd.DataFrame(
                {
                    "decision_time": [times[0]],
                    "release_time": [times[1] + pd.Timedelta(minutes=15)],
                    "side": ["BUY"],
                    "entry_price": [1.0],
                    "barrier_atr_h3": [0.01],
                    "exit_m15_bar": [2],
                    "exit_type": ["RSI_EXIT"],
                }
            )
            markets[instrument] = (market, market, {time: i for i, time in enumerate(times)})
            costs[instrument] = {
                "annual_rates": {"BUY": 0.0, "SELL": 0.0},
                "conversion_mid": 1.0,
                "pip_size": 0.0001,
                "slippage_pips_per_side": 0.0,
            }
        result = simulate_synchronized_mtm(trades, markets, costs, 0.01)
        self.assertEqual(result["maximum_simultaneous_positions"], 2)
        self.assertAlmostEqual(result["terminal_equity_multiple"], 1.0133333333)

    def test_nonpositive_risk_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            simulate_synchronized_mtm({}, {}, {}, 0.0)


if __name__ == "__main__":
    unittest.main()
