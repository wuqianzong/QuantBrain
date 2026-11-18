"""s03 EDA screen of new data families on EUR/USD (decision D-011). Development data only.

Families: A calendar (repaired Forex Factory archive), B OANDA order/position books.
For each feature: coverage, shape, transformation, redundancy against the 13 D-010 baseline features
(Spearman, VIF), and signal against the mid-price fade move (Spearman with month-block CI, quintiles,
halves). Promotion follows the lenient D-011 rule.

Run:  python -m research.p5_ml.s03_eurusd_screen
"""

from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import ks_2samp, kurtosis, skew, spearmanr

from quantbrain.market.indicators import atr, bollinger_bands, rsi, sma
from research.p5_ml.s01_fade_final_round import aggregate, arr, read_m15, start_time
from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development

OUT = ART / "p5_ml/s03_eurusd_screen"
H = 48
SEED = 42
MIDPOINT = "2019-09"
BASELINE = ["hour", "dow", "atr_pct", "overshoot", "bandwidth", "range_atr", "body_ratio", "sma_dist",
            "sma_slope", "ret24", "since_last", "spread_atr", "rsi_signed"]
CAL = ["A1_news_in_bar", "A2_hours_since_high", "A3_hours_to_next_high", "A4_surprise_signed", "A5_surprise_abs",
       "A6_cb_within_24h"]
BOOK = ["B1_crowd_with_breakout", "B2_crowd_change_24h", "B3_stop_fuel", "B4_limit_wall", "B5_trapped"]
BINARY = {"A1_news_in_bar", "A6_cb_within_24h"}
DURATION = {"A2_hours_since_high", "A3_hours_to_next_high"}
TIMED = ("stated", "imputed", "scheduled")
RATE_DECISIONS = {("USD", "Federal Funds Rate"), ("EUR", "Main Refinancing Rate")}


# ---------------------------------------------------------------- events + baseline features
def build_events(raw=None):
    raw = raw or ART / "oanda_profile5/raw"
    bid, ask = aggregate(read_m15(raw / "m15_bid.csv.gz"), 60), aggregate(read_m15(raw / "m15_ask.csv.gz"), 60)
    step = timedelta(hours=1)
    keys = [k for k in sorted(set(bid) & set(ask)) if start_time(k) + step <= TEST_START]
    require_bars_before_test(start_time(k) + step for k in keys)
    n = len(keys)
    bo, bh, bl, bc = np.array([bid[k] for k in keys]).T
    ao, ah, al, ac = np.array([ask[k] for k in keys]).T
    mo, mc = (bo + ao) / 2, (bc + ac) / 2
    up, _, lo = (arr(x) for x in bollinger_bands(list(bc), 20, 2.0))
    a14 = arr(atr(list(bh), list(bl), list(bc), 14))
    s100 = arr(sma(list(bc), 100))
    r14 = arr(rsi(list(bc), 14))
    ok = np.isfinite(a14) & (a14 > 0) & np.isfinite(up) & np.isfinite(s100)
    atr_pct = np.full(n, np.nan)
    atr_pct[500:] = (sliding_window_view(a14, 500)[:-1] < a14[500:, None]).mean(1)
    rows, last = [], {1: -10**9, -1: -10**9}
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
        t0 = start_time(keys[i])
        rng_ = bh[i] - bl[i]
        rows.append({
            "t": pd.Timestamp(t0 + step).tz_convert("UTC"), "b": b, "month": keys[i][:7],
            "label_end": start_time(keys[e + 23]) + step,
            **{f"mid_h{h}": d * (mc[e + h - 1] - mo[e]) / u for h in (3, 12, 24)},
            "net_h12": ((bc[e + 11] - entry) if d == 1 else (entry - ac[e + 11])) / u,
            "hour": t0.hour, "dow": t0.weekday(), "atr_pct": atr_pct[i],
            "overshoot": ((bc[i] - up[i]) if b == 1 else (lo[i] - bc[i])) / u,
            "bandwidth": (up[i] - lo[i]) / u, "range_atr": rng_ / u,
            "body_ratio": abs(bc[i] - bo[i]) / rng_ if rng_ > 0 else 0.0,
            "sma_dist": d * (bc[i] - s100[i]) / u,
            "sma_slope": d * (s100[i] - s100[i - 24]) / u if np.isfinite(s100[i - 24]) else np.nan,
            "ret24": b * (bc[i] - bc[i - 24]) / u, "since_last": since, "spread_atr": (ac[i] - bc[i]) / u,
            "rsi_signed": (r14[i] - 50) if d == 1 else (50 - r14[i]),
        })
    ev = pd.DataFrame(rows)
    require_development(list(ev["t"] - pd.Timedelta(hours=1)), list(ev["label_end"]))
    return ev


