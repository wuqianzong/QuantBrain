"""Different construction from the rolling-regression trendline test: for
each open position, draw a straight line from (entry_time, entry_price) to
(current_time, current_price) -- re-drawn every bar as the position ages,
so the far endpoint always tracks the latest close. Measure three
properties of the ACTUAL H4 price path relative to that line:
  - dispersion: std of residuals (close - line value), normalized by
    entry-fixed H4 ATR.
  - skew: skewness of those same residuals -- distinguishes "wanders
    evenly both sides" from "mostly hugs one side with occasional sharp
    excursions."
  - touch_pct: fraction of intermediate bars where the line's interpolated
    value falls between that bar's low and high (i.e. the line actually
    passes through the bar's traded range) -- the classic chartist
    "trendline validity" concept.
Unlike the fixed-window regression test, this line's span grows with the
trade's own age, so it doesn't hit the same "trade too short for the
window" power problem.

Sampled at non-overlapping 4-H4-bar (16h) steps within each trade's open
life (elapsed >= 2 bars needed for a defined residual std). Forward label:
directional price change over the next 2 H4 bars (8h), matching the
horizon used throughout this research line, on continuous market data.

Run: python -m research.oanda_rule_based.exit_entry_line_dispersion
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from quantbrain.market.indicators import atr
from research.oanda_profile5.timeframe_sweep import _frame

OUT = Path("artifacts/oanda_rule_based_exit_switch")
H4_PATH = Path("artifacts/oanda_profile5/raw/h4_bid.csv.gz")
TRADE_FILES = {
    "eurusd_2015_2019": Path("artifacts/oanda_rule_based_oos/reports/exit_overlay_study/baseline_eurusd_2015_2019.csv.gz"),
    "eurusd_2019_2026": Path("artifacts/oanda_rule_based/trades/backtest_2020_2025.csv.gz"),
}
STEP = 4
FORWARD = 2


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


def build_pool() -> pd.DataFrame:
    h4 = _frame(H4_PATH)
    closes = h4.close.astype(float).to_numpy()
    highs = h4.high.astype(float).to_numpy()
    lows = h4.low.astype(float).to_numpy()
    index = h4.index
    n_bars = len(closes)
    atr_values = np.array([np.nan if x is None else float(x) for x in atr(h4.high.astype(float).tolist(), h4.low.astype(float).tolist(), h4.close.astype(float).tolist(), 14)])

    trades = _load_trades()
    rows: list[dict[str, Any]] = []

    for row in trades.itertuples(index=False):
        is_buy = row.side == "BUY"
        direction = 1.0 if is_buy else -1.0
        entry_idx = int(index.searchsorted(row.entry_time, side="left"))
        exit_idx = int(index.searchsorted(row.exit_time, side="left"))
        if entry_idx < 20 or not math.isfinite(atr_values[entry_idx]) or atr_values[entry_idx] <= 0:
            continue
        entry_price = closes[entry_idx]
        entry_atr = atr_values[entry_idx]

        for t0 in range(entry_idx + 2, exit_idx, STEP):
            t_fwd = t0 + FORWARD
            if t_fwd >= n_bars:
                break
            elapsed = t0 - entry_idx
            segment = closes[entry_idx: t0 + 1]
            straight_line = np.linspace(entry_price, closes[t0], elapsed + 1)
            residuals = segment - straight_line
            dispersion = residuals.std(ddof=1) / entry_atr
            skew = float(stats.skew(residuals)) if elapsed >= 3 else float("nan")

            seg_high = highs[entry_idx: t0 + 1]
            seg_low = lows[entry_idx: t0 + 1]
            touches = (straight_line >= seg_low) & (straight_line <= seg_high)
            touch_pct = float(touches.mean())

            forward_change = direction * (closes[t_fwd] - closes[t0])
            rows.append(dict(
                cohort_id=row.cohort_id, side=row.side, profile=row.profile,
                timestamp=index[t0], elapsed_bars=elapsed, dispersion=dispersion,
                skew=skew, touch_pct=touch_pct,
                forward_change=forward_change, continuation=bool(forward_change > 0),
            ))

    return pd.DataFrame(rows)


def _two_prop_ztest(x1: int, n1: int, x2: int, n2: int) -> tuple[float, float]:
    p1, p2 = x1 / n1, x2 / n2
    p_pool = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
    z = (p1 - p2) / se if se else 0.0
    return z, 2 * (1 - stats.norm.cdf(abs(z)))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pool = build_pool()
    pool.to_csv(OUT / "entry_line_dispersion_pool.csv", index=False)
    print(f"checkpoints: {len(pool)}, distinct trades: {pool.cohort_id.nunique()}")
    print(f"elapsed_bars distribution: median={pool.elapsed_bars.median()}, "
          f"p25={pool.elapsed_bars.quantile(.25)}, p75={pool.elapsed_bars.quantile(.75)}")
    base_rate = float(pool.continuation.mean())
    print(f"unconditional base rate of continuation: {base_rate:.4f}\n")

    print("--- dispersion quartiles, all checkpoints pooled ---")
    pool["bucket"] = pd.qcut(pool.dispersion, 4, labels=["Q1_low", "Q2", "Q3", "Q4_high"], duplicates="drop")
    for bucket, group in pool.groupby("bucket", observed=True):
        print(f"{bucket}: n={len(group)}, dispersion_range=[{group.dispersion.min():.3f},{group.dispersion.max():.3f}], "
              f"continuation_rate={group.continuation.mean():.4f}")
    low = pool[pool.bucket == "Q1_low"]
    high = pool[pool.bucket == "Q4_high"]
    x1, n1 = int(low.continuation.sum()), len(low)
    x2, n2 = int(high.continuation.sum()), len(high)
    z, p = _two_prop_ztest(x1, n1, x2, n2)
    print(f"Q1(low dispersion) vs Q4(high dispersion): {x1/n1:.4f} vs {x2/n2:.4f}, z={z:.3f}, p={p:.5f}\n")

    print("--- dispersion quartiles, mature trades only (elapsed_bars >= 8) ---")
    mature = pool[pool.elapsed_bars >= 8]
    mature = mature.assign(bucket=pd.qcut(mature.dispersion, 4, labels=["Q1_low", "Q2", "Q3", "Q4_high"], duplicates="drop"))
    for bucket, group in mature.groupby("bucket", observed=True):
        print(f"{bucket}: n={len(group)}, continuation_rate={group.continuation.mean():.4f}")
    low = mature[mature.bucket == "Q1_low"]
    high = mature[mature.bucket == "Q4_high"]
    x1, n1 = int(low.continuation.sum()), len(low)
    x2, n2 = int(high.continuation.sum()), len(high)
    z, p = _two_prop_ztest(x1, n1, x2, n2)
    print(f"mature Q1(low) vs Q4(high): {x1/n1:.4f} vs {x2/n2:.4f}, z={z:.3f}, p={p:.5f}")

    t, p_t = stats.ttest_ind(low.forward_change, high.forward_change, equal_var=False)
    print(f"mature: mean forward_change low-dispersion={low.forward_change.mean():.6f}, "
          f"high-dispersion={high.forward_change.mean():.6f}, t-test p={p_t:.5f}")

    for metric in ("skew", "touch_pct"):
        print(f"\n--- {metric} quartiles, mature trades only (elapsed_bars >= 8) ---")
        m = mature.dropna(subset=[metric]).copy()
        m["mbucket"] = pd.qcut(m[metric], 4, labels=["Q1_low", "Q2", "Q3", "Q4_high"], duplicates="drop")
        for bucket, group in m.groupby("mbucket", observed=True):
            print(f"{bucket}: n={len(group)}, {metric}_range=[{group[metric].min():.3f},{group[metric].max():.3f}], "
                  f"continuation_rate={group.continuation.mean():.4f}")
        low_m = m[m.mbucket == "Q1_low"]
        high_m = m[m.mbucket == "Q4_high"]
        x1, n1 = int(low_m.continuation.sum()), len(low_m)
        x2, n2 = int(high_m.continuation.sum()), len(high_m)
        z, p = _two_prop_ztest(x1, n1, x2, n2)
        print(f"Q1(low {metric}) vs Q4(high {metric}): {x1/n1:.4f} vs {x2/n2:.4f}, z={z:.3f}, p={p:.5f}")


if __name__ == "__main__":
    main()
