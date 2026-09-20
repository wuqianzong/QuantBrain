"""Validate H4-level trendline/dispersion signals on their own terms, same
methodology as exit_rsi_predictive_validity.py: does a rolling linear
regression fit to H4 close price predict forward price direction over its
own natural horizon (lookback window length, used symmetrically as the
forward window)? Sampled at non-overlapping WINDOW-bar steps across every
P1/P2 trade's real open life, using continuous H4 market data (not cut off
at the trade's own exit), to avoid the same pseudo-replication trap found
earlier in this research line.

Two candidate signals, per the literature review:
  - r_squared: fraction of price variance explained by the linear fit over
    the past WINDOW H4 bars -- "trend coherence." Conceptually a refined
    cousin of the efficiency_ratio signal already tested and found null in
    exit_disagreement_gates.py; this checks whether the refinement matters.
  - z_score: how many residual-standard-deviations the current price sits
    from the fitted line's value at the current bar -- "overextension."
    The classic regression-channel signal; distinct in character from R2.

Both are computed DIRECTIONALLY (flipped sign for SELL trades, matching
the "directional RSI" convention used throughout this research line) so
"high/positive" always means "in the trade's favor."

Run: python -m research.oanda_rule_based.exit_trendline_predictive_validity [window]
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_profile5.timeframe_sweep import _frame

OUT = Path("artifacts/oanda_rule_based_exit_switch")
H4_PATH = Path("artifacts/oanda_profile5/raw/h4_bid.csv.gz")
TRADE_FILES = {
    "eurusd_2015_2019": Path("artifacts/oanda_rule_based_oos/reports/exit_overlay_study/baseline_eurusd_2015_2019.csv.gz"),
    "eurusd_2019_2026": Path("artifacts/oanda_rule_based/trades/backtest_2020_2025.csv.gz"),
}


def _load_trades() -> pd.DataFrame:
    frames = []
    for era_name, path in TRADE_FILES.items():
        frame = pd.read_csv(path)
        frame["entry_time"] = pd.to_datetime(frame.entry_time, utc=True)
        frame["exit_time"] = pd.to_datetime(frame.exit_time, utc=True)
        frame["era"] = era_name
        frames.append(frame[["era", "profile", "side", "entry_time", "exit_time"]])
    trades = pd.concat(frames, ignore_index=True)
    trades["cohort_id"] = range(len(trades))
    return trades


def build_pool(window: int) -> pd.DataFrame:
    h4 = _frame(H4_PATH)
    closes = h4.close.astype(float).to_numpy()
    index = h4.index
    n_bars = len(index)
    x = np.arange(window, dtype=float)
    x_mean = x.mean()
    x_var = ((x - x_mean) ** 2).sum()

    trades = _load_trades()
    rows: list[dict[str, Any]] = []

    for row in trades.itertuples(index=False):
        is_buy = row.side == "BUY"
        direction = 1.0 if is_buy else -1.0
        entry_idx = int(index.searchsorted(row.entry_time, side="left"))
        exit_idx = int(index.searchsorted(row.exit_time, side="left"))
        first_checkpoint = entry_idx + window - 1
        for t0 in range(first_checkpoint, exit_idx, window):
            t_fwd = t0 + window
            if t_fwd >= n_bars:
                break
            y = closes[t0 - window + 1: t0 + 1]
            if len(y) != window or not np.all(np.isfinite(y)):
                continue
            y_mean = y.mean()
            cov_xy = ((x - x_mean) * (y - y_mean)).sum()
            slope = cov_xy / x_var if x_var else 0.0
            intercept = y_mean - slope * x_mean
            fitted = intercept + slope * x
            residuals = y - fitted
            residual_std = residuals.std(ddof=2) if window > 2 else float("nan")
            y_var = ((y - y_mean) ** 2).sum()
            r_squared = (cov_xy ** 2) / (x_var * y_var) if x_var and y_var else 0.0
            z_raw = (y[-1] - fitted[-1]) / residual_std if residual_std else float("nan")

            forward_change = direction * (closes[t_fwd] - closes[t0])
            rows.append(dict(
                cohort_id=row.cohort_id, side=row.side, profile=row.profile,
                timestamp=index[t0], r_squared=r_squared,
                z_score=direction * z_raw, slope_directional=direction * slope,
                forward_change=forward_change, continuation=bool(forward_change > 0),
            ))

    return pd.DataFrame(rows)


def _two_prop_ztest(x1: int, n1: int, x2: int, n2: int) -> tuple[float, float]:
    p1, p2 = x1 / n1, x2 / n2
    p_pool = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
    z = (p1 - p2) / se if se else 0.0
    return z, 2 * (1 - stats.norm.cdf(abs(z)))


def analyze(pool: pd.DataFrame, window: int) -> None:
    print(f"\n===== window={window} H4 bars ({window*4}h) =====")
    print(f"checkpoints: {len(pool)}, distinct trades: {pool.cohort_id.nunique()}")
    base_rate = float(pool.continuation.mean())
    print(f"unconditional base rate of continuation: {base_rate:.4f}")

    print("\n--- R^2 (trend coherence) quartiles ---")
    pool["r2_bucket"] = pd.qcut(pool.r_squared, 4, labels=["Q1_low", "Q2", "Q3", "Q4_high"], duplicates="drop")
    for bucket, group in pool.groupby("r2_bucket", observed=True):
        print(f"{bucket}: n={len(group)}, r2_range=[{group.r_squared.min():.3f},{group.r_squared.max():.3f}], "
              f"continuation_rate={group.continuation.mean():.4f}")
    low = pool[pool.r2_bucket == "Q1_low"]
    high = pool[pool.r2_bucket == "Q4_high"]
    x1, n1 = int(low.continuation.sum()), len(low)
    x2, n2 = int(high.continuation.sum()), len(high)
    z, p = _two_prop_ztest(x1, n1, x2, n2)
    print(f"Q1(low R2) vs Q4(high R2): {x1/n1:.4f} vs {x2/n2:.4f}, z={z:.3f}, p={p:.5f}")

    print("\n--- |z-score| (overextension) quartiles ---")
    pool["abs_z"] = pool.z_score.abs()
    pool["z_bucket"] = pd.qcut(pool.abs_z, 4, labels=["Q1_low", "Q2", "Q3", "Q4_high"], duplicates="drop")
    for bucket, group in pool.groupby("z_bucket", observed=True):
        print(f"{bucket}: n={len(group)}, |z|_range=[{group.abs_z.min():.3f},{group.abs_z.max():.3f}], "
              f"continuation_rate={group.continuation.mean():.4f}")
    low = pool[pool.z_bucket == "Q1_low"]
    high = pool[pool.z_bucket == "Q4_high"]
    x1, n1 = int(low.continuation.sum()), len(low)
    x2, n2 = int(high.continuation.sum()), len(high)
    z, p = _two_prop_ztest(x1, n1, x2, n2)
    print(f"Q1(low |z|) vs Q4(high |z|, most overextended): {x1/n1:.4f} vs {x2/n2:.4f}, z={z:.3f}, p={p:.5f}")

    print("\n--- directional z-score (positive = extended favorably) ---")
    pos_z = pool[pool.z_score > 1.0]
    neg_z = pool[pool.z_score < -1.0]
    if len(pos_z) > 10 and len(neg_z) > 10:
        x1, n1 = int(pos_z.continuation.sum()), len(pos_z)
        x2, n2 = int(neg_z.continuation.sum()), len(neg_z)
        z, p = _two_prop_ztest(x1, n1, x2, n2)
        print(f"z>1 (favorably extended, n={n1}): cont_rate={x1/n1:.4f}   z<-1 (unfavorably extended, n={n2}): cont_rate={x2/n2:.4f}   p={p:.5f}")


def main() -> None:
    import sys
    OUT.mkdir(parents=True, exist_ok=True)
    windows = [int(sys.argv[1])] if len(sys.argv) > 1 else [10, 20, 40]
    for window in windows:
        pool = build_pool(window)
        pool.to_csv(OUT / f"trendline_predictive_pool_w{window}.csv", index=False)
        analyze(pool, window)


if __name__ == "__main__":
    main()