# ---------------------------------------------------------------- family A: calendar
def calendar_features(ev, base="EUR", quote="USD"):
    cal = pd.read_csv(ART / "p5_ml/s02_data/calendar_clean.csv.gz")
    cal["time_utc"] = pd.to_datetime(cal["time_utc"], utc=True, format="ISO8601").dt.tz_localize(None)
    cal = cal[cal["time_quality"].isin(TIMED)].sort_values("time_utc")
    # causal surprise scale per event: std of that event's earlier surprises (all currencies, from 2007)
    cal["surprise"] = cal["actual"] - cal["forecast"]
    grp = cal.groupby(["Currency", "Event"])["surprise"]
    prior_std = grp.transform(lambda s: s.shift(1).expanding(min_periods=8).std())
    cal["z"] = (cal["surprise"] / prior_std).where(prior_std > 0)
    ccy_sign = cal["Currency"].map({base: 1.0, quote: -1.0})
    cal["dir_eurusd"] = (cal["effect_sign"] * cal["z"] * ccy_sign).clip(-5, 5)
    hi = cal[cal["Currency"].isin([base, quote]) & (cal["impact"] == "High")]
    ht = hi["time_utc"].to_numpy()
    rate_t = hi[[k in RATE_DECISIONS for k in zip(hi["Currency"], hi["Event"])]]["time_utc"].to_numpy()

    t = ev["t"].dt.tz_localize(None).to_numpy()
    bar_start = t - np.timedelta64(1, "h")
    lo_i = np.searchsorted(ht, bar_start, side="left")
    hi_i = np.searchsorted(ht, t, side="left")          # releases in [bar_start, t)
    dirs = hi["dir_eurusd"].to_numpy()
    out = pd.DataFrame(index=ev.index)
    out["A1_news_in_bar"] = (hi_i > lo_i).astype(float)
    s = np.array([np.nansum(dirs[a:c]) if c > a else 0.0 for a, c in zip(lo_i, hi_i)])
    out["A4_surprise_signed"] = np.clip(ev["b"].to_numpy() * s, -5, 5)
    out["A5_surprise_abs"] = np.abs(s)
    prev_i = np.searchsorted(ht, t, side="left") - 1
    hrs_since = np.where(prev_i >= 0, (t - ht[np.maximum(prev_i, 0)]) / np.timedelta64(1, "h"), 72)
    nxt_i = np.searchsorted(ht, t, side="left")
    hrs_to = np.where(nxt_i < len(ht), (ht[np.minimum(nxt_i, len(ht) - 1)] - t) / np.timedelta64(1, "h"), 72)
    out["A2_hours_since_high"] = np.minimum(hrs_since, 72)
    out["A3_hours_to_next_high"] = np.minimum(hrs_to, 72)
    k = np.searchsorted(rate_t, t)
    near = np.zeros(len(t), bool)
    for j in ((k - 1, k) if len(rate_t) else ()):
        jj = np.clip(j, 0, len(rate_t) - 1)
        near |= np.abs((rate_t[jj] - t) / np.timedelta64(1, "h")) <= 24
    out["A6_cb_within_24h"] = near.astype(float)
    return out


