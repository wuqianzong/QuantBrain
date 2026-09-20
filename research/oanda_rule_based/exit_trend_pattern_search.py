"""Exploratory pattern search: what distinguishes the small minority of P1/P2
trades that actually became big trends from the rest that didn't?

"Trend" = top 20 of 442 trades by realized net_r (the same threshold this
session's PF-ex-top-20 tail-robustness metric is built around -- these ~20
trades carry essentially all of the strategy's net profit). "Non-trend" =
the remaining ~422.

For each trade, computes features available EARLY in its life (not
hindsight-contaminated by the eventual outcome):
  - entry context: hour (UTC), day of week, profile, side, entry H4/H1 ATR,
    initial risk (pips)
  - market regime AT ENTRY: the five "disagreement" signals from
    exit_disagreement_gates.py (efficiency ratio, ADX, body/range, MA
    divergence, RSI/price correlation), evaluated on H1 data at the entry
    bar
  - the same five signals re-evaluated 8h and 24h into the trade's life
  - max favorable/adverse excursion (R) within the first 8h and first 24h

Compares "trend" vs "non-trend" groups per feature with Mann-Whitney U
(robust to the small n=20 trend group and non-normal R data) and reports a
rough Bonferroni-corrected significance bar given ~20 features tested.
This is exploratory/hypothesis-generating, not confirmatory -- n=20 for the
trend group is small, so treat any hits as candidates to validate further,
not settled findings.

Run: python -m research.oanda_rule_based.exit_trend_pattern_search
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from quantbrain.market.indicators import atr
from research.oanda_profile5.timeframe_sweep import _frame, aggregate
from research.oanda_rule_based.exit_disagreement_gates import SIGNAL_CONFIGS, compute_signal

UNITS = 1_000.0
OUT = Path("artifacts/oanda_rule_based_exit_switch")
TOP_N_TREND = 20

TRADE_FILES = {
    "eurusd_2015_2019": Path("artifacts/oanda_rule_based_oos/reports/exit_overlay_study/baseline_eurusd_2015_2019.csv.gz"),
    "eurusd_2019_2026": Path("artifacts/oanda_rule_based/trades/backtest_2020_2025.csv.gz"),
}
M5_DIRS = {
    "eurusd_2015_2019": Path("artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw"),
    "eurusd_2019_2026": Path("artifacts/oanda_rule_based/raw"),
}
M15_PATH = Path("artifacts/oanda_profile5/raw/m15_bid.csv.gz")
H4_PATH = Path("artifacts/oanda_profile5/raw/h4_bid.csv.gz")

SIGNAL_NAMES = list(SIGNAL_CONFIGS.keys())


def _load_trades() -> pd.DataFrame:
    frames = []
    for era_name, path in TRADE_FILES.items():
        frame = pd.read_csv(path)
        frame["entry_time"] = pd.to_datetime(frame.entry_time, utc=True)
        frame["exit_time"] = pd.to_datetime(frame.exit_time, utc=True)
        if "initial_risk_usd" not in frame.columns:
            frame["initial_risk_usd"] = (frame.net_usd / frame.net_r).abs()
        frame["era"] = era_name
        frames.append(frame[["era", "profile", "side", "entry_time", "exit_time", "entry_price", "initial_risk_usd", "net_r"]])
    trades = pd.concat(frames, ignore_index=True)
    trades["cohort_id"] = range(len(trades))
    return trades


def build_features() -> pd.DataFrame:
    trades = _load_trades()
    m15 = _frame(M15_PATH)
    h1 = aggregate(m15, 60)
    h4 = _frame(H4_PATH)
    h1_atr = np.array([np.nan if x is None else float(x) for x in atr(h1.high.astype(float).tolist(), h1.low.astype(float).tolist(), h1.close.astype(float).tolist(), 14)])
    h4_atr = np.array([np.nan if x is None else float(x) for x in atr(h4.high.astype(float).tolist(), h4.low.astype(float).tolist(), h4.close.astype(float).tolist(), 14)])
    signal_arrays = {name: compute_signal(h1, name) for name in SIGNAL_NAMES}
    h1_index = h1.index
    h4_index = h4.index

    m5_cache: dict[str, tuple[pd.DataFrame, pd.DataFrame]] = {}
    rows: list[dict[str, Any]] = []

    for row in trades.itertuples(index=False):
        if row.era not in m5_cache:
            m5_dir = M5_DIRS[row.era]
            bid, ask = _frame(m5_dir / "m5_bid.csv.gz"), _frame(m5_dir / "m5_ask.csv.gz")
            common = bid.index.intersection(ask.index)
            m5_cache[row.era] = (bid.loc[common], ask.loc[common])
        bid, ask = m5_cache[row.era]

        h1_idx = int(h1_index.searchsorted(row.entry_time, side="right")) - 1
        h4_idx = int(h4_index.searchsorted(row.entry_time, side="right")) - 1
        if h1_idx < 30 or h4_idx < 30:
            continue

        feat: dict[str, Any] = dict(
            cohort_id=row.cohort_id, profile=row.profile, side=row.side, net_r=row.net_r,
            hour_utc=row.entry_time.hour, day_of_week=row.entry_time.dayofweek,
            entry_h4_atr_pips=h4_atr[h4_idx] * 10000.0, entry_h1_atr_pips=h1_atr[h1_idx] * 10000.0,
            initial_risk_pips=row.initial_risk_usd / UNITS * 10000.0,
        )
        for name, arr in signal_arrays.items():
            feat[f"{name}_at_entry"] = arr[h1_idx]

        for hours_ahead in (8, 24):
            future_idx = h1_idx + hours_ahead
            if future_idx < len(h1_index):
                for name, arr in signal_arrays.items():
                    feat[f"{name}_plus{hours_ahead}h"] = arr[future_idx]

        is_buy = row.side == "BUY"
        direction = 1.0 if is_buy else -1.0
        m5_idx = int(bid.index.searchsorted(row.entry_time, side="left"))
        for hours_ahead, bars in ((8, 96), (24, 288)):
            window_end = min(m5_idx + bars, len(bid))
            if window_end <= m5_idx:
                continue
            bid_window = bid.iloc[m5_idx:window_end]
            ask_window = ask.iloc[m5_idx:window_end]
            if is_buy:
                favorable = (bid_window.high.astype(float) - row.entry_price).max()
                adverse = (row.entry_price - bid_window.low.astype(float)).max()
            else:
                favorable = (row.entry_price - ask_window.low.astype(float)).max()
                adverse = (ask_window.high.astype(float) - row.entry_price).max()
            feat[f"mfe_{hours_ahead}h_r"] = float(favorable) * UNITS / row.initial_risk_usd
            feat[f"mae_{hours_ahead}h_r"] = float(adverse) * UNITS / row.initial_risk_usd

        rows.append(feat)

    return pd.DataFrame(rows)


def main() -> None:
    print("building per-trade early-life features...", flush=True)
    features = build_features()
    features.to_csv(OUT / "trend_pattern_features.csv", index=False)
    print(f"features built for {len(features)} trades")

    ranked = features.sort_values("net_r", ascending=False).reset_index(drop=True)
    trend = ranked.iloc[:TOP_N_TREND]
    non_trend = ranked.iloc[TOP_N_TREND:]
    print(f"trend group: n={len(trend)}, net_r range [{trend.net_r.min():.2f}, {trend.net_r.max():.2f}]")
    print(f"non-trend group: n={len(non_trend)}, net_r range [{non_trend.net_r.min():.2f}, {non_trend.net_r.max():.2f}]")

    feature_cols = [c for c in features.columns if c not in ("cohort_id", "profile", "side", "net_r")]
    bonferroni = 0.05 / len(feature_cols)
    print(f"\nBonferroni-corrected significance bar for {len(feature_cols)} features: p < {bonferroni:.5f}\n")

    results = []
    for col in feature_cols:
        t = trend[col].dropna()
        nt = non_trend[col].dropna()
        if len(t) < 5 or len(nt) < 5:
            continue
        try:
            u, p = stats.mannwhitneyu(t, nt, alternative="two-sided")
        except ValueError:
            continue
        results.append(dict(
            feature=col, trend_median=t.median(), non_trend_median=nt.median(),
            trend_mean=t.mean(), non_trend_mean=nt.mean(), p_value=p,
            significant=p < bonferroni,
        ))
    results = pd.DataFrame(results).sort_values("p_value")
    pd.set_option("display.width", 160)
    pd.set_option("display.max_rows", 100)
    print(results.to_string(index=False))

    # categorical features
    print("\n=== categorical breakdown ===")
    for col in ("profile", "side", "hour_utc", "day_of_week"):
        print(f"\n{col}: trend group distribution")
        print(trend[col].value_counts(normalize=True).sort_index().round(3).to_string())
        print(f"{col}: non-trend group distribution")
        print(non_trend[col].value_counts(normalize=True).sort_index().round(3).to_string())


if __name__ == "__main__":
    main()
