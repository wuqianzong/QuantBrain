"""s04g cost reduction by execution (decision D-020). Information fixed at base + F3; only execution changes.

Run:  python -m research.p5_ml.s04g_execution labels
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04g_execution fit E1 E2 E3        (and 'fit E1b E2b E3b' in parallel)
      python -m research.p5_ml.s04g_execution compare
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04g_execution null <lever> 0 2     (and part 1; then 'pc <lever>')
      python -m research.p5_ml.s04g_execution verdict
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.p5_ml.s01_replication import ART
from research.p5_ml.s04b_walk_forward import GB
from research.p5_ml.s04c_trigger_compare import N_PERM, bar_features, block_ci, rho
from research.p5_ml.s04e_powered_retest import CROSSES, FOLDS, MAJORS, SEED, load_stitched, scored_mask
from research.p5_ml.s04f_test import OUT as F_OUT, design, load as load_cache

OUT = ART / "p5_ml/s04g_execution"
H = 24
LIVE = 4                     # E2 limit order lives for 4 M15 bars (1 h)
STRESS = 0.25                # stress test: trade-through by >= 25% of the entry spread
LEVERS = ["E1", "E2", "E3"]
N_CMP = len(LEVERS)
BONF = (100 * 0.05 / N_CMP / 2, 100 - 100 * 0.05 / N_CMP / 2)
CLIP = 5


# ---------------------------------------------------------------- labels (outcomes under each execution rule)

def pair_labels(pair):
    bid, ask, h1, h4 = load_stitched(pair)
    _, _, ok, _, a1, h1_end = bar_features(h1, h4)
    m = bid.index.tz_convert(None).to_numpy()
    bo, bh, bl, bc = (bid[k].to_numpy() for k in ("open", "high", "low", "close"))
    ao, ah, al, ac = (ask[k].to_numpy() for k in ("open", "high", "low", "close"))
    t0 = pd.DatetimeIndex(h1_end).hour % 4 == 0
    e = np.searchsorted(m, h1_end)
    n = len(m)
    e_c = np.clip(e, 0, n - 1)
    x_c = np.clip(e + 4 * H - 1, 0, n - 1)
    keep = t0 & ok & (e < n) & (m[e_c] == h1_end) & (e + 4 * H - 1 < n)
    e, x, a = e_c[keep], x_c[keep], a1[keep]
    out = {"pair": np.full(keep.sum(), pair), "t": h1_end[keep], "a1": a,
           "half_e": (ao[e] - bo[e]) / 2 / a, "half_x": (ac[x] - bc[x]) / 2 / a,
           "exit_hour": pd.DatetimeIndex(m[x] + np.timedelta64(15, "m")).hour.to_numpy(),
           "gross_long": ((bc[x] + ac[x]) / 2 - (bo[e] + ao[e]) / 2) / a,
           "net_long": (bc[x] - ao[e]) / a, "net_short": (bo[e] - ac[x]) / a}
    # passive entry: buy limit at the bid at t, sell limit at the ask at t; bars e .. e+LIVE-1 within t + 1 h
    win = np.arange(LIVE)
    idx = np.clip(e[:, None] + win, 0, n - 1)
    inwin = m[idx] < (out["t"][:, None] + np.timedelta64(60, "m"))
    al_min = np.where(inwin, al[idx], np.inf).min(1)
    bh_max = np.where(inwin, bh[idx], -np.inf).max(1)
    spread = ao[e] - bo[e]
    for tag, margin in (("", 0.0), ("_stress", STRESS)):
        fill_l = al_min < bo[e] - margin * spread
        fill_s = bh_max > ao[e] + margin * spread
        out[f"fill_long{tag}"] = fill_l
        out[f"fill_short{tag}"] = fill_s
        out[f"e2_long{tag}"] = np.where(fill_l, (bc[x] - bo[e]) / a, 0.0)
        out[f"e2_short{tag}"] = np.where(fill_s, (ao[e] - ac[x]) / a, 0.0)
    # gross move from the fill price to the exit mid (for E3)
    out["g3_long"] = np.where(out["fill_long"], ((bc[x] + ac[x]) / 2 - bo[e]) / a, 0.0)
    out["g3_short"] = np.where(out["fill_short"], (ao[e] - (bc[x] + ac[x]) / 2) / a, 0.0)
    return out


def labels():
    c = load_cache()
    key = lambda p, t: np.char.add(np.char.add(np.asarray(p).astype(str), "|"), pd.DatetimeIndex(t).asi8.astype(str))
    ck = key(c["pair"], c["t"])
    L = {k: np.full(len(ck), np.nan) for k in ("half_e", "half_x", "exit_hour", "gross", "net", "e2", "e2_stress",
                                                 "fill", "fill_stress", "g3")}
    found = np.zeros(len(ck), bool)
    for p in MAJORS + CROSSES:
        o = pair_labels(p)
        lk = pd.Series(np.arange(len(o["t"])), index=key(o["pair"], o["t"]))
        rows = np.where(c["pair"] == p)[0]
        j = lk.reindex(ck[rows]).to_numpy()
        have = np.isfinite(j)
        r, jj = rows[have], j[have].astype(int)
        lo = c["d"][r] == 1
        side = lambda nl, ns: np.where(lo, o[nl][jj], o[ns][jj])
        L["half_e"][r], L["half_x"][r], L["exit_hour"][r] = o["half_e"][jj], o["half_x"][jj], o["exit_hour"][jj]
        L["gross"][r] = np.where(lo, o["gross_long"][jj], -o["gross_long"][jj])
        L["net"][r] = side("net_long", "net_short")
        L["e2"][r] = side("e2_long", "e2_short")
        L["e2_stress"][r] = side("e2_long_stress", "e2_short_stress")
        L["fill"][r] = side("fill_long", "fill_short")
        L["fill_stress"][r] = side("fill_long_stress", "fill_short_stress")
        L["g3"][r] = side("g3_long", "g3_short")
        found[r] = True
        diff = np.nanmax(np.abs(L["net"][r] - c["y"][r]))
        print(f"{p}: {have.sum()}/{len(rows)} rows, max |net - cached y| {diff:.2e}, "
              f"fill {np.nanmean(L['fill'][r]):.3f}", flush=True)
        if diff > 1e-9:
            raise RuntimeError(f"{p}: rebuilt net label does not match the cached label")
    if not found.all():
        raise RuntimeError(f"{(~found).sum()} candidates without execution labels")
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "labels.npz", **L)
    print(f"labels for {len(ck)} candidates")


# ---------------------------------------------------------------- walk-forward with lever-specific target and score

def lever_spec(lever, L, c):
    """(training target, label scored, cost offset function) for a lever."""
    if lever == "E1":
        return L["gross"], L["net"], "e1"
    if lever == "E2":
        return L["e2"], L["e2"], None
    if lever == "E3":
        return L["g3"], L["e2"], "e3"
    raise ValueError(lever)


def cost_offset(kind, L, c, tr, te):
    """Known/forecast cost subtracted from the gross prediction, using training rows only for forecasts."""
    keys = pd.Series(c["pair"]).astype(str) + "|" + pd.Series(L["exit_hour"].astype(int)).astype(str)
    hx_tr = pd.Series(L["half_x"][tr]).groupby(keys[tr].to_numpy()).median()
    hx_fc = keys.map(hx_tr).fillna(float(np.median(L["half_x"][tr]))).to_numpy()
    if kind == "e1":
        return L["half_e"] + hx_fc                    # entry spread known at t; exit spread forecast
    # e3: expected exit cost = P(fill | pair, entry hour, side) * forecast exit half-spread
    hour = pd.DatetimeIndex(c["t"]).hour.to_numpy()
    fk = pd.Series(c["pair"]).astype(str) + "|" + pd.Series(hour).astype(str) + "|" + pd.Series(c["d"]).astype(str)
    f_tr = pd.Series(L["fill"][tr]).groupby(fk[tr].to_numpy()).mean()
    f_fc = fk.map(f_tr).fillna(float(L["fill"][tr].mean())).to_numpy()
    return f_fc * hx_fc


def wf_lever(X, target, kind, L, c, shuffle=None):
    times, le = c["t"], c["le"]
    yc = np.clip(target, -CLIP, CLIP)
    score = np.full(len(X), np.nan); sel = np.zeros(len(X), bool)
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
        sel[te] = p_te >= np.percentile(p_tr, 80)
    return score, sel


def features(c, lever):
    return c["Xb"] if lever.endswith("b") else design(c, "F3_vol")


def load_labels():
    z = np.load(OUT / "labels.npz")
    return {k: z[k] for k in z.files}


def fit(levers):
    c, L = load_cache(), load_labels()
    sc = scored_mask(c["t"], c["pair"])
    for lv in levers:
        target, scored, kind = lever_spec(lv.rstrip("b"), L, c)
        score, sel = wf_lever(features(c, lv), target, kind, L, c)
        np.savez_compressed(OUT / f"pred_{lv}.npz", pred=score, sel=sel)
        print(f"{lv}: rho {rho(score[sc], scored[sc]):+.4f} selected {scored[sel & sc].mean():+.4f}", flush=True)


# ---------------------------------------------------------------- comparison

def summary(c, y, pred, sel, sc, rng, q=BONF):
    months, pairs = c["month"], c["pair"]
    po, yo, mo, pa = pred[sc], y[sc], months[sc], pairs[sc]
    mid = np.sort(np.unique(mo))[len(np.unique(mo)) // 2]
    s = sel & sc
    qn = np.digitize(po, np.percentile(po, (20, 40, 60, 80)))
    hour = pd.DatetimeIndex(c["t"]).hour.to_numpy()
    req = float(-yo.mean() / (1.4 * yo.std()))
    r = rho(po, yo)
    return {"cost_R": round(float(-yo.mean()), 4), "sd_R": round(float(yo.std()), 3), "rho_req": round(req, 4),
            "rho": round(r, 4), "headroom": round(r / req, 3) if req > 0 else None,
            "rho_ci_bonf": block_ci(lambda ix: rho(po[ix], yo[ix]), mo, rng, draws=1000, q=q),
            "selected_n": int(s.sum()), "selected_mean": round(float(y[s].mean()), 4),
            "selected_ci95": block_ci(lambda ix: y[s][ix].mean(), months[s], rng),
            "by_quintile": [round(float(yo[qn == k].mean()), 4) for k in range(5)],
            "rho_by_pair": {p: round(rho(po[pa == p], yo[pa == p]), 4) for p in MAJORS + CROSSES},
            "rho_halves": [round(rho(po[mo < mid], yo[mo < mid]), 4), round(rho(po[mo >= mid], yo[mo >= mid]), 4)],
            "selected_by_hour": {int(h): [int((s & (hour == h)).sum()), round(float(y[s & (hour == h)].mean()), 4)]
                                 for h in range(0, 24, 4)}}


def compare():
    c, L = load_cache(), load_labels()
    sc = scored_mask(c["t"], c["pair"])
    rng = np.random.default_rng(SEED)
    rep = {"study": "s04g (D-020)", "scored": int(sc.sum()), "levers": {}}
    ref = np.load(F_OUT / "pred_F3_vol.npz")
    rep["E0"] = summary(c, L["net"], ref["pred"], ref["sel"], sc, rng)
    ex = {"fill_rate": round(float(L["fill"][sc].mean()), 4), "fill_rate_stress": round(float(L["fill_stress"][sc].mean()), 4),
          "market_net_if_filled": round(float(L["net"][sc & (L["fill"] == 1)].mean()), 4),
          "market_net_if_unfilled": round(float(L["net"][sc & (L["fill"] == 0)].mean()), 4),
          "e2_net_if_filled": round(float(L["e2"][sc & (L["fill"] == 1)].mean()), 4),
          "mean_half_e": round(float(L["half_e"][sc].mean()), 4), "mean_half_x": round(float(L["half_x"][sc].mean()), 4)}
    rep["execution"] = ex
    print(f"E0 (D-019 F3, market): rho {rep['E0']['rho']:+.4f} headroom {rep['E0']['headroom']} "
          f"sel {rep['E0']['selected_mean']:+.4f}\nexecution {ex}", flush=True)
    for lv in LEVERS + [f"{x}b" for x in LEVERS]:
        P = np.load(OUT / f"pred_{lv}.npz")
        _, y, _ = lever_spec(lv.rstrip("b"), L, c)
        s = summary(c, y, P["pred"], P["sel"], sc, rng)
        if lv.rstrip("b") in ("E2", "E3"):
            s["selected_mean_stress"] = round(float(L["e2_stress"][P["sel"] & sc].mean()), 4)
            s["selected_fill_rate"] = round(float(L["fill"][P["sel"] & sc].mean()), 4)
        rep["levers"][lv] = s
        print(f"{lv:<4} cost {s['cost_R']:.4f} req {s['rho_req']:.4f} rho {s['rho']:+.4f} {s['rho_ci_bonf']} "
              f"headroom {s['headroom']} sel {s['selected_mean']:+.4f} {s['selected_ci95']} q {s['by_quintile']} "
              f"pairs+ {sum(v > 0 for v in s['rho_by_pair'].values())}/15 halves {s['rho_halves']}"
              + (f" stress {s['selected_mean_stress']:+.4f} fill {s['selected_fill_rate']}" if "selected_mean_stress" in s else ""),
              flush=True)
    cand = [lv for lv in LEVERS if (rep["levers"][lv]["headroom"] or 0) >= 1 and rep["levers"][lv]["selected_mean"] > 0]
    rep["advance_candidates"] = cand
    rep["advance_model"] = max(cand, key=lambda lv: rep["levers"][lv]["selected_mean"]) if cand else None
    (OUT / "compare.json").write_text(json.dumps(rep, indent=2, default=str))
    print(f"\nadvance candidates (headroom >= 1 and selected > 0): {cand} -> {rep['advance_model']}")


def null(lever, part, nparts):
    c, L = load_cache(), load_labels()
    target, y, kind = lever_spec(lever, L, c)
    X, sc = features(c, lever), scored_mask(c["t"], c["pair"])
    perm = np.random.default_rng(SEED + 1 + part)
    out = []
    for k in range(part, N_PERM, nparts):
        _, sn = wf_lever(X, target, kind, L, c, shuffle=perm)
        out.append(float(y[sn & sc].mean()))
        print(f"null {k}: {out[-1]:+.4f}", flush=True)
    (OUT / f"null_{lever}_{part}.json").write_text(json.dumps(out))


def pc(lever):
    c, L = load_cache(), load_labels()
    target, y, kind = lever_spec(lever, L, c)
    X, sc = features(c, lever), scored_mask(c["t"], c["pair"])
    req = json.loads((OUT / "compare.json").read_text())["levers"][lever]["rho_req"]
    key = pd.factorize(pd.Series(c["pair"]).astype(str) + pd.Series(c["t"].astype(str)))[0]
    sgn = np.random.default_rng(SEED).standard_normal(key.max() + 1)[key] * c["d"]
    lo_, hi_ = 0.0, 3.0
    for _ in range(40):
        lam = (lo_ + hi_) / 2
        lo_, hi_ = (lam, hi_) if rho(sgn[sc], (y + lam * sgn)[sc]) < req else (lo_, lam)
    p, _ = wf_lever(np.c_[X, sgn], target + lam * sgn, kind, L, c)
    ypc = y + lam * sgn
    rng = np.random.default_rng(SEED)
    res = {"planted": round(rho(sgn[sc], ypc[sc]), 4), "rho": round(rho(p[sc], ypc[sc]), 4),
           "ci95": block_ci(lambda ix: rho(p[sc][ix], ypc[sc][ix]), c["month"][sc], rng, draws=500)}
    (OUT / f"pc_{lever}.json").write_text(json.dumps(res))
    print(res)


def verdict():
    rep = json.loads((OUT / "compare.json").read_text())
    res = {}
    for lv in rep["advance_candidates"]:
        g = rep["levers"][lv]
        nulls = sum((json.loads(f.read_text()) for f in sorted(OUT.glob(f"null_{lv}_*.json"))), [])
        pcr = json.loads((OUT / f"pc_{lv}.json").read_text())
        crit = {"C1": bool(g["rho"] > 0 and g["rho_ci_bonf"][0] > 0), "C2": bool(g["headroom"] >= 1),
                "C3": bool(g["selected_mean"] > np.percentile(nulls, 95)),
                "C4": bool(sum(v > 0 for v in g["rho_by_pair"].values()) >= 10 and all(h > 0 for h in g["rho_halves"])),
                "C5": bool(pcr["ci95"][0] > 0), "C6": bool(g["selected_mean"] > 0)}
        res[lv] = {"null_p95": round(float(np.percentile(nulls, 95)), 4), "positive_control": pcr, "criteria": crit,
                   "verdict": "advances" if all(crit.values()) else ("inconclusive (underpowered)" if not crit["C5"] else "fails")}
    adv = [lv for lv, r in res.items() if r["verdict"] == "advances"]
    rep["tests"] = res
    rep["advances"] = max(adv, key=lambda lv: rep["levers"][lv]["selected_mean"]) if adv else None
    rep["verdict"] = f"{rep['advances']} advances" if adv else "no lever advances"
    (OUT / "verdict.json").write_text(json.dumps(rep, indent=2, default=str))
    print(json.dumps({"tests": res, "verdict": rep["verdict"]}, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "labels":
        labels()
    elif cmd == "fit":
        fit(sys.argv[2:])
    elif cmd == "compare":
        compare()
    elif cmd == "null":
        null(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    elif cmd == "pc":
        pc(sys.argv[2])
    else:
        verdict()