# ---------------------------------------------------------------- family B: books
def book_features(ev):
    def load(name):
        df = pd.read_csv(ART / f"oanda_books/EUR_USD_{name}_h60_summary.csv.gz")
        df["time"] = pd.to_datetime(df["time"], utc=True).dt.tz_localize(None)
        return df.sort_values("time").reset_index(drop=True)

    ob, pb = load("orderBook"), load("positionBook")
    target = (ev["t"].dt.tz_localize(None) - pd.Timedelta(minutes=60)).to_numpy()

    def snap(df, times):
        idx = np.searchsorted(df["time"].to_numpy(), times, side="right") - 1
        age = (times - df["time"].to_numpy()[np.maximum(idx, 0)]) / np.timedelta64(1, "h")
        good = (idx >= 0) & (age <= 2)
        return np.where(good, idx, -1)

    b = ev["b"].to_numpy()
    out = pd.DataFrame(index=ev.index, columns=BOOK, dtype=float)
    ip = snap(pb, target)
    ip24 = snap(pb, np.array([x - np.timedelta64(24, "h") for x in pb["time"].to_numpy()[np.maximum(ip, 0)]]))
    io = snap(ob, target)

    def col(df, i, c):
        return np.where(i >= 0, df[c].to_numpy()[np.maximum(i, 0)], np.nan)

    def ratio(x, y):
        s = x + y
        return np.where(s > 0, (x - y) / np.where(s > 0, s, 1), np.nan)

    ls = col(pb, ip, "long_share")
    out["B1_crowd_with_breakout"] = b * (ls - 0.5)
    out["B2_crowd_change_24h"] = np.where(ip24 >= 0, b * (ls - col(pb, ip24, "long_share")), np.nan)
    out["B3_stop_fuel"] = b * ratio(col(ob, io, "long_near_above"), col(ob, io, "short_near_below"))
    out["B4_limit_wall"] = b * ratio(col(ob, io, "short_near_above"), col(ob, io, "long_near_below"))
    out["B5_trapped"] = b * ratio(col(pb, ip, "short_near_below"), col(pb, ip, "long_near_above"))
    return out, {"orderBook_sha": sha(ART / "oanda_books/EUR_USD_orderBook_h60_summary.csv.gz"),
                 "positionBook_sha": sha(ART / "oanda_books/EUR_USD_positionBook_h60_summary.csv.gz")}


# ---------------------------------------------------------------- EDA helpers
def describe(x):
    x = x[np.isfinite(x)]
    med, mad = np.median(x), np.median(np.abs(x - np.median(x))) * 1.4826
    return {"n": int(len(x)), "mean": round(float(x.mean()), 4), "std": round(float(x.std()), 4),
            "skew": round(float(skew(x)), 3), "excess_kurtosis": round(float(kurtosis(x)), 3),
            "quantiles": {q: round(float(np.percentile(x, q)), 4) for q in (1, 5, 25, 50, 75, 95, 99)},
            "robust_z_gt5_share": round(float((np.abs(x - med) > 5 * mad).mean()), 4) if mad > 0 else None,
            "unique_values": int(len(np.unique(x)))}


def transform(name, x, halves_mask):
    """Apply the D-011 rules; returns (transformed, steps, ks_stat)."""
    steps = []
    y = x.astype(float).copy()
    fin = np.isfinite(y)
    if name in BINARY:
        steps.append("none (binary)")
    elif name in DURATION:
        y = np.log1p(y); steps.append("log1p")
    else:
        sk, ku = skew(y[fin]), kurtosis(y[fin])
        if abs(sk) > 1 or ku > 5:
            lo, hi = np.percentile(y[fin], (1, 99))
            y = np.clip(y, lo, hi); steps.append(f"winsorise 1/99 [{lo:.4g}, {hi:.4g}]")
            if abs(skew(y[fin])) > 1:
                y = np.sign(y) * np.log1p(np.abs(y)); steps.append("signed log")
        else:
            steps.append("none (shape ok)")
    a, c = y[fin & halves_mask], y[fin & ~halves_mask]
    ks = float(ks_2samp(a, c).statistic) if len(a) > 30 and len(c) > 30 else np.nan
    return y, steps, ks


def rolling_rank(y, window=2000):
    out = np.full(len(y), np.nan)
    s = pd.Series(y)
    for i in range(len(y)):
        if not np.isfinite(y[i]):
            continue
        prev = s.iloc[max(0, i - window):i].dropna()
        if len(prev) >= 200:
            out[i] = (prev < y[i]).mean()
    return out


