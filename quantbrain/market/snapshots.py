"""Build the legacy QuantBrain snapshot schema from normalized candles."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from quantbrain.domain import Candle
from quantbrain.market.indicators import (
    adx,
    atr,
    bollinger_bands,
    ema,
    macd,
    require_tail,
    rsi,
    sma,
)


TIMEFRAME_IDS = {
    "M1": 1,
    "M5": 5,
    "M15": 15,
    "M30": 30,
    "H1": 16385,
    "H2": 16386,
    "H3": 16387,
    "H4": 16388,
    "H6": 16390,
    "H12": 16396,
    "D": 16408,
}


class QuantBrainSnapshotBuilder:
    """Translate broker candles into the schema currently emitted by MQL5.

    The moving-average choices intentionally mirror the existing MQL5 source:
    the fields named ``ema_50`` and ``ema_100`` contain SMA values, and the
    field named ``lwa_240`` contains EMA values. Renaming/correcting those
    fields requires model retraining and is therefore deferred.
    """

    def __init__(self, output_bars: int = 50) -> None:
        if output_bars < 25:
            raise ValueError("at least 25 output bars are required")
        self.output_bars = output_bars

    def build(self, candles: Sequence[Candle], granularity: str) -> dict[str, Any]:
        if granularity not in TIMEFRAME_IDS:
            raise ValueError(f"unsupported granularity: {granularity}")
        if len(candles) < 260:
            raise ValueError("at least 260 chronological candles are required for indicator warm-up")
        if any(candles[index].time > candles[index + 1].time for index in range(len(candles) - 1)):
            raise ValueError("candles must be chronological")

        close = [candle.close for candle in candles]
        high = [candle.high for candle in candles]
        low = [candle.low for candle in candles]

        ma_5 = sma(close, 5)
        sma_25 = sma(close, 25)
        legacy_ema_50 = sma(close, 50)
        legacy_ema_100 = sma(close, 100)
        ema_200 = ema(close, 200)
        legacy_lwa_240 = ema(close, 240)
        rsi_values = rsi(close, 14)
        macd_main, macd_signal, macd_histogram = macd(close, 10, 21, 7)
        adx_main, plus_di, minus_di = adx(high, low, close, 14)
        upper, middle, lower = bollinger_bands(close, 20, 2.0)
        atr_values = atr(high, low, close, 14)

        count = self.output_bars
        selected_candles = candles[-count:]
        historical_reference = candles[-101] if len(candles) >= 101 else candles[0]
        snapshot: dict[str, Any] = {
            "time": selected_candles[-1].time,
            "timeframe": TIMEFRAME_IDS[granularity],
            "candles": [candle.as_quantbrain_dict() for candle in selected_candles],
            # The legacy MQL5 code reads the single candle at shift 100 rather
            # than calculating a 100-bar extreme. Preserve that behavior here.
            "recent_high": historical_reference.high,
            "recent_low": historical_reference.low,
            "ma_5": require_tail(ma_5, count, "ma_5"),
            "sma_25": require_tail(sma_25, count, "sma_25"),
            "ema_50": require_tail(legacy_ema_50, count, "legacy ema_50"),
            "ema_100": require_tail(legacy_ema_100, count, "legacy ema_100"),
            "ema_200": require_tail(ema_200, count, "ema_200"),
            "lwa_240": require_tail(legacy_lwa_240, count, "legacy lwa_240"),
            "rsi": require_tail(rsi_values, count, "rsi"),
            "macd": require_tail(macd_main, count, "macd"),
            "macd_signal": require_tail(macd_signal, count, "macd signal"),
            "macd_histogram": require_tail(macd_histogram, count, "macd histogram"),
            "adx_main": require_tail(adx_main, count, "adx"),
            "di_plus": require_tail(plus_di, count, "di_plus"),
            "di_minus": require_tail(minus_di, count, "di_minus"),
            # MQL5 field aliases used by the legacy rule-based strategies.
            "adx_plus_di": require_tail(plus_di, count, "adx_plus_di"),
            "adx_minus_di": require_tail(minus_di, count, "adx_minus_di"),
            "ibb_upper": require_tail(upper, count, "Bollinger upper"),
            "ibb_middle": require_tail(middle, count, "Bollinger middle"),
            "ibb_lower": require_tail(lower, count, "Bollinger lower"),
            "atr": require_tail(atr_values, count, "atr"),
        }

        # These summaries reproduce trendGroup() in the MQL5 EA.  Profiles 1
        # and 2 use the first two groups extensively.
        trend_sources = {
            "ma_5_trend": snapshot["ma_5"],
            "sma_25_trend": snapshot["sma_25"],
            "ema_50_trend": snapshot["ema_50"],
            "ema_100_trend": snapshot["ema_100"],
            "ema_200_trend": snapshot["ema_200"],
            "lwa_240_trend": snapshot["lwa_240"],
            "rsi_trend": snapshot["rsi"],
            "macd_trend": snapshot["macd"],
            "signal_trend": snapshot["macd_signal"],
            "histogram_trend": snapshot["macd_histogram"],
            "adx_main_trend": snapshot["adx_main"],
            "adx_plus_di_trend": snapshot["adx_plus_di"],
            "adx_minus_di_trend": snapshot["adx_minus_di"],
            "ibb_upper_trend": snapshot["ibb_upper"],
            "ibb_middle_trend": snapshot["ibb_middle"],
            "ibb_lower_trend": snapshot["ibb_lower"],
            "atr_trend": snapshot["atr"],
        }
        for field, values in trend_sources.items():
            snapshot[field] = _legacy_trend_groups(values)

        snapshot["processed_candles"] = _legacy_processed_candles(selected_candles)

        # The TopBottomWarning indicator call is commented out in the current
        # EA.  MQL5 therefore leaves the resized numeric arrays at zero and the
        # resized enum structures at their zero value (TREND_UPWARD).  Preserve
        # that surprising behavior until the indicator itself is restored.
        for field in ("tbw_ratio", "tbw_ratioAvg", "tbw_ratioStd", "tbw_ratioAdj"):
            snapshot[field] = [0.0] * count
        default_tbw_trend = [_trend_result("UPWARD", 0.0) for _ in range(5)]
        for field in (
            "tbw_ratio_trend",
            "tbw_ratioAvg_trend",
            "tbw_ratioStd_trend",
            "tbw_ratioAdj_trend",
        ):
            snapshot[field] = [dict(item) for item in default_tbw_trend]
        return snapshot


def _legacy_trend_groups(values: Sequence[float]) -> list[dict[str, float | str | int]]:
    """Mirror the five hard-coded MQL5 trendGroup windows."""

    if len(values) < 50:
        # SnapshotBuilder historically allowed shorter output windows.  They
        # remain valid for consumers that do not use the legacy rule engine.
        return []
    values = values[-50:]
    return [
        _analyze_legacy_trend(values, 47, 49),
        _analyze_legacy_trend(values, 46, 48),
        _analyze_legacy_trend(values, 35, 48),
        _analyze_legacy_trend(values, 10, 49),
        _analyze_legacy_trend(values, 0, 48),
    ]


def _analyze_legacy_trend(
    values: Sequence[float], start: int, end: int
) -> dict[str, float | str | int]:
    window = [float(item) for item in values[start : end + 1]]
    positive = sum(right > left for left, right in zip(window, window[1:]))
    negative = sum(right < left for left, right in zip(window, window[1:]))
    direction = "UPWARD" if positive > negative else ("DOWNWARD" if negative > positive else "UNCERTAIN")
    size = len(window)
    x_mean = (size - 1) / 2.0
    y_mean = sum(window) / size
    denominator = sum((index - x_mean) ** 2 for index in range(size))
    slope = (
        sum((index - x_mean) * (value - y_mean) for index, value in enumerate(window))
        / denominator
        if denominator
        else 0.0
    )
    return _trend_result(direction, slope)


def _trend_result(direction: str, slope: float) -> dict[str, float | str | int]:
    intensity = 1 if (direction == "UPWARD" and slope > 0) or (direction == "DOWNWARD" and slope < 0) else -1
    if direction == "UNCERTAIN":
        intensity = 0
    return {"trend_type": direction, "slope": slope, "trendIntensity": intensity}


def _legacy_processed_candles(candles: Sequence[Candle]) -> list[dict[str, float | int]]:
    """Reproduce the EA's containment-combined candles, newest group first."""

    newest_first = list(reversed(candles))
    groups: list[tuple[int, int]] = []
    index = len(newest_first) - 1
    while index >= 0:
        left = newest_first[index]
        current_start = index
        combined = 1
        probe = index - 1
        while probe >= 0:
            right = newest_first[probe]
            if left.high >= right.high and left.low <= right.low:
                combined += 1
                current_start = probe
                probe -= 1
            else:
                break
        groups.append((current_start, combined))
        index = current_start - 1

    result: list[dict[str, float | int]] = []
    for start, combined in reversed(groups):
        selected = newest_first[start : start + combined]
        result.append(
            {
                "maxHigh": max(item.high for item in selected),
                "maxLow": max(item.low for item in selected),
                "minHigh": min(item.high for item in selected),
                "minLow": min(item.low for item in selected),
                "startIndex": start,
                "endIndex": start + combined - 1,
            }
        )
    return result
