"""Build the legacy QuantBrain snapshot schema from normalized candles."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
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


@dataclass(frozen=True)
class SnapshotParameters:
    """Indicator contract for one P1/P2 instrument preset.

    Defaults reproduce the legacy EUR/USD snapshot exactly.  The historically
    misleading field names remain part of the strategy contract: ``ema_50`` and
    ``ema_100`` use SMA, while ``lwa_240`` uses EMA.
    """

    output_bars: int = 50
    ma_5_period: int = 5
    sma_25_period: int = 25
    legacy_ema_50_period: int = 50
    legacy_ema_100_period: int = 100
    ema_200_period: int = 200
    legacy_lwa_240_period: int = 240
    rsi_period: int = 14
    macd_fast_period: int = 10
    macd_slow_period: int = 21
    macd_signal_period: int = 7
    adx_period: int = 14
    bollinger_period: int = 20
    bollinger_deviations: float = 2.0
    atr_period: int = 14
    historical_reference_shift: int = 100
    trend_windows: tuple[tuple[int, int], ...] = (
        (47, 49), (46, 48), (35, 48), (10, 49), (0, 48)
    )

    def __post_init__(self) -> None:
        periods = (
            self.ma_5_period, self.sma_25_period, self.legacy_ema_50_period,
            self.legacy_ema_100_period, self.ema_200_period,
            self.legacy_lwa_240_period, self.rsi_period,
            self.macd_fast_period, self.macd_slow_period,
            self.macd_signal_period, self.adx_period, self.bollinger_period,
            self.atr_period, self.historical_reference_shift,
        )
        if min(periods) <= 0 or self.output_bars < 25:
            raise ValueError("snapshot periods must be positive and output_bars at least 25")
        if self.macd_fast_period >= self.macd_slow_period:
            raise ValueError("MACD fast period must be shorter than slow period")
        if self.bollinger_deviations <= 0:
            raise ValueError("Bollinger deviations must be positive")
        if len(self.trend_windows) != 5:
            raise ValueError("the P1/P2 contract requires five trend windows")
        for start, end in self.trend_windows:
            if start < 0 or end < start or end >= self.output_bars:
                raise ValueError("trend windows must fit inside output_bars")

    @property
    def minimum_candle_count(self) -> int:
        longest_period = max(
            self.ma_5_period,
            self.sma_25_period,
            self.legacy_ema_50_period,
            self.legacy_ema_100_period,
            self.ema_200_period,
            self.legacy_lwa_240_period,
            self.rsi_period,
            self.macd_slow_period + self.macd_signal_period,
            self.adx_period * 2,
            self.bollinger_period,
            self.atr_period,
        )
        return max(
            260,
            longest_period + self.output_bars - 1,
            self.historical_reference_shift + 1,
        )


class QuantBrainSnapshotBuilder:
    """Translate broker candles into the schema currently emitted by MQL5.

    The moving-average choices intentionally mirror the existing MQL5 source:
    the fields named ``ema_50`` and ``ema_100`` contain SMA values, and the
    field named ``lwa_240`` contains EMA values. Renaming/correcting those
    fields requires model retraining and is therefore deferred.
    """

    def __init__(
        self,
        output_bars: int = 50,
        parameters: SnapshotParameters | None = None,
    ) -> None:
        # Keep the positional output_bars API for existing callers.  Pair
        # presets use ``parameters`` and may not also override it positionally.
        if parameters is not None and output_bars != 50:
            raise ValueError("pass output_bars through SnapshotParameters")
        self.parameters = parameters or SnapshotParameters(output_bars=output_bars)
        self.output_bars = self.parameters.output_bars

    def build(self, candles: Sequence[Candle], granularity: str) -> dict[str, Any]:
        if granularity not in TIMEFRAME_IDS:
            raise ValueError(f"unsupported granularity: {granularity}")
        minimum = self.parameters.minimum_candle_count
        if len(candles) < minimum:
            raise ValueError(
                f"at least {minimum} chronological candles are required for indicator warm-up"
            )
        if any(candles[index].time > candles[index + 1].time for index in range(len(candles) - 1)):
            raise ValueError("candles must be chronological")

        close = [candle.close for candle in candles]
        high = [candle.high for candle in candles]
        low = [candle.low for candle in candles]

        p = self.parameters
        ma_5 = sma(close, p.ma_5_period)
        sma_25 = sma(close, p.sma_25_period)
        legacy_ema_50 = sma(close, p.legacy_ema_50_period)
        legacy_ema_100 = sma(close, p.legacy_ema_100_period)
        ema_200 = ema(close, p.ema_200_period)
        legacy_lwa_240 = ema(close, p.legacy_lwa_240_period)
        rsi_values = rsi(close, p.rsi_period)
        macd_main, macd_signal, macd_histogram = macd(
            close, p.macd_fast_period, p.macd_slow_period, p.macd_signal_period
        )
        adx_main, plus_di, minus_di = adx(high, low, close, p.adx_period)
        upper, middle, lower = bollinger_bands(
            close, p.bollinger_period, p.bollinger_deviations
        )
        atr_values = atr(high, low, close, p.atr_period)

        count = self.output_bars
        selected_candles = candles[-count:]
        reference_index = p.historical_reference_shift + 1
        historical_reference = candles[-reference_index] if len(candles) >= reference_index else candles[0]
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
            snapshot[field] = _trend_groups(values, p.trend_windows)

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

    return _trend_groups(values, SnapshotParameters().trend_windows)


def _trend_groups(
    values: Sequence[float], windows: Sequence[tuple[int, int]]
) -> list[dict[str, float | str | int]]:
    """Summarize configured windows while retaining the legacy direction rule."""

    required = max(end for _, end in windows) + 1
    if len(values) < required:
        # SnapshotBuilder historically allowed shorter output windows.  They
        # remain valid for consumers that do not use the legacy rule engine.
        return []
    values = values[-required:]
    return [_analyze_legacy_trend(values, start, end) for start, end in windows]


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