def vif(frame):
    X = frame.dropna()
    X = (X - X.mean()) / X.std(ddof=0)
    X = X.loc[:, X.std(ddof=0) > 0]
    vals = X.to_numpy()
    out = {}
    for j, c in enumerate(X.columns):
        others = np.delete(vals, j, axis=1)
        beta, *_ = np.linalg.lstsq(np.c_[np.ones(len(vals)), others], vals[:, j], rcond=None)
        resid = vals[:, j] - np.c_[np.ones(len(vals)), others] @ beta
        r2 = 1 - resid.var() / vals[:, j].var()
        out[c] = round(float(1 / max(1e-9, 1 - r2)), 2)
    return out, int(len(X))


def block_ci(fn, months, rng, draws=1000):
    um = np.unique(months)
    groups = {m: np.flatnonzero(months == m) for m in um}
    vals = []
    for _ in range(draws):
        ix = np.concatenate([groups[m] for m in rng.choice(um, len(um))])
        v = fn(ix)
        if np.isfinite(v):
            vals.append(v)
    return [round(float(np.percentile(vals, 2.5)), 4), round(float(np.percentile(vals, 97.5)), 4)]


def signal(name, x, y, months, half, rng):
    m = np.isfinite(x) & np.isfinite(y)
    x, y, months, half = x[m], y[m], months[m], half[m]
    res = {"n": int(m.sum())}
    if name in BINARY:
        diff = lambda ix: y[ix][x[ix] == 1].mean() - y[ix][x[ix] == 0].mean() if (x[ix] == 1).any() else np.nan
        res["share_1"] = round(float(x.mean()), 4)
        res["mean_y_0_1"] = [round(float(y[x == 0].mean()), 4), round(float(y[x == 1].mean()), 4)]
        res["effect"] = round(float(diff(np.arange(len(x)))), 4)
        res["effect_ci95"] = block_ci(diff, months, rng)
        res["halves_effect"] = [round(float(diff(np.flatnonzero(half == h))), 4) for h in (True, False)]
    else:
        rho = lambda ix: spearmanr(x[ix], y[ix]).statistic
        res["effect"] = round(float(rho(np.arange(len(x)))), 4)
        res["effect_ci95"] = block_ci(rho, months, rng)
        res["halves_effect"] = [round(float(rho(np.flatnonzero(half == h))), 4) for h in (True, False)]
        q = pd.qcut(pd.Series(x).rank(method="first"), 5, labels=False).to_numpy()
        res["mean_y_by_quintile"] = [round(float(y[q == k].mean()), 4) for k in range(5)]
    return res


