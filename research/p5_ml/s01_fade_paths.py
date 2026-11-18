"""s01 post-trigger path study (decision D-009). Development data only, descriptive.

What does price do after the frozen F0 fade trigger: revert, continue, or chop?
Is the edge decay consistent with crowding?

Run:  python -m research.p5_ml.s01_fade_paths
"""

from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score

from quantbrain.market.indicators import atr, bollinger_bands, sma
from research.p5_ml.s01_fade_final_round import FOLDERS, aggregate, arr, read_m15, start_time
from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development

OUT = ART / "p5_ml/s01_fade_paths"
H = 48
SEED = 42
MIDPOINT = "2019-09"
FAV, ADV, WHIP = 1.0, 1.5, 0.75
TYPES = ("R", "W", "C", "O")
TP_GRID = (0.5, 1.0, 1.5, 2.0)
SL_GRID = (1.0, 1.5, 2.0, 3.0)
T_GRID = (12, 24, 48)


def analyse(bid_m15, ask_m15):
    bid, ask = aggregate(bid_m15, 60), aggregate(ask_m15, 60)
    step = timedelta(hours=1)
    keys = [k for k in sorted(set(bid) & set(ask)) if start_time(k) + step <= TEST_START]
    require_bars_before_test(start_time(k) + step for k in keys)
    n = len(keys)
    bo, bh, bl, bc = np.array([bid[k] for k in keys]).T
    ao, ah, al, ac = np.array([ask[k] for k in keys]).T
    mo, mh, ml, mc = (bo + ao) / 2, (bh + ah) / 2, (bl + al) / 2, (bc + ac) / 2
    up, midband, lo = (arr(x) for x in bollinger_bands(list(bc), 20, 2.0))
    a14 = arr(atr(list(bh), list(bl), list(bc), 14))
    s100 = arr(sma(list(bc), 100))
    ok = np.isfinite(a14) & (a14 > 0) & np.isfinite(up) & np.isfinite(s100)   # same event set as D-008
    atr_pct = np.full(n, np.nan)
    atr_pct[500:] = (sliding_window_view(a14, 500)[:-1] < a14[500:, None]).mean(1)

    ev = []
    for i in range(n - H):
        if not ok[i]:
            continue
        if bo[i] < up[i] and bc[i] > up[i]:
            d = -1
        elif bo[i] > lo[i] and bc[i] < lo[i]:
            d = 1
        else:
            continue
        e, u = i + 1, a14[i]
        s = slice(e, e + H)
        if d == 1:
            entry = ao[e]
            fav, adv = (bh[s] - entry) / u, (entry - bl[s]) / u
            openf, close = (bo[s] - entry) / u, (bc[s] - entry) / u
            band_touch = np.flatnonzero(bh[s] >= midband[s])
        else:
            entry = bo[e]
            fav, adv = (entry - al[s]) / u, (ah[s] - entry) / u
            openf, close = (entry - ao[s]) / u, (entry - ac[s]) / u
            band_touch = np.flatnonzero(bl[s] <= midband[s])
        m_entry = mo[e]
        mid_path = d * (mc[s] - m_entry) / u
        mid_fav = (mh[s] - m_entry) / u if d == 1 else (m_entry - ml[s]) / u
        ev.append({"i": i, "e": e, "d": d, "fav": fav, "adv": adv, "openf": openf, "close": close,
                   "mid": mid_path, "mid_mfe12": float(mid_fav[:12].max()),
                   "band_bars": int(band_touch[0]) + 1 if band_touch.size else None,
                   "month": keys[i][:7], "year": int(keys[i][:4]), "atr_price": float(u),
                   "atr_pct": atr_pct[i]})
    require_development([keys[r["i"]] + "Z" for r in ev], [start_time(keys[r["e"] + H - 1]) + step for r in ev])

    # every-bar mid null: long and short cancel, so it is 0; report the one-sided drift as context
    idx = np.flatnonzero(ok[:n - H])
    null_mid = {f"long_drift_h{h}": round(float(((mc[idx + h] - mo[idx + 1]) / a14[idx]).mean()), 5) for h in (1, 3, 12)}
    return ev, null_mid


