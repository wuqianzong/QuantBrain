"""OANDA-native Profile 5 v2 feature engineering.

The entry rule remains the broker-neutral Profile 5 Bollinger breakout.  This
module describes market state at the following decision quote without relying
on any future candle or on the legacy MetaTrader feature packet.
"""

from __future__ import annotations

import math
from datetime import datetime
from statistics import median
from typing import Mapping, Sequence

from quantbrain.domain import Candle, OrderSide, Quote
from quantbrain.market.indicators import adx, atr, bollinger_bands, rsi, sma


PROFILE5_V2_SCHEMA = "oanda-profile5-v2.0"
PROFILE5_V2_FEATURE_NAMES = (
    "breakout_close_atr",
    "breakout_wick_atr",
    "signal_body_atr",
    "signal_range_atr",
    "signal_close_location",
    "bollinger_width_atr",
    "bollinger_width_change_6",
    "entry_gap_atr",
    "h1_return_3_atr",
    "h1_return_6_atr",
    "h1_return_12_atr",
    "h1_return_24_atr",
    "h1_return_48_atr",
    "h1_efficiency_6",
    "h1_efficiency_12",
    "h1_efficiency_24",
    "h1_realized_vol_ratio_6_24",
    "h1_range_ratio_6_24",
    "activity_log_ratio_24",
    "activity_same_hour_log_ratio",
    "spread_atr",
    "hour_sin",
    "hour_cos",
    "weekday_sin",
    "weekday_cos",
    "h4_return_1_atr",
    "h4_return_3_atr",
    "h4_return_6_atr",
    "h4_trend_sma25_atr",
    "h4_di_imbalance",
    "h4_adx_level",
    "h4_adx_slope_3",
    "h4_rsi_directional",
    "h4_efficiency_6",
)

CROSS_CURRENCY_INSTRUMENTS = (
    "EUR_GBP",
    "EUR_JPY",
    "EUR_CHF",
    "GBP_USD",
    "USD_JPY",
    "USD_CHF",
)
PROFILE5_V2_CROSS_FEATURE_NAMES = (
    "cross_eur_minus_usd_3",
    "cross_eur_minus_usd_6",
    "cross_eur_minus_usd_12",
    "cross_eur_minus_usd_24",
    "cross_eur_minus_usd_48",
    "cross_relative_slope_6_24",
    "cross_eur_coherence_24",
    "cross_usd_coherence_24",
    "cross_dispersion_24",
)


