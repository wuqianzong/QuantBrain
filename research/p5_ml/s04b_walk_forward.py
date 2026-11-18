"""s04b walk-forward verdict test for the P5 trigger (decision D-015 s04b). Development data only.

Run:  OMP_NUM_THREADS=2 python -m research.p5_ml.s04b_walk_forward
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from quantbrain.market.indicators import atr
from research.p5_ml.s01_fade_final_round import FOLDERS, aggregate, arr, read_m15
from research.p5_ml.s01_replication import ART
from research.p5_ml.s03_stop_test import EMBARGO, FEATURES as BASE13, FOLDS, analyse as base_analyse
from research.p5_ml.split import TEST_START, require_development

OUT = ART / "p5_ml/s04b_walk_forward"
SEED = 42
N_PERM = 20
SELECT_Q = 80
MIDPOINT = "2019-09"
TARGET_RHO = 0.035
GB = dict(max_depth=3, learning_rate=0.05, max_iter=200, min_samples_leaf=200, l2_regularization=1.0, random_state=SEED)


def to_np(ts):
    return np.array(pd.to_datetime(pd.Series(ts), utc=True).dt.tz_convert(None).to_numpy())


def labels_for(pair, folder, events):
    bid, ask = aggregate(read_m15(ART / folder / "raw/m15_bid.csv.gz"), 60), aggregate(read_m15(ART / folder / "raw/m15_ask.csv.gz"), 60)
    keys = sorted(set(bid) & set(ask))
    pos = {k: i for i, k in enumerate(keys)}
    bo, bh, bl, bc = np.array([bid[k] for k in keys]).T
    ao, ah, al, ac = np.array([ask[k] for k in keys]).T
    a14 = arr(atr(list(bh), list(bl), list(bc), 14))
    out = []
    for t, b in zip(events["t"], events["b"]):
        i = pos.get((t - pd.Timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"))
        if i is None or i + 48 >= len(keys):
            out.append((np.nan, np.nan, np.nan, pd.NaT)); continue
        e, u, d = i + 1, a14[i], -b
        entry = ao[e] if d == 1 else bo[e]
        y12 = ((bc[e + 11] - entry) if d == 1 else (entry - ac[e + 11])) / u
        ent = ao[e] if b == 1 else bo[e]
        tp, sl = ent + 2.0 * u * b, ent - 1.5 * u * b
        lab, R = 0, None
        for k in range(e, e + 48):
            if b == 1:
                if bl[k] <= sl: R = -1.5; break
                if bh[k] >= tp: lab, R = 1, 2.0; break
            else:
                if ah[k] >= sl: R = -1.5; break
                if al[k] <= tp: lab, R = 1, 2.0; break
        if R is None:
            R = ((bc[e + 47] - ent) if b == 1 else (ent - ac[e + 47])) / u
        end48 = pd.Timestamp(keys[e + 47] + ":00", tz="UTC") + pd.Timedelta(hours=1)
        out.append((y12, lab, R, end48))
    return pd.DataFrame(out, columns=["y12", "trend_label", "trend_R", "label_end48"], index=events.index)


def walk_forward(X, y, times, label_end, make, classifier=False, shuffle_rng=None):
    pred = np.full(len(X), np.nan)
    sel = np.zeros(len(X), bool)
    for start, end in FOLDS:
        s, e = np.datetime64(start.replace(tzinfo=None)), np.datetime64(end.replace(tzinfo=None))
        tr = label_end <= s - np.timedelta64(int(EMBARGO.total_seconds()), "s")
        te = (times >= s) & (times < e)
        yt = y[tr].copy()
        if shuffle_rng is not None:
            shuffle_rng.shuffle(yt)
        model = make().fit(X[tr], yt)
        f = (lambda Z: model.predict_proba(Z)[:, 1]) if classifier else model.predict
        thr = np.percentile(f(X[tr]), SELECT_Q)
        pred[te] = f(X[te])
        sel[te] = pred[te] >= thr
    return pred, sel


def block_ci(fn, months, rng, draws=1000):
    um = np.unique(months)
    groups = {m: np.flatnonzero(months == m) for m in um}
    vals = [fn(np.concatenate([groups[m] for m in rng.choice(um, len(um))])) for _ in range(draws)]
    vals = [v for v in vals if np.isfinite(v)]
    return [round(float(np.percentile(vals, 2.5)), 4), round(float(np.percentile(vals, 97.5)), 4)]


def evaluate(pred, sel, value, months, pairs, oof, rng, binary=None):
    s = sel & oof
    vs, ms = value[s], months[s]
    po, vo, mo = pred[oof], value[oof], months[oof]
    q = np.digitize(po, np.percentile(po, (20, 40, 60, 80)))
    res = {"selected": int(s.sum()), "share": round(float(s.sum() / oof.sum()), 3),
           "all_oof_mean": round(float(vo.mean()), 4), "selected_mean": round(float(vs.mean()), 4),
           "selected_ci95": block_ci(lambda ix: vs[ix].mean(), ms, rng),
           "spearman": round(float(spearmanr(po, vo).statistic), 4),
           "spearman_ci95": block_ci(lambda ix: spearmanr(po[ix], vo[ix]).statistic, mo, rng, draws=500),
           "by_quintile": [round(float(vo[q == k].mean()), 4) for k in range(5)],
           "by_pair": {p: round(float(value[s & (pairs == p)].mean()), 4) for p in FOLDERS},
           "halves": [round(float(vs[ms < MIDPOINT].mean()), 4), round(float(vs[ms >= MIDPOINT].mean()), 4)]}
    if binary is not None:
        res["auc"] = round(float(roc_auc_score(binary[oof], po)), 4)
    return res


def main() -> None:
    rng = np.random.default_rng(SEED)
    feats = pd.read_csv(ART / "p5_ml/s04_p5_features/features.csv.gz")
    feats["t"] = pd.to_datetime(feats["t"], utc=True)
    F22 = [c for c in feats.columns if c not in ("pair", "t", "month", "b", "label_end")]
    parts = []
    for p, f in FOLDERS.items():
        ev = feats[feats["pair"] == p].copy()
        ev = ev.join(labels_for(p, f, ev))
        base = pd.DataFrame(base_analyse(p, read_m15(ART / f / "raw/m15_bid.csv.gz"), read_m15(ART / f / "raw/m15_ask.csv.gz")))
        base["t"] = pd.to_datetime(base["time"], utc=True)
        ev = ev.merge(base[["t"] + BASE13].rename(columns={c: f"base_{c}" for c in BASE13}), on="t", how="left")
        parts.append(ev)
        print(f"{p}: {len(ev)} events labelled", flush=True)
    df = pd.concat(parts, ignore_index=True).dropna(subset=["y12", "trend_R"])
    require_development(list(df["t"] - pd.Timedelta(hours=1)), list(df["label_end48"]))
    times, months, pairs = to_np(df["t"]), df["month"].to_numpy(), df["pair"].to_numpy()
    le24, le48 = to_np(df["label_end"]), to_np(df["label_end48"])
    first = np.datetime64(FOLDS[0][0].replace(tzinfo=None))
    oof = (times >= first) & (times < np.datetime64(TEST_START.replace(tzinfo=None)))
    X22 = df[F22].to_numpy(float)
    X35 = df[F22 + [f"base_{c}" for c in BASE13]].to_numpy(float)
    y = df["y12"].to_numpy(); yc = np.clip(y, -5, 5)
    G = lambda: HistGradientBoostingRegressor(**GB)
    L = lambda: make_pipeline(StandardScaler(), Ridge(alpha=1.0))
    Xr = np.nan_to_num(X22, nan=0.0)

    report = {"study": "s04b_walk_forward (D-015)", "events": int(len(df)), "oof_events": int(oof.sum()), "features": F22, "results": {}}
    for name, X, make in (("G22_primary", X22, G), ("L22_primary", Xr, L), ("G35_primary", X35, G)):
        pred, sel = walk_forward(X, yc, times, le24, make)
        report["results"][name] = evaluate(pred, sel, y, months, pairs, oof, rng)
        print(f"{name}: {report['results'][name]['selected_mean']} rho {report['results'][name]['spearman']}", flush=True)
    yb, tR = df["trend_label"].to_numpy(int), df["trend_R"].to_numpy()
    pred, sel = walk_forward(X22, yb, times, le48, lambda: HistGradientBoostingClassifier(**GB), classifier=True)
    report["results"]["G22_original_label"] = evaluate(pred, sel, tR, months, pairs, oof, rng, binary=yb)
    report["original_label_base_rate"] = round(float(yb.mean()), 4)
    print(f"original label: AUC {report['results']['G22_original_label']['auc']}", flush=True)

    # null
    perm = np.random.default_rng(SEED + 1)
    null_sel, null_rho = [], []
    for k in range(N_PERM):
        pred, sel = walk_forward(X22, yc, times, le24, G, shuffle_rng=perm)
        null_sel.append(float(y[sel & oof].mean())); null_rho.append(float(spearmanr(pred[oof], y[oof]).statistic))
    report["null"] = {"selected": [round(v, 4) for v in null_sel], "p95_selected": round(float(np.percentile(null_sel, 95)), 4),
                      "p95_rho": round(float(np.percentile(null_rho, 95)), 4)}
    print(f"null p95 selected {report['null']['p95_selected']}", flush=True)

    # positive control
    s = np.random.default_rng(SEED).standard_normal(len(y))
    lo_, hi_ = 0.0, 2.0
    for _ in range(40):
        lam = (lo_ + hi_) / 2
        r = spearmanr(s, y + lam * s).statistic
        lo_, hi_ = (lam, hi_) if r < TARGET_RHO else (lo_, lam)
    ypc = y + lam * s
    pred, sel = walk_forward(np.c_[X22, s], np.clip(ypc, -5, 5), times, le24, G)
    pc = evaluate(pred, sel, ypc, months, pairs, oof, rng)
    pc["lambda"], pc["planted_rho_all"] = round(float(lam), 4), round(float(spearmanr(s, ypc).statistic), 4)
    pc["detected"] = bool(pc["spearman_ci95"][0] > 0 and pc["selected_mean"] > report["results"]["G22_primary"]["selected_mean"])
    report["positive_control"] = pc

    g = report["results"]["G22_primary"]
    crit = {"P1_selected_positive_ci": bool(g["selected_mean"] > 0 and g["selected_ci95"][0] > 0),
            "P2_beats_null_p95": bool(g["selected_mean"] > report["null"]["p95_selected"]),
            "P3_pairs_5_of_7_and_halves": bool(sum(v > 0 for v in g["by_pair"].values()) >= 5 and all(h > 0 for h in g["halves"])),
            "P4_spearman_ci": bool(g["spearman"] > 0 and g["spearman_ci95"][0] > 0),
            "P5_positive_control_detected": pc["detected"]}
    if not crit["P5_positive_control_detected"]:
        verdict = "inconclusive (underpowered)"
    elif all(crit.values()):
        verdict = "P5 trigger alive"
    else:
        verdict = "trigger retired" + (" (features carry signal below cost)" if crit["P2_beats_null_p95"] and crit["P4_spearman_ci"] else "")
    report["criteria"], report["verdict"] = crit, verdict
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, default=str))

    print(f"\n{len(df)} events, out-of-fold {int(oof.sum())}")
    for k, r in report["results"].items():
        print(f"\n{k}: all {r['all_oof_mean']:+.4f}  selected {r['selected']} mean {r['selected_mean']:+.4f} CI {r['selected_ci95']}"
              f"  rho {r['spearman']:+.4f} CI {r['spearman_ci95']}" + (f"  AUC {r['auc']}" if "auc" in r else ""))
        print(f"   quintiles {r['by_quintile']}  halves {r['halves']}\n   pairs {r['by_pair']}")
    print(f"\nnull: p95 selected {report['null']['p95_selected']:+.4f}  p95 rho {report['null']['p95_rho']:+.4f}")
    print(f"positive control (lambda {pc['lambda']}, planted rho {pc['planted_rho_all']}): rho {pc['spearman']:+.4f} CI {pc['spearman_ci95']} "
          f"selected {pc['selected_mean']:+.4f} -> detected {pc['detected']}")
    print(f"original label base rate {report['original_label_base_rate']}")
    print(f"criteria {crit}\nVERDICT: {verdict}\nsaved to {OUT}")


if __name__ == "__main__":
    main()
