"""Entry edge vs exit contribution for the two live pairs, full history.

Uses the live configurations' own trade ledgers (all windows already opened
in their studies, so this spends no holdout):
  EUR/USD P1, P2   -- production baseline replay 2015-2026
  USD/JPY P1       -- final ledger, exit threshold scale 0.75
  USD/JPY P2       -- bearish-regime candidate (below EMA200, H4 RSI >= 40)

For every trade:
  entry_r   the entry_lab triple-barrier outcome from the actual entry (+2R
            before -1R within 60 H4 bars, else mark-to-market), net of cost
  base_r    the same game started at a random H4 bar, same pair/direction
  entry_excess = entry_r - base_r   -> what the entry alone earns
  realized_r    the live strategy's actual net R for that trade
  exit_added = realized_r - entry_r -> what the dynamic exit adds or removes

Run: python -m research.oanda_rule_based.p1p2_live_pair_entry_edge
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.entry_lab import HORIZON, OUT, ROOT, STOP_ATR, _barrier, load_pairs

START = pd.Timestamp("2015-04-01", tz="UTC")
END = pd.Timestamp("2026-09-05", tz="UTC")

LEDGERS = {
    ("EUR_USD", 1): [ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2015_2019.csv.gz",
                     ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2019_2026.csv.gz"],
    ("EUR_USD", 2): [ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2015_2019.csv.gz",
                     ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2019_2026.csv.gz"],
    ("USD_JPY", 1): [ROOT / "artifacts/oanda_rule_based_usdjpy/final_exit_risk_075_full.csv.gz"],
    ("USD_JPY", 2): [ROOT / "artifacts/oanda_rule_based_usdjpy/p2_regime_candidate_full.csv.gz"],
}


def main() -> None:
    pairs = load_pairs()
    rows = []
    for (name, profile), paths in LEDGERS.items():
        p = pairs[name]
        d = 1 if profile == 1 else -1
        led = pd.concat([pd.read_csv(x) for x in paths], ignore_index=True)
        led["entry_time"] = pd.to_datetime(led.entry_time, utc=True)
        led = led[(led.profile == profile) & (led.entry_time >= START) & (led.entry_time < END)]
        led = led.drop_duplicates("entry_time")
        atr_v = p.f.atr.to_numpy()
        last_ok = int(p.index.searchsorted(END, side="left")) - HORIZON - 1
        w0 = int(p.index.searchsorted(START, side="left"))
        cost_all = p.cost_pips * p.pip / (STOP_ATR * atr_v[w0:last_ok + 1])
        base = float(np.nanmean(p.outcome[d][w0:last_ok + 1] - cost_all))
        for e in led.itertuples(index=False):
            k = int(p.index.searchsorted(e.entry_time, side="right")) - 1
            if k < 1 or k - 1 > last_ok or not math.isfinite(atr_v[k - 1]):
                continue
            risk = STOP_ATR * atr_v[k - 1]
            r, _ = _barrier(p.high, p.low, p.close, k + 1, float(e.entry_price), risk, d)
            entry_r = r - p.cost_pips * p.pip / risk
            rows.append(dict(pair=name, profile=profile, year=e.entry_time.year,
                             entry_r=entry_r, base_r=base, entry_excess=entry_r - base,
                             realized_r=float(e.net_r), exit_added=float(e.net_r) - entry_r))
    t = pd.DataFrame(rows)
    out = []
    for (name, profile), g in t.groupby(["pair", "profile"]):
        te, pe = stats.ttest_1samp(g.entry_excess, 0.0)
        tr, pr = stats.ttest_1samp(g.realized_r, 0.0)
        tx, px = stats.ttest_1samp(g.exit_added, 0.0)
        yrs = g.groupby("year").entry_excess.mean()
        out.append(dict(pair=name, profile=profile, trades=len(g),
                        entry_excess=round(g.entry_excess.mean(), 3), entry_t=round(float(te), 2),
                        entry_years_pos=f"{int((yrs > 0).sum())}/{len(yrs)}",
                        realized_r=round(g.realized_r.mean(), 3), realized_t=round(float(tr), 2),
                        exit_added=round(g.exit_added.mean(), 3), exit_t=round(float(tx), 2)))
    res = pd.DataFrame(out)
    res.to_csv(OUT / "live_pair_entry_edge.csv", index=False)
    pd.set_option("display.width", 250)
    print(res.to_string(index=False))
    print("\nper-year entry excess R:")
    print(t.pivot_table(index="year", columns=["pair", "profile"], values="entry_excess", aggfunc="mean").round(3).to_string())


if __name__ == "__main__":
    main()
