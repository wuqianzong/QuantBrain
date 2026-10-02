"""Instrument risk for the arena model (read-only, full D1 history 2004-2026).

Per instrument, on mid prices:
* tail: daily log return divided by the PREVIOUS 60-day volatility (a
  surprise score known before the day); the largest absolute score and the
  share of days beyond 4;
* gaps: the weekly reopening gap (first candle after a break of more than 36
  hours: open minus prior close), in the same surprise units; 99th percentile
  and maximum;
* liquidity stress: 99th percentile of the D1-close spread divided by its
  median (the rollover spread, so only the ratio is used);
* volatility instability: standard deviation of 20-day volatility divided by
  its mean;
* worst single day in percent, and the largest peak-to-trough fall.
Group medians and group worst cases are reported.

Run: python -m research.arenas.arena_risk
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from research.arenas.arena_facts import UNIVERSE, group_of

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "arenas"


def load(name: str) -> pd.DataFrame:
    b = pd.read_csv(UNIVERSE / "raw" / f"{name}_d1_bid.csv.gz")
    a = pd.read_csv(UNIVERSE / "raw" / f"{name}_d1_ask.csv.gz")
    m = b.merge(a, on="time", suffixes=("_b", "_a"))
    m["time"] = pd.to_datetime(m.time, utc=True)
    m = m.set_index("time").sort_index()
    out = pd.DataFrame({"open": (m.open_b + m.open_a) / 2, "close": (m.close_b + m.close_a) / 2,
                        "spread": m.close_a - m.close_b})
    return out[~out.index.duplicated()]


def measure(name: str) -> dict:
    df = load(name)
    ret = np.log(df.close).diff()
    vol60 = ret.rolling(60, min_periods=40).std().shift(1)
    z = (ret / vol60).replace([np.inf, -np.inf], np.nan).dropna()
    gap_mask = df.index.to_series().diff() > pd.Timedelta(hours=36)
    gap = np.log(df.open / df.close.shift(1))[gap_mask]
    gap_z = (gap / vol60[gap_mask]).replace([np.inf, -np.inf], np.nan).dropna().abs()
    vol20 = ret.rolling(20).std()
    rel_spread = (df.spread / df.close).replace([np.inf, -np.inf], np.nan).dropna()
    rel_spread = rel_spread[rel_spread > 0]
    equity = np.log(df.close)
    return {
        "instrument": name, "group": group_of(name), "years": round(len(df) / 260, 1),
        "max_surprise": round(float(z.abs().max()), 1),
        "share_beyond_4": round(float((z.abs() > 4).mean()) * 100, 2),
        "gap_p99": round(float(gap_z.quantile(0.99)), 2) if len(gap_z) > 20 else None,
        "gap_max": round(float(gap_z.max()), 1) if len(gap_z) else None,
        "spread_blowout": round(float(rel_spread.quantile(0.99) / rel_spread.median()), 1) if len(rel_spread) else None,
        "vol_instability": round(float(vol20.std() / vol20.mean()), 2),
        "worst_day_pct": round(float((np.exp(ret.min()) - 1) * 100), 1),
        "best_day_pct": round(float((np.exp(ret.max()) - 1) * 100), 1),
        "max_fall_pct": round(float((1 - np.exp((equity - equity.cummax()).min())) * 100), 1),
    }


def main() -> None:
    facts = pd.read_csv(OUT / "instrument_facts.csv")
    rows = [measure(name) for name in facts.instrument]
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "instrument_risk.csv", index=False)
    agg = table.groupby("group").agg(
        instruments=("instrument", "count"),
        max_surprise_median=("max_surprise", "median"), max_surprise_worst=("max_surprise", "max"),
        beyond4_pct_median=("share_beyond_4", "median"),
        gap_p99_median=("gap_p99", "median"), gap_max_worst=("gap_max", "max"),
        spread_blowout_median=("spread_blowout", "median"),
        vol_instability_median=("vol_instability", "median"),
        worst_day_pct_worst=("worst_day_pct", "min"), best_day_pct_worst=("best_day_pct", "max"),
        max_fall_pct_median=("max_fall_pct", "median"),
    ).reset_index().sort_values("max_surprise_median")
    agg.to_csv(OUT / "group_risk.csv", index=False)
    with pd.option_context("display.width", 260, "display.max_rows", 200, "display.max_columns", 30):
        print(agg.to_string(index=False))
        print(table.sort_values(["group", "max_surprise"]).to_string(index=False))


if __name__ == "__main__":
    main()
