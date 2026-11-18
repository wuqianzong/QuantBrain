"""s04a: cleaned original P5 features at F0 decisions, plus a target-free EDA (decision D-015).

No outcome is read here. Features are computed causally at the F0 decision close t from bid candles:
the decision H1 bar, and the last H4 bar (OANDA default alignment, 17:00 New York) completed by t.

Run:  python -m research.p5_ml.s04_p5_features
"""

from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import ks_2samp, kurtosis, skew

from quantbrain.market.indicators import adx, atr, bollinger_bands, macd, rsi, sma
from research.p5_ml.s01_fade_final_round import FOLDERS, arr
from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development

OUT = ART / "p5_ml/s04_p5_features"
H = 48
MIDPOINT = "2019-09"
FEATURES = ["h4_macd_atr", "h4_hist_atr", "h4_hist_slope", "h4_trend_sma50", "flow_alignment", "h4_ret3", "h4_adx",
            "h4_di_balance", "h4_di_floor", "h4_trend_persistence", "dev_sma100_h4", "h1_hist_slope3", "h1_vol_change",
            "h1_rel_volume", "h1_range_vs_h4", "atr_ratio_h1_h4", "h1_breach", "h1_breach_prev", "h1_rsi_signed",
            "dist_ma_z", "h1_ker10", "h1_rsi_accel", "h1_atr_pct"]
DISCRETE = {"flow_alignment"}
NY = "America/New_York"


def read_m15(path):
    df = pd.read_csv(path)
    df = df[df["complete"].astype(str).str.lower() == "true"]
    df["time"] = pd.to_datetime(df["time"].str[:19], utc=True)
    return df.set_index("time")[["open", "high", "low", "close", "volume"]]


def ohlcv(df, key):
    g = df.groupby(key, sort=True)
    return pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                         "close": g["close"].last(), "volume": g["volume"].sum()})


def h4_key(index):
    wall = index.tz_convert(NY).tz_localize(None)
    start_wall = (wall - pd.Timedelta(hours=17)).floor("4h") + pd.Timedelta(hours=17)
    return start_wall.tz_localize(NY, ambiguous="NaT", nonexistent="shift_forward").tz_convert("UTC")


def ind(df):
    h, l, c = (list(df[x]) for x in ("high", "low", "close"))
    m, _, hist = macd(c, 10, 21, 7)
    a, dip, dim = adx(h, l, c, 14)
    up, _, lo = bollinger_bands(c, 20, 2.0)
    return {"macd": arr(m), "hist": arr(hist), "adx": arr(a), "dip": arr(dip), "dim": arr(dim), "atr": arr(atr(h, l, c, 14)),
            "rsi": arr(rsi(c, 14)), "up": arr(up), "lo": arr(lo), "sma25": arr(sma(c, 25)), "sma50": arr(sma(c, 50)),
            "sma100": arr(sma(c, 100))}


