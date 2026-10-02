"""Separate "the pair has no catchable trends" from "P1/P2 enters at the wrong
time" -- independently of the exit engine.

Yardstick (triple barrier on H4 bid bars): from a start price, with R = 1.5 x
the last completed H4 ATR(14) (the strategy's own initial stop distance), does
price reach +2R (or +3R) in the trade direction before -1R, within 60 H4 bars
(~10 trading days)? If both barriers fall inside the same bar, the stop is
assumed hit first (conservative).

  supply     the yardstick applied at every H4 bar close, both directions --
             how many catchable trends the pair offers with no entry logic
  entries    the same yardstick applied from each actual P1 (long) / P2 (short)
             discovery entry, ignoring the strategy's own exit
  lift       entry hit rate / supply hit rate; > 1 means the entry selects
             better-than-random moments on that pair

Window: 2015-04-01 to 2020-12-31 (discovery, already opened for every pair).

Run: python -m research.oanda_rule_based.p1p2_trend_supply_vs_entry
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from quantbrain.market.indicators import atr
from research.oanda_profile5.timeframe_sweep import _frame

ROOT = Path(__file__).resolve().parents[2]
OOS = ROOT / "artifacts/oanda_rule_based_oos"
START = pd.Timestamp("2015-04-01", tz="UTC")
END = pd.Timestamp("2021-01-01", tz="UTC")
HORIZON = 60
STOP_ATR = 1.5
TARGETS = (2.0, 3.0)

PAIRS = {
    "EUR_USD": dict(h4=ROOT / "artifacts/oanda_profile5/raw/h4_bid.csv.gz",
                    ledgers=[ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2015_2019.csv.gz",
                             ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2019_2026.csv.gz"]),
    "USD_JPY": dict(h4=OOS / "usdjpy/raw/h4_bid.csv.gz",
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_usdjpy/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "USD_CAD": dict(h4=OOS / "usdcad/raw/h4_bid.csv.gz",
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_usdcad/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "AUD_JPY": dict(h4=OOS / "audjpy/raw/h4_bid.csv.gz",
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_audjpy/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "USD_CHF": dict(h4=OOS / "usdchf/raw/h4_bid.csv.gz",
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_usdchf/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "GBP_USD": dict(h4=OOS / "gbpusd/raw/h4_bid.csv.gz",
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_gbpusd/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "AUD_USD": dict(h4=OOS / "audusd/raw/h4_bid.csv.gz",
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_audusd/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
}


def _first_touch(high, low, start_i, entry, risk, direction, target_r) -> bool:
    """True if +target_r*risk is reached before -1*risk within HORIZON bars."""
    end_i = min(start_i + HORIZON, len(high))
    if direction > 0:
        tp, sl = entry + target_r * risk, entry - risk
        for i in range(start_i, end_i):
            if low[i] <= sl:
                return False
            if high[i] >= tp:
                return True
    else:
        tp, sl = entry - target_r * risk, entry + risk
        for i in range(start_i, end_i):
            if high[i] >= sl:
                return False
            if low[i] <= tp:
                return True
    return False


def _rate(hits: list[bool]) -> tuple[float, int]:
    return (float(np.mean(hits)) if hits else float("nan")), len(hits)


def main() -> None:
    rows = []
    for instrument, cfg in PAIRS.items():
        h4 = _frame(cfg["h4"])
        high = h4.high.astype(float).to_numpy()
        low = h4.low.astype(float).to_numpy()
        close = h4.close.astype(float).to_numpy()
        atr_v = np.array([np.nan if x is None else float(x)
                          for x in atr(h4.high.astype(float).tolist(), low.tolist(), close.tolist(), 14)])
        idx = h4.index
        in_window = np.nonzero((idx >= START) & (idx < END))[0]

        ledger = pd.concat([pd.read_csv(p) for p in cfg["ledgers"]], ignore_index=True)
        ledger["entry_time"] = pd.to_datetime(ledger.entry_time, utc=True)
        ledger = ledger[(ledger.entry_time >= START) & (ledger.entry_time < END)].drop_duplicates(["profile", "entry_time"])

        for profile, direction in ((1, 1.0), (2, -1.0)):
            row = dict(pair=instrument, profile=profile)
            entries = ledger[ledger.profile == profile]
            for target in TARGETS:
                supply = []
                for t in in_window:
                    if t + 1 >= len(close) or not math.isfinite(atr_v[t]):
                        continue
                    supply.append(_first_touch(high, low, t + 1, close[t], STOP_ATR * atr_v[t], direction, target))
                picked = []
                for e in entries.itertuples(index=False):
                    # bar containing the entry; ATR from the last completed bar; walk from the next bar
                    k = int(idx.searchsorted(e.entry_time, side="right")) - 1
                    if k < 1 or not math.isfinite(atr_v[k - 1]):
                        continue
                    picked.append(_first_touch(high, low, k + 1, float(e.entry_price), STOP_ATR * atr_v[k - 1], direction, target))
                s_rate, s_n = _rate(supply)
                e_rate, e_n = _rate(picked)
                se = math.sqrt(s_rate * (1 - s_rate) / e_n) if e_n else float("nan")
                tag = f"{int(target)}R"
                row[f"supply_{tag}"] = round(s_rate, 3)
                row[f"entry_{tag}"] = round(e_rate, 3)
                row[f"lift_{tag}"] = round(e_rate / s_rate, 2) if s_rate else None
                row[f"z_{tag}"] = round((e_rate - s_rate) / se, 2) if se else None
            row["entries"] = len(entries)
            rows.append(row)
            print(row, flush=True)

    out = pd.DataFrame(rows)
    out.to_csv(ROOT / "artifacts/oanda_rule_based_exit_switch/p1p2_trend_supply_vs_entry.csv", index=False)
    pd.set_option("display.width", 250)
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
