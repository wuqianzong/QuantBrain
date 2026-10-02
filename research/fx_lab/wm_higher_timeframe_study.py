"""Higher-timeframe trend relationship for the independent W/M strategy.

The causal shape parameters and design-selected RSI/MACD overlay are frozen
from the two preceding studies. Only higher-timeframe trend filters are new.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from research.fx_lab.data import MAJORS, bars
from research.fx_lab.engine import atr
from research.fx_lab.wm_indicator_study import (
    FROZEN_SHAPE,
    indicator_flags,
    keep_signal,
    rsi,
    macd,
)
from research.fx_lab.wm_shape_study import (
    TF_SPEC,
    WINDOWS,
    Signal,
    backtest,
    confirmed_pivots,
    metrics,
    pattern_signals,
    subset,
)


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "fx_lab" / "wm_higher_timeframe_study_20260930"
FROZEN_INDICATOR = {
    "M15": "rsi_extreme_and_macd_divergence",
    "H1": "macd_cross_after_second_pivot",
    "H4": "rsi_divergence_0",
    "D1": "rsi_divergence_0",
}
HIGHER_TIMEFRAMES = {
    "M15": ("H1", "H4"),
    "H1": ("H4", "D1"),
    "H4": ("D1", "W1"),
    "D1": ("W1", "MN1"),
}
FILTERS = (
    "indicator_baseline",
    "primary_aligned",
    "primary_countertrend",
    "primary_strong_aligned",
    "primary_strong_countertrend",
    "primary_neutral",
    "secondary_aligned",
    "secondary_countertrend",
    "both_aligned",
    "both_countertrend",
    "primary_aligned_level_and_slope",
    "primary_counter_level_and_slope",
)


def aggregate_higher(df: pd.DataFrame, frequency: str) -> pd.DataFrame:
    """Aggregate D1 bars and index each row by when that bar was complete."""
    rule = "W-FRI" if frequency == "W1" else "ME"
    grouped = df.resample(rule, label="right", closed="right")
    out = grouped.agg({
        "mid_o": "first", "mid_h": "max", "mid_l": "min", "mid_c": "last",
    }).dropna()
    # The D1 source bar is labelled at its open and completes one day later.
    last_source = grouped.apply(lambda value: value.index.max() if len(value) else pd.NaT).dropna()
    out = out.loc[last_source.index]
    out.index = pd.DatetimeIndex(last_source.to_numpy()) + pd.Timedelta(days=1)
    out.index.name = "available_at"
    return out


def trend_features(df: pd.DataFrame, *, available_after: pd.Timedelta | None) -> pd.DataFrame:
    close = df.mid_c.astype(float)
    ema20 = close.ewm(span=20, adjust=False, min_periods=20).mean()
    ema50 = close.ewm(span=50, adjust=False, min_periods=50).mean()
    av = atr(df.rename(columns={"mid_h": "mid_h", "mid_l": "mid_l", "mid_c": "mid_c"}), 14)
    out = pd.DataFrame({
        "trend": (ema20 - ema50) / av.replace(0, np.nan),
        "slope": (ema20 - ema20.shift(5)) / (5 * av.replace(0, np.nan)),
    }).dropna()
    if available_after is not None:
        out.index = out.index + available_after
    out.index.name = "available_at"
    return out


def higher_feature_frame(pair: str, timeframe: str) -> pd.DataFrame:
    if timeframe in {"H1", "H4", "D1"}:
        duration = {"H1": pd.Timedelta(hours=1), "H4": pd.Timedelta(hours=4), "D1": pd.Timedelta(days=1)}[timeframe]
        return trend_features(bars(pair, timeframe), available_after=duration)
    daily = bars(pair, "D1")
    return trend_features(aggregate_higher(daily, timeframe), available_after=None)


def lookup(frame: pd.DataFrame, timestamp: pd.Timestamp) -> tuple[float, float] | None:
    location = frame.index.searchsorted(timestamp, side="right") - 1
    if location < 0:
        return None
    row = frame.iloc[location]
    return float(row.trend), float(row.slope)


def trend_values(signal: Signal, lower: pd.DataFrame, primary: pd.DataFrame, secondary: pd.DataFrame) -> dict[str, float] | None:
    timestamp = lower.index[signal.signal_i]
    first = lookup(primary, timestamp)
    second = lookup(secondary, timestamp)
    if first is None or second is None:
        return None
    return {
        "primary": signal.side * first[0],
        "primary_slope": signal.side * first[1],
        "secondary": signal.side * second[0],
        "secondary_slope": signal.side * second[1],
    }


def keep_trend(rule: str, value: dict[str, float]) -> bool:
    p, s = value["primary"], value["secondary"]
    if rule == "indicator_baseline":
        return True
    if rule == "primary_aligned":
        return p > 0
    if rule == "primary_countertrend":
        return p < 0
    if rule == "primary_strong_aligned":
        return p >= 0.25
    if rule == "primary_strong_countertrend":
        return p <= -0.25
    if rule == "primary_neutral":
        return abs(p) < 0.25
    if rule == "secondary_aligned":
        return s > 0
    if rule == "secondary_countertrend":
        return s < 0
    if rule == "both_aligned":
        return p > 0 and s > 0
    if rule == "both_countertrend":
        return p < 0 and s < 0
    if rule == "primary_aligned_level_and_slope":
        return p > 0 and value["primary_slope"] > 0
    if rule == "primary_counter_level_and_slope":
        return p < 0 and value["primary_slope"] < 0
    raise ValueError(rule)


def correlation(trades: pd.DataFrame, window: tuple[str, str]) -> dict:
    part = subset(trades, window).dropna(subset=["primary_trend", "secondary_trend"])
    if len(part) < 10:
        return {"trades": int(len(part)), "primary_rho": None, "primary_p": None, "secondary_rho": None, "secondary_p": None}
    primary = spearmanr(part.primary_trend, part.net_r)
    secondary = spearmanr(part.secondary_trend, part.net_r)
    return {
        "trades": int(len(part)),
        "primary_rho": float(primary.statistic), "primary_p": float(primary.pvalue),
        "secondary_rho": float(secondary.statistic), "secondary_p": float(secondary.pvalue),
    }


def select_filter(rows: list[dict], timeframe: str, baseline_n: int) -> dict:
    candidates = [row for row in rows if row["timeframe"] == timeframe and row["window"] == "design"]
    minimum = max(35, int(0.20 * baseline_n))
    eligible = [row for row in candidates if row["portfolio"]["trades"] >= minimum]
    return max(eligible, key=lambda row: (row["portfolio"]["sharpe"] + 0.08 * row["positive_pairs"], row["portfolio"]["mean_r"]))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    cache: dict[tuple, pd.DataFrame] = {}
    correlations = {}
    alignment_bins = {}
    availability_audit = {}
    for tf, shape_params in FROZEN_SHAPE.items():
        primary_name, secondary_name = HIGHER_TIMEFRAMES[tf]
        indicator_rule = FROZEN_INDICATOR[tf]
        for pair in MAJORS:
            lower = bars(pair, tf).copy()
            lower["_rsi"] = rsi(lower.mid_c)
            lower["_macd"], lower["_macd_signal"], lower["_macd_hist"] = macd(lower.mid_c)
            primary = higher_feature_frame(pair, primary_name)
            secondary = higher_feature_frame(pair, secondary_name)
            spec = TF_SPEC[tf]
            pivots = confirmed_pivots(lower, shape_params["threshold"])
            shapes = pattern_signals(
                lower, pivots, tolerance=shape_params["tolerance"],
                min_sep=spec["min_sep"], max_sep=spec["max_sep"],
                confirm_wait=spec["confirm_wait"],
            )
            indicator_shapes = [shape for shape in shapes if keep_signal(indicator_rule, indicator_flags(lower, shape))]
            valued = [(shape, trend_values(shape, lower, primary, secondary)) for shape in indicator_shapes]
            valued = [(shape, value) for shape, value in valued if value is not None]
            availability_audit[f"{pair}_{tf}"] = {
                "primary": primary_name, "secondary": secondary_name,
                "indicator_shapes": len(indicator_shapes), "trend_available": len(valued),
                "first_primary_available": str(primary.index[0]),
                "first_secondary_available": str(secondary.index[0]),
            }
            for rule in FILTERS:
                filtered = [shape for shape, value in valued if keep_trend(rule, value)]
                trade = backtest(
                    lower, pair, filtered, stop_pad=shape_params["stop_pad"],
                    target_mult=shape_params["target_mult"], hold=spec["hold"],
                )
                if len(trade):
                    mapping = {lower.index[shape.signal_i]: value for shape, value in valued}
                    values = [mapping[pd.Timestamp(t)] for t in pd.to_datetime(trade.signal_time, utc=True)]
                    trade["primary_trend"] = [value["primary"] for value in values]
                    trade["primary_slope"] = [value["primary_slope"] for value in values]
                    trade["secondary_trend"] = [value["secondary"] for value in values]
                    trade["secondary_slope"] = [value["secondary_slope"] for value in values]
                cache[(tf, rule, pair)] = trade

        for rule in FILTERS:
            combined = pd.concat([cache[(tf, rule, pair)] for pair in MAJORS], ignore_index=True)
            cache[(tf, rule)] = combined
            for window_name, window in WINDOWS.items():
                part = subset(combined, window)
                per_pair = {pair: metrics(part[part.pair == pair]) for pair in MAJORS}
                rows.append({
                    "timeframe": tf, "filter": rule, "window": window_name,
                    "portfolio": metrics(part), "per_pair": per_pair,
                    "positive_pairs": sum(value["mean_r"] > 0 for value in per_pair.values()),
                })
        baseline = cache[(tf, "indicator_baseline")]
        correlations[tf] = {name: correlation(baseline, window) for name, window in WINDOWS.items()}
        alignment_bins[tf] = {}
        for window_name, window in WINDOWS.items():
            part = subset(baseline, window)
            alignment_bins[tf][window_name] = {
                "strong_countertrend": metrics(part[part.primary_trend <= -0.25]),
                "neutral": metrics(part[part.primary_trend.abs() < 0.25]),
                "strong_aligned": metrics(part[part.primary_trend >= 0.25]),
            }

    selected = {}
    selected_frames = []
    for tf in FROZEN_SHAPE:
        baseline_design = next(row for row in rows if row["timeframe"] == tf and row["filter"] == "indicator_baseline" and row["window"] == "design")
        choice = select_filter(rows, tf, baseline_design["portfolio"]["trades"])
        selected[tf] = {
            "filter": choice["filter"],
            "primary_timeframe": HIGHER_TIMEFRAMES[tf][0],
            "secondary_timeframe": HIGHER_TIMEFRAMES[tf][1],
            "windows": {},
        }
        frame = cache[(tf, choice["filter"])].copy()
        frame["timeframe"] = tf
        frame["trend_filter"] = choice["filter"]
        selected_frames.append(frame)
        for window_name, window in WINDOWS.items():
            part = subset(frame, window)
            selected[tf]["windows"][window_name] = {
                "portfolio": metrics(part),
                "per_pair": {pair: metrics(part[part.pair == pair]) for pair in MAJORS},
            }

    pd.DataFrame([
        {"timeframe": row["timeframe"], "filter": row["filter"], "window": row["window"], "positive_pairs": row["positive_pairs"], **row["portfolio"]}
        for row in rows
    ]).to_csv(OUT / "filter_results.csv", index=False)
    pd.concat(selected_frames, ignore_index=True).to_csv(OUT / "selected_trades.csv.gz", index=False, compression="gzip")
    payload = {
        "protocol": {
            "windows": WINDOWS, "pairs": MAJORS, "frozen_shape": FROZEN_SHAPE,
            "frozen_indicator": FROZEN_INDICATOR, "higher_timeframes": HIGHER_TIMEFRAMES,
            "trend": "(EMA20 - EMA50) / ATR14; signed positive when aligned with W/M trade direction",
            "slope": "five-higher-bar EMA20 slope / ATR14",
            "filters": FILTERS,
        },
        "selected": selected,
        "correlations": correlations,
        "alignment_bins": alignment_bins,
        "availability_audit": availability_audit,
    }
    (OUT / "results.json").write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(json.dumps({
        "selected": {tf: {"filter": value["filter"], "higher": [value["primary_timeframe"], value["secondary_timeframe"]], "validation": value["windows"]["validation"]["portfolio"], "test": value["windows"]["test"]["portfolio"]} for tf, value in selected.items()},
        "correlations": correlations,
    }, indent=2))


if __name__ == "__main__":
    main()
