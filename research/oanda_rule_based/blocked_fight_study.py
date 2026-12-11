"""Does P1/P2-vs-DI disagreement produce a measurable 'contested market' path?

The hypothesis: when P1/P2 finds a setup but H4 DI disagrees, two forces are
fighting and the market has not reached agreement.  That is not a directional
claim; it is a claim about the *character* of the path afterwards.  A contested
market should look like:

    low efficiency (net move small relative to the path travelled)
    frequent crossings of the signal level
    variance ratio below 1 (mean-reverting rather than trending)
    price contained in a band around the signal level

This study measures those properties over 5, 10, and 20 trading days for the
DI-blocked cohorts, the admitted cohorts, and an unconditional sample.

Horizons are deliberately longer than the earlier 48h study: the user's point
is that a fight may persist, so 48 hours is the wrong window.

Run:
    python3 -m research.oanda_rule_based.blocked_fight_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare
from research.oanda_rule_based.blocked_trend_study import first_of_run

OUT = ROOT / "artifacts/oanda_rule_based/fight"
HORIZONS = {"5d": 1440, "10d": 2880, "20d": 5760}
VR_Q = {"1h": 12, "4h": 48, "1d": 288, "5d": 1440}


def path_metrics(closes: np.ndarray, highs: np.ndarray, lows: np.ndarray, atr: float) -> dict:
    net = float(closes[-1] - closes[0])
    path = float(np.sum(np.abs(np.diff(closes))))
    er = abs(net) / path if path > 0 else 0.0
    dev = np.sign(closes[1:] - closes[0])
    dev = dev[dev != 0]
    crossings = int(np.sum(dev[1:] != dev[:-1])) if len(dev) > 1 else 0
    rng = float(highs.max() - lows.min())
    contained = float(np.mean(np.abs(closes - closes[0]) <= atr)) if atr > 0 else 0.0
    out = {
        "er": er,
        "crossings_per_day": crossings / (len(closes) / 288.0),
        "range_atr": rng / atr if atr > 0 else np.nan,
        "net_atr": abs(net) / atr if atr > 0 else np.nan,
        "contained_1atr": contained,
    }
    r1 = np.diff(np.log(closes))
    for name, q in VR_Q.items():
        if len(closes) > q + 2 and np.var(r1, ddof=1) > 0:
            rq = np.log(closes[q:]) - np.log(closes[:-q])
            out[f"vr_{name}"] = float(np.var(rq, ddof=1) / (q * np.var(r1, ddof=1)))
        else:
            out[f"vr_{name}"] = np.nan
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    bc = frame.bid.close.to_numpy(float)
    bh = frame.bid.high.to_numpy(float)
    bl = frame.bid.low.to_numpy(float)
    atr_h4 = np.asarray(frame.series["H4"].values["atr"], dtype=float)[frame.bar_h4.astype(int)]
    valid = frame.bar_h4 >= 0

    def collect(bars: np.ndarray, h: int, label: str) -> pd.DataFrame:
        rows = []
        for b in bars:
            if b + h >= frame.n or not np.isfinite(atr_h4[b]) or atr_h4[b] <= 0:
                continue
            m = path_metrics(bc[b:b + h + 1], bh[b:b + h + 1], bl[b:b + h + 1], float(atr_h4[b]))
            m["cohort"] = label
            rows.append(m)
        return pd.DataFrame(rows)

    p1_blocked = first_of_run(((frame.nd1_code > 0) & (frame.di_sign <= 0)) & valid)
    p1_admitted = first_of_run(((frame.nd1_code > 0) & (frame.di_sign > 0)) & valid)
    p2_blocked = first_of_run(((frame.nd2_code > 0) & (frame.di_sign >= 0)) & valid)
    p2_admitted = first_of_run(((frame.nd2_code > 0) & (frame.di_sign < 0)) & valid)
    uncond = np.flatnonzero(valid)[::48]

    cohorts = {
        "P1 blocked": p1_blocked,
        "P1 admitted": p1_admitted,
        "P2 blocked": p2_blocked,
        "P2 admitted": p2_admitted,
        "unconditional": uncond,
    }
    frames = []
    for label, bars in cohorts.items():
        for hname, h in HORIZONS.items():
            d = collect(bars, h, label)
            d["horizon"] = hname
            frames.append(d)
    allm = pd.concat(frames, ignore_index=True)
    allm.to_csv(OUT / "path_metrics.csv.gz", index=False)

    # Summarise the core fighting metrics.
    rows = []
    for hname in HORIZONS:
        sub = allm[allm.horizon == hname]
        for cohort in cohorts:
            c = sub[sub.cohort == cohort]
            if c.empty:
                continue
            base = sub[sub.cohort == "unconditional"]
            row = {"horizon": hname, "cohort": cohort, "n": len(c),
                   "er": round(float(c.er.mean()), 3),
                   "er_t_vs_uncond": None,
                   "crossings_day": round(float(c.crossings_per_day.mean()), 2),
                   "range_atr": round(float(c.range_atr.mean()), 2),
                   "contained_1atr": round(float(c.contained_1atr.mean()), 3),
                   "vr_1h": round(float(c["vr_1h"].mean()), 3),
                   "vr_1d": round(float(c["vr_1d"].mean()), 3),
                   "vr_5d": round(float(c["vr_5d"].mean()), 3)}
            if cohort != "unconditional" and len(base) > 10:
                row["er_t_vs_uncond"] = round(float(stats.ttest_ind(c.er, base.er, equal_var=False).statistic), 2)
                row["cross_t_vs_uncond"] = round(float(stats.ttest_ind(c.crossings_per_day, base.crossings_per_day, equal_var=False).statistic), 2)
                row["contained_t_vs_uncond"] = round(float(stats.ttest_ind(c.contained_1atr, base.contained_1atr, equal_var=False).statistic), 2)
            rows.append(row)
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "fight_summary.csv", index=False)

    for hname in HORIZONS:
        print(f"\n=== {hname} ===")
        s = table[table.horizon == hname]
        print(s[["cohort", "n", "er", "er_t_vs_uncond", "crossings_day", "cross_t_vs_uncond",
                 "range_atr", "contained_1atr", "contained_t_vs_uncond", "vr_1h", "vr_1d", "vr_5d"]].to_string(index=False))

    print("\n=== interpretation thresholds ===")
    print("ER < 0.5 means the net move is under half the distance travelled (choppy).")
    print("VR < 1 means q-period returns vary less than q times the 1-period variance (mean-reverting).")
    (OUT / "summary.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
