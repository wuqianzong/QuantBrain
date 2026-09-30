"""RSI and MACD overlays for the independent causal W/M strategy study.

The underlying shape, execution model, and chronological windows are frozen
from ``wm_shape_study.py``. Indicator rules are selected on 2015-2020 only,
checked on 2021-2023, and evaluated once on 2024-2026.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.data import MAJORS, bars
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
OUT = ROOT / "artifacts" / "fx_lab" / "wm_indicator_study_20260930"
FROZEN_SHAPE = {
    "M15": {"threshold": 1.0, "tolerance": 0.25, "stop_pad": 0.50, "target_mult": 1.00},
    "H1": {"threshold": 2.0, "tolerance": 0.25, "stop_pad": 0.25, "target_mult": 0.75},
    "H4": {"threshold": 1.0, "tolerance": 0.25, "stop_pad": 0.25, "target_mult": 1.00},
    "D1": {"threshold": 1.0, "tolerance": 0.50, "stop_pad": 0.25, "target_mult": 0.75},
}
VARIANTS = (
    "baseline",
    "rsi_divergence_0",
    "rsi_divergence_3",
    "rsi_extreme_35_65",
    "rsi_extreme_40_60",
    "rsi_breakout_50",
    "macd_pivot_divergence",
    "macd_direction",
    "macd_histogram_sign",
    "macd_cross_after_second_pivot",
    "rsi_div3_and_macd_direction",
    "rsi_extreme_and_macd_direction",
    "rsi_div3_and_macd_divergence",
    "rsi_extreme_and_macd_divergence",
    "indicator_score_2_of_3",
)


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    relative = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + relative)).fillna(50.0)


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[pd.Series, pd.Series, pd.Series]:
    line = close.ewm(span=fast, adjust=False).mean() - close.ewm(span=slow, adjust=False).mean()
    signal_line = line.ewm(span=signal, adjust=False).mean()
    return line, signal_line, line - signal_line


def indicator_flags(df: pd.DataFrame, shape: Signal) -> dict[str, bool]:
    rv = df["_rsi"].to_numpy(float)
    ml = df["_macd"].to_numpy(float)
    ms = df["_macd_signal"].to_numpy(float)
    mh = df["_macd_hist"].to_numpy(float)
    first, second, confirm, signal_i = (
        shape.first_pivot_i,
        shape.second_pivot_i,
        shape.second_confirmed_i,
        shape.signal_i,
    )
    direction = shape.side
    rsi_change = direction * (rv[second] - rv[first])
    rsi_extreme_35 = min(rv[first], rv[second]) <= 35 if direction > 0 else max(rv[first], rv[second]) >= 65
    rsi_extreme_40 = min(rv[first], rv[second]) <= 40 if direction > 0 else max(rv[first], rv[second]) >= 60
    rsi_breakout = rv[signal_i] >= 50 if direction > 0 else rv[signal_i] <= 50
    macd_divergence = direction * (mh[second] - mh[first]) >= 0
    macd_direction = direction * (ml[signal_i] - ms[signal_i]) > 0
    histogram_sign = direction * mh[signal_i] > 0
    diff = direction * (ml - ms)
    left = max(1, confirm)
    recent_cross = any(diff[i] > 0 and diff[i - 1] <= 0 for i in range(left, signal_i + 1))
    return {
        "rsi_div0": rsi_change >= 0,
        "rsi_div3": rsi_change >= 3,
        "rsi_extreme_35": rsi_extreme_35,
        "rsi_extreme_40": rsi_extreme_40,
        "rsi_breakout": rsi_breakout,
        "macd_divergence": macd_divergence,
        "macd_direction": macd_direction,
        "histogram_sign": histogram_sign,
        "recent_cross": recent_cross,
    }


def keep_signal(variant: str, flags: dict[str, bool]) -> bool:
    if variant == "baseline":
        return True
    if variant == "rsi_divergence_0":
        return flags["rsi_div0"]
    if variant == "rsi_divergence_3":
        return flags["rsi_div3"]
    if variant == "rsi_extreme_35_65":
        return flags["rsi_extreme_35"]
    if variant == "rsi_extreme_40_60":
        return flags["rsi_extreme_40"]
    if variant == "rsi_breakout_50":
        return flags["rsi_breakout"]
    if variant == "macd_pivot_divergence":
        return flags["macd_divergence"]
    if variant == "macd_direction":
        return flags["macd_direction"]
    if variant == "macd_histogram_sign":
        return flags["histogram_sign"]
    if variant == "macd_cross_after_second_pivot":
        return flags["recent_cross"]
    if variant == "rsi_div3_and_macd_direction":
        return flags["rsi_div3"] and flags["macd_direction"]
    if variant == "rsi_extreme_and_macd_direction":
        return flags["rsi_extreme_40"] and flags["macd_direction"]
    if variant == "rsi_div3_and_macd_divergence":
        return flags["rsi_div3"] and flags["macd_divergence"]
    if variant == "rsi_extreme_and_macd_divergence":
        return flags["rsi_extreme_40"] and flags["macd_divergence"]
    if variant == "indicator_score_2_of_3":
        return sum((flags["rsi_div3"], flags["rsi_extreme_40"], flags["macd_direction"])) >= 2
    raise ValueError(variant)


def daily_portfolio(trades: pd.DataFrame) -> pd.Series:
    if trades.empty:
        return pd.Series(dtype=float)
    work = trades.copy()
    work["day"] = pd.to_datetime(work.exit_time, utc=True).dt.floor("D")
    by_pair = work.groupby(["day", "pair"]).net_r.sum().unstack(fill_value=0.0)
    return by_pair.reindex(columns=MAJORS, fill_value=0.0).sum(axis=1) / len(MAJORS)


def block_bootstrap_difference(selected: pd.DataFrame, baseline: pd.DataFrame, seed: int, draws: int = 2000, block: int = 20) -> dict:
    s, b = daily_portfolio(selected), daily_portfolio(baseline)
    index = s.index.union(b.index)
    difference = s.reindex(index, fill_value=0.0) - b.reindex(index, fill_value=0.0)
    if len(difference) == 0:
        return {"mean_daily_difference": 0.0, "ci95": [0.0, 0.0], "p_selected_not_better": 1.0}
    values = difference.to_numpy(float)
    rng = np.random.default_rng(seed)
    means = []
    for _ in range(draws):
        sampled = []
        while len(sampled) < len(values):
            start = int(rng.integers(0, max(1, len(values) - block + 1)))
            sampled.extend(values[start : start + block])
        means.append(float(np.mean(sampled[: len(values)])))
    means_array = np.asarray(means)
    return {
        "mean_daily_difference": float(values.mean()),
        "ci95": [float(np.quantile(means_array, 0.025)), float(np.quantile(means_array, 0.975))],
        "p_selected_not_better": float(np.mean(means_array <= 0)),
    }


def select_variant(rows: list[dict], timeframe: str, baseline_trades: int) -> dict:
    candidates = [row for row in rows if row["timeframe"] == timeframe and row["window"] == "design"]
    minimum = max(40, int(0.20 * baseline_trades))
    eligible = [row for row in candidates if row["portfolio"]["trades"] >= minimum]
    # A small breadth reward prevents one pair from selecting the overlay.
    return max(eligible, key=lambda row: (row["portfolio"]["sharpe"] + 0.08 * row["positive_pairs"], row["portfolio"]["mean_r"]))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    all_rows: list[dict] = []
    trade_cache: dict[tuple[str, str], pd.DataFrame] = {}
    signal_audit = {}
    for tf, params in FROZEN_SHAPE.items():
        spec = TF_SPEC[tf]
        for pair in MAJORS:
            df = bars(pair, tf).copy()
            df["_rsi"] = rsi(df.mid_c)
            df["_macd"], df["_macd_signal"], df["_macd_hist"] = macd(df.mid_c)
            pivots = confirmed_pivots(df, params["threshold"])
            signals = pattern_signals(
                df, pivots, tolerance=params["tolerance"],
                min_sep=spec["min_sep"], max_sep=spec["max_sep"],
                confirm_wait=spec["confirm_wait"],
            )
            flags = [indicator_flags(df, shape) for shape in signals]
            signal_audit[f"{pair}_{tf}"] = {"shapes": len(signals), "first_bar": str(df.index[0]), "last_bar": str(df.index[-1])}
            for variant in VARIANTS:
                filtered = [shape for shape, values in zip(signals, flags) if keep_signal(variant, values)]
                trades = backtest(
                    df, pair, filtered, stop_pad=params["stop_pad"],
                    target_mult=params["target_mult"], hold=spec["hold"],
                )
                trade_cache[(tf, variant, pair)] = trades

        for variant in VARIANTS:
            combined = pd.concat([trade_cache[(tf, variant, pair)] for pair in MAJORS], ignore_index=True)
            trade_cache[(tf, variant)] = combined
            for window_name, window in WINDOWS.items():
                part = subset(combined, window)
                per_pair = {pair: metrics(part[part.pair == pair]) for pair in MAJORS}
                all_rows.append({
                    "timeframe": tf, "variant": variant, "window": window_name,
                    "portfolio": metrics(part), "per_pair": per_pair,
                    "positive_pairs": sum(value["mean_r"] > 0 for value in per_pair.values()),
                })

    selected = {}
    selected_trades = []
    for tf in FROZEN_SHAPE:
        baseline_design = next(row for row in all_rows if row["timeframe"] == tf and row["variant"] == "baseline" and row["window"] == "design")
        choice = select_variant(all_rows, tf, baseline_design["portfolio"]["trades"])
        variant = choice["variant"]
        windows = {}
        for window_name, window in WINDOWS.items():
            selected_part = subset(trade_cache[(tf, variant)], window)
            baseline_part = subset(trade_cache[(tf, "baseline")], window)
            windows[window_name] = {
                "selected": metrics(selected_part),
                "baseline": metrics(baseline_part),
                "incremental_block_bootstrap": block_bootstrap_difference(selected_part, baseline_part, seed=9300 + list(FROZEN_SHAPE).index(tf) * 10 + list(WINDOWS).index(window_name)),
                "per_pair": {pair: metrics(selected_part[selected_part.pair == pair]) for pair in MAJORS},
                "W": metrics(selected_part[selected_part.pattern == "W"]),
                "M": metrics(selected_part[selected_part.pattern == "M"]),
            }
        chosen_trades = trade_cache[(tf, variant)].copy()
        chosen_trades["timeframe"] = tf
        chosen_trades["variant"] = variant
        selected_trades.append(chosen_trades)
        selected[tf] = {"variant": variant, "frozen_shape": FROZEN_SHAPE[tf], "windows": windows}

    summary = pd.DataFrame([
        {"timeframe": row["timeframe"], "variant": row["variant"], "window": row["window"], "positive_pairs": row["positive_pairs"], **row["portfolio"]}
        for row in all_rows
    ])
    summary.to_csv(OUT / "variant_results.csv", index=False)
    pd.concat(selected_trades, ignore_index=True).to_csv(OUT / "selected_trades.csv.gz", index=False, compression="gzip")
    payload = {
        "protocol": {
            "windows": WINDOWS, "pairs": MAJORS, "shape_parameters": FROZEN_SHAPE,
            "rsi": {"period": 14, "method": "Wilder EMA"},
            "macd": {"fast": 12, "slow": 26, "signal": 9},
            "variants": VARIANTS,
            "selection": "design Sharpe plus 0.08 per positive pair; minimum 20% of baseline trades or 40",
        },
        "selected": selected,
        "signal_audit": signal_audit,
    }
    (OUT / "results.json").write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(json.dumps({tf: {"variant": result["variant"], "validation": result["windows"]["validation"]["selected"], "test": result["windows"]["test"]["selected"], "test_vs_baseline": result["windows"]["test"]["incremental_block_bootstrap"]} for tf, result in selected.items()}, indent=2))


if __name__ == "__main__":
    main()
