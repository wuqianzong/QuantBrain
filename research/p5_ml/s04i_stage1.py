"""s04i stage 1 (decisions D-022, D-022a, D-022b): pooled regime gate vs rule baselines, as a portfolio.

Run:  python -m research.p5_ml.s04i_stage1 marks
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04i_stage1 fit W0      (and 'fit W3' in parallel)
      python -m research.p5_ml.s04i_stage1 evaluate
  only for an arm passing C1, C3, C5 and C7 (D-022b order):
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04i_stage1 labels 0 2   (and part 1; neighbour label sets)
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04i_stage1 neighbours ARM
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04i_stage1 null ARM 0 2  (and part 1)
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04i_stage1 pc ARM
      python -m research.p5_ml.s04i_stage1 verdict
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.p5_ml.s04b_walk_forward import GB
from research.p5_ml.s04c_trigger_compare import rho
from research.p5_ml.s04e_powered_retest import CROSSES, FOLDS, MAJORS, SEED, load_stitched, scored_mask
from research.p5_ml.s04f_test import design, load as load_cache
from research.p5_ml.s04i_regime_exit import CENTRAL, OUT as S0_OUT, simulate
from research.p5_ml.split import TEST_START

OUT = S0_OUT / "stage1"
PAIRS = MAJORS + CROSSES
CLIP = 10.0
HALF_LIFE_Y = 3.0
ARMS = ("W0", "W3")
Q = (1.25, 98.75)                     # two-sided 97.5%: Bonferroni over 2 arms
DRAWS = 2000
N_NULL = 20
MIN_PAIR_TRADES = 50
NEIGHBOURS = {"tf_trail2": {"tf_trail": 2.0}, "tf_trail4": {"tf_trail": 4.0}, "tf_limit72": {"tf_limit": 72},
              "tf_limit240": {"tf_limit": 240}, "mr_stop1.5": {"mr_stop": 1.5}, "mr_stop3": {"mr_stop": 3.0},
              "mr_limit12": {"mr_limit": 12}, "mr_limit48": {"mr_limit": 48}}
D0 = np.datetime64("2010-01-01")
T_END = np.datetime64(TEST_START.replace(tzinfo=None))
ns = lambda x: np.asarray(x).astype("datetime64[ns]").astype(np.int64)


# ---------------------------------------------------------------- data

def marks():
    """Per pair: M15 bar starts and mid opens, and weekday 21:00 UTC mid-close marks (last bar ending at or before)."""
    OUT.mkdir(parents=True, exist_ok=True)
    for p in PAIRS:
        bid, ask = load_stitched(p)[:2]
        m = bid.index.tz_convert(None).to_numpy()
        mo = ((bid["open"] + ask["open"]) / 2).to_numpy()
        mc = ((bid["close"] + ask["close"]) / 2).to_numpy()
        days = np.arange(np.datetime64("2007-01-01"), T_END.astype("datetime64[D]") + 1)
        days = days[np.is_busday(days)]
        mt = days.astype("datetime64[ns]") + np.timedelta64(21, "h")
        k = np.searchsorted(m + np.timedelta64(15, "m"), mt, side="right") - 1
        np.savez_compressed(OUT / f"marks_{p}.npz", m=m, mo=mo, day=days, mark=np.where(k >= 0, mc[np.clip(k, 0, None)], np.nan))
        print(f"marks {p}", flush=True)


def load_marks():
    return {p: dict(np.load(OUT / f"marks_{p}.npz")) for p in PAIRS}


def option_table(c, config="central"):
    """One row per (candidate, family) with a valid option: cache index, family, net-after-all-costs label, exit."""
    key_c = pd.Series(c["pair"]).astype(str).to_numpy() + "|" + ns(c["t"]).astype(str)
    parts = {"TF": [], "MR": []}
    for p in PAIRS:
        z = np.load((S0_OUT / f"labels_central_{p}.npz") if config == "central" else (OUT / f"labels_{config}_{p}.npz"))
        kl = pd.Series(p + "|" + ns(z["t"]).astype(str))
        for fam in ("TF", "MR"):
            for d, tag in ((1, f"{fam}+"), (-1, f"{fam}-")):
                v = z[f"{tag}_valid"]
                parts[fam].append(pd.DataFrame({"key": kl[v].to_numpy(), "d": d, "y": (z[f"{tag}_net"] - z[f"{tag}_fin"])[v],
                                                "exit": z[f"{tag}_exit"][v].astype("datetime64[ns]"),
                                                "fin": z[f"{tag}_fin"][v], "cost": z[f"{tag}_spread_cost"][v],
                                                "ad": z["ad"][v]}))
    idx = pd.Series(np.arange(len(key_c)), index=pd.MultiIndex.from_arrays([key_c, c["d"]]))
    rows = []
    for fam, f in (("TF", 1), ("MR", 0)):
        df = pd.concat(parts[fam], ignore_index=True)
        ci = idx.reindex(pd.MultiIndex.from_arrays([df["key"], df["d"]])).to_numpy()
        df = df[np.isfinite(ci)].assign(ci=ci[np.isfinite(ci)].astype(int), fam=f)
        rows.append(df.drop(columns="key"))
    R = pd.concat(rows, ignore_index=True)
    R["t"] = c["t"][R["ci"]].astype("datetime64[ns]")
    R["pair"] = c["pair"][R["ci"]]
    R["dec"] = pd.factorize(R["pair"].astype(str) + "|" + ns(R["t"]).astype(str))[0]
    return R


def features(c, R, extra=None):
    X = np.c_[design(c, "F3_vol")[R["ci"].to_numpy()], R["fam"].to_numpy()]
    return X if extra is None else np.c_[X, extra]


# ---------------------------------------------------------------- gate

def wf(X, y, R, arm, shuffle=None):
    t, ex = R["t"].to_numpy(), R["exit"].to_numpy()
    yc = np.clip(y, -CLIP, CLIP)
    score = np.full(len(X), np.nan)
    for s, e in FOLDS:
        s_, e_ = np.datetime64(s.replace(tzinfo=None), "ns"), np.datetime64(e.replace(tzinfo=None), "ns")
        tr = ex <= s_ - np.timedelta64(72, "h")
        te = (t >= s_) & (t < e_)
        yt = yc[tr].copy()
        if shuffle is not None:
            shuffle.shuffle(yt)
        w = None
        if arm == "W3":
            age_y = (s_ - t[tr]) / np.timedelta64(1, "D") / 365.25
            w = 0.5 ** (age_y / HALF_LIFE_Y)
        mdl = HistGradientBoostingRegressor(**GB).fit(X[tr], yt, sample_weight=w)
        score[te] = mdl.predict(X[te])
    return score


def gate_pick(R, score):
    """Per decision: the available option with the highest score; traded if > 0. Returns row indices."""
    ok = np.isfinite(score)
    df = pd.DataFrame({"dec": R["dec"].to_numpy()[ok], "s": score[ok], "i": np.flatnonzero(ok)})
    best = df.loc[df.groupby("dec")["s"].idxmax()]
    return best.loc[best["s"] > 0, "i"].to_numpy()


def baselines(c, R):
    """B1 (TF where d1_ret20 > 0) and B2 (er72 terciles from each pair's training rows) as row-index arrays."""
    kept = list(c["kept"])
    r20 = c["N"][:, kept.index("d1_ret20")][R["ci"].to_numpy()]
    er = c["N"][:, kept.index("er72")][R["ci"].to_numpy()]
    t, fam, pair = R["t"].to_numpy(), R["fam"].to_numpy(), R["pair"].to_numpy()
    in_fold = (t >= D0) & (t < T_END)
    b1 = np.flatnonzero(in_fold & (fam == 1) & (r20 > 0))
    ct, cp = c["t"].astype("datetime64[ns]"), c["pair"]
    cer = c["N"][:, kept.index("er72")]
    one = c["d"] == 1
    b2 = []
    for s, e in FOLDS:
        s_, e_ = np.datetime64(s.replace(tzinfo=None), "ns"), np.datetime64(e.replace(tzinfo=None), "ns")
        te = (t >= s_) & (t < e_)
        for p in PAIRS:
            h = cer[one & (cp == p) & (ct < s_)]
            h = h[np.isfinite(h)]
            if len(h) < 100:
                continue
            lo, hi = np.percentile(h, (100 / 3, 200 / 3))
            m = te & (pair == p)
            b2.append(np.flatnonzero(m & (fam == 1) & (er >= hi) & (r20 > 0)))
            b2.append(np.flatnonzero(m & (fam == 0) & (er <= lo)))
    return {"B1": b1, "B2": np.sort(np.concatenate(b2))}


# ---------------------------------------------------------------- portfolio

def portfolio(R, picks, y, M):
    """One open position per pair; scored rows only. Returns taken row indices and a daily P&L series (R units)."""
    picks = np.asarray(picks)
    t, ex, pair = R["t"].to_numpy(), R["exit"].to_numpy(), R["pair"].to_numpy()
    sc = scored_mask(t[picks], pair[picks]) & (t[picks] < T_END)
    picks = picks[sc]
    picks = picks[np.lexsort((t[picks], pair[picks]))]
    taken = []
    busy = {}
    for i in picks:
        p = pair[i]
        if p in busy and ex[busy[p]] > t[i]:
            continue
        busy[p] = i
        taken.append(i)
    taken = np.array(taken, int)
    days = np.arange(D0, T_END.astype("datetime64[D]") + 1)
    days = days[np.is_busday(days)]
    pnl = np.zeros(len(days))
    d_, ad = R["d"].to_numpy(), R["ad"].to_numpy()
    for p in np.unique(pair[taken]):
        mk = M[p]
        tk = taken[pair[taken] == p]
        e = np.searchsorted(mk["m"], t[tk])
        entry = mk["mo"][np.clip(e, 0, len(mk["m"]) - 1)]
        mt = mk["day"].astype("datetime64[ns]") + np.timedelta64(21, "h")
        for j, i in enumerate(tk):
            k0 = np.searchsorted(mt, t[i], side="right")             # first mark after entry
            k1 = np.searchsorted(mt, ex[i], side="left")             # first mark at or after exit (exit day)
            k1 = min(k1, len(mt) - 1)
            cum = d_[i] * (mk["mark"][k0:k1] - entry[j]) / ad[i]
            cum = np.nan_to_num(cum, nan=0.0)
            inc = np.r_[np.diff(np.r_[0.0, cum]), y[i] - (cum[-1] if len(cum) else 0.0)]
            di = np.searchsorted(days, mk["day"][k0:k1 + 1])
            okd = (di < len(days)) & (days[np.clip(di, 0, len(days) - 1)] == mk["day"][k0:k1 + 1])
            np.add.at(pnl, di[okd], inc[okd])
    return taken, pd.Series(pnl, index=pd.DatetimeIndex(days))


def sharpe(x):
    sd = x.std()
    return float(x.mean() / sd * np.sqrt(260)) if sd > 0 else np.nan


def month_groups(daily):
    mo = daily.index.to_period("M").to_numpy()
    um = np.unique(mo)
    return [np.flatnonzero(mo == m) for m in um]


def boot_sharpe(series_list, rng, fn, draws=DRAWS, q=Q):
    """Month-block bootstrap; series share the same resampled months (paired)."""
    g = month_groups(series_list[0])
    arrs = [s.to_numpy() for s in series_list]
    vals = []
    for _ in range(draws):
        ix = np.concatenate([g[k] for k in rng.integers(0, len(g), len(g))])
        vals.append(fn(*[a[ix] for a in arrs]))
    vals = np.array([v for v in vals if np.isfinite(v)])
    return [round(float(np.percentile(vals, q[0])), 3), round(float(np.percentile(vals, q[1])), 3)]


def trade_ci(R, taken, y, rng, q=(2.5, 97.5), draws=1000):
    mo = R["t"].to_numpy()[taken].astype("datetime64[M]")
    ys = y[taken]
    um = np.unique(mo)
    g = {m: np.flatnonzero(mo == m) for m in um}
    vals = [ys[np.concatenate([g[m] for m in rng.choice(um, len(um))])].mean() for _ in range(draws)]
    return [round(float(np.percentile(vals, q[0])), 4), round(float(np.percentile(vals, q[1])), 4)]


def stats(c, R, taken, daily, y, rng):
    t, pair, fam, d = (R[k].to_numpy()[taken] for k in ("t", "pair", "fam", "d"))
    ys = y[taken]
    mo_all = np.sort(np.unique(c["month"][scored_mask(c["t"], c["pair"])]))
    mid = pd.Period(str(mo_all[len(mo_all) // 2])[:7], "M")
    dm = daily.index.to_period("M")
    halves_daily = [daily[dm < mid], daily[dm >= mid]]
    tm = pd.DatetimeIndex(t).to_period("M")
    yr = pd.DatetimeIndex(t).year.to_numpy()
    n_years = (T_END - D0) / np.timedelta64(1, "D") / 365.25
    by_pair = {p: [int((pair == p).sum()), round(float(ys[pair == p].mean()), 4) if (pair == p).any() else None] for p in PAIRS}
    big = {p: v for p, v in by_pair.items() if v[0] >= MIN_PAIR_TRADES}
    period = lambda a, b: (yr >= a) & (yr <= b)
    dyr = daily.index.year
    out = {"n": int(len(taken)), "per_year": round(len(taken) / n_years, 1),
           "sharpe": round(sharpe(daily.to_numpy()), 3), "sharpe_ci": boot_sharpe([daily], rng, sharpe),
           "sharpe_halves": [round(sharpe(h.to_numpy()), 3) for h in halves_daily],
           "halves_n": [int((tm < mid).sum()), int((tm >= mid).sum())],
           "trade_mean": round(float(ys.mean()), 4), "trade_ci95": trade_ci(R, taken, y, rng),
           "pairs_big": len(big), "pairs_big_positive": sum(v[1] > 0 for v in big.values()), "by_pair": by_pair,
           "by_year": {int(k): [int((yr == k).sum()), round(float(ys[yr == k].mean()), 4), round(float(daily[dyr == k].sum()), 2)]
                       for k in np.unique(yr)},
           "by_period": {f"{a}-{b}": {"trades": int(period(a, b).sum()),
                                     "trade_mean": round(float(ys[period(a, b)].mean()), 4) if period(a, b).any() else None,
                                     "sharpe": round(sharpe(daily[(dyr >= a) & (dyr <= b)].to_numpy()), 3)}
                         for a, b in ((2010, 2014), (2015, 2019), (2020, 2024))},
           "mix": {f"{'TF' if f else 'MR'}{'+' if s == 1 else '-'}": int(((fam == f) & (d == s)).sum()) for f in (1, 0) for s in (1, -1)},
           "cost": {"spread_slip": round(float(R["cost"].to_numpy()[taken].mean()), 4),
                    "financing": round(float(R["fin"].to_numpy()[taken].mean()), 4)},
           "total_R": round(float(daily.sum()), 1)}
    return out


def criteria(st, paired_ci):
    return {"C1": bool(st["sharpe"] > 0 and st["sharpe_ci"][0] > 0),
            "C3": bool(all(h > 0 for h in st["sharpe_halves"]) and st["pairs_big"] > 0
                       and st["pairs_big_positive"] >= 2 / 3 * st["pairs_big"]),
            "C5": bool(st["per_year"] >= 250 and min(st["halves_n"]) >= 300),
            "C7": bool(paired_ci[0] > 0)}


# ---------------------------------------------------------------- commands

def fit(arm, config="central"):
    c = load_cache()
    R = option_table(c, config)
    y = R["y"].to_numpy()
    score = wf(features(c, R), y, R, arm)
    OUT.mkdir(parents=True, exist_ok=True)
    np.save(OUT / f"score_{arm}_{config}.npy", score)
    sc = np.isfinite(score) & scored_mask(R["t"].to_numpy(), R["pair"].to_numpy())
    f = R["fam"].to_numpy()
    print(f"{arm} {config}: rows {len(R)} rho all {rho(score[sc], y[sc]):+.4f} TF {rho(score[sc & (f == 1)], y[sc & (f == 1)]):+.4f} "
          f"MR {rho(score[sc & (f == 0)], y[sc & (f == 0)]):+.4f}", flush=True)


def evaluate():
    c = load_cache()
    R = option_table(c)
    y = R["y"].to_numpy()
    M = load_marks()
    rng = np.random.default_rng(SEED)
    sc_rows = scored_mask(R["t"].to_numpy(), R["pair"].to_numpy()) & (R["t"].to_numpy() >= D0)
    f = R["fam"].to_numpy()
    rep = {"study": "s04i stage 1 (D-022, D-022a, D-022b)", "rows": int(len(R)), "rho_req": {}}
    for fam, m in (("TF", f == 1), ("MR", f == 0), ("all", np.ones(len(f), bool))):
        mm = sc_rows & m
        rep["rho_req"][fam] = round(float(-y[mm].mean() / (1.4 * y[mm].std())), 4)
    res = {}
    for name, picks in baselines(c, R).items():
        taken, daily = portfolio(R, picks, y, M)
        res[name] = {"taken": taken, "daily": daily, "stats": stats(c, R, taken, daily, y, rng)}
    best_b = max(("B1", "B2"), key=lambda b: res[b]["stats"]["sharpe"])
    for arm in ARMS:
        score = np.load(OUT / f"score_{arm}_central.npy")
        taken, daily = portfolio(R, gate_pick(R, score), y, M)
        st = stats(c, R, taken, daily, y, rng)
        ok = np.isfinite(score) & sc_rows
        st["rho"] = {"all": round(rho(score[ok], y[ok]), 4), "TF": round(rho(score[ok & (f == 1)], y[ok & (f == 1)]), 4),
                     "MR": round(rho(score[ok & (f == 0)], y[ok & (f == 0)]), 4)}
        paired = boot_sharpe([daily, res[best_b]["daily"]], rng, lambda a, b: sharpe(a) - sharpe(b))
        st["vs_best_baseline"] = {"baseline": best_b, "sharpe_diff": round(st["sharpe"] - res[best_b]["stats"]["sharpe"], 3),
                                  "paired_ci": paired}
        st["criteria"] = criteria(st, paired)
        res[arm] = {"taken": taken, "daily": daily, "stats": st}
    for k, v in res.items():
        s = v["stats"]
        print(f"{k}: trades {s['n']} ({s['per_year']}/yr) Sharpe {s['sharpe']:+.3f} ci {s['sharpe_ci']} halves {s['sharpe_halves']} "
              f"trade {s['trade_mean']:+.4f} ci95 {s['trade_ci95']} pairs+ {s['pairs_big_positive']}/{s['pairs_big']} "
              f"mix {s['mix']} periods {s['by_period']}" + (f" rho {s['rho']} vs {s['vs_best_baseline']} {s['criteria']}" if k in ARMS else ""),
              flush=True)
        v["daily"].to_csv(OUT / f"daily_{k}.csv")
    rep.update({k: v["stats"] for k, v in res.items()})
    rep["pass_first4"] = [a for a in ARMS if all(res[a]["stats"]["criteria"].values())]
    (OUT / "evaluate.json").write_text(json.dumps(rep, indent=2, default=str))
    print("rho_req", rep["rho_req"], "| arms passing C1, C3, C5, C7:", rep["pass_first4"])


def labels(part, nparts):
    names = list(NEIGHBOURS)
    for k in range(part, len(names), nparts):
        name = names[k]
        cfg = {**CENTRAL, **NEIGHBOURS[name]}
        for p in PAIRS:
            bid, ask = load_stitched(p)[:2]
            r = simulate(bid, ask, cfg)
            np.savez_compressed(OUT / f"labels_{name}_{p}.npz", t=r["t"], ad=r["ad"],
                                **{f"{o}_{q}": v for o in ("TF+", "TF-", "MR+", "MR-") for q, v in r[o].items()})
        print(f"labels {name} done", flush=True)


def neighbours(arm):
    c = load_cache()
    M = load_marks()
    out = {}
    for name in NEIGHBOURS:
        R = option_table(c, name)
        y = R["y"].to_numpy()
        score = wf(features(c, R), y, R, arm)
        taken, daily = portfolio(R, gate_pick(R, score), y, M)
        out[name] = {"sharpe": round(sharpe(daily.to_numpy()), 3), "trades": int(len(taken)), "trade_mean": round(float(y[taken].mean()), 4)}
        print(f"{arm} {name}: {out[name]}", flush=True)
    (OUT / f"neighbours_{arm}.json").write_text(json.dumps(out, indent=2))


def null(arm, part, nparts):
    c = load_cache()
    R = option_table(c)
    y = R["y"].to_numpy()
    X = features(c, R)
    M = load_marks()
    perm = np.random.default_rng(SEED + 1 + part)
    out = []
    for k in range(part, N_NULL, nparts):
        score = wf(X, y, R, arm, shuffle=perm)
        taken, daily = portfolio(R, gate_pick(R, score), y, M)
        out.append({"trade_mean": float(y[taken].mean()) if len(taken) else None, "sharpe": sharpe(daily.to_numpy())})
        print(f"null {arm} {k}: {out[-1]}", flush=True)
    (OUT / f"null_{arm}_{part}.json").write_text(json.dumps(out))


def pc(arm):
    c = load_cache()
    R = option_table(c)
    y = R["y"].to_numpy()
    M = load_marks()
    sc = scored_mask(R["t"].to_numpy(), R["pair"].to_numpy()) & (R["t"].to_numpy() >= D0)
    req = float(-y[sc].mean() / (1.4 * y[sc].std()))
    sgn = np.random.default_rng(SEED).standard_normal(R["dec"].max() + 1)[R["dec"].to_numpy()] * R["d"].to_numpy()
    lo_, hi_ = 0.0, 3.0
    for _ in range(40):
        lam = (lo_ + hi_) / 2
        lo_, hi_ = (lam, hi_) if rho(sgn[sc], (y + lam * sgn)[sc]) < req else (lo_, lam)
    ypc = y + lam * sgn
    score = wf(features(c, R, sgn), ypc, R, arm)
    taken, daily = portfolio(R, gate_pick(R, score), ypc, M)
    base = json.loads((OUT / "evaluate.json").read_text())[arm]["trade_mean"]
    ci = trade_ci(R, taken, ypc, np.random.default_rng(SEED))
    res = {"rho_req": round(req, 4), "planted_rho": round(rho(sgn[sc], ypc[sc]), 4), "lambda": round(lam, 4),
           "trade_mean": round(float(ypc[taken].mean()), 4), "ci95": ci, "unplanted_trade_mean": base,
           "sharpe": round(sharpe(daily.to_numpy()), 3), "detected": bool(ci[0] > base)}
    (OUT / f"pc_{arm}.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res))


def verdict():
    rep = json.loads((OUT / "evaluate.json").read_text())
    res = {}
    for arm in ARMS:
        cr = dict(rep[arm]["criteria"])
        nulls = sum((json.loads(f.read_text()) for f in sorted(OUT.glob(f"null_{arm}_*.json"))), [])
        cr["C2"] = bool(rep[arm]["trade_mean"] > np.percentile([n["trade_mean"] for n in nulls if n["trade_mean"] is not None], 95)) \
            if nulls else None
        p = OUT / f"pc_{arm}.json"
        cr["C4"] = json.loads(p.read_text())["detected"] if p.exists() else None
        p = OUT / f"neighbours_{arm}.json"
        cr["C6"] = bool(sum(v["sharpe"] > 0 for v in json.loads(p.read_text()).values()) >= 6) if p.exists() else None
        res[arm] = {"criteria": cr, "passes": bool(all(v is True for v in cr.values()))}
    rep["tests"] = res
    rep["verdict"] = ("arms passing C1-C7: " + ", ".join(a for a in ARMS if res[a]["passes"])) if any(
        res[a]["passes"] for a in ARMS) else ("no arm passes C1, C3, C5 and C7; null, control and neighbours not run"
                                             if not rep["pass_first4"] else "no arm passes all criteria")
    (OUT / "verdict.json").write_text(json.dumps(rep, indent=2, default=str))
    print(json.dumps({"tests": res, "verdict": rep["verdict"]}, indent=1))


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    {"marks": lambda: marks(), "fit": lambda: fit(*args), "evaluate": lambda: evaluate(),
     "labels": lambda: labels(int(args[0]), int(args[1])), "neighbours": lambda: neighbours(args[0]),
     "null": lambda: null(args[0], int(args[1]), int(args[2])), "pc": lambda: pc(args[0]), "verdict": lambda: verdict()}[cmd]()
