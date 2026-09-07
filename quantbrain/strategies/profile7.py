"""Profile 7: OANDA-native H4 trend pullback and resumption rules.

This module contains only deterministic strategy mechanics.  It deliberately
does not know about broker credentials, models, order submission, or research
periods, which keeps the historical and eventual shadow implementations on the
same rule contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, ema


PROFILE7_SCHEMA = "oanda-profile7-h4-trend-pullback-v1"
PROFILE7_STRATEGY_ID = "oanda_profile7_h4_trend_pullback_001"


@dataclass(frozen=True)
class Profile7Config:
    strategy_id: str = PROFILE7_STRATEGY_ID
    primary_granularity: str = "H4"
    fast_ema_period: int = 20
    medium_ema_period: int = 60
    slow_ema_period: int = 120
    slope_lookback_bars: int = 10
    atr_period: int = 14
    maximum_recovery_distance_atr: float = 0.75
    initial_stop_atr: float = 2.0
    trailing_stop_atr: float = 3.0
    maximum_holding_days: int = 90

    def __post_init__(self) -> None:
        if not self.strategy_id:
            raise ValueError("strategy_id is required")
        if self.primary_granularity != "H4":
            raise ValueError("Profile 7 v1 requires H4 candles")
        if not (1 < self.fast_ema_period < self.medium_ema_period < self.slow_ema_period):
            raise ValueError("EMA periods must be ordered fast < medium < slow")
        if self.slope_lookback_bars < 1 or self.atr_period < 2:
            raise ValueError("lookback periods are invalid")
        if self.maximum_recovery_distance_atr <= 0:
            raise ValueError("maximum recovery distance must be positive")
        if self.initial_stop_atr <= 0 or self.trailing_stop_atr <= 0:
            raise ValueError("stop multiples must be positive")
        if self.maximum_holding_days < 1:
            raise ValueError("maximum holding period must be positive")


@dataclass(frozen=True)
class Profile7Signal:
    side: OrderSide
    signal_index: int
    signal_close: float
    fast_ema: float
    medium_ema: float
    slow_ema: float
    atr: float


def profile7_signal_at(
    opens: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    index: int,
    config: Profile7Config | None = None,
) -> Profile7Signal | None:
    """Return a signal using completed candles no later than ``index``.

    The regime is an ordered three-EMA trend with a confirming medium-EMA
    slope.  Entry requires price to recover the fast EMA after a one-bar-or-
    longer pullback.  A same-direction candle and a distance cap reject gap or
    exhaustion bars.  Execution belongs to the next H4 open, outside this
    function.
    """

    signals = profile7_signal_series(opens, highs, lows, closes, config)
    if index <= 0 or index >= len(signals):
        raise IndexError("signal index must have a preceding candle")
    return signals[index]


def profile7_signal_series(
    opens: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    config: Profile7Config | None = None,
) -> list[Profile7Signal | None]:
    """Calculate the complete causal signal series in one indicator pass."""

    cfg = config or Profile7Config()
    size = len(closes)
    if not (len(opens) == len(highs) == len(lows) == size):
        raise ValueError("OHLC series must have equal lengths")
    fast = ema(closes, cfg.fast_ema_period)
    medium = ema(closes, cfg.medium_ema_period)
    slow = ema(closes, cfg.slow_ema_period)
    atr_values = atr(highs, lows, closes, cfg.atr_period)
    result: list[Profile7Signal | None] = [None] * size
    for index in range(1, size):
        slope_index = index - cfg.slope_lookback_bars
        if slope_index < 0:
            continue
        required = (
            fast[index - 1], fast[index], medium[slope_index],
            medium[index], slow[index], atr_values[index],
        )
        if any(value is None for value in required):
            continue
        previous_fast = float(fast[index - 1])
        current_fast = float(fast[index])
        current_medium = float(medium[index])
        previous_medium = float(medium[slope_index])
        current_slow = float(slow[index])
        current_atr = float(atr_values[index])
        if current_atr <= 0:
            continue
        long_regime = current_fast > current_medium > current_slow and current_medium > previous_medium
        short_regime = current_fast < current_medium < current_slow and current_medium < previous_medium
        long_recovery = (
            closes[index - 1] <= previous_fast
            and closes[index] > current_fast
            and closes[index] > opens[index]
            and closes[index] - current_fast <= cfg.maximum_recovery_distance_atr * current_atr
        )
        short_recovery = (
            closes[index - 1] >= previous_fast
            and closes[index] < current_fast
            and closes[index] < opens[index]
            and current_fast - closes[index] <= cfg.maximum_recovery_distance_atr * current_atr
        )
        side = OrderSide.BUY if long_regime and long_recovery else None
        if short_regime and short_recovery:
            side = OrderSide.SELL
        if side is not None:
            result[index] = Profile7Signal(
                side, index, float(closes[index]), current_fast,
                current_medium, current_slow, current_atr,
            )
    return result


def initial_stop(entry_price: float, side: OrderSide, entry_atr: float, multiple: float = 2.0) -> float:
    if entry_price <= 0 or entry_atr <= 0 or multiple <= 0:
        raise ValueError("entry price, ATR and stop multiple must be positive")
    direction = 1.0 if side is OrderSide.BUY else -1.0
    return entry_price - direction * multiple * entry_atr


def ratchet_trailing_stop(
    current_stop: float,
    side: OrderSide,
    favorable_extreme: float,
    current_atr: float,
    multiple: float = 3.0,
) -> float:
    if min(current_stop, favorable_extreme, current_atr, multiple) <= 0:
        raise ValueError("trailing-stop inputs must be positive")
    candidate = (
        favorable_extreme - multiple * current_atr
        if side is OrderSide.BUY
        else favorable_extreme + multiple * current_atr
    )
    return max(current_stop, candidate) if side is OrderSide.BUY else min(current_stop, candidate)
