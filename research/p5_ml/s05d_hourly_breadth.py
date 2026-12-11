"""s05d breadth: the D-025 gate at every H1 close, staggered 1/H-R slices (decision D-026). Development 2010-2019 only.

Run:  python -m research.p5_ml.s05d_hourly_breadth build           (hourly features + 8 h / 12 h labels; exact match check)
      OMP_NUM_THREADS=2 python -m research.p5_ml.s05d_hourly_breadth fit H8      (and 'fit H12' in parallel)
      python -m research.p5_ml.s05d_hourly_breadth evaluate
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.p5_ml.s01_replication import ART
from research.p5_ml.s04b_walk_forward import GB
from research.p5_ml.s04c_trigger_compare import rho
from research.p5_ml.s04d_trigger_mine import pair_context
from research.p5_ml.s04e_powered_retest import CROSSES, MAJORS, SEED, START, load_calendar, load_stitched, scored_mask
from research.p5_ml.s04f_features import FAMILIES, own_features
from research.p5_ml.s04f_test import design, load as load_cache
from research.p5_ml.s04i_regime_exit import FIN_RATE, rollovers
from research.p5_ml.s04i_stage1 import boot_sharpe, load_marks, sharpe
from research.p5_ml.s05c_short_horizon import ARMS, CLIP, DEV_END, DEV_FOLDS, GAP, OUT as C_OUT, Q, load_labels as load_c_labels
from research.p5_ml.split import TEST_START

OUT = ART / "p5_ml/s05d_hourly_breadth"
PAIRS = MAJORS + CROSSES
F3 = FAMILIES["F3_vol"]
SIGNED_F3 = {"ret_skew120"}
MIN_PAIR_R_TRADES = 50
ns = lambda x: np.asarray(x).astype("datetime64[ns]")


# ---------------------------------------------------------------- build

def build():
    cal = load_calendar()
    test_np = np.datetime64(TEST_START.replace(tzinfo=None))
    start_np = np.datetime64(START.tz_localize(None))
    parts = []
    for p in PAIRS:
        bid, ask, h1, h4 = load_stitched(p)
        cx = pair_context(p, None, cal, loaded=(bid, ask, h1, h4), keep={"REF_T0_every4h"})
        own = own_features(p, bid, ask, h1, cx["a1"], cx["t"])
        t = ns(cx["t"])
        i = np.flatnonzero(np.isfinite(cx["Y"][(1, 24)]) & (t >= start_np) & (ns(cx["LE"][24]) <= test_np))
        m = bid.index.tz_convert(None).to_numpy().astype("datetime64[ns]")
        bo, ao = bid["open"].to_numpy(), ask["open"].to_numpy()
        mo = (bo + ao) / 2
        ti, a = t[i], cx["a1"][i]
        e = np.clip(np.searchsorted(m, ti), 0, len(m) - 1)
        okb = (m[e] == ti) & np.isfinite(a)
        fin_night = FIN_RATE / 365 * mo[e] / a
        for d in (1, -1):
            f3 = own[F3].to_numpy(float)[i].copy()
            f3[:, [F3.index(c) for c in SIGNED_F3]] *= d
            rec = {"X": np.c_[cx["X"][d][i], np.full(len(i), d), f3].astype(np.float32), "t": ti, "d": np.full(len(i), d, np.int8),
                   "pair": np.full(len(i), p), "month": cx["month"][i], "a1": a, "mid_e": mo[e]}
            for arm, h in ARMS.items():
                want = ti + np.timedelta64(h, "h")
                j = np.searchsorted(m, want)
                jc = np.clip(j, 0, len(m) - 1)
                ok = okb & (j < len(m)) & (m[jc] - want <= GAP)
                px_in = np.where(d == 1, ao[e], bo[e])
                px_out = np.where(d == 1, bo[jc], ao[jc])
                fin = fin_night * rollovers(ti, m[jc])
                nan = lambda v: np.where(ok, v, np.nan)
                rec[f"{arm}_gross"] = nan(d * (mo[jc] - mo[e]) / a)
                rec[f"{arm}_net"] = nan(d * (px_out - px_in) / a - fin)
                rec[f"{arm}_half_e"] = nan((ao[e] - bo[e]) / 2 / a)
                rec[f"{arm}_half_x"] = nan((ao[jc] - bo[jc]) / 2 / a)
                rec[f"{arm}_fin"] = nan(fin)
                rec[f"{arm}_exit"] = nan(m[jc].astype(np.int64).astype(float))
                rec[f"{arm}_hour_x"] = pd.DatetimeIndex(want).hour.to_numpy().astype(float)
                rec[f"{arm}_fin_fc"] = fin_night * rollovers(ti, want)
            parts.append(rec)
        print(f"build {p}: {len(i)} hourly decisions", flush=True)
    Hc = {k: np.concatenate([r[k] for r in parts]) for k in parts[0]}
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez(OUT / "hourly.npz", **Hc)
    check(Hc)


def check(Hc):
    """At the 4-hourly times the rebuilt rows must equal the D-019 cache features and the D-025 labels exactly."""
    c, L = load_cache(), load_c_labels()
    key = lambda p, t, d: pd.Series(np.asarray(p).astype(str)) + "|" + pd.Series(ns(t).astype(np.int64)).astype(str) + "|" + pd.Series(d).astype(str)
    idx = pd.Series(np.arange(len(Hc["t"])), index=key(Hc["pair"], Hc["t"], Hc["d"]).to_numpy())
    j = idx.reindex(key(c["pair"], c["t"], c["d"]).to_numpy()).to_numpy()
    if np.isnan(j).any():
        raise RuntimeError(f"{int(np.isnan(j).sum())} cache rows missing from the hourly build")
    j = j.astype(int)
    Xc = design(c, "F3_vol").astype(np.float32)
    Xh = Hc["X"][j]
    both = np.isfinite(Xc) & np.isfinite(Xh)
    feat_diff = float(np.max(np.abs(Xc[both] - Xh[both]) / np.maximum(1.0, np.abs(Xc[both]))))      # relative (float32)
    nan_mismatch = int((np.isfinite(Xc) != np.isfinite(Xh)).sum())
    lab = {}
    for arm in ARMS:
        for k in ("gross", "net", "half_e", "half_x", "fin", "fin_fc"):
            a_, b_ = L[f"{arm}_{k}"], Hc[f"{arm}_{k}"][j]
            ok = np.isfinite(a_) & np.isfinite(b_)
            lab[f"{arm}_{k}"] = [float(np.max(np.abs(a_[ok] - b_[ok]))), int((np.isfinite(a_) != np.isfinite(b_)).sum())]
    res = {"rows_hourly": int(len(Hc["t"])), "rows_cache": int(len(c["t"])), "feature_max_diff": feat_diff,
           "feature_nan_mismatch": nan_mismatch, "labels": lab}
    (OUT / "check.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res))
    if feat_diff > 1e-5 or nan_mismatch or any(v[0] > 1e-9 or v[1] for v in lab.values()):
        raise RuntimeError("hourly rebuild does not match the D-019 cache / D-025 labels at the 4-hourly times")


def load_hourly():
    return dict(np.load(OUT / "hourly.npz", allow_pickle=True))


# ---------------------------------------------------------------- gate

def wf(Hc, arm, shuffle=None):
    X, t = Hc["X"], ns(Hc["t"])
    ex = np.where(np.isfinite(Hc[f"{arm}_exit"]), Hc[f"{arm}_exit"], np.inf)
    y = Hc[f"{arm}_gross"]
    have = np.isfinite(y)
    pair = pd.Series(Hc["pair"]).astype(str)
    keys = (pair + "|" + pd.Series(Hc[f"{arm}_hour_x"]).astype(str)).to_numpy()
    off_e = Hc[f"{arm}_half_e"] + Hc[f"{arm}_fin_fc"]
    score = np.full(len(t), np.nan, np.float64)
    thr = np.full(len(t), np.nan, np.float64)
    for s, e in DEV_FOLDS:
        s_, e_ = np.datetime64(s.replace(tzinfo=None), "ns"), np.datetime64(e.replace(tzinfo=None), "ns")
        tr = np.flatnonzero(have & (ex <= float((s_ - GAP).astype(np.int64))))
        te = np.flatnonzero((t >= s_) & (t < e_))
        yt = np.clip(y[tr], -CLIP, CLIP)
        if shuffle is not None:
            shuffle.shuffle(yt)
        mdl = HistGradientBoostingRegressor(**GB).fit(X[tr], yt)
        hx = pd.Series(Hc[f"{arm}_half_x"][tr]).groupby(keys[tr]).median()
        fb = float(np.median(Hc[f"{arm}_half_x"][tr]))
        hx_fc = lambda ix: pd.Series(keys[ix]).map(hx).fillna(fb).to_numpy()
        p_tr = mdl.predict(X[tr]) - off_e[tr] - hx_fc(tr)
        score[te] = mdl.predict(X[te]) - off_e[te] - hx_fc(te)
        thr[te] = np.nanpercentile(p_tr, 90)
        print(f"  {arm} fold {s.year}: train {len(tr)} test {len(te)}", flush=True)
    return score, thr


def dev_rows(Hc, arm):
    t = ns(Hc["t"])
    return (scored_mask(Hc["t"], Hc["pair"]) & (t >= np.datetime64("2010-01-01", "ns")) & np.isfinite(Hc[f"{arm}_net"])
            & (Hc[f"{arm}_exit"] < float(DEV_END.astype(np.int64))))


def fit(arm):
    Hc = load_hourly()
    score, thr = wf(Hc, arm)
    np.savez_compressed(OUT / f"score_{arm}.npz", score=score, thr=thr)
    dev = dev_rows(Hc, arm)
    print(f"{arm}: rho (net, hourly dev rows) {rho(score[dev], Hc[f'{arm}_net'][dev]):+.4f}", flush=True)


# ---------------------------------------------------------------- portfolios

def select(Hc, score, thr, dev):
    q = dev & np.isfinite(score) & (score >= thr) & (score > 0)
    dec = pd.factorize(pd.Series(Hc["pair"]).astype(str) + "|" + pd.Series(ns(Hc["t"]).astype(np.int64)).astype(str))[0]
    s = pd.Series(np.where(q, score, -np.inf))
    best = s.groupby(dec).transform("max").to_numpy() == s.to_numpy()
    return np.flatnonzero(q & best)


def daily(Hc, arm, rows, size, M):
    days = np.arange(np.datetime64("2010-01-01"), np.datetime64("2019-12-31") + 1)
    days = days[np.is_busday(days)]
    pnl = np.zeros(len(days))
    t = ns(Hc["t"])
    ex = Hc[f"{arm}_exit"].astype(np.int64).view("datetime64[ns]")
    y = Hc[f"{arm}_net"]
    for p in np.unique(Hc["pair"][rows]):
        mk = M[p]
        mt = mk["day"].astype("datetime64[ns]") + np.timedelta64(21, "h")
        rr = rows[Hc["pair"][rows] == p]
        k0s = np.searchsorted(mt, t[rr], side="right")
        k1s = np.minimum(np.searchsorted(mt, ex[rr], side="left"), len(mt) - 1)
        for i, k0, k1 in zip(rr, k0s, k1s):
            if k1 <= k0:                                      # no mark inside the trade: all P&L on the exit day
                inc, dd = np.array([y[i]]), mk["day"][k1:k1 + 1]
            else:
                cum = np.nan_to_num(Hc["d"][i] * (mk["mark"][k0:k1] - Hc["mid_e"][i]) / Hc["a1"][i] - Hc[f"{arm}_half_e"][i], nan=0.0)
                inc = np.r_[np.diff(np.r_[0.0, cum]), y[i] - cum[-1]]
                dd = mk["day"][k0:k1 + 1]
            di = np.searchsorted(days, dd)
            ok = (di < len(days)) & (days[np.clip(di, 0, len(days) - 1)] == dd)
            np.add.at(pnl, di[ok], size * inc[ok])
    return pd.Series(pnl, index=pd.DatetimeIndex(days))


def one_per_pair(Hc, arm, picks):
    t, pair = ns(Hc["t"]), Hc["pair"]
    ex = Hc[f"{arm}_exit"].astype(np.int64).view("datetime64[ns]")
    order = picks[np.lexsort((t[picks], pair[picks]))]
    taken, busy = [], {}
    for i in order:
        p = pair[i]
        if p in busy and ex[busy[p]] > t[i]:
            continue
        busy[p] = i
        taken.append(i)
    return np.array(taken, int)


def stats(Hc, arm, rows, dly, size, rng):
    t = pd.DatetimeIndex(Hc["t"][rows])
    y = Hc[f"{arm}_net"][rows]
    pair, yr, hr = Hc["pair"][rows], t.year.to_numpy(), t.hour.to_numpy()
    dyr = dly.index.year
    bp = pd.DataFrame({"p": pair, "y": y}).groupby("p")["y"].agg(["size", "mean"])
    big = bp[bp["size"] * size >= MIN_PAIR_R_TRADES]
    mo = t.to_period("M").astype(str).to_numpy()
    um = np.unique(mo)
    g = {k: np.flatnonzero(mo == k) for k in um}
    tci = np.percentile([y[np.concatenate([g[k] for k in rng.choice(um, len(um))])].mean() for _ in range(500)], (2.5, 97.5))
    late = (yr >= 2016) & (yr <= 2019)
    return {"slices": int(len(rows)), "R_trades_per_year": round(len(rows) * size / 10.0, 1),
            "sharpe": round(sharpe(dly.to_numpy()), 3), "sharpe_ci": boot_sharpe([dly], rng, sharpe, q=Q),
            "sharpe_halves": [round(sharpe(dly[dyr <= 2014].to_numpy()), 3), round(sharpe(dly[dyr >= 2015].to_numpy()), 3)],
            "per_trade": round(float(y.mean()), 4), "per_trade_ci95": [round(float(v), 4) for v in tci],
            "per_trade_2016_2019": round(float(y[late].mean()), 4) if late.any() else None,
            "pairs_big": int(len(big)), "pairs_big_positive": int((big["mean"] > 0).sum()),
            "cost": {k: round(float(Hc[f"{arm}_{k}"][rows].mean()), 4) for k in ("gross", "half_e", "half_x", "fin")},
            "by_hour": {int(k): [int((hr == k).sum()), round(float(y[hr == k].mean()), 4)] for k in np.unique(hr)},
            "by_year": {int(k): [int((yr == k).sum()), round(float(y[yr == k].mean()), 4), round(float(dly[dyr == k].sum()), 1)]
                        for k in np.unique(yr)},
            "by_side": {int(s_): [int((Hc["d"][rows] == s_).sum()), round(float(y[Hc["d"][rows] == s_].mean()), 4)] for s_ in (1, -1)},
            "by_pair": {p: [int(r["size"]), round(float(r["mean"]), 4)] for p, r in bp.iterrows()},
            "total_R": round(float(dly.sum()), 1), "sum_y_sized": round(float(y.sum() * size), 1)}


def evaluate():
    Hc = load_hourly()
    M = load_marks()
    rng = np.random.default_rng(SEED)
    yr = pd.DatetimeIndex(Hc["t"]).year.to_numpy()
    rep = {"study": "s05d development (D-026)", "check": json.loads((OUT / "check.json").read_text()), "arms": {}}
    for arm, h in ARMS.items():
        z = np.load(OUT / f"score_{arm}.npz")
        score, thr = z["score"], z["thr"]
        dev = dev_rows(Hc, arm)
        y = Hc[f"{arm}_net"]
        req = float(-y[dev].mean() / (1.4 * y[dev].std()))
        r_ = rho(score[dev], y[dev])
        res = {"rho": round(r_, 4), "rho_req": round(req, 4), "headroom": round(r_ / req, 3),
               "rho_by_period": {n_: round(rho(score[dev & (yr >= a) & (yr <= b)], y[dev & (yr >= a) & (yr <= b)]), 4)
                                 for n_, (a, b) in (("2010-2015", (2010, 2015)), ("2016-2019", (2016, 2019)))}}
        picks = select(Hc, score, thr, dev)
        dS = daily(Hc, arm, picks, 1.0 / h, M)
        S = stats(Hc, arm, picks, dS, 1.0 / h, rng)
        S["criteria"] = {"C1": bool(S["sharpe"] > 0 and S["sharpe_ci"][0] > 0),
                         "C3": bool(all(x > 0 for x in S["sharpe_halves"]) and (S["per_trade_2016_2019"] or -1) > 0
                                    and S["pairs_big"] > 0 and S["pairs_big_positive"] >= 2 / 3 * S["pairs_big"]),
                         "C5": bool(S["R_trades_per_year"] >= 250)}
        d25 = pd.read_csv(C_OUT / f"daily_{arm}.csv", index_col=0, parse_dates=True).iloc[:, 0].reindex(dS.index).fillna(0.0)
        S["breadth"] = {"sharpe_D025": round(sharpe(d25.to_numpy()), 3),
                        "ratio": round(S["sharpe"] / sharpe(d25.to_numpy()), 3), "daily_corr_with_D025": round(float(np.corrcoef(dS, d25)[0, 1]), 3)}
        S["mean_open_slices_per_pair"] = round(float(len(picks) * h / (10 * 260 * 24) / len(PAIRS)), 3)
        res["S"] = S
        tk = one_per_pair(Hc, arm, picks)
        dO = daily(Hc, arm, tk, 1.0, M)
        res["O"] = stats(Hc, arm, tk, dO, 1.0, rng)
        dS.to_csv(OUT / f"daily_S_{arm}.csv")
        dO.to_csv(OUT / f"daily_O_{arm}.csv")
        rep["arms"][arm] = res
        for k in ("S", "O"):
            s_ = res[k]
            print(f"{arm} {k}: slices {s_['slices']} ({s_['R_trades_per_year']} R-trades/yr) Sharpe {s_['sharpe']:+.3f} ci {s_['sharpe_ci']} "
                  f"halves {s_['sharpe_halves']} per-trade {s_['per_trade']:+.4f} {s_['per_trade_ci95']} 2016-19 {s_['per_trade_2016_2019']} "
                  f"pairs+ {s_['pairs_big_positive']}/{s_['pairs_big']} cost {s_['cost']} sides {s_['by_side']} total {s_['total_R']} "
                  f"sized-sum {s_['sum_y_sized']}" + (f" breadth {s_['breadth']} {s_['criteria']}" if k == "S" else ""), flush=True)
        print(f"{arm}: rho {res['rho']} rho_req {res['rho_req']} headroom {res['headroom']} by period {res['rho_by_period']}", flush=True)
        print(f"{arm} S by hour: {res['S']['by_hour']}", flush=True)
    rep["pass_first3"] = [a for a in ARMS if all(rep["arms"][a]["S"]["criteria"].values())]
    (OUT / "evaluate.json").write_text(json.dumps(rep, indent=2, default=str))
    print("arms passing C1, C3, C5:", rep["pass_first3"])


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    {"build": lambda: build(), "check": lambda: check(load_hourly()), "fit": lambda: fit(*args), "evaluate": lambda: evaluate()}[cmd]()