# ---------------------------------------------------------------- main
def main() -> None:
    rng = np.random.default_rng(SEED)
    ev = build_events()
    cal = calendar_features(ev)
    books, book_inputs = book_features(ev)
    ev = pd.concat([ev, cal, books], axis=1)
    months = ev["month"].to_numpy()
    y = ev["mid_h12"].to_numpy()
    book_rows = ev[BOOK].notna().any(axis=1)
    book_mid = ev.loc[book_rows, "month"].sort_values().iloc[book_rows.sum() // 2]
    report = {"study": "s03_eurusd_screen (D-011)", "events": int(len(ev)), "seed": SEED,
              "inputs": {"calendar_clean_sha": sha(ART / "p5_ml/s02_data/calendar_clean.csv.gz"), **book_inputs},
              "outcome_summary": {c: describe(ev[c].to_numpy()) for c in ("mid_h3", "mid_h12", "mid_h24", "net_h12")},
              "book_halves_cut": book_mid, "features": {}}

    transformed = {}
    for name in CAL + BOOK:
        x = ev[name].to_numpy(dtype=float)
        half = months < (MIDPOINT if name in CAL else book_mid)
        xt, steps, ks = transform(name, x, half)
        entry = {"family": "A" if name in CAL else "B", "coverage": round(float(np.isfinite(x).mean()), 4),
                 "raw": describe(x), "transform": steps, "ks_halves": round(ks, 3) if np.isfinite(ks) else None}
        if np.isfinite(ks) and ks > 0.1 and name not in BINARY:
            order = np.argsort(ev["t"].dt.tz_localize(None).to_numpy())
            rr = np.full(len(xt), np.nan)
            rr[order] = rolling_rank(xt[order])
            entry["rolling_rank_added"] = True
            entry["signal_rolling_rank"] = signal(name, rr, y, months, half, rng)
        entry["transformed"] = describe(xt)
        entry["signal"] = signal(name, xt, y, months, half, rng)
        entry["signal_other_outcomes"] = {o: round(float(spearmanr(xt[np.isfinite(xt)], ev[o].to_numpy()[np.isfinite(xt)]).statistic), 4)
                                          for o in ("mid_h3", "mid_h24", "net_h12")} if name not in BINARY else None
        transformed[name] = xt
        report["features"][name] = entry
        print(f"{name}: done", flush=True)

    # redundancy: Spearman with baseline, VIF per family (hour as sin/cos)
    base = ev[BASELINE].copy()
    base["hour_sin"], base["hour_cos"] = np.sin(2 * np.pi * base["hour"] / 24), np.cos(2 * np.pi * base["hour"] / 24)
    base = base.drop(columns=["hour"])
    for fam, names in (("A", CAL), ("B", BOOK)):
        frame = pd.concat([base, pd.DataFrame({n: transformed[n] for n in names}, index=ev.index)], axis=1)
        v, n_cc = vif(frame)
        report[f"vif_family_{fam}"] = {"complete_cases": n_cc, "vif": v}
        for n in names:
            corr = {bcol: round(float(spearmanr(transformed[n], base[bcol], nan_policy="omit").statistic), 3) for bcol in base}
            top = sorted(corr.items(), key=lambda kv: -abs(kv[1]))[:3]
            report["features"][n]["top_baseline_spearman"] = top
            report["features"][n]["vif"] = v.get(n)
        within = pd.DataFrame({n: transformed[n] for n in names}).corr(method="spearman").round(3)
        report[f"within_family_spearman_{fam}"] = within.to_dict()

    # promotion
    for n, f in report["features"].items():
        s = f["signal"]
        thr = 0.10 if n in BINARY else 0.02
        same_sign = all(np.sign(h) == np.sign(s["effect"]) and h != 0 for h in s["halves_effect"])
        f["promising"] = bool(same_sign and abs(s["effect"]) >= thr and (f["vif"] or 99) < 5)
    report["family_promoted"] = {fam: any(report["features"][n]["promising"] for n in names)
                                 for fam, names in (("A_calendar", CAL), ("B_books", BOOK))}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, default=str))
    ev.to_csv(OUT / "eurusd_events_features.csv.gz", index=False)

    print(f"\nEUR/USD F0 events (development): {len(ev)}; books cover {int(book_rows.sum())} (halves cut {book_mid})")
    print(f"{'feature':<26}{'cover':>7}{'skew':>7}{'kurt':>7}{'KS':>6}  transform")
    for n, f in report["features"].items():
        r = f["raw"]
        print(f"{n:<26}{f['coverage']:>7.2f}{r['skew']:>7.2f}{r['excess_kurtosis']:>7.1f}{(f['ks_halves'] or 0):>6.2f}  {f['transform']}"
              + ("  +rolling rank" if f.get("rolling_rank_added") else ""))
    print(f"\n{'feature':<26}{'effect':>8}{'CI95':>20}{'halves':>18}{'VIF':>6}  top baseline corr / quintiles  -> promising")
    for n, f in report["features"].items():
        s = f["signal"]
        extra = s.get("mean_y_by_quintile") or s.get("mean_y_0_1")
        print(f"{n:<26}{s['effect']:>8.3f}{str(s['effect_ci95']):>20}{str(s['halves_effect']):>18}{(f['vif'] or 0):>6.1f}  "
              f"{f['top_baseline_spearman'][:2]} {extra}  -> {f['promising']}")
        if "signal_rolling_rank" in f:
            rr = f["signal_rolling_rank"]
            print(f"{'   (rolling rank)':<26}{rr['effect']:>8.3f}{str(rr['effect_ci95']):>20}{str(rr['halves_effect']):>18}")
    print(f"\nVIF A: {report['vif_family_A']}\nVIF B: {report['vif_family_B']}")
    print(f"family promoted: {report['family_promoted']}\nsaved to {OUT}")


if __name__ == "__main__":
    main()
