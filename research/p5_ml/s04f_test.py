"""s04f stage 2 (decision D-019): do the new feature families add information over the 36-feature baseline?

Run:  python -m research.p5_ml.s04f_test prepare
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04f_test fit base F1_d1 F2_ccy F3_vol      (and the rest in parallel)
      python -m research.p5_ml.s04f_test compare
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04f_test null 0 2      (and 'null 1 2'; then 'pc')
      python -m research.p5_ml.s04f_test verdict
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from research.p5_ml.s01_replication import ART
from research.p5_ml.s04c_trigger_compare import N_PERM, block_ci, rho
from research.p5_ml.s04d_trigger_mine import FEATS, event_rows
from research.p5_ml.s04e_powered_retest import CROSSES, MAJORS, SEED, START, load_all, scored_mask, wf
from research.p5_ml.s04f_features import FAMILIES, OUT as FEAT_OUT, SIGNED_NEW
from research.p5_ml.split import TEST_START

OUT = ART / "p5_ml/s04f_test"
H = 24
MODELS = ["base", *FAMILIES, "all"]
N_CMP = len(MODELS) - 1
BONF = (100 * 0.05 / N_CMP / 2, 100 - 100 * 0.05 / N_CMP / 2)
RANKED = {"d1_atr_ratio", "spread_rel"}          # stage-1 drift rule: use the causal rolling rank


def prepare():
    ctxs = load_all({"REF_T0_every4h"})
    ev = event_rows(ctxs, "REF_T0_every4h", H, START, TEST_START)
    feats = pd.read_pickle(FEAT_OUT / "features.pkl")
    kept = json.loads((FEAT_OUT / "eda.json").read_text())["kept"]
    ranked = pd.read_pickle(FEAT_OUT / "kept_transformed.pkl")
    for c in RANKED:
        feats[c] = ranked[c].to_numpy()
    ns = lambda t: pd.DatetimeIndex(t).asi8.astype(str)
    key = feats["pair"].astype(str).to_numpy() + "|" + ns(feats["t"])
    lookup = pd.Series(np.arange(len(feats)), index=key)
    ek = np.asarray(ev["pair"]).astype(str) + "|" + ns(ev["t"])
    j = lookup.reindex(ek).to_numpy()
    if np.isnan(j).any():
        raise RuntimeError(f"{int(np.isnan(j).sum())} candidates without new features")
    N = feats[kept].to_numpy(float)[j.astype(int)]
    sign = np.array([-1.0 if c in SIGNED_NEW else 1.0 for c in kept])
    flip = ev["d"] == -1
    N[flip] = N[flip] * np.where(sign < 0, -1.0, 1.0)
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "cache.npz", Xb=ev["X"], N=N, y=ev["y"], d=ev["d"], t=ev["t"], le=ev["le"],
                        month=ev["month"], pair=ev["pair"], kept=np.array(kept))
    print(f"cached {len(ev['y'])} candidates ({len(ev['y']) // 2} decisions), {ev['X'].shape[1]} baseline + {N.shape[1]} new")


def load():
    z = np.load(OUT / "cache.npz", allow_pickle=True)
    return {k: z[k] for k in z.files}


def design(c, model):
    kept = list(c["kept"])
    if model == "base":
        return c["Xb"]
    cols = kept if model == "all" else [f for f in FAMILIES[model] if f in kept]
    return np.c_[c["Xb"], c["N"][:, [kept.index(f) for f in cols]]]


def fit(models):
    c = load()
    yc = np.clip(c["y"], -5, 5)
    for m in models:
        pred, sel = wf(design(c, m), yc, c["t"], c["le"])
        np.savez_compressed(OUT / f"pred_{m}.npz", pred=pred, sel=sel)
        sc = scored_mask(c["t"], c["pair"])
        print(f"{m}: rho {rho(pred[sc], c['y'][sc]):+.4f}", flush=True)


def summary(c, pred, sel, sc, rng, q=BONF):
    y, months, pairs = c["y"], c["month"], c["pair"]
    po, yo, mo, pa = pred[sc], y[sc], months[sc], pairs[sc]
    mid = np.sort(np.unique(mo))[len(np.unique(mo)) // 2]
    s = sel & sc
    qn = np.digitize(po, np.percentile(po, (20, 40, 60, 80)))
    return {"rho": round(rho(po, yo), 4), "rho_ci_bonf": block_ci(lambda ix: rho(po[ix], yo[ix]), mo, rng, draws=1000, q=q),
            "selected_mean": round(float(y[s].mean()), 4), "selected_ci95": block_ci(lambda ix: y[s][ix].mean(), months[s], rng),
            "by_quintile": [round(float(yo[qn == k].mean()), 4) for k in range(5)],
            "rho_by_pair": {p: round(rho(po[pa == p], yo[pa == p]), 4) for p in MAJORS + CROSSES},
            "rho_halves": [round(rho(po[mo < mid], yo[mo < mid]), 4), round(rho(po[mo >= mid], yo[mo >= mid]), 4)]}


def compare():
    c = load()
    sc = scored_mask(c["t"], c["pair"])
    y, mo = c["y"][sc], c["month"][sc]
    req = float(-y.mean() / (1.4 * y.std()))
    rng = np.random.default_rng(SEED)
    P = {m: np.load(OUT / f"pred_{m}.npz") for m in MODELS}
    base = P["base"]["pred"][sc]
    rep = {"study": "s04f stage 2 (D-019)", "candidates": int(len(c["y"])), "scored": int(sc.sum()),
           "cost_R": round(float(-y.mean()), 4), "rho_req": round(req, 4), "models": {}}
    for m in MODELS:
        s = summary(c, P[m]["pred"], P[m]["sel"], sc, rng)
        s["headroom"] = round(s["rho"] / req, 3)
        if m != "base":
            pm = P[m]["pred"][sc]
            s["delta_rho"] = round(rho(pm, y) - rho(base, y), 4)
            s["delta_ci_bonf"] = block_ci(lambda ix: rho(pm[ix], y[ix]) - rho(base[ix], y[ix]), mo, rng, draws=1000, q=BONF)
            s["adds"] = bool(s["delta_ci_bonf"][0] > 0)
        rep["models"][m] = s
        print(f"{m:<8} rho {s['rho']:+.4f} {s['rho_ci_bonf']} headroom {s['headroom']:.2f} sel {s['selected_mean']:+.4f} "
              f"q {s['by_quintile']} pairs+ {sum(v > 0 for v in s['rho_by_pair'].values())}/15 halves {s['rho_halves']}"
              + (f"  d_rho {s['delta_rho']:+.4f} {s['delta_ci_bonf']} adds {s['adds']}" if m != "base" else ""), flush=True)
    fams = [m for m in FAMILIES if rep["models"][m]["adds"]]
    adv = "all" if rep["models"]["all"]["adds"] else (max(fams, key=lambda m: rep["models"][m]["delta_rho"]) if fams else None)
    rep["advance_model"] = adv
    (OUT / "compare.json").write_text(json.dumps(rep, indent=2, default=str))
    print(f"\nrho_req {req:.4f}  families that add: {fams}  advance-test model: {adv}")


def null(part, nparts):
    rep = json.loads((OUT / "compare.json").read_text())
    m = rep["advance_model"]
    c = load()
    X, yc, sc = design(c, m), np.clip(c["y"], -5, 5), scored_mask(c["t"], c["pair"])
    perm = np.random.default_rng(SEED + 1 + part)
    out = []
    for k in range(part, N_PERM, nparts):
        _, sn = wf(X, yc, c["t"], c["le"], shuffle=perm)
        out.append(float(c["y"][sn & sc].mean()))
        print(f"null {k}: {out[-1]:+.4f}", flush=True)
    (OUT / f"null_{part}.json").write_text(json.dumps(out))


def pc():
    rep = json.loads((OUT / "compare.json").read_text())
    m = rep["advance_model"]
    c = load()
    X, y, sc = design(c, m), c["y"], scored_mask(c["t"], c["pair"])
    key = pd.factorize(pd.Series(c["pair"]).astype(str) + pd.Series(c["t"].astype(str)))[0]
    sgn = np.random.default_rng(SEED).standard_normal(key.max() + 1)[key] * c["d"]
    target = rep["rho_req"]
    lo_, hi_ = 0.0, 3.0
    for _ in range(40):
        lam = (lo_ + hi_) / 2
        lo_, hi_ = (lam, hi_) if rho(sgn[sc], (y + lam * sgn)[sc]) < target else (lo_, lam)
    ypc = y + lam * sgn
    p, _ = wf(np.c_[X, sgn], np.clip(ypc, -5, 5), c["t"], c["le"])
    rng = np.random.default_rng(SEED)
    res = {"planted": round(rho(sgn[sc], ypc[sc]), 4), "rho": round(rho(p[sc], ypc[sc]), 4),
           "ci95": block_ci(lambda ix: rho(p[sc][ix], ypc[sc][ix]), c["month"][sc], rng, draws=500)}
    (OUT / "pc.json").write_text(json.dumps(res))
    print(res)


def verdict():
    rep = json.loads((OUT / "compare.json").read_text())
    m = rep["advance_model"]
    if m is None:
        rep["verdict"] = "no family adds information; nothing advances"
    else:
        g = rep["models"][m]
        nulls = sum((json.loads(f.read_text()) for f in sorted(OUT.glob("null_*.json"))), [])
        pcr = json.loads((OUT / "pc.json").read_text())
        crit = {"C1": bool(g["rho"] > 0 and g["rho_ci_bonf"][0] > 0), "C2": bool(g["headroom"] >= 1),
                "C3": bool(g["selected_mean"] > np.percentile(nulls, 95)),
                "C4": bool(sum(v > 0 for v in g["rho_by_pair"].values()) >= 10 and all(h > 0 for h in g["rho_halves"])),
                "C5": bool(pcr["ci95"][0] > 0)}
        rep.update(null_p95=round(float(np.percentile(nulls, 95)), 4), positive_control=pcr, criteria=crit,
                   verdict="advances" if all(crit.values()) else ("inconclusive (underpowered)" if not crit["C5"] else "fails"))
    (OUT / "verdict.json").write_text(json.dumps(rep, indent=2, default=str))
    print(json.dumps({k: rep.get(k) for k in ("advance_model", "null_p95", "positive_control", "criteria", "verdict")}, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "prepare":
        prepare()
    elif cmd == "fit":
        fit(sys.argv[2:])
    elif cmd == "compare":
        compare()
    elif cmd == "null":
        null(int(sys.argv[2]), int(sys.argv[3]))
    elif cmd == "pc":
        pc()
    else:
        verdict()
