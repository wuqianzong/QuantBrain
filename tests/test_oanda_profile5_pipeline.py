import unittest

from quantbrain.domain import Candle, OrderSide
from research.oanda_profile5.pipeline import aggregate_partial_h4, label_outcome


class OandaProfile5PipelineTests(unittest.TestCase):
    def test_partial_h4_uses_only_completed_h1_and_current_open(self):
        candles = [
            Candle("2026-01-01T00:00:00Z", 1.10, 1.12, 1.09, 1.11, 10),
            Candle("2026-01-01T01:00:00Z", 1.11, 1.13, 1.10, 1.12, 20),
        ]
        result = aggregate_partial_h4("2026-01-01T00:00:00Z", candles, 1.105)
        self.assertEqual(result.open, 1.10)
        self.assertEqual(result.high, 1.13)
        self.assertEqual(result.low, 1.09)
        self.assertEqual(result.close, 1.105)
        self.assertEqual(result.volume, 30)
        self.assertFalse(result.complete)

    def test_labels_buy_on_bid_and_sell_on_ask(self):
        bid = [Candle("t", 1.10, 1.13, 1.08, 1.12, 1)]
        ask = [Candle("t", 1.11, 1.14, 1.09, 1.13, 1)]
        self.assertEqual(label_outcome(OrderSide.BUY, 1.07, 1.125, bid, ask), (1, 1))
        self.assertEqual(label_outcome(OrderSide.SELL, 1.15, 1.095, bid, ask), (1, 1))

    def test_ambiguous_bar_is_a_loss(self):
        bid = [Candle("t", 1.10, 1.20, 1.00, 1.10, 1)]
        ask = [Candle("t", 1.11, 1.21, 1.01, 1.11, 1)]
        self.assertEqual(label_outcome(OrderSide.BUY, 1.05, 1.15, bid, ask), (0, 1))


if __name__ == "__main__":
    unittest.main()
