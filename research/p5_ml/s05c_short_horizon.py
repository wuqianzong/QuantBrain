"""s05c cost-aware gate at the information horizon, 8 h / 12 h (decision D-025). Development window 2010-2019 only.

Run:  python -m research.p5_ml.s05c_short_horizon labels
      OMP_NUM_THREADS=2 python -m research.p5_ml.s05c_short_horizon fit H8      (and 'fit H12' in parallel)
      python -m research.p5_ml.s05c_short_horizon evaluate
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.p5_ml.s01_replication import ART
from research.p5_ml.s04b_walk_forward import GB
from research.p5_ml.s04c_trigger_compare import bar_features, rho
from research.p5_ml.s04e_powered_retest import CROSSES, FOLDS, MAJORS, SEED, load_stitched, scored_mask
from research.p5_ml.s04f_test import design, load as load_cache
from research.p5_ml.s04g_execution import load_labels as load_e1_labels
from research.p5_ml.s04h_selection import OUT as H_OUT
from research.p5_ml.s04i_regime_exit import rollovers
from research.p5_ml.s04i_stage1 import boot_sharpe, load_marks, sharpe
from research.p5_ml.s05a_signal_hold import OUT as A_OUT

OUT = ART / "p5_ml/s05c_short_horizon"
PAIRS = MAJORS + CROSSES
ARMS = {"H8": 8, "H12": 12}
CLIP = 5.0
GAP = np.timedelta64(72, "h")
DEV_END = np.datetime64("2020-01-01", "ns")
DEV_FOLDS = [f for f in FOLDS if f[0].year < 2020]
Q = (1.25, 98.75)
MIN_PAIR_TRADES = 50
ns = lambda x: np.asarray(x).astype("datetime64[ns]")


# ---------------------------------------------------------------- labels

def labels():
    c = load_cache()
    fin_night = np.load(A_OUT / "rows.npz")["fin_night"]
    t_all = ns(c["t"])
    N = len(t_all)
    out = {f"{a}_{k}": np.full(N, np.nan) for a in ARMS for k in ("gross", "net", "half_e", "half_x", "fin", "exit", "hour_x")}
    out["a1"], out["mid_e"] = np.full(N, np.nan), np.full(N, np.nan)
    for p in PAIRS:
        bid, ask, h1, h4 = load_stitched(p)
        _, _, _, _, a1, h1_end = bar_features(h1, h4)
        m = bid.index.tz_convert(None).to_numpy().astype("datetime64[ns]")
        bo, ao = bid["open"].to_numpy(), ask["open"].to_numpy()
        mo = (bo + ao) / 2
        r = np.flatnonzero(c["pair"] == p)
        t, d = t_all[r], c["d"][r]
        e = np.clip(np.searchsorted(m, t), 0, len(m) - 1)
        a = pd.Series(a1, index=ns(h1_end)).reindex(t).to_numpy()
        okb = (m[e] == t) & np.isfinite(a)
        out["a1"][r], out["mid_e"][r] = a, mo[e]
        for arm, h in ARMS.items():
            want = t + np.timedelta64(h, "h")
            j = np.searchsorted(m, want)
            jc = np.clip(j, 0, len(m) - 1)
            ok = okb & (j < len(m)) & (m[jc] - want <= GAP)
            px_in = np.where(d == 1, ao[e], bo[e])
            px_out = np.where(d == 1, bo[jc], ao[jc])
            fin = fin_night[r] * rollovers(t, m[jc])
            vals = {"gross": d * (mo[jc] - mo[e]) / a, "net": d * (px_out - px_in) / a - fin,
                    "half_e": (ao[e] - bo[e]) / 2 / a, "half_x": (ao[jc] - bo[jc]) / 2 / a, "fin": fin,
                    "exit": m[jc].astype(np.int64).astype(float), "hour_x": pd.DatetimeIndex(want).hour.to_numpy().astype(float)}
            for k, v in vals.items():
                out[f"{arm}_{k}"][r[ok]] = v[ok]
        print(f"labels {p}: " + " ".join(f"{arm} {np.isfinite(out[f'{arm}_net'][r]).mean():.3f}" for arm in ARMS), flush=True)
    # forecastable financing at t: rollovers between t and t + H (known at t)
    for arm, h in ARMS.items():
        out[f"{arm}_fin_fc"] = fin_night * rollovers(t_all, t_all + np.timedelta64(h, "h"))
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "labels.npz", **out)
    for arm in ARMS:
        g, n_ = out[f"{arm}_gross"], out[f"{arm}_net"]
        chk = np.nanmax(np.abs(g - out[f"{arm}_half_e"] - out[f"{arm}_half_x"] - out[f"{arm}_fin"] - n_))
        print(f"{arm}: labelled {np.isfinite(n_).sum()} / {N}; mean net {np.nanmean(n_):+.4f}; gross-cost identity max err {chk:.2e}")


def load_labels():
    return dict(np.load(OUT / "labels.npz"))


# ---------------------------------------------------------------- gate

def wf(c, L, arm, shuffle=None, extra=None, target=None):
    """Walk-forward on development folds; returns cost-aware score and fold training 90th percentile per test row."""
    X = design(c, "F3_vol")
    if extra is not None:
        X = np.c_[X, extra]
    t = ns(c["t"])
    ex = np.where(np.isfinite(L[f"{arm}_exit"]), L[f"{arm}_exit"], np.inf)          # exit time, ns since epoch
    y = L[f"{arm}_gross"] if target is None else target
    have = np.isfinite(y)
    keys = pd.Series(c["pair"]).astype(str) + "|" + pd.Series(L[f"{arm}_hour_x"]).astype(str)
    hour_fc = pd.Series(c["pair"]).astype(str) + "|" + pd.Series(
        pd.DatetimeIndex(t + np.timedelta64(ARMS[arm], "h")).hour.astype(float)).astype(str)
    score = np.full(len(t), np.nan)
    thr = np.full(len(t), np.nan)
    for s, e in DEV_FOLDS:
        s_, e_ = np.datetime64(s.replace(tzinfo=None), "ns"), np.datetime64(e.replace(tzinfo=None), "ns")
        tr = have & (ex <= (s_ - GAP).astype(np.int64))
        te = (t >= s_) & (t < e_)
        yt = np.clip(y[tr], -CLIP, CLIP)
        if shuffle is not None:
            shuffle.shuffle(yt)
        mdl = HistGradientBoostingRegressor(**GB).fit(X[tr], yt)
        hx = pd.Series(L[f"{arm}_half_x"][tr]).groupby(keys[tr].to_numpy()).median()
        hx_fc = hour_fc.map(hx).fillna(float(np.median(L[f"{arm}_half_x"][tr]))).to_numpy()
        off = L[f"{arm}_half_e"] + hx_fc + L[f"{arm}_fin_fc"]
        p_tr = mdl.predict(X[tr]) - off[tr]
        score[te] = mdl.predict(X[te]) - off[te]
        thr[te] = np.nanpercentile(p_tr, 90)
    return score, thr


def fit(arm):
    c, L = load_cache(), load_labels()
    score, thr = wf(c, L, arm)
    np.savez_compressed(OUT / f"score_{arm}.npz", score=score, thr=thr)
    dev = dev_rows(c, L, arm)
    print(f"{arm}: rho (net, dev scored) {rho(score[dev], L[f'{arm}_net'][dev]):+.4f}", flush=True)


def dev_rows(c, L, arm):
    t = ns(c["t"])
    ex = L[f"{arm}_exit"]
    return (scored_mask(c["t"], c["pair"]) & (t >= np.datetime64("2010-01-01", "ns")) & np.isfinite(L[f"{arm}_net"])
            & (ex < DEV_END.astype(np.int64)))


# ---------------------------------------------------------------- policy and portfolio

def select(c, score, thr, dev, positive=True):
    q = dev & np.isfinite(score) & (score >= thr) & ((score > 0) if positive else True)
    dec = pd.factorize(pd.Series(c["pair"]).astype(str) + "|" + pd.Series(ns(c["t"]).astype(np.int64)).astype(str))[0]
    s = pd.Series(np.where(q, score, -np.inf))
    best = s.groupby(dec).transform("max").to_numpy() == s.to_numpy()
    return np.flatnonzero(q & best)


def portfolio(c, L, arm, picks, y):
    t, pair = ns(c["t"]), c["pair"]
    ex = np.nan_to_num(L[f"{arm}_exit"], nan=0.0).astype(np.int64).view("datetime64[ns]")
    order = picks[np.lexsort((t[picks], pair[picks]))]
    taken, busy = [], {}
    for i in order:
        p = pair[i]
        if p in busy and ex[busy[p]] > t[i]:
            continue
        busy[p] = i
        taken.append(i)
    taken = np.array(taken, int)
    days = np.arange(np.datetime64("2010-01-01"), np.datetime64("2019-12-31") + 1)
    days = days[np.is_busday(days)]
    pnl = np.zeros(len(days))
    M = load_marks()
    for p in np.unique(pair[taken]):
        mk = M[p]
        mt = mk["day"].astype("datetime64[ns]") + np.timedelta64(21, "h")
        for i in taken[pair[taken] == p]:
            k0 = np.searchsorted(mt, t[i], side="right")
            k1 = min(np.searchsorted(mt, ex[i], side="left"), len(mt) - 1)
            cum = np.nan_to_num(c["d"][i] * (mk["mark"][k0:k1] - L["mid_e"][i]) / L["a1"][i] - L[f"{arm}_half_e"][i], nan=0.0)
            inc = np.r_[np.diff(np.r_[0.0, cum]), y[i] - (cum[-1] if len(cum) else 0.0)]
            dd = mk["day"][k0:k1 + 1]
            di = np.searchsorted(days, dd)
            ok = (di < len(days)) & (days[np.clip(di, 0, len(days) - 1)] == dd)
            np.add.at(pnl, di[ok], inc[ok])
    return taken, pd.Series(pnl, index=pd.DatetimeIndex(days))


def stats(c, L, arm, taken, daily, y, rng):
    t = pd.DatetimeIndex(c["t"][taken])
    ys, pair, yr, hr = y[taken], c["pair"][taken], t.year.to_numpy(), t.hour.to_numpy()
    dyr = daily.index.year
    by_pair = pd.DataFrame({"p": pair, "y": ys}).groupby("p")["y"].agg(["size", "mean"])
    big = by_pair[by_pair["size"] >= MIN_PAIR_TRADES]
    mo = t.to_period("M").astype(str).to_numpy()
    um = np.unique(mo)
    g = {k: np.flatnonzero(mo == k) for k in um}
    tci = np.percentile([ys[np.concatenate([g[k] for k in rng.choice(um, len(um))])].mean() for _ in range(1000)], (2.5, 97.5))
    late = (yr >= 2016) & (yr <= 2019)
    return {"n": int(len(taken)), "per_year": round(len(taken) / 10.0, 1),
            "sharpe": round(sharpe(daily.to_numpy()), 3), "sharpe_ci": boot_sharpe([daily], rng, sharpe, q=Q),
            "sharpe_halves": [round(sharpe(daily[dyr <= 2014].to_numpy()), 3), round(sharpe(daily[dyr >= 2015].to_numpy()), 3)],
            "trade_mean": round(float(ys.mean()), 4), "trade_ci95": [round(float(v), 4) for v in tci],
            "trade_mean_2016_2019": round(float(ys[late].mean()), 4) if late.any() else None, "n_2016_2019": int(late.sum()),
            "pairs_big": int(len(big)), "pairs_big_positive": int((big["mean"] > 0).sum()),
            "cost": {"half_e": round(float(L[f"{arm}_half_e"][taken].mean()), 4),
                     "half_x": round(float(L[f"{arm}_half_x"][taken].mean()), 4),
                     "fin": round(float(L[f"{arm}_fin"][taken].mean()), 4),
                     "gross": round(float(L[f"{arm}_gross"][taken].mean()), 4)},
            "by_year": {int(k): [int((yr == k).sum()), round(float(ys[yr == k].mean()), 4), round(float(daily[dyr == k].sum()), 1)]
                        for k in np.unique(yr)},
            "by_hour": {int(k): [int((hr == k).sum()), round(float(ys[hr == k].mean()), 4)] for k in np.unique(hr)},
            "by_side": {int(s_): [int((c["d"][taken] == s_).sum()), round(float(ys[c["d"][taken] == s_].mean()), 4)] for s_ in (1, -1)},
            "by_pair": {p: [int(r["size"]), round(float(r["mean"]), 4)] for p, r in by_pair.iterrows()},
            "total_R": round(float(daily.sum()), 1), "sum_y": round(float(ys.sum()), 1)}


def evaluate():
    c, L = load_cache(), load_labels()
    E1 = load_e1_labels()
    e1s = np.load(H_OUT / "score_E1.npz")["score"]
    rng = np.random.default_rng(SEED)
    yr = pd.DatetimeIndex(c["t"]).year.to_numpy()
    rep = {"study": "s05c development (D-025)", "arms": {}}
    for arm in ARMS:
        z = np.load(OUT / f"score_{arm}.npz")
        score, thr = z["score"], z["thr"]
        dev = dev_rows(c, L, arm)
        y = L[f"{arm}_net"]
        req = float(-y[dev].mean() / (1.4 * y[dev].std()))
        r_ = rho(score[dev], y[dev])
        ok24 = dev & np.isfinite(e1s) & np.isfinite(E1["net"])
        res = {"rho": round(r_, 4), "rho_req": round(req, 4), "headroom": round(r_ / req, 3),
               "rho_by_period": {n_: round(rho(score[dev & (yr >= a) & (yr <= b)], y[dev & (yr >= a) & (yr <= b)]), 4)
                                 for n_, (a, b) in (("2010-2015", (2010, 2015)), ("2016-2019", (2016, 2019)))},
               "ref_E1_24h": {"rho_on_own_label": round(rho(e1s[ok24], E1["net"][ok24]), 4),
                              "rho_on_this_label": round(rho(e1s[dev & np.isfinite(e1s)], y[dev & np.isfinite(e1s)]), 4)}}
        for pol, positive in (("P10+", True), ("P10", False)):
            picks = select(c, score, thr, dev, positive)
            taken, daily = portfolio(c, L, arm, picks, y)
            st = stats(c, L, arm, taken, daily, y, rng)
            if pol == "P10+":
                st["criteria"] = {"C1": bool(st["sharpe"] > 0 and st["sharpe_ci"][0] > 0),
                                  "C3": bool(all(h > 0 for h in st["sharpe_halves"]) and (st["trade_mean_2016_2019"] or -1) > 0
                                             and st["pairs_big"] > 0 and st["pairs_big_positive"] >= 2 / 3 * st["pairs_big"]),
                                  "C5": bool(st["per_year"] >= 250)}
                daily.to_csv(OUT / f"daily_{arm}.csv")
            res[pol] = st
            print(f"{arm} {pol}: trades {st['n']} ({st['per_year']}/yr) Sharpe {st['sharpe']:+.3f} ci {st['sharpe_ci']} "
                  f"halves {st['sharpe_halves']} trade {st['trade_mean']:+.4f} {st['trade_ci95']} 2016-19 {st['trade_mean_2016_2019']} "
                  f"pairs+ {st['pairs_big_positive']}/{st['pairs_big']} cost {st['cost']} sides {st['by_side']} "
                  f"hours {st['by_hour']} total {st['total_R']} sum_y {st['sum_y']}"
                  + (f" {st['criteria']}" if "criteria" in st else ""), flush=True)
        print(f"{arm}: rho {res['rho']} rho_req {res['rho_req']} headroom {res['headroom']} by period {res['rho_by_period']} "
              f"ref E1 {res['ref_E1_24h']}", flush=True)
        rep["arms"][arm] = res
    rep["pass_first3"] = [a for a in ARMS if all(rep["arms"][a]["P10+"]["criteria"].values())]
    (OUT / "evaluate.json").write_text(json.dumps(rep, indent=2, default=str))
    print("arms passing C1, C3, C5:", rep["pass_first3"])


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    {"labels": lambda: labels(), "fit": lambda: fit(*args), "evaluate": lambda: evaluate()}[cmd]()
