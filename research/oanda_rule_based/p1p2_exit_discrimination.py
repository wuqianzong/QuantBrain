"""Does the P1/P2 exit tell real trends from false ones, and is that where the
rejected pairs lose? Discovery 2015-2020 ledgers for all seven pairs.

For each trade, the entry_lab barrier game classifies what price did after
entry, independently of the exit:
  real   +2R reached before -1R within 60 H4 bars
  false  -1R reached first
  flat   neither within the horizon
Then compares with the live strategy's realized R on the same trades:
  exit_added      realized R - barrier R (the exit's contribution overall)
  realized|real   what the exit kept on trades that did become 2R trends
  realized|false  what the exit lost on trades that failed (> -1 = cut early)

Run: python -m research.oanda_rule_based.p1p2_exit_discrimination
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.entry_lab import HORIZON, OUT, STOP_ATR, TARGET_R, WINDOWS, _barrier, load_pairs


def main() -> None:
    start, end = WINDOWS["discovery"]
    pairs = load_pairs()
    rows = []
    for name, p in pairs.items():
        atr_v = p.f.atr.to_numpy()
        last_ok = int(p.index.searchsorted(end, side="left")) - HORIZON - 1
        led = p.ledger[(p.ledger.entry_time >= start) & (p.ledger.entry_time < end)]
        for e in led.itertuples(index=False):
            d = 1 if e.profile == 1 else -1
            k = int(p.index.searchsorted(e.entry_time, side="right")) - 1
            if k < 1 or k - 1 > last_ok or not math.isfinite(atr_v[k - 1]):
                continue
            risk = STOP_ATR * atr_v[k - 1]
            raw, _ = _barrier(p.high, p.low, p.close, k + 1, float(e.entry_price), risk, d)
            cls = "real" if raw >= TARGET_R else ("false" if raw <= -1.0 else "flat")
            r = raw - p.cost_pips * p.pip / risk  # same cost basis as the realized R
            rows.append(dict(pair=name, profile=int(e.profile), cls=cls, barrier_r=r,
                             realized_r=float(e.net_r), exit_added=float(e.net_r) - r))
    t = pd.DataFrame(rows)
    out = []
    for (name, profile), g in t.groupby(["pair", "profile"]):
        tx, _ = stats.ttest_1samp(g.exit_added, 0.0)
        real, false = g[g.cls == "real"], g[g.cls == "false"]
        out.append(dict(pair=name, profile=profile, trades=len(g),
                        real_share=round(len(real) / len(g), 3),
                        realized_mean=round(g.realized_r.mean(), 3),
                        barrier_mean=round(g.barrier_r.mean(), 3),
                        exit_added=round(g.exit_added.mean(), 3), exit_t=round(float(tx), 2),
                        kept_on_real=round(real.realized_r.mean(), 2) if len(real) else np.nan,
                        real_closed_le0=round((real.realized_r <= 0).mean(), 2) if len(real) else np.nan,
                        lost_on_false=round(false.realized_r.mean(), 2) if len(false) else np.nan,
                        false_cut_early=round((false.realized_r > -0.8).mean(), 2) if len(false) else np.nan))
    res = pd.DataFrame(out)
    res.to_csv(OUT / "exit_discrimination_discovery.csv", index=False)
    pd.set_option("display.width", 250)
    print(res.to_string(index=False))


if __name__ == "__main__":
    main()
