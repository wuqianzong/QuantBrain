"""s05e Asian-session hypothesis (decision D-027): freeze on development data, one validation run on 2020 -> TEST_START.

Run:  python -m research.p5_ml.s05e_session freeze
      OMP_NUM_THREADS=2 python -m research.p5_ml.s05e_session fitval FROZEN     (e.g. G1_H8; validation folds only)
      python -m research.p5_ml.s05e_session validate
      OMP_NUM_THREADS=2 python -m research.p5_ml.s05e_session fitval OTHER     (the other candidates, reported only)
      python -m research.p5_ml.s05e_session report_others
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

import research.p5_ml.s05c_short_horizon as C
import research.p5_ml.s05d_hourly_breadth as D
from research.p5_ml.s01_replication import ART
from research.p5_ml.s04e_powered_retest import FOLDS, SEED, scored_mask
from research.p5_ml.s04f_test import load as load_cache
from research.p5_ml.s04i_stage1 import boot_sharpe, load_marks, sharpe
from research.p5_ml.split import TEST_START

OUT = ART / "p5_ml/s05e_session"
ASIAN = (23, 0, 1, 2, 3, 4, 5, 6, 7)
LONDON = (9, 10, 11, 12)
CANDIDATES = ("G4_H8", "G4_H12", "G1_H8", "G1_H12")
VAL_FOLDS = [f for f in FOLDS if f[0].year >= 2020]
DEV = (np.datetime64("2010-01-01"), np.datetime64("2019-12-31"))
VAL = (np.datetime64("2020-01-01"), np.datetime64(TEST_START.replace(tzinfo=None)).astype("datetime64[D]"))
ns = lambda x: np.asarray(x).astype("datetime64[ns]")


# ---------------------------------------------------------------- data per candidate

def rows_for(cand):
    """A flat dict with pair, t, d, mid_e, a1 and the arm's label fields, plus its development scores."""
    g, arm = cand.split("_")
    if g == "G4":
        c, L = load_cache(), C.load_labels()
        R = {"pair": c["pair"], "t": ns(c["t"]), "d": c["d"], "mid_e": L["mid_e"], "a1": L["a1"], "month": c["month"]}
        R.update({k: v for k, v in L.items() if k.startswith(arm + "_")})
        z = np.load(C.OUT / f"score_{arm}.npz")
    else:
        Hc = D.load_hourly()
        R = {k: v for k, v in Hc.items() if k in ("pair", "t", "d", "mid_e", "a1", "month") or k.startswith(arm + "_")}
        R["t"] = ns(R["t"])
        z = np.load(D.OUT / f"score_{arm}.npz")
    return g, arm, R, z["score"].copy(), z["thr"].copy()


def window_rows(R, arm, lo, hi):
    t = R["t"]
    ex = R[f"{arm}_exit"]
    return (scored_mask(R["t"], R["pair"]) & (t >= ns(lo)) & (t < ns(hi + 1)) & np.isfinite(R[f"{arm}_net"])
            & (ex < float(ns(hi + 1).astype(np.int64))))


def select(R, score, thr, mask, hours=None):
    q = mask & np.isfinite(score) & (score >= thr) & (score > 0)
    if hours is not None:
        q &= np.isin(pd.DatetimeIndex(R["t"]).hour, hours)
    dec = pd.factorize(pd.Series(R["pair"]).astype(str) + "|" + pd.Series(R["t"].astype(np.int64)).astype(str))[0]
    s = pd.Series(np.where(q, score, -np.inf))
    best = s.groupby(dec).transform("max").to_numpy() == s.to_numpy()
    return np.flatnonzero(q & best)


def construct(g, arm, R, picks):
    """G4: one position per pair, size 1; G1: every pick is a 1/H slice."""
    h = C.ARMS[arm]
    if g == "G4":
        return D.one_per_pair(R, arm, picks), 1.0
    return picks, 1.0 / h


def daily(R, arm, rows, size, M, lo, hi):
    days = np.arange(lo, hi + 1)
    days = days[np.is_busday(days)]
    pnl = np.zeros(len(days))
    t = R["t"]
    ex = R[f"{arm}_exit"].astype(np.int64).view("datetime64[ns]")
    y = R[f"{arm}_net"]
    for p in np.unique(R["pair"][rows]):
        mk = M[p]
        mt = mk["day"].astype("datetime64[ns]") + np.timedelta64(21, "h")
        rr = rows[R["pair"][rows] == p]
        k0s = np.searchsorted(mt, t[rr], side="right")
        k1s = np.minimum(np.searchsorted(mt, ex[rr], side="left"), len(mt) - 1)
        for i, k0, k1 in zip(rr, k0s, k1s):
            if k1 <= k0:
                inc, dd = np.array([y[i]]), mk["day"][k1:k1 + 1]
            else:
                cum = np.nan_to_num(R["d"][i] * (mk["mark"][k0:k1] - R["mid_e"][i]) / R["a1"][i] - R[f"{arm}_half_e"][i], nan=0.0)
                inc = np.r_[np.diff(np.r_[0.0, cum]), y[i] - cum[-1]]
                dd = mk["day"][k0:k1 + 1]
            di = np.searchsorted(days, dd)
            ok = (di < len(days)) & (days[np.clip(di, 0, len(days) - 1)] == dd)
            np.add.at(pnl, di[ok], size * inc[ok])
    return pd.Series(pnl, index=pd.DatetimeIndex(days))


