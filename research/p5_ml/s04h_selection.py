"""s04h selection policy on the cost-aware gate (decision D-021). The E1 gate is fixed; only the selection rule varies.

Run:  OMP_NUM_THREADS=2 python -m research.p5_ml.s04h_selection fit E1      (and 'fit E1b', then 'fit E0')
      python -m research.p5_ml.s04h_selection evaluate
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04h_selection null 0 2       (and part 1; then 'pc'), only if a policy passes C1
      python -m research.p5_ml.s04h_selection verdict
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.p5_ml.s01_replication import ART
from research.p5_ml.s04b_walk_forward import GB
from research.p5_ml.s04c_trigger_compare import N_PERM, block_ci, rho
from research.p5_ml.s04e_powered_retest import CROSSES, FOLDS, MAJORS, SEED, scored_mask
from research.p5_ml.s04f_test import design, load as load_cache
from research.p5_ml.s04g_execution import CLIP, OUT as G_OUT, cost_offset, load_labels

OUT = ART / "p5_ml/s04h_selection"
PCTS = (80, 90, 95, 98)
POLICIES = ["P20", "P10", "P05", "P02", "PZ"]
Q99 = (0.5, 99.5)                       # Bonferroni over 5 policies
MIN_PAIR_TRADES = 50


def model_spec(model, c, L):
    """(features, training target, cost kind)."""
    if model == "E1":
        return design(c, "F3_vol"), L["gross"], "e1"
    if model == "E1b":
        return c["Xb"], L["gross"], "e1"
    if model == "E0":
        return design(c, "F3_vol"), L["net"], None
    raise ValueError(model)


def wf_thr(X, target, kind, L, c, shuffle=None):
    """Walk-forward as s04g.wf_lever, also returning each test row's fold training-score percentiles."""
    times, le = c["t"], c["le"]
    yc = np.clip(target, -CLIP, CLIP)
    score = np.full(len(X), np.nan)
    thr = np.full((len(X), len(PCTS)), np.nan)
    for s, e in FOLDS:
        s_, e_ = np.datetime64(s.replace(tzinfo=None)), np.datetime64(e.replace(tzinfo=None))
        tr = le <= s_ - np.timedelta64(72, "h")
        te = (times >= s_) & (times < e_)
        yt = yc[tr].copy()
        if shuffle is not None:
            shuffle.shuffle(yt)
        mdl = HistGradientBoostingRegressor(**GB).fit(X[tr], yt)
        p_tr, p_te = mdl.predict(X[tr]), mdl.predict(X[te])
        if kind is not None:
            off = cost_offset(kind, L, c, tr, te)
            p_tr, p_te = p_tr - off[tr], p_te - off[te]
        score[te] = p_te
        thr[te] = np.percentile(p_tr, PCTS)
    return score, thr


def select(score, thr, c):
    """Boolean selection per policy; if both sides of a decision qualify, keep the higher score."""
    raw = {f"P{100 - q:02d}": score >= thr[:, i] for i, q in enumerate(PCTS)}
    raw["PZ"] = score > 0
    dec = pd.factorize(pd.Series(c["pair"]).astype(str) + "|" + pd.Series(pd.DatetimeIndex(c["t"]).asi8).astype(str))[0]
    s = pd.Series(np.nan_to_num(score, nan=-np.inf))
    best = s.groupby(dec).transform("max").to_numpy() == s.to_numpy()
    return {p: m & best & np.isfinite(score) for p, m in raw.items()}


def fit(model):
    c, L = load_cache(), load_labels()
    X, target, kind = model_spec(model, c, L)
    score, thr = wf_thr(X, target, kind, L, c)
    if model in ("E1", "E1b"):
        saved = np.load(G_OUT / f"pred_{model}.npz")["pred"]
        ok = np.isfinite(saved)
        diff = float(np.nanmax(np.abs(score[ok] - saved[ok])))
        print(f"{model}: max |refit - saved| {diff:.2e}", flush=True)
        if diff >= 1e-9 or not np.array_equal(ok, np.isfinite(score)):
            raise RuntimeError(f"{model}: refit does not reproduce the saved D-020 scores")
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / f"score_{model}.npz", score=score, thr=thr)
    print(f"{model}: saved", flush=True)


def max_open(t, le):
    """Maximum number of simultaneously open positions given entry times t and exit times le."""
    ev = np.r_[np.ones(len(t)), -np.ones(len(le))]
    tm = np.r_[t.astype("datetime64[ns]").astype(np.int64), le.astype("datetime64[ns]").astype(np.int64)]
    o = np.lexsort((ev, tm))                       # exits before entries at equal times
    return int(np.cumsum(ev[o]).max()) if len(t) else 0


