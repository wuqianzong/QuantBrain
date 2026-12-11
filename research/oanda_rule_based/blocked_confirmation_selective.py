"""Selective confirmations for DI-blocked signals: retest, squeeze, exogenous.

Tests the three candidates that survived the first screen's logic:

1. retest_and_hold   price leaves the blocked level, returns to it, and closes
                     back in the signal direction (selective by construction)
2. squeeze_then_break volatility contracts below 1.5 ATR over 2 hours, then
                     closes beyond the 2-hour range
4. exogenous         OANDA client positioning (long share / underwater longs)
                     and cross-asset trend (SPX 500, Euro Stoxx 50 H1)

Each candidate is reported as confirmation rate, +3R rate among confirmed,
lift over the unconditional blocked rate, a fixed-R control, and per-window
stability.  A candidate is only interesting if the lift survives both checks.

Run:
    python3 -m research.oanda_rule_based.blocked_confirmation_selective
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.blocked_trend_study import first_of_run
from research.oanda_rule_based.cross_pair_common import ROOT, load_h4, load_m15
from research.oanda_rule_based.cross_pair_gate_study import prepare

OUT = ROOT / "artifacts/oanda_rule_based/blocked_watchlist"
H4B = 48
WINDOW = 24 * H4B
HORIZON = 60 * H4B
PIP = 0.0001
WINDOWS = {
    "disc": ("2015-04-01", "2021-01-01"),
    "val": ("2021-01-01", "2024-01-01"),
    "unt": ("2024-01-01", "2026-09-04"),
}


def fwd_max(v, w):
    return pd.Series(v[::-1]).rolling(w, min_periods=1).max().to_numpy()[::-1]


def fwd_min(v, w):
    return pd.Series(v[::-1]).rolling(w, min_periods=1).min().to_numpy()[::-1]


def h1_state(path: Path, index: pd.DatetimeIndex) -> np.ndarray:
    d = pd.read_csv(path)
    d["time"] = pd.to_datetime(d["time"], utc=True)
    d = d.set_index("time").sort_index()
    close = d.close.astype(float)
    ema = close.ewm(span=50, adjust=False).mean()
    idx = close.index.to_numpy()
    state = np.where(close.to_numpy() > ema.to_numpy(), 1,
                     np.where(close.to_numpy() < ema.to_numpy(), -1, 0)).astype(np.int8)
    pos = np.searchsorted(idx, index.to_numpy(), side="right") - 1
    out = np.zeros(len(index), dtype=np.int8)
    ok = pos >= 0
    out[ok] = state[pos[ok]]
    return out


def positioning_frame() -> pd.DataFrame:
    p = ROOT / "artifacts/oanda_books/EUR_USD_positionBook_h60_summary.csv.gz"
    d = pd.read_csv(p)
    d["time"] = pd.to_datetime(d["time"], utc=True)
    d = d.set_index("time").sort_index()
    total = d.long_total + d.short_total
    d["underwater"] = (d.long_above - d.short_below) / total.replace(0, np.nan)
    return d[["long_share", "underwater"]]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    f = prepare()
    bc = f.bid.close.to_numpy(float); bh = f.bid.high.to_numpy(float); bl = f.bid.low.to_numpy(float)
    ac = f.ask.close.to_numpy(float); ah = f.ask.high.to_numpy(float); al = f.ask.low.to_numpy(float)
    m5atr = np.asarray(f.series["M5"].values["atr"], float)
    valid = f.bar_h4 >= 0
    ts = pd.DatetimeIndex(f.common)
    fmax_bid = fwd_max(bh, HORIZON); fmin_ask = fwd_min(al, HORIZON)

    pos = positioning_frame()
    pos_idx = pos.index
    spx = h1_state(ROOT / "artifacts/oanda_history/spx500_usd_h1_2004_2026/h1_bid.csv.gz", ts)
    eu50 = h1_state(ROOT / "artifacts/oanda_history/eu50_eur_h1_2004_2026/h1_bid.csv.gz", ts)

    rows = []
    for cohort, mask, prof in (
        ("P1 blocked", (f.nd1_code > 0) & (f.di_sign <= 0), 1),
        ("P2 blocked", (f.nd2_code > 0) & (f.di_sign >= 0), 2),
    ):
        bars = first_of_run(mask & valid)
        bars = bars[bars + HORIZON < f.n]
        direction = 1 if prof == 1 else -1
        risk_all = (np.abs(f.nd1_entry[bars] - f.nd1_stop[bars]) if prof == 1
                    else np.abs(f.nd2_entry[bars] - f.nd2_stop[bars]))
        h4_atr = np.asarray(f.series["H4"].values["atr"], float)
        r_fixed = 1.5 * float(np.median(h4_atr[f.bar_h4[bars].astype(int)]))
        for b, risk in zip(bars, risk_all):
            if risk <= 0:
                continue
            level = bc[b]
            atr = m5atr[b]
            end = min(b + WINDOW, f.n - HORIZON - 1)
            retest = squeeze = None
            moved = False
            for j in range(b + 1, end + 1):
                # retest and hold
                if retest is None:
                    if direction > 0:
                        moved = moved or bh[j] >= level + 0.5 * atr
                        if moved and bl[j] <= level + 0.1 * atr and bc[j] > level:
                            retest = j
                    else:
                        moved = moved or bl[j] <= level - 0.5 * atr
                        if moved and bh[j] >= level - 0.1 * atr and bc[j] < level:
                            retest = j
                # squeeze then break
                if squeeze is None and j >= b + 24:
                    hi = bh[j - 23:j + 1].max(); lo = bl[j - 23:j + 1].min()
                    if (hi - lo) / atr < 1.5:
                        prior_hi = bh[j - 24:j].max(); prior_lo = bl[j - 24:j].min()
                        if (direction > 0 and bc[j] > prior_hi) or (direction < 0 and bc[j] < prior_lo):
                            squeeze = j
            for rule, c in (("blocked_bar", b), ("retest", retest), ("squeeze", squeeze)):
                if c is None or c + HORIZON >= f.n:
                    continue
                if prof == 1:
                    entry = ac[c]; mfe_r = (fmax_bid[c] - entry) / risk; mfe_fx = (fmax_bid[c] - entry) / r_fixed
                else:
                    entry = bc[c]; mfe_r = (entry - fmin_ask[c]) / risk; mfe_fx = (entry - fmin_ask[c]) / r_fixed
                rows.append({"cohort": cohort, "rule": rule, "bar": int(b), "conf_bar": int(c),
                             "time": ts[b], "label_3R": int(mfe_r >= 3), "label_3R_fixed": int(mfe_fx >= 3)})
            # exogenous: static at the blocked bar
            k = int(pos_idx.searchsorted(ts[b], side="right") - 1)
            if k >= 0:
                rows.append({"cohort": cohort, "rule": "positioning", "bar": int(b), "conf_bar": int(b),
                             "time": ts[b], "label_3R": int((((fmax_bid[b]-ac[b]) if prof==1 else (bc[b]-fmin_ask[b]))/risk) >= 3),
                             "label_3R_fixed": int((((fmax_bid[b]-ac[b]) if prof==1 else (bc[b]-fmin_ask[b]))/r_fixed) >= 3),
                             "long_share": float(pos.long_share.iloc[k]), "underwater": float(pos.underwater.iloc[k])})
            sx = spx[b]; ex = eu50[b]
            rows.append({"cohort": cohort, "rule": "spx_agree", "bar": int(b), "conf_bar": int(b),
                         "time": ts[b], "ok": int(sx == direction),
                         "label_3R": int((((fmax_bid[b]-ac[b]) if prof==1 else (bc[b]-fmin_ask[b]))/risk) >= 3),
                         "label_3R_fixed": int((((fmax_bid[b]-ac[b]) if prof==1 else (bc[b]-fmin_ask[b]))/r_fixed) >= 3)})
            rows.append({"cohort": cohort, "rule": "eu50_agree", "bar": int(b), "conf_bar": int(b),
                         "time": ts[b], "ok": int(ex == direction),
                         "label_3R": int((((fmax_bid[b]-ac[b]) if prof==1 else (bc[b]-fmin_ask[b]))/risk) >= 3),
                         "label_3R_fixed": int((((fmax_bid[b]-ac[b]) if prof==1 else (bc[b]-fmin_ask[b]))/r_fixed) >= 3)})
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "selective_detail.csv.gz", index=False)

    def rate(sub): return float(sub.label_3R.mean()) if len(sub) else np.nan
    def rate_fx(sub): return float(sub.label_3R_fixed.mean()) if len(sub) else np.nan

    print("=== selective confirmations ===")
    summary = []
    for cohort, g in d.groupby("cohort"):
        base_all = g[g.rule == "blocked_bar"]
        base = rate(base_all); base_fx = rate_fx(base_all)
        for rule in ("retest", "squeeze"):
            sub = g[g.rule == rule]
            if len(sub) < 30:
                continue
            summary.append({"cohort": cohort, "rule": rule, "n": len(sub),
                            "confirm_rate": round(len(sub) / len(base_all), 3),
                            "rate_3R": round(rate(sub), 3), "base_3R": round(base, 3),
                            "lift": round(rate(sub) / base, 2) if base else np.nan,
                            "rate_3R_fixed": round(rate_fx(sub), 3), "base_fixed": round(base_fx, 3)})
        for rule in ("spx_agree", "eu50_agree"):
            sub = g[(g.rule == rule) & (g.ok == 1)]
            if len(sub) < 30:
                continue
            summary.append({"cohort": cohort, "rule": rule, "n": len(sub),
                            "confirm_rate": round(len(sub) / len(base_all), 3),
                            "rate_3R": round(rate(sub), 3), "base_3R": round(base, 3),
                            "lift": round(rate(sub) / base, 2) if base else np.nan,
                            "rate_3R_fixed": round(rate_fx(sub), 3), "base_fixed": round(base_fx, 3)})
    print(pd.DataFrame(summary).to_string(index=False))

    print("\n=== retest / squeeze by window ===")
    for cohort, g in d.groupby("cohort"):
        for rule in ("retest", "squeeze"):
            sub = g[g.rule == rule]
            if len(sub) < 30:
                continue
            vals = []
            for w, (s, e) in WINDOWS.items():
                x = sub[(sub.time >= s) & (sub.time < e)]
                vals.append(f"{w} {rate(x):.3f}(n={len(x)})" if len(x) >= 10 else f"{w} n/a")
            print(f"  {cohort:10s} {rule:8s} " + " | ".join(vals))

    print("\n=== positioning terciles (static) ===")
    posd = d[d.rule == "positioning"]
    for cohort, g in posd.groupby("cohort"):
        for feat in ("long_share", "underwater"):
            q = g[feat].quantile([1 / 3, 2 / 3]).to_numpy()
            lo = g[g[feat] <= q[0]]; hi = g[g[feat] >= q[1]]
            print(f"  {cohort:10s} {feat:10s} lo {rate(lo):.3f}(n={len(lo)}) hi {rate(hi):.3f}(n={len(hi)})")

    (OUT / "selective_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
