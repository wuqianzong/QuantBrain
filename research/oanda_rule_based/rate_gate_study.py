"""Do ECB/Fed policy-rate levels and their change dynamics differentiate blocked trades?

Rate data
    ECB deposit facility: official ECB key-rate table (effective dates).
    Fed funds target: Forex Factory cache (authoritative to 2025-03), extended
    with the late-2025 cuts and the Sep-2026 hike reported in the press. The
    extension is approximate and flagged.

Features at each blocked entry
    eur, usd, diff = eur - usd
    diff_90d        change in the differential over the prior 90 days
    eur_dir/usd_dir +1 last change was a hike, -1 a cut, 0 hold
    days_since_*    days since the last change
    *_speed         bp per 30 days of the last change
    *_accel         change in speed versus the previous change
    policy_gap      eur_dir - usd_dir

Outcome: +3R before -1R within 60 H4 bars, in the signal direction.

Run:
    python3 -m research.oanda_rule_based.rate_gate_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.blocked_trend_study import first_of_run
from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare

OUT = ROOT / "artifacts/oanda_rule_based/rate_gate"
H = 60 * 48

# ECB deposit facility rate, effective dates (percent)
ECB = [
    ("2014-09-10", -0.20), ("2015-12-09", -0.30), ("2016-03-16", -0.40),
    ("2019-09-18", -0.50), ("2022-07-27", 0.00), ("2022-09-14", 0.75),
    ("2022-11-02", 1.50), ("2022-12-21", 2.00), ("2023-02-08", 2.50),
    ("2023-03-22", 3.00), ("2023-05-10", 3.25), ("2023-06-21", 3.50),
    ("2023-08-02", 3.75), ("2023-09-20", 4.00), ("2024-06-12", 3.75),
    ("2024-09-18", 3.50), ("2024-10-23", 3.25), ("2024-12-18", 3.00),
    ("2025-02-05", 2.75), ("2025-03-12", 2.50), ("2025-04-23", 2.25),
    ("2025-06-11", 2.00), ("2026-06-17", 2.25), ("2026-09-16", 2.50),
]
# Fed funds target midpoint, effective dates (percent). Cache to 2025-03;
# the 2025-2026 points are the reported cuts and Sep-2026 hike (approximate dates).
FED = [
    ("2014-12-17", 0.125), ("2015-12-16", 0.375), ("2016-12-14", 0.625),
    ("2017-03-15", 0.875), ("2017-06-14", 1.125), ("2017-12-13", 1.375),
    ("2018-03-21", 1.625), ("2018-06-13", 1.875), ("2018-09-26", 2.125),
    ("2018-12-19", 2.375), ("2019-07-31", 2.125), ("2019-09-18", 1.875),
    ("2019-10-30", 1.625), ("2020-03-03", 1.125), ("2020-03-15", 0.125),
    ("2022-03-16", 0.375), ("2022-05-04", 0.875), ("2022-06-15", 1.625),
    ("2022-07-27", 2.375), ("2022-09-21", 3.125), ("2022-11-02", 3.875),
    ("2022-12-14", 4.375), ("2023-02-01", 4.625), ("2023-03-22", 4.875),
    ("2023-05-03", 5.125), ("2023-07-26", 5.375), ("2024-09-18", 4.875),
    ("2024-11-07", 4.625), ("2024-12-18", 4.375), ("2025-01-29", 4.375),
    ("2025-03-19", 4.375), ("2025-09-17", 4.125), ("2025-10-29", 3.875),
    ("2025-12-10", 3.625), ("2026-09-16", 3.875),
]


def series(points):
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz="UTC") for d, _ in points])
    return pd.Series([v for _, v in points], index=idx).sort_index()


def features_at(ts: pd.Timestamp, eur: pd.Series, usd: pd.Series) -> dict:
    def last(s, t):
        i = s.index.searchsorted(t, side="right") - 1
        return (float(s.iloc[i]), s.index[i]) if i >= 0 else (np.nan, None)

    e, e_t = last(eur, ts)
    u, u_t = last(usd, ts)
    # change history
    e_changes = eur.diff().dropna()
    u_changes = usd.diff().dropna()
    e_prev = eur[eur.index <= ts]
    u_prev = usd[usd.index <= ts]

    def dir_speed(changes, hist, t, current):
        past = changes[changes.index <= t]
        if len(past) == 0:
            return 0, np.nan, np.nan, np.nan
        last_change = float(past.iloc[-1])
        last_t = past.index[-1]
        direction = 1 if last_change > 0 else (-1 if last_change < 0 else 0)
        prev_t = hist.index[hist.index.get_loc(last_t) - 1] if hist.index.get_loc(last_t) > 0 else None
        days_between = (last_t - prev_t).days if prev_t is not None else np.nan
        speed = abs(last_change) * 100 / (days_between / 30.0) if days_between and days_between > 0 else np.nan
        prev_change = float(past.iloc[-2]) if len(past) > 1 else 0.0
        prev_speed = abs(prev_change) * 100 / (days_between / 30.0) if days_between and days_between > 0 else np.nan
        accel = speed - prev_speed if np.isfinite(speed) and np.isfinite(prev_speed) else np.nan
        return direction, (t - last_t).days, speed, accel

    ed, e_days, e_speed, e_accel = dir_speed(e_changes, eur, e_t, e)
    ud, u_days, u_speed, u_accel = dir_speed(u_changes, usd, u_t, u)
    diff = e - u
    d90 = diff - float((eur[eur.index <= ts - pd.Timedelta(days=90)].iloc[-1] if (eur.index <= ts - pd.Timedelta(days=90)).any() else e)) \
        + float((usd[usd.index <= ts - pd.Timedelta(days=90)].iloc[-1] if (usd.index <= ts - pd.Timedelta(days=90)).any() else u))
    return {
        "eur": e, "usd": u, "diff": diff, "diff_90d": d90,
        "eur_dir": ed, "usd_dir": ud, "eur_days": e_days, "usd_days": u_days,
        "eur_speed": e_speed, "usd_speed": u_speed, "eur_accel": e_accel, "usd_accel": u_accel,
        "policy_gap": ed - ud,
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    eur, usd = series(ECB), series(FED)
    frame = prepare()
    bc = frame.bid.close.to_numpy(float); bh = frame.bid.high.to_numpy(float)
    bl = frame.bid.low.to_numpy(float); ac = frame.ask.close.to_numpy(float); al = frame.ask.low.to_numpy(float)
    valid = frame.bar_h4 >= 0
    fmax = pd.Series(bh[::-1]).rolling(H, min_periods=1).max().to_numpy()[::-1]
    fmin = pd.Series(al[::-1]).rolling(H, min_periods=1).min().to_numpy()[::-1]
    ts = pd.DatetimeIndex(frame.common)

    rows = []
    for cohort, mask, prof in (
        ("P1 blocked", (frame.nd1_code > 0) & (frame.di_sign <= 0), 1),
        ("P2 blocked", (frame.nd2_code > 0) & (frame.di_sign >= 0), 2),
    ):
        bars = first_of_run(mask & valid)
        bars = bars[bars + H < frame.n]
        for b in bars:
            f = features_at(ts[b], eur, usd)
            if prof == 1:
                mfe = (fmax[b] - ac[b]) / abs(frame.nd1_entry[b] - frame.nd1_stop[b])
            else:
                mfe = (bc[b] - fmin[b]) / abs(frame.nd2_entry[b] - frame.nd2_stop[b])
            f.update({"cohort": cohort, "time": ts[b], "label_3R": int(mfe >= 3)})
            rows.append(f)
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "rate_features.csv.gz", index=False)

    feats = ["eur", "usd", "diff", "diff_90d", "eur_dir", "usd_dir", "eur_days", "usd_days",
             "eur_speed", "usd_speed", "eur_accel", "usd_accel", "policy_gap"]
    print("=== rate features vs +3R (AUC and tercile spread) ===")
    out = []
    for cohort, g in d.groupby("cohort"):
        for feat in feats:
            x = g[feat].to_numpy(float); y = g.label_3R.to_numpy()
            ok = np.isfinite(x)
            if ok.sum() < 50:
                continue
            pos, neg = x[ok & (y == 1)], x[ok & (y == 0)]
            if len(pos) < 5 or len(neg) < 5:
                continue
            ranks = stats.rankdata(np.concatenate([pos, neg]))
            auc = (ranks[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))
            q = pd.Series(x[ok]).quantile([1 / 3, 2 / 3]).to_numpy()
            lo = y[ok][x[ok] <= q[0]].mean(); hi = y[ok][x[ok] >= q[1]].mean()
            out.append({"cohort": cohort, "feature": feat, "auc": round(float(auc), 3),
                        "lo_3R": round(float(lo), 3), "hi_3R": round(float(hi), 3),
                        "spread": round(float(hi - lo), 3)})
    t = pd.DataFrame(out).sort_values(["cohort", "spread"], ascending=[True, False])
    print(t.to_string(index=False))
    t.to_csv(OUT / "rate_screen.csv", index=False)
    (OUT / "rate_series.json").write_text(json.dumps({
        "ecb": ECB, "fed": FED,
        "fed_note": "2025-09 onwards approximate (press reports), cache authoritative to 2025-03",
    }, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