def classify(r):
    tf = np.flatnonzero(r["fav"] >= FAV)
    ta = np.flatnonzero(r["adv"] >= ADV)
    tf = int(tf[0]) if tf.size else None
    ta = int(ta[0]) if ta.size else None
    if ta is not None and (tf is None or ta <= tf):        # same bar -> against first
        rec = r["fav"][ta + 1:]
        return "C", ta + 1, {"to_entry": bool((rec >= 0).any()), "to_fav": bool((rec >= FAV).any())}
    if tf is not None:                                     # adverse up to and including the resolving bar
        return ("W" if r["adv"][:tf + 1].max() >= WHIP else "R"), tf + 1, None
    return "O", H, None


def exit_map(FAVm, ADVm, OPENm, CLOSEm):
    out = {}
    for T in T_GRID:
        for a in TP_GRID:
            for b in SL_GRID:
                f, ad, op = FAVm[:, :T], ADVm[:, :T], OPENm[:, :T]
                code = np.select([op <= -b, op >= a, ad >= b, f >= a], [1, 2, 3, 4], 0)
                hit = code > 0
                first = np.where(hit.any(1), hit.argmax(1), -1)
                rows = np.arange(len(first))
                c = np.where(first >= 0, code[rows, np.maximum(first, 0)], 0)
                o = op[rows, np.maximum(first, 0)]
                val = np.select([c == 1, c == 2, c == 3, c == 4], [o, o, -b, a], CLOSEm[:, T - 1])
                out[f"T{T}_tp{a}_sl{b}"] = {"mean_R": round(float(val.mean()), 4),
                                            "tp_rate": round(float(np.isin(c, (2, 4)).mean()), 3),
                                            "sl_rate": round(float(np.isin(c, (1, 3)).mean()), 3)}
    return out


def boot_diff(values, months, stat, rng, draws=2000):
    """95% month-block CI of stat(late) - stat(early), resampling all months jointly."""
    all_m = np.unique(months)
    groups = {m: np.flatnonzero(months == m) for m in all_m}
    late = months >= MIDPOINT
    diffs = []
    for _ in range(draws):
        sel = np.concatenate([groups[m] for m in rng.choice(all_m, len(all_m))])
        lm = late[sel]
        diffs.append(stat(values[sel][lm]) - stat(values[sel][~lm]))
    point = stat(values[late]) - stat(values[~late])
    return {"early": round(float(stat(values[~late])), 4), "late": round(float(stat(values[late])), 4),
            "diff": round(float(point), 4),
            "ci95": [round(float(np.percentile(diffs, 2.5)), 4), round(float(np.percentile(diffs, 97.5)), 4)]}


def shares(types):
    t = np.asarray(types)
    return {k: round(float((t == k).mean()), 3) for k in TYPES}