def month_ci(vals, months, fn, rng, draws=1000, q=(2.5, 97.5)):
    um = np.unique(months)
    g = {k: np.flatnonzero(months == k) for k in um}
    out = [fn(np.concatenate([g[k] for k in rng.choice(um, len(um))])) for _ in range(draws)]
    out = [v for v in out if np.isfinite(v)]
    return [round(float(np.percentile(out, q[0])), 4), round(float(np.percentile(out, q[1])), 4)]


def summary(R, arm, rows, size, dly, rng, q, min_pair):
    t = pd.DatetimeIndex(R["t"][rows])
    y = R[f"{arm}_net"][rows]
    mo = t.to_period("M").astype(str).to_numpy()
    yr = t.year.to_numpy()
    bp = pd.DataFrame({"p": R["pair"][rows], "y": y}).groupby("p")["y"].agg(["size", "mean"])
    big = bp[bp["size"] * size >= min_pair]
    return {"trades": int(len(rows)), "R_trades_per_year": round(len(rows) * size / (len(dly) / 260), 1),
            "sharpe": round(sharpe(dly.to_numpy()), 3), "sharpe_ci": boot_sharpe([dly], rng, sharpe, q=q),
            "per_trade": round(float(y.mean()), 4), "per_trade_ci95": month_ci(y, mo, lambda ix: y[ix].mean(), rng),
            "pairs_big": int(len(big)), "pairs_big_positive": int((big["mean"] > 0).sum()),
            "by_year": {int(k): [int((yr == k).sum()), round(float(y[yr == k].mean()), 4)] for k in np.unique(yr)},
            "by_side": {int(s_): [int((R["d"][rows] == s_).sum()), round(float(y[R["d"][rows] == s_].mean()), 4)] for s_ in (1, -1)},
            "by_pair": {p: [int(r["size"]), round(float(r["mean"]), 4)] for p, r in bp.iterrows()},
            "cost": {k: round(float(R[f"{arm}_{k}"][rows].mean()), 4) for k in ("gross", "half_e", "half_x", "fin")},
            "total_R": round(float(dly.sum()), 2), "sum_y_sized": round(float(y.sum() * size), 2)}


def by_hour(R, arm, rows):
    hr = pd.DatetimeIndex(R["t"][rows]).hour.to_numpy()
    y = R[f"{arm}_net"][rows]
    return {int(h): [int((hr == h).sum()), round(float(y[hr == h].mean()), 4)] for h in np.unique(hr)}


# ---------------------------------------------------------------- freeze (development only)

def freeze():
    OUT.mkdir(parents=True, exist_ok=True)
    M = load_marks()
    rng = np.random.default_rng(SEED)
    rep = {"study": "s05e freeze (D-027), development 2010-2019", "asian_hours": ASIAN, "candidates": {}}
    for cand in CANDIDATES:
        g, arm, R, score, thr = rows_for(cand)
        dev = window_rows(R, arm, *DEV)
        picks = select(R, score, thr, dev, ASIAN)
        rows, size = construct(g, arm, R, picks)
        dly = daily(R, arm, rows, size, M, *DEV)
        st = summary(R, arm, rows, size, dly, rng, q=(1.25, 98.75), min_pair=50)
        st["dev_by_hour_all_hours"] = by_hour(R, arm, construct(g, arm, R, select(R, score, thr, dev))[0])
        rep["candidates"][cand] = st
        print(f"{cand}: trades {st['trades']} ({st['R_trades_per_year']} R/yr) Sharpe {st['sharpe']:+.3f} ci {st['sharpe_ci']} "
              f"per-trade {st['per_trade']:+.4f} {st['per_trade_ci95']} pairs+ {st['pairs_big_positive']}/{st['pairs_big']}", flush=True)
    ranked = sorted(CANDIDATES, key=lambda k: (-rep["candidates"][k]["sharpe_ci"][0], rep["candidates"][k]["trades"]))
    rep["frozen"] = ranked[0]
    (OUT / "freeze.json").write_text(json.dumps(rep, indent=2, default=str))
    print("FROZEN:", rep["frozen"])


# ---------------------------------------------------------------- validation folds

def fitval(cand):
    """Fit the validation folds (2020 .. 2024-01 -> TEST_START) with exactly the declared gate code."""
    g, arm = cand.split("_")
    if g == "G4":
        C.DEV_FOLDS = VAL_FOLDS                         # same wf code, validation folds only
        c, L = load_cache(), C.load_labels()
        score, thr = C.wf(c, L, arm)
    else:
        D.DEV_FOLDS = VAL_FOLDS
        score, thr = D.wf(D.load_hourly(), arm)
    np.savez_compressed(OUT / f"valscore_{cand}.npz", score=score, thr=thr)
    print(f"{cand}: validation scores for {int(np.isfinite(score).sum())} rows", flush=True)