def policy_stats(c, y, sel, sc, rng, tested=True):
    s = sel & sc
    ys, ms, ps = y[s], c["month"][s], c["pair"][s]
    mo_all = np.sort(np.unique(c["month"][sc]))
    mid = mo_all[len(mo_all) // 2]
    yr = pd.DatetimeIndex(c["t"][s]).year.to_numpy()
    hr = pd.DatetimeIndex(c["t"][s]).hour.to_numpy()
    n_years = len(np.unique(pd.DatetimeIndex(c["t"][sc]).year))
    by_pair = {p: [int((ps == p).sum()), round(float(ys[ps == p].mean()), 4) if (ps == p).any() else None]
               for p in MAJORS + CROSSES}
    big = {p: v for p, v in by_pair.items() if v[0] >= MIN_PAIR_TRADES}
    halves = [ys[ms < mid], ys[ms >= mid]]
    out = {"n": int(s.sum()), "per_year": round(s.sum() / n_years, 1), "mean": round(float(ys.mean()), 4),
           "ci99": block_ci(lambda ix: ys[ix].mean(), ms, rng, draws=1000, q=Q99) if tested else None,
           "ci95": block_ci(lambda ix: ys[ix].mean(), ms, rng),
           "halves": [round(float(h.mean()), 4) for h in halves], "halves_n": [int(len(h)) for h in halves],
           "pairs_big": len(big), "pairs_big_positive": sum(v[1] > 0 for v in big.values()),
           "by_pair": by_pair,
           "by_year": {int(k): [int((yr == k).sum()), round(float(ys[yr == k].mean()), 4)] for k in np.unique(yr)},
           "by_hour": {int(k): [int((hr == k).sum()), round(float(ys[hr == k].mean()), 4)] for k in range(0, 24, 4)},
           "by_side": {int(d): [int((c["d"][s] == d).sum()), round(float(ys[c["d"][s] == d].mean()), 4)] for d in (1, -1)}}
    if s.any():
        pnl_pair = pd.Series(ys).groupby(ps).sum()
        pnl_year = pd.Series(ys).groupby(yr).sum()
        tot = ys.sum()
        out["share_best_pair"] = round(float(pnl_pair.max() / tot), 3) if tot > 0 else None
        out["share_best_year"] = round(float(pnl_year.max() / tot), 3) if tot > 0 else None
        out["max_open_per_pair"] = max(max_open(c["t"][s][ps == p], c["le"][s][ps == p]) for p in np.unique(ps))
    return out


def tail_shape(c, y, score, thr, sc):
    """Out-of-fold mean net R in training-percentile bins 80-90, 90-95, 95-98, 98-100."""
    edges = np.c_[thr, np.full(len(thr), np.inf)]
    res = {}
    for i, name in enumerate(("80-90", "90-95", "95-98", "98-100")):
        m = sc & (score >= edges[:, i]) & (score < edges[:, i + 1])
        res[name] = [int(m.sum()), round(float(y[m].mean()), 4)]
    return res


def criteria(st):
    return {"C1": bool(st["mean"] > 0 and st["ci99"][0] > 0),
            "C3": bool(all(h > 0 for h in st["halves"]) and st["pairs_big"] > 0
                       and st["pairs_big_positive"] >= 2 / 3 * st["pairs_big"]),
            "C5": bool(st["per_year"] >= 250 and min(st["halves_n"]) >= 300)}


def evaluate():
    c, L = load_cache(), load_labels()
    sc = scored_mask(c["t"], c["pair"])
    y = L["net"]
    rep = {"study": "s04h (D-021)", "models": {}}
    for model in ("E1", "E0", "E1b"):
        z = np.load(OUT / f"score_{model}.npz")
        sels = select(z["score"], z["thr"], c)
        rng = np.random.default_rng(SEED)
        m = {"tail": tail_shape(c, y, z["score"], z["thr"], sc), "policies": {}}
        for p in POLICIES:
            st = policy_stats(c, y, sels[p], sc, rng, tested=(model == "E1"))
            if model == "E1":
                st["criteria"] = criteria(st)
            m["policies"][p] = st
            print(f"{model:<4} {p}: n {st['n']:>6} ({st['per_year']:>7}/yr) mean {st['mean']:+.4f} "
                  f"ci99 {st['ci99']} ci95 {st['ci95']} halves {st['halves']} pairs+ {st['pairs_big_positive']}/{st['pairs_big']} "
                  f"best-pair {st.get('share_best_pair')} best-year {st.get('share_best_year')} max-open {st.get('max_open_per_pair')}"
                  + (f" {st['criteria']}" if "criteria" in st else ""), flush=True)
        print(f"{model} tail {m['tail']}", flush=True)
        rep["models"][model] = m
    e1 = rep["models"]["E1"]["policies"]
    rep["c1_pass"] = [p for p in POLICIES if e1[p]["criteria"]["C1"]]
    (OUT / "evaluate.json").write_text(json.dumps(rep, indent=2, default=str))
    print(f"\npolicies passing C1: {rep['c1_pass']}")


def null(part, nparts):
    c, L = load_cache(), load_labels()
    X, target, kind = model_spec("E1", c, L)
    sc = scored_mask(c["t"], c["pair"])
    perm = np.random.default_rng(SEED + 1 + part)
    out = []
    for k in range(part, N_PERM, nparts):
        score, thr = wf_thr(X, target, kind, L, c, shuffle=perm)
        sels = select(score, thr, c)
        out.append({p: float(L["net"][sels[p] & sc].mean()) if (sels[p] & sc).any() else None for p in POLICIES})
        print(f"null {k}: {out[-1]}", flush=True)
    (OUT / f"null_{part}.json").write_text(json.dumps(out))


def pc():
    c, L = load_cache(), load_labels()
    X, target, kind = model_spec("E1", c, L)
    sc = scored_mask(c["t"], c["pair"])
    y = L["net"]
    req = float(-y[sc].mean() / (1.4 * y[sc].std()))
    key = pd.factorize(pd.Series(c["pair"]).astype(str) + pd.Series(c["t"].astype(str)))[0]
    sgn = np.random.default_rng(SEED).standard_normal(key.max() + 1)[key] * c["d"]
    lo_, hi_ = 0.0, 3.0
    for _ in range(40):
        lam = (lo_ + hi_) / 2
        lo_, hi_ = (lam, hi_) if rho(sgn[sc], (y + lam * sgn)[sc]) < req else (lo_, lam)
    score, thr = wf_thr(np.c_[X, sgn], target + lam * sgn, kind, L, c)
    ypc = y + lam * sgn
    sels = select(score, thr, c)
    base = json.loads((OUT / "evaluate.json").read_text())["models"]["E1"]["policies"]
    rng = np.random.default_rng(SEED)
    res = {"planted_rho": round(rho(sgn[sc], ypc[sc]), 4), "lambda": round(lam, 4), "policies": {}}
    for p in POLICIES:
        s = sels[p] & sc
        ci = block_ci(lambda ix: ypc[s][ix].mean(), c["month"][s], rng, draws=500)
        res["policies"][p] = {"mean": round(float(ypc[s].mean()), 4), "ci95": ci, "unplanted_mean": base[p]["mean"],
                              "detected": bool(ci[0] > base[p]["mean"])}
    (OUT / "pc.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=1))


def verdict():
    rep = json.loads((OUT / "evaluate.json").read_text())
    e1 = rep["models"]["E1"]["policies"]
    nulls = sum((json.loads(f.read_text()) for f in sorted(OUT.glob("null_*.json"))), [])
    pcr = json.loads((OUT / "pc.json").read_text()) if (OUT / "pc.json").exists() else None
    res = {}
    for p in POLICIES:
        cr = dict(e1[p]["criteria"])
        if nulls:
            p95 = float(np.percentile([n[p] for n in nulls if n[p] is not None], 95))
            cr["C2"] = bool(e1[p]["mean"] > p95)
        else:
            p95, cr["C2"] = None, None
        cr["C4"] = pcr["policies"][p]["detected"] if pcr else None
        res[p] = {"null_p95": p95, "criteria": cr, "passes": bool(all(v is True for v in cr.values()))}
    passing = [p for p in POLICIES if res[p]["passes"]]
    choice = max(passing, key=lambda p: (e1[p]["ci99"][0], e1[p]["n"])) if passing else None
    rep.update(tests=res, chosen=choice,
               verdict=f"{choice} passes and is frozen" if choice else
               ("no policy passes C1; null and control not run" if not rep["c1_pass"] else "no policy passes all criteria"))
    (OUT / "verdict.json").write_text(json.dumps(rep, indent=2, default=str))
    print(json.dumps({"tests": res, "verdict": rep["verdict"]}, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "fit":
        fit(sys.argv[2])
    elif cmd == "evaluate":
        evaluate()
    elif cmd == "null":
        null(int(sys.argv[2]), int(sys.argv[3]))
    elif cmd == "pc":
        pc()
    else:
        verdict()