def main() -> None:
    rng = np.random.default_rng(SEED)
    inputs = {p: {s: sha(ART / f / f"raw/m15_{s}.csv.gz") for s in ("bid", "ask")} for p, f in FOLDERS.items()}
    events, nulls = [], {}
    for p, f in FOLDERS.items():
        ev, nulls[p] = analyse(read_m15(ART / f / "raw/m15_bid.csv.gz"), read_m15(ART / f / "raw/m15_ask.csv.gz"))
        for r in ev:
            r["pair"] = p
        events += ev
    for r in events:
        r["type"], r["bars"], r["rec"] = classify(r)

    N = len(events)
    typ = np.array([r["type"] for r in events])
    bars = np.array([r["bars"] for r in events])
    FAVm, ADVm = np.stack([r["fav"] for r in events]), np.stack([r["adv"] for r in events])
    OPENm, CLOSEm = np.stack([r["openf"] for r in events]), np.stack([r["close"] for r in events])
    MID = np.stack([r["mid"] for r in events])
    months = np.array([r["month"] for r in events])
    years = np.array([r["year"] for r in events])
    pairs = np.array([r["pair"] for r in events])

    # ---- 1. taxonomy ----
    tax = {}
    for k in TYPES:
        m = typ == k
        tax[k] = {"share": round(float(m.mean()), 3), "events": int(m.sum()),
                  "median_bars_to_resolve": float(np.median(bars[m])) if m.any() else None,
                  "mean_mfe48": round(float(FAVm[m].max(1).mean()), 3), "mean_mae48": round(float(ADVm[m].max(1).mean()), 3),
                  "mean_R_bar48": round(float(CLOSEm[m, -1].mean()), 3)}
    crec = [r["rec"] for r in events if r["type"] == "C"]
    tax["C"]["recover_to_entry"] = round(float(np.mean([c["to_entry"] for c in crec])), 3)
    tax["C"]["recover_to_+1ATR"] = round(float(np.mean([c["to_fav"] for c in crec])), 3)
    rw = np.isin(typ, ("R", "W"))
    tax["R_W_bars_quartiles"] = [float(q) for q in np.percentile(bars[rw], (25, 50, 75))]
    tax["R_W_resolved_by_bar"] = {f"b{b}": round(float((bars[rw] <= b).mean()), 3) for b in (1, 3, 6, 12, 24)}

    # ---- 2. simple exit map ----
    emap = exit_map(FAVm, ADVm, OPENm, CLOSEm)

    # ---- 3. k-means ----
    X = np.clip(MID, -4, 4)
    sample = rng.choice(N, min(10_000, N), replace=False)
    km = {}
    for k in range(3, 7):
        model = KMeans(n_clusters=k, n_init=10, random_state=SEED).fit(X)
        km[k] = {"model": model, "silhouette": float(silhouette_score(X[sample], model.labels_[sample]))}
    best = max(km, key=lambda k: km[k]["silhouette"])
    lab = km[best]["model"].labels_
    order = np.argsort([X[lab == c, -1].mean() for c in range(best)])   # sort clusters by bar-48 outcome
    remap = {int(c): j for j, c in enumerate(order)}
    lab = np.array([remap[int(c)] for c in lab])
    clusters = {}
    for c in range(best):
        m = lab == c
        clusters[f"K{c}"] = {"share": round(float(m.mean()), 3),
                             "mean_mid_path": {f"b{b}": round(float(X[m, b - 1].mean()), 3) for b in (1, 3, 6, 12, 24, 48)},
                             "taxonomy_mix": shares(typ[m])}
    kmeans = {"silhouette_by_k": {k: round(v["silhouette"], 4) for k, v in km.items()}, "chosen_k": best,
              "ari_vs_taxonomy": round(float(adjusted_rand_score(typ, lab)), 4), "clusters": clusters}

    # ---- 4. crowding ----
    def mid_h(h):
        return MID[:, h - 1]
    t1 = np.array([float(r["bars"]) if r["type"] in ("R", "W") else np.nan for r in events])
    mfe12 = np.array([r["mid_mfe12"] for r in events])
    crowd = {
        "a_excess_h12": boot_diff(mid_h(12), months, np.mean, rng),
        "excess_h1": boot_diff(mid_h(1), months, np.mean, rng),
        "excess_h3": boot_diff(mid_h(3), months, np.mean, rng),
        "b_gap_h12_minus_h3": boot_diff(mid_h(12) - mid_h(3), months, np.mean, rng),
        "c_median_bars_to_+1ATR_RW": boot_diff(t1[rw], months[rw], np.median, rng),
        "d_mid_mfe12": boot_diff(mfe12, months, np.mean, rng),
    }
    a_holds = crowd["a_excess_h12"]["ci95"][1] < 0
    b_holds = crowd["b_gap_h12_minus_h3"]["ci95"][1] < 0
    verdict = "supported" if a_holds and b_holds else ("uniform decay" if a_holds else "no decay")
    atr_pct = np.array([r["atr_pct"] for r in events], dtype=float)
    per_year = {}
    for y in sorted(set(years)):
        m = years == y
        regime = atr_pct[m][np.isfinite(atr_pct[m])]
        per_year[int(y)] = {"events": int(m.sum()), "shares": shares(typ[m]),
                            "mid_excess": {f"h{h}": round(float(mid_h(h)[m].mean()), 4) for h in (1, 3, 12)},
                            "mid_mfe12": round(float(mfe12[m].mean()), 3),
                            "median_bars_to_+1ATR_RW": float(np.nanmedian(t1[m])) if np.isfinite(t1[m]).any() else None,
                            "atr_regime_terciles": [round(float(x), 3) for x in
                                                    ((regime < 1 / 3).mean(), ((regime >= 1 / 3) & (regime < 2 / 3)).mean(), (regime >= 2 / 3).mean())],
                            "median_atr_price_by_pair": {p: round(float(np.median([r["atr_price"] for r in events if r["year"] == y and r["pair"] == p])), 5)
                                                         for p in FOLDERS if any(r["year"] == y and r["pair"] == p for r in events)}}

    # ---- 5. per pair ----
    per_pair = {p: {"events": int((pairs == p).sum()), "shares": shares(typ[pairs == p]),
                    "mid_excess_h12": round(float(mid_h(12)[pairs == p].mean()), 4),
                    "mean_R_bar48_exec": round(float(CLOSEm[pairs == p, -1].mean()), 4)} for p in FOLDERS}

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps({
        "study": "s01_fade_paths (D-009)", "test_start": TEST_START.isoformat(), "seed": SEED, "inputs": inputs,
        "events": N, "mid_null_both_directions": nulls, "taxonomy": tax, "exit_map": emap, "kmeans": kmeans,
        "crowding": {"tests": crowd, "a_holds": a_holds, "b_holds": b_holds, "verdict": verdict, "per_year": per_year},
        "per_pair": per_pair,
    }, indent=2))

    print(f"F0 events, 7 pairs, development data: {N}\n\n1. TAXONOMY (+{FAV} / -{ADV} ATR, executable prices, 48 bars)")
    print(f"{'type':<5}{'share':>7}{'n':>7}{'med bars':>10}{'MFE48':>8}{'MAE48':>8}{'R@48':>8}")
    for k in TYPES:
        s = tax[k]
        print(f"{k:<5}{s['share']:>7.3f}{s['events']:>7}{s['median_bars_to_resolve']:>10.0f}{s['mean_mfe48']:>8.2f}{s['mean_mae48']:>8.2f}{s['mean_R_bar48']:>8.3f}")
    print(f"  C recovers to entry {tax['C']['recover_to_entry']}, to +1 ATR {tax['C']['recover_to_+1ATR']}")
    print(f"  R+W bars-to-resolve quartiles {tax['R_W_bars_quartiles']}, resolved by bar {tax['R_W_resolved_by_bar']}")

    print("\n2. EXIT MAP mean net R (rows TP, cols SL)")
    for T in T_GRID:
        print(f"  time exit {T}:   " + "".join(f"{'SL'+str(b):>8}" for b in SL_GRID))
        for a in TP_GRID:
            print(f"    TP {a:<4}        " + "".join(f"{emap[f'T{T}_tp{a}_sl{b}']['mean_R']:>8.3f}" for b in SL_GRID))

    print(f"\n3. K-MEANS silhouette {kmeans['silhouette_by_k']} -> k={best}, ARI vs taxonomy {kmeans['ari_vs_taxonomy']}")
    for c, s in clusters.items():
        print(f"  {c} share {s['share']:.3f} path {s['mean_mid_path']} mix {s['taxonomy_mix']}")

    print(f"\n4. CROWDING (mid prices, late minus early at {MIDPOINT}) -> {verdict}")
    for k, v in crowd.items():
        print(f"  {k:<28} early {v['early']:+.4f} late {v['late']:+.4f} diff {v['diff']:+.4f} CI {v['ci95']}")
    print(f"  {'year':<6}{'n':>6}  " + "".join(f"{t:>7}" for t in TYPES) + f"{'x1':>8}{'x3':>8}{'x12':>8}{'mfe12':>7}{'t+1':>5}  atr terciles")
    for y, s in per_year.items():
        print(f"  {y:<6}{s['events']:>6}  " + "".join(f"{s['shares'][t]:>7.3f}" for t in TYPES)
              + "".join(f"{s['mid_excess'][h]:>8.3f}" for h in ('h1', 'h3', 'h12')) + f"{s['mid_mfe12']:>7.2f}"
              + f"{s['median_bars_to_+1ATR_RW'] or 0:>5.0f}  {s['atr_regime_terciles']}")

    print("\n5. PER PAIR")
    for p, s in per_pair.items():
        print(f"  {p}: n {s['events']:>5} shares {s['shares']} mid x12 {s['mid_excess_h12']:+.3f} exec R@48 {s['mean_R_bar48_exec']:+.3f}")
    print(f"\nsaved to {OUT}")


if __name__ == "__main__":
    main()
