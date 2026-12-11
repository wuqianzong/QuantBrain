"""s05b exit research for the E1 entry, stage A: edge anatomy (decision D-024). Design window 2010-2019 only.

Run:  OMP_NUM_THREADS=2 python -m research.p5_ml.s05b_exit_anatomy stageA
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.p5_ml.s01_replication import ART
from research.p5_ml.s04b_walk_forward import GB
from research.p5_ml.s04c_trigger_compare import bar_features, block_ci, rho
from research.p5_ml.s04e_powered_retest import CROSSES, MAJORS, SEED, load_stitched, scored_mask
from research.p5_ml.s04f_test import load as load_cache
from research.p5_ml.s04i_regime_exit import rollovers
from research.p5_ml.s05a_signal_hold import OUT as A_OUT, pair_frames

OUT = ART / "p5_ml/s05b_exit_anatomy"
PAIRS = MAJORS + CROSSES
HORIZONS = (1, 2, 4, 8, 12, 24, 48, 72, 120, 240)
D_START, D_END, CUT = np.datetime64("2010-01-01", "ns"), np.datetime64("2019-12-20", "ns"), np.datetime64("2020-01-01", "ns")
GAP = np.timedelta64(72, "h")
H = np.timedelta64(1, "h")
STATES = (4, 24)
PERIODS = {"2010-2015": (2010, 2015), "2016-2019": (2016, 2019)}
ns = lambda x: np.asarray(x).astype("datetime64[ns]")


def load_pair(p):
    bid, ask, h1, h4 = load_stitched(p)
    _, _, _, _, a1, h1_end = bar_features(h1, h4)
    P = {"m": bid.index.tz_convert(None).to_numpy().astype("datetime64[ns]"),
         "bo": bid["open"].to_numpy(), "ao": ask["open"].to_numpy(),
         "mh": ((bid["high"] + ask["high"]) / 2).to_numpy(), "ml": ((bid["low"] + ask["low"]) / 2).to_numpy(),
         "half_c": ((ask["close"] - bid["close"]) / 2).to_numpy(),
         "a1": pd.Series(a1, index=ns(h1_end)), "h1_start": ns(h1.index.tz_convert(None)), "a1_arr": a1}
    P["mo"] = (P["bo"] + P["ao"]) / 2
    return P


def at(P, when):
    """Index of the first M15 bar at or after `when`, and whether it is within the gap tolerance and before CUT."""
    m = P["m"]
    j = np.searchsorted(m, when)
    jc = np.clip(j, 0, len(m) - 1)
    ok = (j < len(m)) & (m[jc] - when <= GAP) & (m[jc] < CUT)
    return jc, ok


def stageA():
    OUT.mkdir(parents=True, exist_ok=True)
    c = load_cache()
    Z = dict(np.load(A_OUT / "rows.npz"))
    t_all = ns(c["t"])
    design = scored_mask(c["t"], c["pair"]) & (t_all >= D_START) & (t_all < D_END) & np.isfinite(Z["score"])
    N = len(t_all)
    MV = np.full((N, len(HORIZONS)), np.nan)
    NET = np.full((N, len(HORIZONS)), np.nan)
    A1R = np.full(N, np.nan)
    # P10 entry signals: qualifying side with the higher score per decision
    qual = design & (Z["score"] >= Z["thr"])
    dec = pd.factorize(pd.Series(c["pair"]).astype(str) + "|" + pd.Series(t_all.astype(np.int64)).astype(str))[0]
    s_ = pd.Series(np.where(qual, Z["score"], -np.inf))
    best = s_.groupby(dec).transform("max").to_numpy() == s_.to_numpy()
    entry = qual & best
    F = pair_frames(c, Z)
    states = []
    spread_rows = []
    for p in PAIRS:
        P = load_pair(p)
        r = np.flatnonzero((c["pair"] == p) & design)
        t = t_all[r]
        d = c["d"][r]
        e = np.clip(np.searchsorted(P["m"], t), 0, len(P["m"]) - 1)
        okb = P["m"][e] == t
        a = P["a1"].reindex(t).to_numpy()
        A1R[r] = a
        for k, h in enumerate(HORIZONS):
            j, ok = at(P, t + h * H)
            ok &= okb & np.isfinite(a)
            MV[r[ok], k] = (d * (P["mo"][j] - P["mo"][e]) / a)[ok]
            px_in = np.where(d == 1, P["ao"][e], P["bo"][e])
            px_out = np.where(d == 1, P["bo"][j], P["ao"][j])
            fin = Z["fin_night"][r] * rollovers(t, P["m"][j])
            NET[r[ok], k] = (d * (px_out - px_in) / a - fin)[ok]
        # A3 states for P10 entries
        A = F[p]
        T = A["T"]
        for i in np.flatnonzero(entry[r] & okb & np.isfinite(a)):
            ri, ti, di, ei, ai = r[i], t[i], d[i], e[i], a[i]
            side = 0 if di == 1 else 1
            for kh in STATES:
                q = np.searchsorted(T, ti + kh * H)
                if q >= len(T) or T[q] - (ti + kh * H) > GAP:
                    continue
                s_t = T[q]
                bs, ok1 = at(P, np.array([s_t]))
                be, ok2 = at(P, np.array([s_t + 24 * H]))
                if not (ok1[0] and ok2[0]) or bs[0] <= ei:
                    continue
                bs, be = bs[0], be[0]
                fav = (P["mh"][ei:bs] - P["mo"][ei]) if di == 1 else (P["mo"][ei] - P["ml"][ei:bs])
                adv = (P["ml"][ei:bs] - P["mo"][ei]) if di == 1 else (P["mo"][ei] - P["mh"][ei:bs])
                states.append({"k": kh, "pair": p, "t": ti, "s": s_t, "end": P["m"][be],
                               "score_held": A["score"][q, side], "score_opp": A["score"][q, 1 - side],
                               "unreal": di * (P["mo"][bs] - P["mo"][ei]) / ai, "mfe": fav.max() / ai, "mae": adv.min() / ai,
                               "elapsed": (s_t - ti) / H, "y": di * (P["mo"][be] - P["mo"][bs]) / ai})
        # A4 spread by UTC hour (design window, scored years for this pair)
        m = P["m"]
        win = (m >= D_START) & (m < CUT)
        yr = pd.DatetimeIndex(m[win]).year.to_numpy()
        keep = ~(np.isin(p, MAJORS) & (yr >= 2015) & (yr <= 2019))
        hi = np.clip(np.searchsorted(P["h1_start"], m[win], side="right") - 1, 0, len(P["a1_arr"]) - 1)
        rel = P["half_c"][win] / P["a1_arr"][hi]
        hr = pd.DatetimeIndex(m[win] + np.timedelta64(15, "m")).hour.to_numpy()
        df = pd.DataFrame({"hr": hr[keep], "rel": rel[keep]})
        spread_rows.append(df.groupby("hr")["rel"].median().rename(p))
        print(f"stageA {p}: {len(r)} candidates, {int(entry[r].sum())} P10 entries", flush=True)

    rng = np.random.default_rng(SEED)
    yr_all = pd.DatetimeIndex(t_all).year.to_numpy()
    months = c["month"]
    rep = {"study": "s05b stage A (D-024)", "design_window": ["2010-01-01", "2019-12-20"], "horizons_h": HORIZONS}

    # ---------------- A1: IC decay
    a1rep = {}
    for name, (y0, y1) in PERIODS.items():
        out = []
        for k, h in enumerate(HORIZONS):
            mk = design & np.isfinite(MV[:, k]) & (yr_all >= y0) & (yr_all <= y1)
            sc, mv, mo = Z["score"][mk], MV[mk, k], months[mk]
            out.append({"h": h, "n": int(mk.sum()), "rho": round(rho(sc, mv), 4),
                        "ci95": block_ci(lambda ix: rho(sc[ix], mv[ix]), mo, rng, draws=500)})
        a1rep[name] = out
    late = a1rep["2016-2019"]
    rep["A1"] = a1rep
    rep["A1_stop"] = bool(all(x["ci95"][0] <= 0 <= x["ci95"][1] and abs(x["rho"]) < 0.01 for x in late))

    # ---------------- A2: P10 edge curve
    side_year = {}
    for k in range(len(HORIZONS)):
        mk = design & np.isfinite(MV[:, k])
        side_year[k] = pd.Series(MV[mk, k]).groupby([c["d"][mk], yr_all[mk]]).mean()
    a2rep = {}
    for name, (y0, y1) in {"all": (2010, 2019), **PERIODS}.items():
        out = []
        for k, h in enumerate(HORIZONS):
            mk = entry & np.isfinite(MV[:, k]) & np.isfinite(NET[:, k]) & (yr_all >= y0) & (yr_all <= y1)
            base = side_year[k].reindex(pd.MultiIndex.from_arrays([c["d"][mk], yr_all[mk]])).to_numpy()
            edge, net, mo = MV[mk, k] - base, NET[mk, k], months[mk]
            out.append({"h": h, "n": int(mk.sum()), "gross_edge": round(float(np.nanmean(edge)), 4),
                        "gross_edge_ci95": block_ci(lambda ix: np.nanmean(edge[ix]), mo, rng, draws=500),
                        "net": round(float(net.mean()), 4), "net_ci95": block_ci(lambda ix: net[ix].mean(), mo, rng, draws=500)})
        a2rep[name] = out
    rep["A2"] = a2rep
    nets = {x["h"]: x["net"] for x in a2rep["all"]}
    best_h = max((h for h in HORIZONS if h != 24), key=lambda h: nets[h])
    rep["A2_best_other_h"] = {"h": best_h, "net": nets[best_h], "net_24h": nets[24], "gain": round(nets[best_h] - nets[24], 4)}
    rep["go_stage_B"] = bool(nets[best_h] - nets[24] >= 0.03)

    # ---------------- A3: incremental information of trade state
    S = pd.DataFrame(states)
    S.to_pickle(OUT / "states.pkl")
    a3rep = {}
    for kh in STATES:
        D = S[S["k"] == kh].reset_index(drop=True)
        cols_s = ["score_held", "score_opp"]
        cols_t = cols_s + ["unreal", "mfe", "mae", "elapsed"]
        pred = {m_: np.full(len(D), np.nan) for m_ in ("S", "ST")}
        s_ns, end_ns = ns(D["s"]), ns(D["end"])
        for y in range(2011, 2020):
            f0, f1 = np.datetime64(f"{y}-01-01", "ns"), np.datetime64(f"{y + 1}-01-01", "ns")
            tr = end_ns <= f0 - GAP
            te = (s_ns >= f0) & (s_ns < f1)
            if tr.sum() < 1000 or not te.any():
                continue
            yt = np.clip(D["y"].to_numpy()[tr], -5, 5)
            for m_, cols in (("S", cols_s), ("ST", cols_t)):
                X = D[cols].to_numpy(float)
                pred[m_][te] = HistGradientBoostingRegressor(**GB).fit(X[tr], yt).predict(X[te])
        ok = np.isfinite(pred["S"]) & np.isfinite(pred["ST"])
        y_, ps, pst = D["y"].to_numpy()[ok], pred["S"][ok], pred["ST"][ok]
        mo = pd.DatetimeIndex(s_ns[ok]).to_period("M").astype(str).to_numpy()
        yr_s = pd.DatetimeIndex(s_ns[ok]).year.to_numpy()
        gain_ci = block_ci(lambda ix: rho(pst[ix], y_[ix]) - rho(ps[ix], y_[ix]), mo, rng, draws=1000)
        a3rep[f"t+{kh}h"] = {"n_states": int(len(D)), "n_oof": int(ok.sum()), "rho_S": round(rho(ps, y_), 4),
                             "rho_ST": round(rho(pst, y_), 4), "gain": round(rho(pst, y_) - rho(ps, y_), 4), "gain_ci95": gain_ci,
                             "rho_score_held_raw": round(rho(D["score_held"].to_numpy()[ok], y_), 4),
                             "by_period": {n_: {"rho_S": round(rho(ps[(yr_s >= a) & (yr_s <= b)], y_[(yr_s >= a) & (yr_s <= b)]), 4),
                                                "rho_ST": round(rho(pst[(yr_s >= a) & (yr_s <= b)], y_[(yr_s >= a) & (yr_s <= b)]), 4)}
                                           for n_, (a, b) in PERIODS.items()},
                             "y_by_unreal_quintile": [round(float(v), 4) for v in pd.Series(y_).groupby(
                                 pd.qcut(D["unreal"].to_numpy()[ok], 5, labels=False)).mean()]}
    rep["A3"] = a3rep
    rep["go_stage_C"] = bool(any(v["gain_ci95"][0] > 0 for v in a3rep.values()))

    # ---------------- A4: spread by UTC hour
    sp = pd.concat(spread_rows, axis=1)
    rep["A4_median_half_spread_R_by_utc_hour"] = {int(h): round(float(v), 4) for h, v in sp.median(axis=1).items()}

    (OUT / "stageA.json").write_text(json.dumps(rep, indent=2, default=str))
    for name, rows_ in a1rep.items():
        print(f"A1 {name}: " + " ".join(f"{x['h']}h {x['rho']:+.4f}{x['ci95']}" for x in rows_))
    print("A1 stop (no IC 2016-19):", rep["A1_stop"])
    for name, rows_ in a2rep.items():
        print(f"A2 {name}: " + " | ".join(f"{x['h']}h edge {x['gross_edge']:+.3f} net {x['net']:+.3f}{x['net_ci95']}" for x in rows_))
    print("A2 best other horizon", rep["A2_best_other_h"], "go B:", rep["go_stage_B"])
    for k, v in a3rep.items():
        print(f"A3 {k}: {json.dumps(v)}")
    print("go C:", rep["go_stage_C"])
    print("A4", rep["A4_median_half_spread_R_by_utc_hour"])


if __name__ == "__main__":
    {"stageA": stageA}[sys.argv[1]]()
