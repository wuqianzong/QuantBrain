"""s03 stop test (decision D-010): can a gate select profitable F0 fades? Development data only.

Run:  OMP_NUM_THREADS=2 python -m research.p5_ml.s03_stop_test
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import spearmanr
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from quantbrain.market.indicators import atr, bollinger_bands, rsi, sma
from research.p5_ml.s01_fade_final_round import FOLDERS, aggregate, arr, read_m15, start_time
from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development

OUT = ART / "p5_ml/s03_stop_test"
H = 48
SEED = 42
MIDPOINT = "2019-09"
EMBARGO = timedelta(hours=72)
FEATURES = ["hour", "dow", "atr_pct", "overshoot", "bandwidth", "range_atr", "body_ratio", "sma_dist",
            "sma_slope", "ret24", "since_last", "spread_atr", "rsi_signed"]
CATEGORICAL = ["hour", "dow"]
UTC = timezone.utc
FOLDS = [(datetime(y, 1, 1, tzinfo=UTC), datetime(y + 1, 1, 1, tzinfo=UTC)) for y in range(2017, 2024)]
FOLDS.append((datetime(2024, 1, 1, tzinfo=UTC), TEST_START))
N_PERM = 20
SELECT_Q = 80


def gbm():
    return HistGradientBoostingRegressor(max_depth=3, learning_rate=0.05, max_iter=200, min_samples_leaf=200,
                                         l2_regularization=1.0, random_state=SEED)


def ridge():
    num = [f for f in FEATURES if f not in CATEGORICAL]
    ct = ColumnTransformer([("cat", OneHotEncoder(handle_unknown="ignore"), [FEATURES.index(c) for c in CATEGORICAL]),
                            ("num", StandardScaler(), [FEATURES.index(c) for c in num])])
    return make_pipeline(ct, Ridge(alpha=1.0))


def analyse(pair, bid_m15, ask_m15):
    bid, ask = aggregate(bid_m15, 60), aggregate(ask_m15, 60)
    step = timedelta(hours=1)
    keys = [k for k in sorted(set(bid) & set(ask)) if start_time(k) + step <= TEST_START]
    require_bars_before_test(start_time(k) + step for k in keys)
    n = len(keys)
    bo, bh, bl, bc = np.array([bid[k] for k in keys]).T
    ao, ah, al, ac = np.array([ask[k] for k in keys]).T
    up, _, lo = (arr(x) for x in bollinger_bands(list(bc), 20, 2.0))
    a14 = arr(atr(list(bh), list(bl), list(bc), 14))
    s100 = arr(sma(list(bc), 100))
    r14 = arr(rsi(list(bc), 14))
    ok = np.isfinite(a14) & (a14 > 0) & np.isfinite(up) & np.isfinite(s100)   # same event set as D-008
    atr_pct = np.full(n, np.nan)
    atr_pct[500:] = (sliding_window_view(a14, 500)[:-1] < a14[500:, None]).mean(1)

    rows = []
    last = {1: -10**9, -1: -10**9}
    for i in range(n - H):
        if not ok[i]:
            continue
        if bo[i] < up[i] and bc[i] > up[i]:
            b = 1
        elif bo[i] > lo[i] and bc[i] < lo[i]:
            b = -1
        else:
            continue
        d, e, u = -b, i + 1, a14[i]
        since = min(i - last[b], 48)
        last[b] = i
        entry = ao[e] if d == 1 else bo[e]
        net = [((bc[e + h - 1] - entry) if d == 1 else (entry - ac[e + h - 1])) / u for h in (12, 24)]
        rng_ = bh[i] - bl[i]
        t = start_time(keys[i])
        rows.append({
            "pair": pair, "time": t + step, "month": keys[i][:7],
            "label_end": start_time(keys[e + 23]) + step,
            "y12": net[0], "y24": net[1],
            "hour": t.hour, "dow": t.weekday(), "atr_pct": atr_pct[i],
            "overshoot": ((bc[i] - up[i]) if b == 1 else (lo[i] - bc[i])) / u,
            "bandwidth": (up[i] - lo[i]) / u, "range_atr": rng_ / u,
            "body_ratio": abs(bc[i] - bo[i]) / rng_ if rng_ > 0 else 0.0,
            "sma_dist": d * (bc[i] - s100[i]) / u,
            "sma_slope": d * (s100[i] - s100[i - 24]) / u if np.isfinite(s100[i - 24]) else np.nan,
            "ret24": b * (bc[i] - bc[i - 24]) / u,
            "since_last": since, "spread_atr": (ac[i] - bc[i]) / u,
            "rsi_signed": (r14[i] - 50) if d == 1 else (50 - r14[i]),
        })
    require_development([r["time"] - step for r in rows], [r["label_end"] for r in rows])
    return rows


def block_ci(values, months, stat, rng, draws=2000):
    um = np.unique(months)
    groups = {m: np.flatnonzero(months == m) for m in um}
    out = [stat(np.concatenate([groups[m] for m in rng.choice(um, len(um))])) for _ in range(draws)]
    return [round(float(np.percentile(out, 2.5)), 4), round(float(np.percentile(out, 97.5)), 4)]


def walk_forward(X, y_train, times, label_end, make_model, shuffle_rng=None):
    """Out-of-fold predictions and a per-event 'selected' flag (threshold from training predictions)."""
    pred = np.full(len(X), np.nan)
    sel = np.zeros(len(X), bool)
    models = []
    for start, end in FOLDS:
        tr = label_end <= start - EMBARGO
        te = (times >= start) & (times < end)
        yt = y_train[tr].copy()
        if shuffle_rng is not None:
            shuffle_rng.shuffle(yt)
        model = make_model().fit(X[tr], yt)
        thr = np.percentile(model.predict(X[tr]), SELECT_Q)
        pred[te] = model.predict(X[te])
        sel[te] = pred[te] >= thr
        models.append((model, te))
    return pred, sel, models


def evaluate(pred, sel, y, months, pairs, rng, oof):
    m = oof
    s = sel & m
    ys, ms = y[s], months[s]
    res = {"selected": int(s.sum()), "share_selected": round(float(s.sum() / m.sum()), 3),
           "all_oof_mean_R": round(float(y[m].mean()), 4),
           "selected_mean_R": round(float(ys.mean()), 4) if s.any() else None,
           "selected_ci95": block_ci(ys, ms, lambda ix: ys[ix].mean(), rng) if s.sum() > 50 else None}
    yo, po, mo = y[m], pred[m], months[m]
    res["spearman"] = round(float(spearmanr(po, yo).statistic), 4)
    res["spearman_ci95"] = block_ci(yo, mo, lambda ix: spearmanr(po[ix], yo[ix]).statistic, rng, draws=500)
    q = np.digitize(po, np.percentile(po, (20, 40, 60, 80)))
    res["mean_R_by_pred_quintile"] = [round(float(yo[q == k].mean()), 4) for k in range(5)]
    res["selected_by_pair"] = {p: round(float(y[s & (pairs == p)].mean()), 4) if (s & (pairs == p)).any() else None
                               for p in FOLDERS}
    res["selected_halves"] = [round(float(ys[ms < MIDPOINT].mean()), 4), round(float(ys[ms >= MIDPOINT].mean()), 4)]
    years = np.array([x[:4] for x in ms])
    res["selected_by_year"] = {yr: [int((years == yr).sum()), round(float(ys[years == yr].mean()), 4)] for yr in sorted(set(years))}
    return res


def main() -> None:
    rng = np.random.default_rng(SEED)
    inputs = {p: {s: sha(ART / f / f"raw/m15_{s}.csv.gz") for s in ("bid", "ask")} for p, f in FOLDERS.items()}
    rows = []
    for p, f in FOLDERS.items():
        rows += analyse(p, read_m15(ART / f / "raw/m15_bid.csv.gz"), read_m15(ART / f / "raw/m15_ask.csv.gz"))
    X = np.array([[r[k] for k in FEATURES] for r in rows], dtype=float)
    times = np.array([r["time"] for r in rows])
    label_end = np.array([r["label_end"] for r in rows])
    months = np.array([r["month"] for r in rows])
    pairs = np.array([r["pair"] for r in rows])
    Y = {h: np.array([r[f"y{h}"] for r in rows]) for h in (12, 24)}
    oof = (times >= FOLDS[0][0]) & (times < TEST_START)
    Xr = np.nan_to_num(X, nan=0.0)   # ridge cannot take NaN (early sma_slope / atr_pct); gbm uses X

    report = {"study": "s03_stop_test (D-010)", "test_start": TEST_START.isoformat(), "seed": SEED, "inputs": inputs,
              "events": len(rows), "oof_events": int(oof.sum()), "features": FEATURES, "results": {}}
    store = {}
    for h in (12, 24):
        yclip = np.clip(Y[h], -5, 5)
        for name, make, XX in (("G", gbm, X), ("L", ridge, Xr)):
            pred, sel, models = walk_forward(XX, yclip, times, label_end, make)
            report["results"][f"{name}_h{h}"] = evaluate(pred, sel, Y[h], months, pairs, rng, oof)
            store[(name, h)] = (pred, sel, models)
            print(f"{name} h{h}: {report['results'][f'{name}_h{h}']['selected_mean_R']} "
                  f"CI {report['results'][f'{name}_h{h}']['selected_ci95']} rho {report['results'][f'{name}_h{h}']['spearman']}", flush=True)

    # shuffled-label null for G, 12 bars
    perm_rng = np.random.default_rng(SEED + 1)
    null_sel, null_rho = [], []
    y12c = np.clip(Y[12], -5, 5)
    for k in range(N_PERM):
        pred, sel, _ = walk_forward(X, y12c, times, label_end, gbm, shuffle_rng=perm_rng)
        s = sel & oof
        null_sel.append(float(Y[12][s].mean()) if s.any() else np.nan)
        null_rho.append(float(spearmanr(pred[oof], Y[12][oof]).statistic))
        print(f"  null {k + 1}/{N_PERM}: selected {null_sel[-1]:+.4f} rho {null_rho[-1]:+.4f}", flush=True)
    null = {"selected_mean_R": [round(v, 4) for v in null_sel], "p95_selected": round(float(np.nanpercentile(null_sel, 95)), 4),
            "rho": [round(v, 4) for v in null_rho], "p95_rho": round(float(np.percentile(null_rho, 95)), 4)}
    report["null_G_h12"] = null

    # permutation importance (descriptive): drop in OOF Spearman when one feature is shuffled
    pred0, _, models = store[("G", 12)]
    base = spearmanr(pred0[oof], Y[12][oof]).statistic
    imp = {}
    for j, f in enumerate(FEATURES):
        drops = []
        for _ in range(3):
            pj = pred0.copy()
            for model, te in models:
                Xp = X[te].copy()
                Xp[:, j] = rng.permutation(Xp[:, j])
                pj[te] = model.predict(Xp)
            drops.append(base - spearmanr(pj[oof], Y[12][oof]).statistic)
        imp[f] = round(float(np.mean(drops)), 4)
    report["importance_G_h12_spearman_drop"] = dict(sorted(imp.items(), key=lambda kv: -kv[1]))

    g = report["results"]["G_h12"]
    crit = {
        "P1_selected_positive_ci_excludes_0": bool(g["selected_mean_R"] > 0 and g["selected_ci95"][0] > 0),
        "P2_beats_null_p95": bool(g["selected_mean_R"] > null["p95_selected"]),
        "P3_pairs_5_of_7_and_both_halves": bool(sum((v or 0) > 0 for v in g["selected_by_pair"].values()) >= 5
                                                and all(v > 0 for v in g["selected_halves"])),
        "P4_spearman_ci_excludes_0": bool(g["spearman"] > 0 and g["spearman_ci95"][0] > 0),
    }
    if all(crit.values()):
        verdict = "gate viable"
    elif crit["P2_beats_null_p95"] and crit["P4_spearman_ci_excludes_0"]:
        verdict = "signal, but below cost"
    else:
        verdict = "no learnable signal"
    report["criteria"], report["verdict"] = crit, verdict
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, default=str))

    print(f"\nF0 events {len(rows)}, out-of-fold (2017-01 .. 2024-05) {int(oof.sum())}")
    for key, r in report["results"].items():
        print(f"\n{key}: all OOF mean R {r['all_oof_mean_R']:+.4f}; selected {r['selected']} ({r['share_selected']:.0%}) "
              f"mean R {r['selected_mean_R']:+.4f} CI {r['selected_ci95']}")
        print(f"   spearman {r['spearman']:+.4f} CI {r['spearman_ci95']}  quintiles {r['mean_R_by_pred_quintile']}")
        print(f"   halves {r['selected_halves']}  pairs {r['selected_by_pair']}")
        print(f"   years {r['selected_by_year']}")
    print(f"\nnull (shuffled labels, G h12): selected p95 {null['p95_selected']:+.4f}, rho p95 {null['p95_rho']:+.4f}")
    print(f"importance (spearman drop): {report['importance_G_h12_spearman_drop']}")
    print(f"criteria: {crit}\nVERDICT: {verdict}\nsaved to {OUT}")


if __name__ == "__main__":
    main()
