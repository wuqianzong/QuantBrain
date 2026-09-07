from __future__ import annotations

import unittest
from types import SimpleNamespace

from research.oanda_profile5.h3_portfolio_equity_validation import marked_pnl_atr


class OandaProfile5H3PortfolioEquityValidationTests(unittest.TestCase):
    def test_buy_mark_uses_bid_close(self) -> None:
        trade = SimpleNamespace(
            side="BUY",
            entry_price=1.1000,
            barrier_atr_h3=0.0100,
            exit_m15_bar=10,
            exit_type="RSI_EXIT",
        )
        bid = SimpleNamespace(close=1.1050)
        ask = SimpleNamespace(close=1.1052)
        pnl = marked_pnl_atr(trade, 0, bid, ask, 0.0, 0.0)
        self.assertAlmostEqual(pnl, 0.5)

    def test_final_stop_mark_is_exact_stop_loss(self) -> None:
        trade = SimpleNamespace(
            side="SELL",
            entry_price=1.1000,
            barrier_atr_h3=0.0100,
            exit_m15_bar=1,
            exit_type="STOP",
        )
        bar = SimpleNamespace(close=1.1200)
        pnl = marked_pnl_atr(trade, 0, bar, bar, 0.0, 0.0)
        self.assertEqual(pnl, -1.5)


if __name__ == "__main__":
    unittest.main()