def val_eval(cand, rng, M):
    g, arm, R, _, _ = rows_for(cand)
    z = np.load(OUT / f"valscore_{cand}.npz")
    score, thr = z["score"], z["thr"]
    val = window_rows(R, arm, *VAL)
    rows, size = construct(g, arm, R, select(R, score, thr, val, ASIAN))
    dly = daily(R, arm, rows, size, M, *VAL)
    st = summary(R, arm, rows, size, dly, rng, q=(2.5, 97.5), min_pair=30)
    # V2: all hours, frozen gate and policy; Asian minus London per-trade, month-block CI
    allr, size_a = construct(g, arm, R, select(R, score, thr, val))
    hr = pd.DatetimeIndex(R["t"][allr]).hour.to_numpy()
    y = R[f"{arm}_net"][allr]
    mo = pd.DatetimeIndex(R["t"][allr]).to_period("M").astype(str).to_numpy()
    a_, l_ = np.isin(hr, ASIAN), np.isin(hr, LONDON)
    diff = lambda ix: (y[ix][a_[ix]].mean() - y[ix][l_[ix]].mean()) if a_[ix].any() and l_[ix].any() else np.nan
    v2 = {"asian": [int(a_.sum()), round(float(y[a_].mean()), 4)], "london": [int(l_.sum()), round(float(y[l_].mean()), 4)],
          "diff": round(float(y[a_].mean() - y[l_].mean()), 4), "diff_ci95": month_ci(y, mo, diff, rng)}
    hours_val = by_hour(R, arm, allr)
    st.update(v2=v2, val_by_hour_all_hours=hours_val)
    return st, dly


def validate():
    fr = json.loads((OUT / "freeze.json").read_text())
    cand = fr["frozen"]
    rng = np.random.default_rng(SEED)
    M = load_marks()
    st, dly = val_eval(cand, rng, M)
    dly.to_csv(OUT / f"val_daily_{cand}.csv")
    yrs = st["by_year"]
    crit = {"V1": bool(st["sharpe"] > 0 and st["per_trade"] > 0),
            "V2": bool(st["v2"]["diff"] > 0 and st["v2"]["diff_ci95"][0] > 0),
            "V3": bool(sum(v[1] > 0 for v in yrs.values()) >= 3 and st["pairs_big"] > 0
                       and st["pairs_big_positive"] >= 2 / 3 * st["pairs_big"])}
    dev_h = fr["candidates"][cand]["dev_by_hour_all_hours"]
    common = sorted(set(map(int, dev_h)) & set(st["val_by_hour_all_hours"]))
    from scipy.stats import spearmanr
    st["hour_profile_spearman_dev_vs_val"] = round(float(spearmanr([dev_h[str(h)][1] if str(h) in dev_h else dev_h[h][1] for h in common],
                                                                  [st["val_by_hour_all_hours"][h][1] for h in common]).statistic), 3)
    rep = {"study": "s05e validation (D-027)", "frozen": cand, "window": [str(VAL[0]), str(VAL[1])], "result": st,
           "criteria": crit, "passes": bool(all(crit.values()))}
    (OUT / "validate.json").write_text(json.dumps(rep, indent=2, default=str))
    print(f"{cand} VALIDATION: trades {st['trades']} ({st['R_trades_per_year']} R/yr) Sharpe {st['sharpe']:+.3f} ci {st['sharpe_ci']} "
          f"per-trade {st['per_trade']:+.4f} {st['per_trade_ci95']} years {yrs} pairs+ {st['pairs_big_positive']}/{st['pairs_big']} "
          f"sides {st['by_side']} cost {st['cost']} total {st['total_R']} sum {st['sum_y_sized']}")
    print("V2", st["v2"])
    print("hours (val, all hours)", st["val_by_hour_all_hours"], "spearman dev vs val", st["hour_profile_spearman_dev_vs_val"])
    print("criteria", crit, "PASS" if rep["passes"] else "FAIL")


def report_others():
    fr = json.loads((OUT / "freeze.json").read_text())
    rng = np.random.default_rng(SEED)
    M = load_marks()
    out = {}
    for cand in CANDIDATES:
        if cand == fr["frozen"] or not (OUT / f"valscore_{cand}.npz").exists():
            continue
        st, _ = val_eval(cand, rng, M)
        out[cand] = {k: st[k] for k in ("trades", "sharpe", "sharpe_ci", "per_trade", "per_trade_ci95", "by_year", "v2")}
        print(f"{cand} (not tested): {json.dumps(out[cand])}", flush=True)
    (OUT / "others.json").write_text(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    {"freeze": lambda: freeze(), "fitval": lambda: fitval(args[0]), "validate": lambda: validate(),
     "report_others": lambda: report_others()}[cmd]()
