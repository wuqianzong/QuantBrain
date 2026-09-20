"""Validate the statistical check on its own terms, decoupled from the rule
exit engine and from any P&L framing: does the past-32-bar (8h) M15
directional RSI test actually predict what happens over the NEXT 8 hours?

For every P1/P2 trade (using its real entry_time/exit_time from the pure
rule-exit baseline, EUR/USD, 2015-2026), sample checkpoints at NON-OVERLAPPING
32-M15-bar (8h) steps across the trade's open life. At each checkpoint:

  - predictor: does H0 (mean directional RSI(14) over the past 32 M15 bars
    >= 50) get rejected at alpha=0.05, one-sided HAC Student-t -- same test
    used throughout this session's exit-overlay work, here purely as a
    forecast, never acted on.
  - label: does price move net favorably (in the trade's direction) over
    the NEXT 32 M15 bars (8h), using continuous market data (not cut off
    at the trade's own exit) -- "continuation" if the forward directional
    close-to-close change is positive, else "reversal".

Checkpoints are spaced exactly 32 bars apart (not every bar) specifically
to avoid the autocorrelation/pseudo-replication trap found earlier this
session: overlapping windows one bar apart share ~31/32 of both their
predictor and outcome data and would grossly inflate the apparent sample
size for any significance test.

Reports: base rate of continuation, continuation rate conditional on each
verdict, lift over base rate, and significance (two-proportion z-test,
valid here because checkpoints are non-overlapping).

Run: python -m research.oanda_rule_based.exit_rsi_predictive_validity
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_rsi_exit import reject_rsi_strength
from research.oanda_profile5.timeframe_sweep import _frame

ALPHA = 0.05
WINDOW = 32
RSI_NULL = 50.0
OUT = Path("artifacts/oanda_rule_based_exit_switch")

TRADE_FILES = {
    "eurusd_2015_2019": Path("artifacts/oanda_rule_based_oos/reports/exit_overlay_study/baseline_eurusd_2015_2019.csv.gz"),
    "eurusd_2019_2026": Path("artifacts/oanda_rule_based/trades/backtest_2020_2025.csv.gz"),
}
M15_PATH = Path("artifacts/oanda_profile5/raw/m15_bid.csv.gz")


def _two_prop_ztest(x1: int, n1: int, x2: int, n2: int) -> tuple[float, float]:
    p1, p2 = x1 / n1, x2 / n2
    p_pool = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
    z = (p1 - p2) / se if se else 0.0
    p = 2 * (1 - stats.norm.cdf(abs(z)))
    return z, p


def main() -> None:
    m15 = _frame(M15_PATH)
    closes = m15.close.astype(float).to_numpy()
    rsi_values = np.array([np.nan if x is None else float(x) for x in rsi(m15.close.astype(float).tolist(), 14)])
    index = m15.index
    n_bars = len(index)

    trades = []
    for era_name, path in TRADE_FILES.items():
        frame = pd.read_csv(path)
        frame["entry_time"] = pd.to_datetime(frame.entry_time, utc=True)
        frame["exit_time"] = pd.to_datetime(frame.exit_time, utc=True)
        frame["era"] = era_name
        trades.append(frame[["era", "profile", "side", "entry_time", "exit_time"]])
    trades = pd.concat(trades, ignore_index=True)
    trades["cohort_id"] = range(len(trades))
    print(f"trades: {len(trades)}")

    checkpoints: list[dict[str, Any]] = []
    for row in trades.itertuples(index=False):
        is_buy = row.side == "BUY"
        entry_idx = int(index.searchsorted(row.entry_time, side="left"))
        exit_idx = int(index.searchsorted(row.exit_time, side="left"))
        first_checkpoint = entry_idx + WINDOW - 1  # first bar with a full 32-bar lookback
        for t0 in range(first_checkpoint, exit_idx, WINDOW):  # non-overlapping 32-bar steps
            t_fwd = t0 + WINDOW
            if t_fwd >= n_bars:
                break
            if not math.isfinite(rsi_values[t0]):
                continue
            window = rsi_values[t0 - WINDOW + 1: t0 + 1]
            directional = window if is_buy else 100.0 - window
            if not np.all(np.isfinite(directional)):
                continue
            rejected, t_stat, _ = reject_rsi_strength(directional, RSI_NULL, ALPHA, "student_t")

            direction = 1.0 if is_buy else -1.0
            forward_change = direction * (closes[t_fwd] - closes[t0])
            checkpoints.append(dict(
                cohort_id=row.cohort_id, era=row.era, profile=row.profile, side=row.side,
                timestamp=index[t0], rsi_rejected=bool(rejected), rsi_t_stat=t_stat,
                forward_change=forward_change, continuation=bool(forward_change > 0),
            ))

    pool = pd.DataFrame(checkpoints)
    pool.to_csv(OUT / "rsi_predictive_validity_pool.csv", index=False)
    print(f"checkpoints (non-overlapping 8h steps): {len(pool)}, distinct trades represented: {pool.cohort_id.nunique()}")

    base_rate = float(pool.continuation.mean())
    print(f"\nunconditional base rate of continuation: {base_rate:.4f} (n={len(pool)})")

    rej = pool[pool.rsi_rejected]
    not_rej = pool[~pool.rsi_rejected]
    x1, n1 = int(rej.continuation.sum()), len(rej)
    x2, n2 = int(not_rej.continuation.sum()), len(not_rej)
    z, p = _two_prop_ztest(x1, n1, x2, n2)
    print(f"\nrejected (predicts reversal):     n={n1}, continuation rate={x1/n1:.4f}")
    print(f"not rejected (predicts continue):  n={n2}, continuation rate={x2/n2:.4f}")
    print(f"two-proportion z-test: z={z:.3f}, p={p:.5f}")
    print(f"lift (not_rej rate - rej rate): {x2/n2 - x1/n1:+.4f}")
    print(f"lift over base rate: not_rej {x2/n2 - base_rate:+.4f}, rej {x1/n1 - base_rate:+.4f}")

    print("\nmean forward_change by verdict:")
    print(f"  rejected:     {rej.forward_change.mean():+.6f} (should be <= 0 if test has real skill)")
    print(f"  not rejected: {not_rej.forward_change.mean():+.6f} (should be > 0 if test has real skill)")
    t_stat, p_t = stats.ttest_ind(rej.forward_change, not_rej.forward_change, equal_var=False)
    print(f"  t-test on forward_change (rej vs not_rej): t={t_stat:.3f}, p={p_t:.5f}")

    print("\n=== By profile ===")
    for profile, group in pool.groupby("profile"):
        r = group[group.rsi_rejected]
        nr = group[~group.rsi_rejected]
        if len(r) < 5 or len(nr) < 5:
            print(f"profile {profile}: insufficient data (n_rej={len(r)}, n_not={len(nr)})")
            continue
        print(f"profile {profile}: base_rate={group.continuation.mean():.4f}, "
              f"rej_rate={r.continuation.mean():.4f} (n={len(r)}), not_rej_rate={nr.continuation.mean():.4f} (n={len(nr)})")


if __name__ == "__main__":
    main()