def extract_profile5_v2_features(
    h1_completed: Sequence[Candle],
    h4_completed: Sequence[Candle],
    quote: Quote,
    side: OrderSide,
) -> dict[str, float]:
    """Return causal, direction-aligned OANDA features for one candidate."""

    if len(h1_completed) < 100 or len(h4_completed) < 100:
        raise ValueError("Profile 5 v2 requires at least 100 completed H1 and H4 candles")
    direction = 1.0 if side is OrderSide.BUY else -1.0
    h1_close = [item.close for item in h1_completed]
    h1_high = [item.high for item in h1_completed]
    h1_low = [item.low for item in h1_completed]
    h1_atr = _last(atr(h1_high, h1_low, h1_close, 14), "H1 ATR")
    upper, _, lower = bollinger_bands(h1_close, 20, 2.0)
    signal = h1_completed[-1]
    active_band = _last(upper if side is OrderSide.BUY else lower, "Bollinger band")
    signal_range = max(signal.high - signal.low, 1e-12)
    entry = quote.ask if side is OrderSide.BUY else quote.bid

    widths: list[float] = []
    for upper_value, lower_value in zip(upper[-7:], lower[-7:]):
        if upper_value is None or lower_value is None:
            raise ValueError("Bollinger width is not warmed up")
        widths.append(float(upper_value - lower_value))
    previous_width = median(widths[:-1])

    h4_close = [item.close for item in h4_completed]
    h4_high = [item.high for item in h4_completed]
    h4_low = [item.low for item in h4_completed]
    h4_atr = _last(atr(h4_high, h4_low, h4_close, 14), "H4 ATR")
    h4_sma25 = _last(sma(h4_close, 25), "H4 SMA25")
    h4_adx, h4_plus, h4_minus = adx(h4_high, h4_low, h4_close, 14)
    adx_now = _last(h4_adx, "H4 ADX")
    plus_now = _last(h4_plus, "H4 +DI")
    minus_now = _last(h4_minus, "H4 -DI")
    rsi_now = _last(rsi(h4_close, 14), "H4 RSI")

    signal_timestamp = _timestamp(signal.time)
    decision_timestamp = _timestamp(quote.time)
    hour_angle = 2.0 * math.pi * decision_timestamp.hour / 24.0
    weekday_angle = 2.0 * math.pi * decision_timestamp.weekday() / 5.0
    same_hour_activity = [
        item.volume
        for item in h1_completed[-24 * 14 : -1]
        if _timestamp(item.time).hour == signal_timestamp.hour
    ]
    activity_reference = median(same_hour_activity) if same_hour_activity else median(
        item.volume for item in h1_completed[-25:-1]
    )

    result = {
        "breakout_close_atr": direction * (signal.close - active_band) / h1_atr,
        "breakout_wick_atr": (
            (signal.high - active_band) / h1_atr
            if side is OrderSide.BUY
            else (active_band - signal.low) / h1_atr
        ),
        "signal_body_atr": direction * (signal.close - signal.open) / h1_atr,
        "signal_range_atr": signal_range / h1_atr,
        "signal_close_location": (
            (signal.close - signal.low) / signal_range
            if side is OrderSide.BUY
            else (signal.high - signal.close) / signal_range
        ),
        "bollinger_width_atr": widths[-1] / h1_atr,
        "bollinger_width_change_6": math.log(max(widths[-1], 1e-12) / max(previous_width, 1e-12)),
        "entry_gap_atr": direction * (entry - signal.close) / h1_atr,
        "h1_realized_vol_ratio_6_24": _realized_vol_ratio(h1_close, 6, 24),
        "h1_range_ratio_6_24": _range_ratio(h1_completed, 6, 24),
        "activity_log_ratio_24": math.log(
            (signal.volume + 1.0) / (median(item.volume for item in h1_completed[-25:-1]) + 1.0)
        ),
        "activity_same_hour_log_ratio": math.log((signal.volume + 1.0) / (activity_reference + 1.0)),
        "spread_atr": (quote.ask - quote.bid) / h1_atr,
        "hour_sin": math.sin(hour_angle),
        "hour_cos": math.cos(hour_angle),
        "weekday_sin": math.sin(weekday_angle),
        "weekday_cos": math.cos(weekday_angle),
        "h4_trend_sma25_atr": direction * (h4_close[-1] - h4_sma25) / h4_atr,
        "h4_di_imbalance": direction * (plus_now - minus_now) / (plus_now + minus_now + 1e-12),
        "h4_adx_level": adx_now / 100.0,
        "h4_adx_slope_3": (adx_now - _at(h4_adx, -4, "H4 ADX lag 3")) / 100.0,
        "h4_rsi_directional": direction * (rsi_now - 50.0) / 50.0,
        "h4_efficiency_6": _efficiency(h4_close, 6, direction),
    }
    for window in (3, 6, 12, 24, 48):
        result[f"h1_return_{window}_atr"] = direction * (h1_close[-1] - h1_close[-1 - window]) / h1_atr
    for window in (6, 12, 24):
        result[f"h1_efficiency_{window}"] = _efficiency(h1_close, window, direction)
    for window in (1, 3, 6):
        result[f"h4_return_{window}_atr"] = direction * (h4_close[-1] - h4_close[-1 - window]) / h4_atr

    missing = set(PROFILE5_V2_FEATURE_NAMES) - result.keys()
    if missing:
        raise RuntimeError(f"Profile 5 v2 feature implementation is incomplete: {sorted(missing)}")
    ordered = {name: float(result[name]) for name in PROFILE5_V2_FEATURE_NAMES}
    if any(not math.isfinite(value) for value in ordered.values()):
        raise ValueError("Profile 5 v2 produced a non-finite feature")
    return ordered


