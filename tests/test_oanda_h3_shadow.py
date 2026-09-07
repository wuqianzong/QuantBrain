from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from quantbrain.domain import Candle, OrderSide
from quantbrain.services.oanda_h3_shadow import (
    OandaH3ShadowSettings,
    OandaH3ShadowTrader,
    ShadowPosition,
    ShadowStateStore,
    aggregate_completed_m15_to_utc_h3,
    latest_frozen_h3_signal,
)


def candle(timestamp: pd.Timestamp, price: float, *, complete: bool = True) -> Candle:
    return Candle(
        time=timestamp.isoformat().replace("+00:00", "Z"),
        open=price,
        high=price + 0.001,
        low=price - 0.001,
        close=price,
        volume=10.0,
        complete=complete,
    )


class OandaH3ShadowTests(unittest.TestCase):
    def test_exact_m15_bucket_aggregates_to_utc_h3(self) -> None:
        start = pd.Timestamp("2026-01-05T00:00:00Z")
        bars = [candle(start + pd.Timedelta(minutes=15 * i), 1.0 + i * 0.001) for i in range(12)]
        result = aggregate_completed_m15_to_utc_h3(bars)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].time, "2026-01-05T00:00:00Z")
        self.assertAlmostEqual(result[0].open, 1.0)
        self.assertAlmostEqual(result[0].close, 1.011)
        self.assertEqual(result[0].volume, 120.0)

    def test_incomplete_or_gapped_bucket_is_not_aggregated(self) -> None:
        start = pd.Timestamp("2026-01-05T00:00:00Z")
        bars = [candle(start + pd.Timedelta(minutes=15 * i), 1.0) for i in range(12)]
        bars.pop(5)
        self.assertEqual(aggregate_completed_m15_to_utc_h3(bars), [])

    def test_latest_h3_breakout_uses_frozen_rule(self) -> None:
        start = pd.Timestamp("2025-12-01T00:00:00Z")
        bars = [
            Candle(
                time=(start + pd.Timedelta(hours=3 * i)).isoformat(),
                open=1.0,
                high=1.001,
                low=0.999,
                close=1.0,
                volume=100.0,
            )
            for i in range(100)
        ]
        bars[-1] = Candle(
            time=bars[-1].time,
            open=1.0,
            high=2.001,
            low=0.999,
            close=2.0,
            volume=100.0,
        )
        signal = latest_frozen_h3_signal(bars)
        self.assertIsNotNone(signal)
        assert signal is not None
        self.assertIs(signal.side, OrderSide.BUY)
        self.assertEqual(
            pd.Timestamp(signal.decision_time), pd.Timestamp(bars[-1].time) + pd.Timedelta(hours=3)
        )

    def test_state_store_round_trip_is_restart_safe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ShadowStateStore(Path(directory) / "state.json")
            state = store.load()
            state["instruments"]["EUR_USD"] = {"position": None}
            store.save(state)
            loaded = store.load()
            self.assertIn("EUR_USD", loaded["instruments"])
            self.assertFalse((Path(directory) / "state.json.tmp").exists())
            self.assertTrue((Path(directory) / "state.audit.jsonl").exists())

    def test_long_cycle_gap_resets_continuous_coverage(self) -> None:
        broker = SimpleNamespace(config=SimpleNamespace(allow_order_submission=False))
        trader = OandaH3ShadowTrader(broker)  # type: ignore[arg-type]
        state = {"monitor": {}}
        instruments = {"EUR_USD": {"latest_complete_m15": "2026-01-01T00:00:00Z"}}
        trader._record_successful_cycle(state, instruments, "2026-01-01T00:00:00Z")
        trader._record_successful_cycle(state, instruments, "2026-01-01T00:05:00Z")
        self.assertEqual(state["monitor"]["continuous_since"], "2026-01-01T00:00:00Z")
        trader._record_successful_cycle(state, instruments, "2026-01-01T01:00:00Z")
        self.assertEqual(state["monitor"]["continuous_since"], "2026-01-01T01:00:00Z")
        self.assertEqual(len(state["monitor"]["coverage_interruptions"]), 1)

    def test_portfolio_mark_uses_executable_side_and_deduplicates(self) -> None:
        timestamp = pd.Timestamp("2026-01-01T00:00:00Z")
        bid = candle(timestamp, 1.01)
        ask = candle(timestamp, 1.0102)
        position = ShadowPosition(
            instrument="EUR_USD",
            side="BUY",
            signal_time="2025-12-31T21:00:00Z",
            decision_time="2026-01-01T00:00:00Z",
            opened_at="2025-12-31T23:00:00Z",
            signal_open=0.99,
            signal_close=1.01,
            signal_band=1.005,
            entry_bid=0.9998,
            entry_ask=1.0,
            entry_price=1.0,
            entry_atr=0.01,
            stop_loss=0.985,
        )
        state = {
            "instruments": {"EUR_USD": {"position": position.__dict__.copy()}},
            "closed_trades": [],
            "portfolio_marks": [],
        }
        market = {"EUR_USD": (bid, ask)}
        OandaH3ShadowTrader._record_portfolio_mark(state, market, timestamp)
        OandaH3ShadowTrader._record_portfolio_mark(state, market, timestamp)
        self.assertEqual(len(state["portfolio_marks"]), 1)
        self.assertAlmostEqual(
            state["portfolio_marks"][0]["instruments"]["EUR_USD"]["pnl_atr_gross"],
            1.0,
        )

    def test_shadow_rejects_order_enabled_broker(self) -> None:
        broker = SimpleNamespace(config=SimpleNamespace(allow_order_submission=True))
        with self.assertRaisesRegex(ValueError, "disable order submission"):
            OandaH3ShadowTrader(broker)  # type: ignore[arg-type]

    def test_market_history_is_full_once_then_incremental(self) -> None:
        start = pd.Timestamp("2026-01-01T00:00:00Z")
        history = [
            candle(start + pd.Timedelta(minutes=15 * i), 1.0)
            for i in range(1500)
        ]

        class Broker:
            config = SimpleNamespace(allow_order_submission=False)

            def __init__(self) -> None:
                self.counts = []

            def get_bid_ask_candles(self, instrument, granularity, count):
                self.counts.append(count)
                return history[-count:], history[-count:]

        broker = Broker()
        with tempfile.TemporaryDirectory() as directory:
            trader = OandaH3ShadowTrader(
                broker,  # type: ignore[arg-type]
                OandaH3ShadowSettings(
                    candle_count=1500,
                    incremental_candle_count=64,
                    state_path=Path(directory) / "state.json",
                ),
            )
            self.assertEqual(len(trader._aligned_m15("EUR_USD")[0]), 1500)
            self.assertEqual(len(trader._aligned_m15("EUR_USD")[0]), 1500)
            self.assertEqual(broker.counts, [1500, 64])

    def test_stop_is_processed_before_any_rsi_checkpoint(self) -> None:
        start = pd.Timestamp("2026-01-01T00:00:00Z")
        bid = [candle(start + pd.Timedelta(minutes=15 * i), 1.0) for i in range(1500)]
        ask = [candle(start + pd.Timedelta(minutes=15 * i), 1.0002) for i in range(1500)]
        last = bid[-1]
        bid[-1] = Candle(
            time=last.time,
            open=1.0,
            high=1.02,
            low=0.98,
            close=1.02,
            volume=10.0,
        )
        with tempfile.TemporaryDirectory() as directory:
            broker = SimpleNamespace(config=SimpleNamespace(allow_order_submission=False))
            trader = OandaH3ShadowTrader(
                broker,  # type: ignore[arg-type]
                OandaH3ShadowSettings(state_path=Path(directory) / "state.json"),
            )
            position = ShadowPosition(
                instrument="EUR_USD",
                side="BUY",
                signal_time=bid[-3].time,
                decision_time=bid[-2].time,
                opened_at=bid[-2].time,
                signal_open=0.99,
                signal_close=1.01,
                signal_band=1.005,
                entry_bid=0.9999,
                entry_ask=1.0,
                entry_price=1.0,
                entry_atr=0.01,
                stop_loss=0.985,
            )
            instrument_state = {
                "last_evaluated_h3": None,
                "last_processed_m15": bid[-2].time,
                "position": position.__dict__.copy(),
            }
            state = {
                "closed_trades": [],
                "skipped_signals": [],
                "checkpoints": [],
                "instruments": {"EUR_USD": instrument_state},
            }
            trader._process_position(state, "EUR_USD", instrument_state, bid, ask)
            self.assertIsNone(instrument_state["position"])
            self.assertEqual(state["closed_trades"][0]["exit_reason"], "STOP")
            self.assertEqual(state["closed_trades"][0]["pnl_atr_gross"], -1.5)


if __name__ == "__main__":
    unittest.main()