def build(pair, folder):
    m15 = read_m15(ART / folder / "raw/m15_bid.csv.gz")
    ask = read_m15(ART / folder / "raw/m15_ask.csv.gz")
    m15 = m15[m15.index.isin(ask.index)]                               # same bar set as the bid/ask studies
    m15 = m15[m15.index + pd.Timedelta(minutes=15) <= TEST_START]
    h1 = ohlcv(m15, m15.index.floor("1h"))
    h1 = h1[h1.index + pd.Timedelta(hours=1) <= TEST_START]
    key4 = h4_key(m15.index)
    h4 = ohlcv(m15[key4.notna()], key4[key4.notna()])
    h4 = h4[h4.index + pd.Timedelta(hours=4) <= TEST_START]
    require_bars_before_test(list(h1.index + pd.Timedelta(hours=1)))
    I1, I4 = ind(h1), ind(h4)
    o, hh, ll, c, v = (h1[x].to_numpy() for x in ("open", "high", "low", "close", "volume"))
    c4, hh4, ll4 = h4["close"].to_numpy(), h4["high"].to_numpy(), h4["low"].to_numpy()
    h4_end = (h4.index + pd.Timedelta(hours=4)).tz_convert(None).to_numpy()
    a1 = I1["atr"]
    atr_pct = np.full(len(c), np.nan)
    atr_pct[500:] = (sliding_window_view(a1, 500)[:-1] < a1[500:, None]).mean(1)
    ok = np.isfinite(a1) & (a1 > 0) & np.isfinite(I1["up"]) & np.isfinite(I1["sma100"])   # D-008 event set
    rows = []
    for i in range(100, len(c) - H):
        if not ok[i]:
            continue
        if o[i] < I1["up"][i] and c[i] > I1["up"][i]:
            b = 1
        elif o[i] > I1["lo"][i] and c[i] < I1["lo"][i]:
            b = -1
        else:
            continue
        t = (h1.index[i] + pd.Timedelta(hours=1))
        k = int(np.searchsorted(h4_end, t.tz_convert(None).to_datetime64(), side="right")) - 1     # last H4 completed by t
        if k < 3:
            continue
        a4 = I4["atr"][k]
        dsum = I4["dip"][k] + I4["dim"][k]
        pers = 0
        for j in range(k, max(k - 90, 0), -1):
            if I4["adx"][j] > 25 and np.sign(I4["dip"][j] - I4["dim"][j]) == b:
                pers += 1
            else:
                break
        prev20 = c[i - 20:i]
        path = np.abs(np.diff(c[i - 10:i + 1])).sum()
        r = I1["rsi"]
        vol_med = np.median(v[i - 100:i])
        breach = (hh[i] - I1["up"][i]) if b == 1 else (I1["lo"][i] - ll[i])
        breach_prev = (hh[i - 1] - I1["up"][i - 1]) if b == 1 else (I1["lo"][i - 1] - ll[i - 1])
        rows.append({
            "pair": pair, "t": t, "month": t.strftime("%Y-%m"), "b": b, "i": i,
            "label_end": h1.index[i + 24] + pd.Timedelta(hours=1),
            "h4_macd_atr": b * I4["macd"][k] / a4, "h4_hist_atr": b * I4["hist"][k] / a4,
            "h4_hist_slope": b * (I4["hist"][k] - I4["hist"][k - 1]) / a4,
            "h4_trend_sma50": b * (c4[k] - I4["sma50"][k]) / a4,
            "flow_alignment": b * np.sign(c4[k] - I4["sma25"][k]), "h4_ret3": b * (c4[k] - c4[k - 3]) / a4,
            "h4_adx": I4["adx"][k], "h4_di_balance": b * (I4["dip"][k] - I4["dim"][k]) / dsum if dsum > 0 else np.nan,
            "h4_di_floor": min(I4["dip"][k], I4["dim"][k]) / dsum if dsum > 0 else np.nan,
            "h4_trend_persistence": np.log1p(pers), "dev_sma100_h4": b * (c[i] - I4["sma100"][k]) / a4,
            "h1_hist_slope3": b * (I1["hist"][i] - I1["hist"][i - 3]) / a1[i],
            "h1_vol_change": np.log(v[i] / v[i - 2]) if v[i] > 0 and v[i - 2] > 0 else np.nan,
            "h1_rel_volume": np.log(v[i - 2:i + 1].mean() / vol_med) if vol_med > 0 else np.nan,
            "h1_range_vs_h4": np.log((hh[i] - ll[i]) / (hh4[k] - ll4[k])) if hh[i] > ll[i] and hh4[k] > ll4[k] else np.nan,
            "atr_ratio_h1_h4": np.log(a1[i] / a4), "h1_breach": breach / a1[i], "h1_breach_prev": breach_prev / a1[i],
            "h1_rsi_signed": b * (r[i] - 50) / 50, "dist_ma_z": b * (c[i] - prev20.mean()) / prev20.std(ddof=1),
            "h1_ker10": abs(c[i] - c[i - 10]) / path if path > 0 else np.nan,
            "h1_rsi_accel": b * ((r[i] - r[i - 3]) - (r[i - 3] - r[i - 6])), "h1_atr_pct": atr_pct[i],
        })
    df = pd.DataFrame(rows)
    require_development(list(df["t"] - pd.Timedelta(hours=1)), list(df["label_end"]))
    return df


def describe(x):
    x = x[np.isfinite(x)]
    med, mad = np.median(x), np.median(np.abs(x - np.median(x))) * 1.4826
    return {"n": int(len(x)), "mean": round(float(x.mean()), 4), "std": round(float(x.std()), 4), "skew": round(float(skew(x)), 3),
            "excess_kurtosis": round(float(kurtosis(x)), 3),
            "quantiles": {q: round(float(np.percentile(x, q)), 4) for q in (1, 5, 50, 95, 99)},
            "robust_z_gt5_share": round(float((np.abs(x - med) > 5 * mad).mean()), 4) if mad > 0 else None}


def transform(name, x):
    y = x.astype(float).copy()
    fin = np.isfinite(y)
    if name in DISCRETE:
        return y, ["none (discrete)"], None
    sk, ku = skew(y[fin]), kurtosis(y[fin])
    if abs(sk) > 1 or ku > 5:
        lo, hi = np.percentile(y[fin], (1, 99))
        y = np.clip(y, lo, hi)
        steps = [f"winsorise 1/99 [{lo:.4g}, {hi:.4g}]"]
        if abs(skew(y[fin])) > 1:
            y = np.sign(y) * np.log1p(np.abs(y)); steps.append("signed log")
        return y, steps, [float(lo), float(hi)]
    return y, ["none (shape ok)"], None


