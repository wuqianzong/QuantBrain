"""Dependency-free, MetaTrader-compatible indicator functions.

Inputs and outputs are chronological (oldest to newest). Warm-up positions are
represented as ``None``; snapshot construction removes them by fetching enough
history before selecting the final decision window.  Recursive calculations
intentionally follow MetaTrader 5's standard indicator implementations because
the inherited QuantBrain strategies were designed and tested against them.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


NumberSeries = Sequence[float]
OptionalSeries = list[float | None]
METATRADER_INDICATOR_CONTRACT = "mt5-standard-v1"


def sma(values: NumberSeries, period: int) -> OptionalSeries:
    _validate_period(period)
    result: OptionalSeries = [None] * len(values)
    window_sum = 0.0
    for index, value in enumerate(values):
        window_sum += value
        if index >= period:
            window_sum -= values[index - period]
        if index >= period - 1:
            result[index] = window_sum / period
    return result


def ema(values: NumberSeries, period: int) -> OptionalSeries:
    """Return MetaTrader ``MODE_EMA`` values.

    MetaTrader seeds an EMA with the first available input value, rather than
    with an SMA after one full period.  The period still controls the recursive
    smoothing factor.
    """

    _validate_period(period)
    result: OptionalSeries = [None] * len(values)
    if not values:
        return result
    alpha = 2.0 / (period + 1.0)
    previous = float(values[0])
    result[0] = previous
    for index in range(1, len(values)):
        previous = (values[index] - previous) * alpha + previous
        result[index] = previous
    return result


def rsi(values: NumberSeries, period: int = 14) -> OptionalSeries:
    _validate_period(period)
    result: OptionalSeries = [None] * len(values)
    if len(values) <= period:
        return result
    gains: list[float] = []
    losses: list[float] = []
    for index in range(1, period + 1):
        change = values[index] - values[index - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    result[period] = _rsi_value(avg_gain, avg_loss)
    for index in range(period + 1, len(values)):
        change = values[index] - values[index - 1]
        avg_gain = ((period - 1) * avg_gain + max(change, 0.0)) / period
        avg_loss = ((period - 1) * avg_loss + max(-change, 0.0)) / period
        result[index] = _rsi_value(avg_gain, avg_loss)
    return result


def true_range(high: NumberSeries, low: NumberSeries, close: NumberSeries) -> list[float]:
    _same_length(high, low, close)
    result: list[float] = []
    for index in range(len(close)):
        if index == 0:
            result.append(high[index] - low[index])
        else:
            result.append(
                max(
                    high[index] - low[index],
                    abs(high[index] - close[index - 1]),
                    abs(low[index] - close[index - 1]),
                )
            )
    return result


def atr(
    high: NumberSeries,
    low: NumberSeries,
    close: NumberSeries,
    period: int = 14,
) -> OptionalSeries:
    """Return MetaTrader ``iATR`` values.

    Standard MT5 ``iATR`` is a rolling simple average of True Range.  Its first
    value is at index ``period`` and uses TR values 1..period; TR[0] is excluded
    because there is no previous close.
    """

    _validate_period(period)
    ranges = true_range(high, low, close)
    result: OptionalSeries = [None] * len(ranges)
    if len(ranges) <= period:
        return result
    previous = sum(ranges[1 : period + 1]) / period
    result[period] = previous
    for index in range(period + 1, len(ranges)):
        previous += (ranges[index] - ranges[index - period]) / period
        result[index] = previous
    return result


def macd(
    values: NumberSeries,
    fast_period: int = 10,
    slow_period: int = 21,
    signal_period: int = 7,
) -> tuple[OptionalSeries, OptionalSeries, OptionalSeries]:
    """Return the MetaTrader-compatible MACD, signal and OsMA series.

    MetaTrader's built-in ``iMACD`` uses EMA for the fast and slow price
    averages and SMA for the signal line.  The legacy QuantBrain EA further
    changes the usual periods to 10/21/7.  Keeping the SMA here is important:
    an EMA signal changes crossover timing and therefore changes both the
    rule-based profiles and any model features derived from this snapshot.
    """
    fast = ema(values, fast_period)
    slow = ema(values, slow_period)
    main: OptionalSeries = [None] * len(values)
    valid_main: list[float] = []
    valid_indices: list[int] = []
    for index, (fast_value, slow_value) in enumerate(zip(fast, slow)):
        if fast_value is not None and slow_value is not None:
            value = fast_value - slow_value
            main[index] = value
            valid_main.append(value)
            valid_indices.append(index)

    signal: OptionalSeries = [None] * len(values)
    valid_signal = sma(valid_main, signal_period)
    for index, value in zip(valid_indices, valid_signal):
        signal[index] = value

    histogram: OptionalSeries = [None] * len(values)
    for index, (main_value, signal_value) in enumerate(zip(main, signal)):
        if main_value is not None and signal_value is not None:
            histogram[index] = main_value - signal_value
    return main, signal, histogram


def bollinger_bands(
    values: NumberSeries,
    period: int = 20,
    deviations: float = 2.0,
) -> tuple[OptionalSeries, OptionalSeries, OptionalSeries]:
    middle = sma(values, period)
    upper: OptionalSeries = [None] * len(values)
    lower: OptionalSeries = [None] * len(values)
    for index in range(period - 1, len(values)):
        mean = middle[index]
        if mean is None:
            continue
        window = values[index - period + 1 : index + 1]
        variance = sum((value - mean) ** 2 for value in window) / period
        standard_deviation = math.sqrt(variance)
        upper[index] = mean + deviations * standard_deviation
        lower[index] = mean - deviations * standard_deviation
    return upper, middle, lower


def adx(
    high: NumberSeries,
    low: NumberSeries,
    close: NumberSeries,
    period: int = 14,
) -> tuple[OptionalSeries, OptionalSeries, OptionalSeries]:
    """Return MetaTrader standard ``iADX`` main, +DI and -DI buffers.

    MT5's ``iADX`` is not ``iADXWilder``.  It first normalizes each bar's
    directional movement by that bar's True Range, then applies an EMA to +DI,
    -DI, and DX.  All three recursive buffers are seeded with zero.
    """

    _validate_period(period)
    _same_length(high, low, close)
    size = len(close)
    adx_values: OptionalSeries = [0.0] * size
    plus_di: OptionalSeries = [0.0] * size
    minus_di: OptionalSeries = [0.0] * size
    if size < 2:
        return adx_values, plus_di, minus_di

    tr = true_range(high, low, close)
    alpha = 2.0 / (period + 1.0)
    previous_plus = 0.0
    previous_minus = 0.0
    previous_adx = 0.0
    for index in range(1, size):
        upward = high[index] - high[index - 1]
        downward = low[index - 1] - low[index]
        raw_plus = max(upward, 0.0)
        raw_minus = max(downward, 0.0)
        if raw_plus > raw_minus:
            raw_minus = 0.0
        elif raw_plus < raw_minus:
            raw_plus = 0.0
        else:
            raw_plus = raw_minus = 0.0

        if tr[index] > 0.0:
            raw_plus = 100.0 * raw_plus / tr[index]
            raw_minus = 100.0 * raw_minus / tr[index]
        else:
            raw_plus = raw_minus = 0.0

        previous_plus = raw_plus * alpha + previous_plus * (1.0 - alpha)
        previous_minus = raw_minus * alpha + previous_minus * (1.0 - alpha)
        plus_di[index] = previous_plus
        minus_di[index] = previous_minus

        denominator = previous_plus + previous_minus
        dx = 100.0 * abs(previous_plus - previous_minus) / denominator if denominator else 0.0
        previous_adx = dx * alpha + previous_adx * (1.0 - alpha)
        adx_values[index] = previous_adx
    return adx_values, plus_di, minus_di


def require_tail(values: OptionalSeries, count: int, name: str) -> list[float]:
    if count < 1 or len(values) < count:
        raise ValueError(f"not enough {name} values")
    tail = values[-count:]
    if any(value is None or not math.isfinite(value) for value in tail):
        raise ValueError(f"{name} is not fully warmed up")
    return [float(value) for value in tail if value is not None]


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    relative_strength = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + relative_strength)


def _validate_period(period: int) -> None:
    if period < 1:
        raise ValueError("indicator period must be positive")


def _same_length(*series: NumberSeries) -> None:
    if len({len(values) for values in series}) > 1:
        raise ValueError("indicator input series must have equal lengths")