def extract_cross_currency_features(
    histories: Mapping[str, Sequence[Candle]],
    side: OrderSide,
) -> dict[str, float]:
    """Describe independent EUR-versus-USD movement from six OANDA crosses."""

    missing = set(CROSS_CURRENCY_INSTRUMENTS) - histories.keys()
    if missing:
        raise ValueError(f"missing cross-currency histories: {sorted(missing)}")
    if any(len(histories[name]) < 121 for name in CROSS_CURRENCY_INSTRUMENTS):
        raise ValueError("cross-currency features require 121 completed H1 candles")
    direction = 1.0 if side is OrderSide.BUY else -1.0
    relative: dict[int, float] = {}
    components_24: list[float] = []
    euro_24: list[float] = []
    usd_24: list[float] = []
    for window in (3, 6, 12, 24, 48):
        returns = {
            name: _standardized_log_return(histories[name], window)
            for name in CROSS_CURRENCY_INSTRUMENTS
        }
        euro = [returns["EUR_GBP"], returns["EUR_JPY"], returns["EUR_CHF"]]
        usd = [returns["USD_JPY"], returns["USD_CHF"], -returns["GBP_USD"]]
        relative[window] = sum(euro) / len(euro) - sum(usd) / len(usd)
        if window == 24:
            euro_24 = euro
            usd_24 = usd
            components_24 = [*euro, *usd]
    result = {
        **{f"cross_eur_minus_usd_{window}": direction * relative[window] for window in relative},
        "cross_relative_slope_6_24": direction * (relative[6] - relative[24]),
        "cross_eur_coherence_24": direction * sum(_sign(value) for value in euro_24) / len(euro_24),
        "cross_usd_coherence_24": -direction * sum(_sign(value) for value in usd_24) / len(usd_24),
        "cross_dispersion_24": _standard_deviation(components_24),
    }
    return {name: float(result[name]) for name in PROFILE5_V2_CROSS_FEATURE_NAMES}


def _efficiency(values: Sequence[float], window: int, direction: float) -> float:
    path = sum(abs(values[index] - values[index - 1]) for index in range(len(values) - window, len(values)))
    return direction * (values[-1] - values[-1 - window]) / (path + 1e-12)


def _realized_vol_ratio(values: Sequence[float], short: int, long: int) -> float:
    returns = [math.log(values[index] / values[index - 1]) for index in range(len(values) - long, len(values))]
    short_vol = math.sqrt(sum(value * value for value in returns[-short:]) / short)
    long_vol = math.sqrt(sum(value * value for value in returns) / long)
    return short_vol / (long_vol + 1e-12)


def _range_ratio(candles: Sequence[Candle], short: int, long: int) -> float:
    ranges = [item.high - item.low for item in candles[-long:]]
    return (sum(ranges[-short:]) / short) / (sum(ranges) / long + 1e-12)


def _standardized_log_return(candles: Sequence[Candle], window: int) -> float:
    closes = [item.close for item in candles]
    hourly = [math.log(closes[index] / closes[index - 1]) for index in range(len(closes) - 120, len(closes))]
    hourly_vol = math.sqrt(sum(value * value for value in hourly) / len(hourly))
    return math.log(closes[-1] / closes[-1 - window]) / (hourly_vol * math.sqrt(window) + 1e-12)


def _standard_deviation(values: Sequence[float]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))


def _sign(value: float) -> float:
    return 1.0 if value > 0 else (-1.0 if value < 0 else 0.0)


def _last(values: Sequence[float | None], name: str) -> float:
    return _at(values, -1, name)


def _at(values: Sequence[float | None], index: int, name: str) -> float:
    value = values[index]
    if value is None or not math.isfinite(value):
        raise ValueError(f"{name} is not available")
    return float(value)


def _timestamp(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    if "." in normalized:
        prefix, fraction_and_zone = normalized.split(".", 1)
        fraction, zone = fraction_and_zone.split("+", 1)
        normalized = f"{prefix}.{fraction[:6]}+{zone}"
    return datetime.fromisoformat(normalized)