def vif(frame):
    X = frame.dropna()
    X = (X - X.mean()) / X.std(ddof=0)
    vals = X.to_numpy()
    out = {}
    for j, col in enumerate(X.columns):
        Z = np.c_[np.ones(len(vals)), np.delete(vals, j, axis=1)]
        beta, *_ = np.linalg.lstsq(Z, vals[:, j], rcond=None)
        r2 = 1 - (vals[:, j] - Z @ beta).var() / vals[:, j].var()
        out[col] = round(float(1 / max(1e-9, 1 - r2)), 2)
    return out, int(len(X))


def main() -> None:
    inputs, frames = {}, []
    for p, f in FOLDERS.items():
        inputs[p] = {s: sha(ART / f / f"raw/m15_{s}.csv.gz") for s in ("bid", "ask")}
        frames.append(build(p, f))
        print(f"{p}: {len(frames[-1])} events", flush=True)
    df = pd.concat(frames, ignore_index=True)
    half = df["month"].to_numpy() < MIDPOINT
    pairs = df["pair"].to_numpy()
    report = {"study": "s04_p5_features (D-015 s04a, target-free)", "inputs": inputs, "events": int(len(df)),
              "events_by_pair": df["pair"].value_counts().to_dict(), "features": {}}
    T = pd.DataFrame(index=df.index)
    for n in FEATURES:
        x = df[n].to_numpy(float)
        xt, steps, bounds = transform(n, x)
        fin = np.isfinite(xt)
        ks_half = float(ks_2samp(xt[fin & half], xt[fin & ~half]).statistic)
        ks_pair = {p: round(float(ks_2samp(xt[fin & (pairs == p)], xt[fin & (pairs != p)]).statistic), 3) for p in FOLDERS}
        report["features"][n] = {"coverage": round(float(np.isfinite(x).mean()), 4), "raw": describe(x), "transform": steps,
                                 "winsor_bounds": bounds, "transformed": describe(xt), "ks_halves": round(ks_half, 3),
                                 "ks_worst_pair": max(ks_pair.items(), key=lambda kv: kv[1])}
        T[n] = xt
    rho = T.corr(method="spearman")
    v, n_cc = vif(T)
    pairs_hi = sorted({tuple(sorted((a, b))): round(float(rho.loc[a, b]), 3) for a in FEATURES for b in FEATURES
                       if a != b and abs(rho.loc[a, b]) >= 0.7}.items(), key=lambda kv: -abs(kv[1]))
    # clusters by single linkage on |rho| >= 0.7
    parent = {n: n for n in FEATURES}
    def find(n):
        while parent[n] != n:
            n = parent[n]
        return n
    for (a, b), _ in pairs_hi:
        parent[find(a)] = find(b)
    clusters = {}
    for n in FEATURES:
        clusters.setdefault(find(n), []).append(n)
    clusters = [c for c in clusters.values() if len(c) > 1]
    near_dupes = [(a, b, r) for (a, b), r in pairs_hi if abs(r) >= 0.9]
    drop = []
    for a, b, _ in near_dupes:           # keep the lower-VIF member of each near-duplicate pair
        if a not in drop and b not in drop:
            drop.append(a if v[a] >= v[b] else b)
    keep = [n for n in FEATURES if n not in drop]
    v_keep, _ = vif(T[keep])
    report.update({"spearman_matrix": rho.round(3).to_dict(), "vif_all": v, "vif_complete_cases": n_cc,
                   "pairs_abs_rho_ge_0_7": [[a, b, r] for (a, b), r in pairs_hi], "clusters_rho_0_7": clusters,
                   "near_duplicates_rho_0_9": near_dupes, "dropped": drop, "kept": keep, "vif_kept": v_keep})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, default=str))
    out = pd.concat([df[["pair", "t", "month", "b", "label_end"]], T[keep]], axis=1)
    out.to_csv(OUT / "features.csv.gz", index=False)

    print(f"\n{len(df)} F0 development events, 7 pairs, 23 cleaned P5 features (target-free EDA)")
    print(f"{'feature':<22}{'cover':>6}{'skew':>7}{'kurt':>8}{'out5':>6}{'KS½':>6}{'KSpair':>16}{'VIF':>7}  transform")
    for n, f in report["features"].items():
        r = f["raw"]
        print(f"{n:<22}{f['coverage']:>6.3f}{r['skew']:>7.2f}{r['excess_kurtosis']:>8.1f}{(r['robust_z_gt5_share'] or 0):>6.3f}"
              f"{f['ks_halves']:>6.2f}{str(f['ks_worst_pair']):>16}{v[n]:>7.1f}  {f['transform']}")
    print("\n|rho| >= 0.7:")
    for a, b, r in report["pairs_abs_rho_ge_0_7"]:
        print(f"  {a} ~ {b}: {r:+.3f}")
    print(f"clusters: {clusters}\nnear duplicates (>=0.9): {near_dupes} -> dropped {drop}")
    print(f"VIF after dropping: max {max(v_keep.values()):.1f} {dict(sorted(v_keep.items(), key=lambda kv: -kv[1])[:6])}")
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
