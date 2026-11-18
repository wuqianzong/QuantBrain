"""s04f feature engineering for the 24 h label (decision D-019).

Stage 1 (this file's `eda`): build the six new feature families causally at every T0 decision, and run the
target-free EDA (shape, transforms, drift, redundancy against the 36 baseline features). No outcome is read.

Run:  python -m research.p5_ml.s04f_features build     (features -> artifacts/p5_ml/s04f_features/features.pkl)
      python -m research.p5_ml.s04f_features eda
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp, kurtosis, skew

from research.p5_ml.s01_replication import ART
from research.p5_ml.s04_p5_features import describe, transform, vif
from research.p5_ml.s04d_trigger_mine import FEATS, atr, htf_bars, lag, pair_context, rsi
from research.p5_ml.s04e_powered_retest import CROSSES, MAJORS, START, load_calendar, load_stitched
from research.p5_ml.split import TEST_START, require_development

OUT = ART / "p5_ml/s04f_features"
H = 24
BASE = [f for f in FEATS if f != "with_event"]                 # 35 baseline columns in cx["X"]; with_event = d added later
FAMILIES = {
    "F1_d1": ["d1_atr_ratio", "d1_range_pos", "d1_trend", "d1_ret5", "d1_ret20", "d1_hl_age", "d1_rsi"],
    "F2_ccy": ["cs_lpo24", "cs_lpo120", "cs_resid24", "cs_disp24"],
    "F3_vol": ["rv_ratio", "vov", "ret_skew120", "bw_pct", "vr24", "er72"],
    "F4_mom": ["r1", "r4", "r12", "r72", "r120"],
    "F5_time": ["dom", "days_to_month_end", "asian_range_atr", "asian_pos", "prevday_pos", "session_ret"],
    "F6_cost": ["spread_rel", "vol_trend"],
}
NEW = [f for v in FAMILIES.values() for f in v]
SIGNED_NEW = {"d1_range_pos", "d1_trend", "d1_ret5", "d1_ret20", "d1_hl_age", "d1_rsi", "cs_lpo24", "cs_lpo120",
              "cs_resid24", "ret_skew120", "r1", "r4", "r12", "r72", "r120", "asian_pos", "prevday_pos", "session_ret"}
CCYS = ["USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF"]
S = pd.Series


def own_features(pair, bid, ask, h1, a1, h1_end):
    """Per-H1-bar families F1, F3, F4, F5, F6 for the long side (signed columns flip with d later)."""
    o, hh, ll, c, v = (h1[x].to_numpy() for x in ("open", "high", "low", "close", "volume"))
    n = len(c)
    out = {}
    with np.errstate(invalid="ignore", divide="ignore"):
        # F1: last D1 bar (NY 17:00) completed by the H1 close
        D = htf_bars(bid, "1D")
        D = D[pd.DatetimeIndex(D["end"]) <= TEST_START]
        dend = pd.DatetimeIndex(D["end"]).tz_convert(None).to_numpy()
        k = np.searchsorted(dend, h1_end, side="right") - 1
        kk = np.clip(k, 0, None)
        dh, dl, dc = D["high"].to_numpy(), D["low"].to_numpy(), D["close"].to_numpy()
        da = atr(dh, dl, dc, 14)
        hh20, ll20 = S(dh).rolling(20).max().to_numpy(), S(dl).rolling(20).min().to_numpy()
        s20 = S(dc).rolling(20).mean().to_numpy()
        age_hi = S(dh).rolling(20).apply(lambda x: 19 - np.argmax(x), raw=True).to_numpy()
        age_lo = S(dl).rolling(20).apply(lambda x: 19 - np.argmin(x), raw=True).to_numpy()
        dr = rsi(dc, 14)
        valid_d = (k >= 25)
        A = da[kk]
        out["d1_atr_ratio"] = np.log(a1 / A)
        out["d1_range_pos"] = (c - (hh20[kk] + ll20[kk]) / 2) / ((hh20[kk] - ll20[kk]) / 2)
        out["d1_trend"] = (c - s20[kk]) / A
        out["d1_ret5"] = (c - dc[np.clip(kk - 5, 0, None)]) / A
        out["d1_ret20"] = (c - dc[np.clip(kk - 20, 0, None)]) / A
        out["d1_hl_age"] = (age_lo[kk] - age_hi[kk]) / 20
        out["d1_rsi"] = (dr[kk] - 50) / 50
        for f in FAMILIES["F1_d1"]:
            out[f] = np.where(valid_d, out[f], np.nan)
        out["prevday_pos"] = np.where(valid_d, (c - (dh[kk] + dl[kk]) / 2) / ((dh[kk] - dl[kk]) / 2), np.nan)
        # F3
        lr = np.diff(np.log(c), prepend=np.nan)
        L = S(lr)
        rv24 = L.rolling(24).std()
        out["rv_ratio"] = np.log(rv24 / L.rolling(480).std()).to_numpy()
        out["vov"] = (rv24.rolling(480).std() / rv24.rolling(480).mean()).to_numpy()
        out["ret_skew120"] = L.rolling(120).skew().to_numpy()
        m, sd = S(c).rolling(20).mean(), S(c).rolling(20).std(ddof=0)
        out["bw_pct"] = (4 * sd / m).rolling(250).rank(pct=True).to_numpy()
        r4s = L.rolling(4).sum()
        out["vr24"] = np.log(r4s.rolling(96).var() / (4 * L.rolling(96).var())).to_numpy()
        path = S(c).diff().abs().rolling(72).sum().to_numpy()
        out["er72"] = np.abs(c - lag(c, 72)) / path
        # F4
        for kq in (1, 4, 12, 72, 120):
            out[f"r{kq}"] = (c - lag(c, kq)) / a1
        # F5
        t_end = pd.DatetimeIndex(h1_end)
        start = h1.index.tz_convert("UTC")
        out["dom"] = t_end.day.to_numpy().astype(float)
        out["days_to_month_end"] = (t_end.days_in_month - t_end.day).to_numpy().astype(float)
        sdate = start.floor("1D")
        shr = start.hour.to_numpy()
        g = pd.DataFrame({"d": sdate, "h": np.where(shr < 7, hh, np.nan), "l": np.where(shr < 7, ll, np.nan),
                          "o7": np.where(shr == 7, o, np.nan)})
        agg = g.groupby("d").agg(h=("h", "max"), l=("l", "min"), o7=("o7", "first"))
        AH, AL, O7 = (agg[x].reindex(sdate).to_numpy() for x in ("h", "l", "o7"))
        after = shr >= 6                                  # decision bar starts >= 06:00 -> Asian 00-07 complete at its close
        out["asian_range_atr"] = np.where(after, (AH - AL) / a1, np.nan)
        out["asian_pos"] = np.where(after & (AH > AL), (c - (AH + AL) / 2) / ((AH - AL) / 2), np.nan)
        out["session_ret"] = np.where(shr >= 7, (c - O7) / a1, np.nan)
        # F6: entry spread at the decision close, relative to its 30-day same-hour median (causal: shift 1)
        m_start = bid.index.tz_convert(None).to_numpy()
        e = np.clip(np.searchsorted(m_start, h1_end), 0, len(m_start) - 1)
        sp = np.where(m_start[e] == h1_end, ask["open"].to_numpy()[e] - bid["open"].to_numpy()[e], np.nan)
        hr_end = t_end.hour.to_numpy()
        med = S(sp).groupby(hr_end).transform(lambda x: x.shift(1).rolling(30, min_periods=10).median()).to_numpy()
        out["spread_rel"] = np.log(sp / med)
        V = S(v)
        out["vol_trend"] = np.log(V.rolling(24).mean() / V.rolling(480).mean()).to_numpy()
    return pd.DataFrame(out)


def currency_strength(ctx):
    """F2 from all 15 pairs on the union of H1 end times; leave-own-pair-out base minus quote strength."""
    idx = np.array(sorted(set().union(*(set(cx["t"]) for cx in ctx.values()))))
    res = {}
    for hz in (24, 120):
        R = pd.DataFrame({p: S((cx["c"] - lag(cx["c"], hz)) / cx["a1"], index=cx["t"]).reindex(idx) for p, cx in ctx.items()})
        sums = {c_: np.zeros(len(idx)) for c_ in CCYS}
        cnts = {c_: np.zeros(len(idx)) for c_ in CCYS}
        for p in R:
            b, q = p.split("_")
            x = R[p].to_numpy(); f = np.isfinite(x)
            sums[b][f] += x[f]; cnts[b][f] += 1
            sums[q][f] -= x[f]; cnts[q][f] += 1
        with np.errstate(invalid="ignore", divide="ignore"):
            full = np.c_[[sums[c_] / cnts[c_] for c_ in CCYS]]
            disp = np.nanstd(full, axis=0)
            for p in R:
                b, q = p.split("_")
                x = R[p].to_numpy(); f = np.isfinite(x)
                own = np.where(f, x, 0.0)
                sb = (sums[b] - own) / (cnts[b] - f)
                sq = (sums[q] + own) / (cnts[q] - f)
                lpo = sb - sq
                res.setdefault(p, {})[f"cs_lpo{hz}"] = S(lpo, index=idx)
                if hz == 24:
                    res[p]["cs_resid24"] = S(x - lpo, index=idx)
                    res[p]["cs_disp24"] = S(disp, index=idx)
    return res


def build():
    cal = load_calendar()
    ctx, own = {}, {}
    for p in MAJORS + CROSSES:
        bid, ask, h1, h4 = load_stitched(p)
        cx = pair_context(p, None, cal, loaded=(bid, ask, h1, h4), keep={"REF_T0_every4h"})
        own[p] = own_features(p, bid, ask, h1, cx["a1"], cx["t"])
        ctx[p] = {k: cx[k] for k in ("t", "c", "a1", "ok", "month", "Y", "LE")}
        ctx[p]["X1"], ctx[p]["trig"] = cx["X"][1], cx["trig"]["REF_T0_every4h"]
        print(f"built {p}", flush=True)
    cs = currency_strength(ctx)
    frames = []
    start_np = np.datetime64(START.tz_localize(None))
    for p, cx in ctx.items():
        i = np.flatnonzero((cx["trig"] != 0) & np.isfinite(cx["Y"][(1, H)]) & (cx["t"] >= start_np))
        df = pd.DataFrame(cx["X1"][i], columns=BASE)
        nf = own[p].iloc[i].reset_index(drop=True)
        for col in ("cs_lpo24", "cs_lpo120", "cs_resid24", "cs_disp24"):
            nf[col] = cs[p][col].reindex(cx["t"][i]).to_numpy()
        df = pd.concat([df, nf[NEW]], axis=1)
        df["pair"], df["t"], df["le"], df["month"], df["i"] = p, cx["t"][i], cx["LE"][H][i], cx["month"][i], i
        frames.append(df)
    out = pd.concat(frames, ignore_index=True)
    require_development(list(pd.DatetimeIndex(out["t"]).tz_localize("UTC") - pd.Timedelta(hours=1)),
                        list(pd.DatetimeIndex(out["le"]).tz_localize("UTC")))
    OUT.mkdir(parents=True, exist_ok=True)
    out.to_pickle(OUT / "features.pkl")
    print(f"saved {len(out)} T0 decisions x {len(BASE)} baseline + {len(NEW)} new features")


def eda():
    df = pd.read_pickle(OUT / "features.pkl")
    rng = np.random.default_rng(42)
    mid = np.sort(df["month"].unique())[df["month"].nunique() // 2]
    half = df["month"].to_numpy() < mid
    pairs = df["pair"].to_numpy()
    rep = {"study": "s04f EDA (D-019 stage 1, target-free)", "rows": int(len(df)), "half_split": mid, "features": {}}
    T = pd.DataFrame(index=df.index)
    for n in NEW:
        x = df[n].to_numpy(float)
        xt, steps, bounds = transform(n, x)
        fin = np.isfinite(xt)
        ksh = float(ks_2samp(xt[fin & half], xt[fin & ~half]).statistic)
        ksp = {p: float(ks_2samp(xt[fin & (pairs == p)], xt[fin & (pairs != p)]).statistic) for p in np.unique(pairs)}
        worst = max(ksp.items(), key=lambda kv: kv[1])
        rep["features"][n] = {"coverage": round(float(np.isfinite(x).mean()), 4), "raw": describe(x), "transform": steps,
                              "bounds": bounds, "ks_halves": round(ksh, 3), "ks_worst_pair": [worst[0], round(worst[1], 3)]}
        if ksh > 0.1:                                   # s03/s04 rule: drifting feature -> causal per-pair rolling rank
            rr = pd.Series(xt).groupby(pairs).transform(lambda z: z.rolling(2000, min_periods=200).rank(pct=True)).to_numpy()
            xt = rr
            fin = np.isfinite(xt)
            rep["features"][n]["transform"] = steps + ["rolling rank (per pair, 2000 decisions)"]
            rep["features"][n]["ks_halves_after"] = round(float(ks_2samp(xt[fin & half], xt[fin & ~half]).statistic), 3)
        T[n] = xt
    sub = rng.choice(len(df), min(150_000, len(df)), replace=False)
    allc = pd.concat([df[BASE].iloc[sub].reset_index(drop=True), T.iloc[sub].reset_index(drop=True)], axis=1)
    rho = allc.corr(method="spearman")
    vs_base = {n: max(((b, float(rho.loc[n, b])) for b in BASE), key=lambda kv: abs(kv[1])) for n in NEW}
    drop = [n for n in NEW if abs(vs_base[n][1]) >= 0.9]
    new_pairs = sorted({tuple(sorted((a, b))): float(rho.loc[a, b]) for a in NEW for b in NEW
                        if a != b and abs(rho.loc[a, b]) >= 0.7}.items(), key=lambda kv: -abs(kv[1]))
    v_new, _ = vif(T.iloc[sub][[n for n in NEW if n not in drop]].reset_index(drop=True))
    for (a, b), r in new_pairs:
        if abs(r) >= 0.9 and a not in drop and b not in drop:
            drop.append(a if v_new.get(a, 0) >= v_new.get(b, 0) else b)
    keep = [n for n in NEW if n not in drop]
    v_chk, _ = vif(allc[BASE + keep])
    exact = [k for k in keep if v_chk[k] > 1e6]          # exact linear combinations of other columns
    for k in exact:                                       # cs_resid24 = ret24 - cs_lpo24 by construction
        if k in keep and k == "cs_resid24":
            keep.remove(k); drop.append(k)
    cross = sorted(((n, b, round(r, 3)) for n, (b, r) in vs_base.items() if abs(r) >= 0.7), key=lambda x: -abs(x[2]))
    v_all, n_cc = vif(allc[BASE + keep])
    rep.update(vs_baseline_max=vs_base, new_new_pairs_ge_0_7=[[a, b, round(r, 3)] for (a, b), r in new_pairs],
               new_vs_base_ge_0_7=cross, dropped=drop, kept=keep, vif_kept_with_baseline={k: v_all[k] for k in keep},
               vif_max_overall=max(v_all.values()), vif_complete_cases=n_cc)
    (OUT / "eda.json").write_text(json.dumps(rep, indent=2, default=str))
    T[keep].assign(pair=df["pair"], t=df["t"]).to_pickle(OUT / "kept_transformed.pkl")

    print(f"{len(df)} T0 decisions (d=+1 view), 15 pairs; halves split at {mid}")
    print(f"{'feature':<18}{'cover':>6}{'skew':>7}{'kurt':>8}{'KS½':>6}{'KSpair':>18}{'maxρ base':>24}  transform")
    for n, f in rep["features"].items():
        r = f["raw"]; b = vs_base[n]
        flag = f" DRIFT -> rank, KS {f['ks_halves_after']}" if "ks_halves_after" in f else ""
        print(f"{n:<18}{f['coverage']:>6.3f}{r['skew']:>7.2f}{r['excess_kurtosis']:>8.1f}{f['ks_halves']:>6.2f}"
              f"{str(f['ks_worst_pair']):>18}{b[0][:14] + ' ' + format(b[1], '+.2f'):>24}  {f['transform']}{flag}")
    print("\nnew~new |rho|>=0.7:", rep["new_new_pairs_ge_0_7"])
    print("new~baseline |rho|>=0.7:", cross)
    print(f"dropped: {drop}\nkept ({len(keep)}): {keep}")
    print(f"VIF of kept (with baseline): max {max(rep['vif_kept_with_baseline'].values()):.1f} "
          f"{dict(sorted(rep['vif_kept_with_baseline'].items(), key=lambda kv: -kv[1])[:6])}; overall max {rep['vif_max_overall']:.1f}")


if __name__ == "__main__":
    {"build": build, "eda": eda}[sys.argv[1]]()
