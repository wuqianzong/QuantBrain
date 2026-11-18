"""s04c trigger comparison (decision D-016): which trigger gives the gate the most usable information after cost?

Every trigger event yields a long and a short candidate; the label, features, models and walk-forward are the same
for all triggers. Development data only.

Run:  OMP_NUM_THREADS=2 python -m research.p5_ml.s04c_trigger_compare T0     (one trigger)
      python -m research.p5_ml.s04c_trigger_compare compare                  (table of finished triggers)
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import QuantileTransformer

from research.p5_ml.s01_fade_final_round import FOLDERS
from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.s03_eurusd_screen import TIMED, calendar_features
from research.p5_ml.s03_stop_test import FOLDS
from research.p5_ml.s04_p5_features import h4_key, ind, ohlcv, read_m15
from research.p5_ml.s04b_walk_forward import GB, to_np, walk_forward
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development

OUT = ART / "p5_ml/s04c_triggers"
SEED = 42
N_PERM = 20
MIDPOINT = "2019-09"
HORIZON = pd.Timedelta(hours=12)
MAX_STALE = pd.Timedelta(hours=2)
N_TRIGGERS = 6
BONF = (100 * 0.05 / N_TRIGGERS / 2, 100 - 100 * 0.05 / N_TRIGGERS / 2)
TRIGGERS = {"T0": "every H1 close, UTC hour = 0 mod 4", "T1": "H1 close through Bollinger band (F0)",
            "T2": "first M15 touch of previous H1 band", "T3": "H4 close through H4 Bollinger band",
            "T4": "first M15 touch of previous NY-day high/low", "T5": "first H1 close after a high-impact release"}
P5 = ["h4_hist_atr", "h4_hist_slope", "h4_trend_sma50", "flow_alignment", "h4_ret3", "h4_adx", "h4_di_balance",
      "h4_di_floor", "h4_trend_persistence", "dev_sma100_h4", "h1_hist_slope3", "h1_vol_change", "h1_rel_volume",
      "h1_range_vs_h4", "atr_ratio_h1_h4", "h1_breach", "h1_breach_prev", "h1_rsi_signed", "dist_ma_z", "h1_ker10",
      "h1_rsi_accel", "h1_atr_pct"]
GENERIC = ["hour", "dow", "spread_atr", "bandwidth", "band_pos", "ret24", "sma_dist", "sma_slope", "body_ratio", "range_atr"]
CAL = ["A1_news_in_bar", "A2_hours_since_high", "A3_hours_to_next_high", "A4_surprise_signed"]
EVENT = ["with_event", "ev_stretch"]
FEATURES = P5 + GENERIC + CAL + EVENT
# features that flip with the trade side d (the rest are side-free, or computed per side below)
SIGNED = {"h4_hist_atr", "h4_hist_slope", "h4_trend_sma50", "flow_alignment", "h4_ret3", "h4_di_balance", "dev_sma100_h4",
          "h1_hist_slope3", "h1_rsi_signed", "dist_ma_z", "h1_rsi_accel", "band_pos", "ret24", "sma_dist", "sma_slope"}


def run_length(mask):
    out = np.zeros(len(mask))
    run = 0
    for j, m in enumerate(mask):
        run = run + 1 if m else 0
        out[j] = min(run, 90)
    return out


# ---------------------------------------------------------------- market data and per-bar features
def load(folder):
    bid, ask = read_m15(ART / folder / "raw/m15_bid.csv.gz"), read_m15(ART / folder / "raw/m15_ask.csv.gz")
    idx = bid.index.intersection(ask.index)
    idx = idx[idx + pd.Timedelta(minutes=15) <= TEST_START]
    bid, ask = bid.loc[idx], ask.loc[idx]
    h1 = ohlcv(bid, bid.index.floor("1h"))
    h1 = h1[h1.index + pd.Timedelta(hours=1) <= TEST_START]
    key4 = h4_key(bid.index)
    h4 = ohlcv(bid[key4.notna()], key4[key4.notna()])
    h4 = h4[h4.index + pd.Timedelta(hours=4) <= TEST_START]
    require_bars_before_test(list(h1.index + pd.Timedelta(hours=1)))
    return bid, ask, h1, h4


def bar_features(h1, h4):
    """Per-H1-bar features, written for the long side (d = +1). SIGNED columns flip for d = -1; per-side columns
    (h1_breach*, h4_trend_persistence) are returned separately for each side."""
    I1, I4 = ind(h1), ind(h4)
    o, hh, ll, c, v = (h1[x].to_numpy() for x in ("open", "high", "low", "close", "volume"))
    c4, hh4, ll4 = h4["close"].to_numpy(), h4["high"].to_numpy(), h4["low"].to_numpy()
    h1_end = (h1.index + pd.Timedelta(hours=1)).tz_convert(None).to_numpy()
    h4_end = (h4.index + pd.Timedelta(hours=4)).tz_convert(None).to_numpy()
    k = np.searchsorted(h4_end, h1_end, side="right") - 1
    kk = np.clip(k, 3, None)
    a1, a4 = I1["atr"], I4["atr"][kk]
    dsum = (I4["dip"] + I4["dim"])[kk]
    n = len(c)
    atr_pct = np.full(n, np.nan)
    atr_pct[500:] = (sliding_window_view(a1, 500)[:-1] < a1[500:, None]).mean(1)
    cs = pd.Series(c)
    prev = cs.shift(1).rolling(20)
    path = cs.diff().abs().rolling(10).sum().to_numpy()
    vol_med = pd.Series(v).shift(1).rolling(100).median().to_numpy()
    r = I1["rsi"]
    lag = lambda x, s: np.r_[np.full(s, np.nan), x[:-s]]
    trend_ok = I4["adx"] > 25
    run_up, run_dn = run_length(trend_ok & (I4["dip"] > I4["dim"])), run_length(trend_ok & (I4["dim"] > I4["dip"]))
    mid = (I1["up"] + I1["lo"]) / 2
    rng = hh - ll
    with np.errstate(divide="ignore", invalid="ignore"):
        F = pd.DataFrame({
            "h4_hist_atr": I4["hist"][kk] / a4, "h4_hist_slope": (I4["hist"][kk] - I4["hist"][kk - 1]) / a4,
            "h4_trend_sma50": (c4[kk] - I4["sma50"][kk]) / a4, "flow_alignment": np.sign(c4[kk] - I4["sma25"][kk]),
            "h4_ret3": (c4[kk] - c4[kk - 3]) / a4, "h4_adx": I4["adx"][kk],
            "h4_di_balance": np.where(dsum > 0, (I4["dip"] - I4["dim"])[kk] / dsum, np.nan),
            "h4_di_floor": np.where(dsum > 0, np.minimum(I4["dip"], I4["dim"])[kk] / dsum, np.nan),
            "dev_sma100_h4": (c - I4["sma100"][kk]) / a4,
            "h1_hist_slope3": (I1["hist"] - lag(I1["hist"], 3)) / a1,
            "h1_vol_change": np.where((v > 0) & (lag(v, 2) > 0), np.log(v / lag(v, 2)), np.nan),
            "h1_rel_volume": np.where(vol_med > 0, np.log(pd.Series(v).rolling(3).mean().to_numpy() / vol_med), np.nan),
            "h1_range_vs_h4": np.where((rng > 0) & (hh4[kk] > ll4[kk]), np.log(rng / (hh4[kk] - ll4[kk])), np.nan),
            "atr_ratio_h1_h4": np.log(a1 / a4), "h1_rsi_signed": (r - 50) / 50,
            "dist_ma_z": ((cs - prev.mean()) / prev.std(ddof=1)).to_numpy(),
            "h1_ker10": np.where(path > 0, np.abs(c - lag(c, 10)) / path, np.nan),
            "h1_rsi_accel": (r - lag(r, 3)) - (lag(r, 3) - lag(r, 6)), "h1_atr_pct": atr_pct,
            "bandwidth": (I1["up"] - I1["lo"]) / a1, "band_pos": (c - mid) / (I1["up"] - mid),
            "ret24": (c - lag(c, 24)) / a1, "sma_dist": (c - I1["sma100"]) / a1,
            "sma_slope": (I1["sma100"] - lag(I1["sma100"], 24)) / a1,
            "body_ratio": np.where(rng > 0, np.abs(c - o) / rng, 0.0), "range_atr": rng / a1,
        })
        side = {+1: {"h1_breach": (hh - I1["up"]) / a1, "h1_breach_prev": lag(hh - I1["up"], 1) / a1,
                     "h4_trend_persistence": np.log1p(run_up[kk])},
                -1: {"h1_breach": (I1["lo"] - ll) / a1, "h1_breach_prev": lag(I1["lo"] - ll, 1) / a1,
                     "h4_trend_persistence": np.log1p(run_dn[kk])}}
    ok = (np.isfinite(a1) & (a1 > 0) & np.isfinite(I1["up"]) & np.isfinite(I1["sma100"]) & (k >= 3)
          & (np.arange(n) >= 100) & np.isfinite(a4) & (a4 > 0))
    return F, side, ok, I1, a1, h1_end


# ---------------------------------------------------------------- triggers: (t, b, level, price) per event
def events_for(T, pair, bid, h1, h4, I1):
    o, c = h1["open"].to_numpy(), h1["close"].to_numpy()
    up, lo = I1["up"], I1["lo"]
    h1_end = h1.index + pd.Timedelta(hours=1)
    ev = []
    if T == "T0":
        sel = np.flatnonzero(h1_end.hour % 4 == 0)
        ev = [(h1_end[i], 0, np.nan, c[i]) for i in sel]
    elif T == "T1":
        for i in np.flatnonzero((o < up) & (c > up)):
            ev.append((h1_end[i], 1, up[i], c[i]))
        for i in np.flatnonzero((o > lo) & (c < lo)):
            ev.append((h1_end[i], -1, lo[i], c[i]))
    elif T == "T2":
        hour = bid.index.floor("1h")
        pos = {t: j for j, t in enumerate(h1.index)}
        bh, bl, bc, bo = (bid[x].to_numpy() for x in ("high", "low", "close", "open"))
        starts = np.flatnonzero(np.r_[True, hour[1:] != hour[:-1]])
        ends = np.r_[starts[1:], len(bid)]
        for s, e in zip(starts, ends):
            j = pos.get(hour[s])
            if j is None or j < 1:
                continue
            U, L = up[j - 1], lo[j - 1]
            if not (np.isfinite(U) and L < bo[s] < U):
                continue
            for m in range(s, e):
                tu, tl = bh[m] >= U, bl[m] <= L
                if tu and tl:
                    break
                if tu or tl:
                    ev.append((bid.index[m] + pd.Timedelta(minutes=15), 1 if tu else -1, U if tu else L, bc[m]))
                    break
    elif T == "T3":
        I4 = ind(h4)
        o4, c4 = h4["open"].to_numpy(), h4["close"].to_numpy()
        e4 = h4.index + pd.Timedelta(hours=4)
        for i in np.flatnonzero((o4 < I4["up"]) & (c4 > I4["up"])):
            ev.append((e4[i], 1, I4["up"][i], c4[i]))
        for i in np.flatnonzero((o4 > I4["lo"]) & (c4 < I4["lo"])):
            ev.append((e4[i], -1, I4["lo"][i], c4[i]))
    elif T == "T4":
        ny = bid.index.tz_convert("America/New_York").tz_localize(None)
        day = np.array((ny - pd.Timedelta(hours=17)).floor("1D"))
        bh, bl, bc = (bid[x].to_numpy() for x in ("high", "low", "close"))
        starts = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
        ends = np.r_[starts[1:], len(bid)]
        for q in range(1, len(starts)):
            ps, pe, s, e = starts[q - 1], ends[q - 1], starts[q], ends[q]
            if (day[s] - day[ps]) > np.timedelta64(4, "D"):
                continue
            PH, PL = bh[ps:pe].max(), bl[ps:pe].min()
            hit_u = np.flatnonzero(bh[s:e] >= PH)
            hit_l = np.flatnonzero(bl[s:e] <= PL)
            mu = hit_u[0] if len(hit_u) else None
            ml = hit_l[0] if len(hit_l) else None
            if mu is not None and mu != ml:
                ev.append((bid.index[s + mu] + pd.Timedelta(minutes=15), 1, PH, bc[s + mu]))
            if ml is not None and ml != mu:
                ev.append((bid.index[s + ml] + pd.Timedelta(minutes=15), -1, PL, bc[s + ml]))
    elif T == "T5":
        cal = pd.read_csv(ART / "p5_ml/s02_data/calendar_clean.csv.gz")
        cal = cal[cal["time_quality"].isin(TIMED) & (cal["impact"] == "High") & cal["Currency"].isin(pair.split("_"))]
        rt = pd.to_datetime(cal["time_utc"], utc=True, format="ISO8601")
        tt = np.unique((rt.dt.floor("1h") + pd.Timedelta(hours=1)).dt.tz_convert(None).to_numpy())
        pos = {t: i for i, t in enumerate(h1_end.tz_convert(None).to_numpy())}
        for t in tt:
            i = pos.get(np.datetime64(t, "ns"))
            if i is None or c[i] == o[i]:
                continue
            ev.append((h1_end[i], int(np.sign(c[i] - o[i])), o[i], c[i]))
    return pd.DataFrame(ev, columns=["t", "b", "level", "price"]).sort_values("t").reset_index(drop=True)


def candidates(T, pair, folder):
    bid, ask, h1, h4 = load(folder)
    F, side, ok, I1, a1, h1_end = bar_features(h1, h4)
    ev = events_for(T, pair, bid, h1, h4, I1)
    ev = ev[ev["t"] <= TEST_START - HORIZON]
    t_np = ev["t"].dt.tz_convert(None).to_numpy()
    i = np.searchsorted(h1_end, t_np, side="right") - 1                  # last H1 bar completed by t
    m_start = bid.index.tz_convert(None).to_numpy()
    e = np.searchsorted(m_start, t_np)                                    # M15 bar opening at t
    x = np.searchsorted(m_start, t_np + np.timedelta64(11 * 60 + 45, "m"), side="right") - 1
    keep = ((i >= 0) & (e < len(m_start)) & (x >= 0)
            & (t_np - h1_end[np.clip(i, 0, None)] < np.timedelta64(1, "h")))
    e_c, x_c = np.clip(e, 0, len(m_start) - 1), np.clip(x, 0, len(m_start) - 1)
    keep &= (m_start[e_c] == t_np) & ((t_np + np.timedelta64(11 * 60 + 45, "m") - m_start[x_c]) <= MAX_STALE.to_timedelta64())
    keep &= ok[np.clip(i, 0, None)]
    ev, i, e, x = ev[keep].reset_index(drop=True), i[keep], e[keep], x[keep]
    bo, bc = bid["open"].to_numpy(), bid["close"].to_numpy()
    ao, ac = ask["open"].to_numpy(), ask["close"].to_numpy()
    u = a1[i]
    parts = []
    for d in (1, -1):
        X = F.iloc[i].reset_index(drop=True).copy()
        for col in SIGNED:
            X[col] = d * X[col]
        for col, vals in side[d].items():
            X[col] = vals[i]
        X["hour"], X["dow"] = ev["t"].dt.hour.to_numpy(), ev["t"].dt.weekday.to_numpy()
        X["spread_atr"] = (ao[e] - bo[e]) / u
        X["with_event"] = d * ev["b"].to_numpy()
        # T0 has no trigger level: a constant 0 (an all-NaN column breaks the tree binner; same information)
        X["ev_stretch"] = np.nan_to_num(d * (ev["price"].to_numpy() - ev["level"].to_numpy()) / u, nan=0.0)
        X["y"] = ((bc[x] - ao[e]) if d == 1 else (bo[e] - ac[x])) / u
        X["d"], X["b"], X["event_id"] = d, ev["b"].to_numpy(), np.arange(len(ev))
        X["t"], X["label_end"] = ev["t"], ev["t"] + HORIZON
        parts.append(X)
    df = pd.concat(parts, ignore_index=True)
    base, quote = pair.split("_")
    cal = calendar_features(df.assign(b=df["d"]), base=base, quote=quote)
    for col in CAL:
        df[col] = cal[col].to_numpy()
    df["pair"], df["month"] = pair, df["t"].dt.strftime("%Y-%m")
    return df


# ---------------------------------------------------------------- evaluation
def block_ci(fn, months, rng, draws=1000, q=(2.5, 97.5)):
    um = np.unique(months)
    groups = {m: np.flatnonzero(months == m) for m in um}
    vals = [fn(np.concatenate([groups[m] for m in rng.choice(um, len(um))])) for _ in range(draws)]
    vals = [v for v in vals if np.isfinite(v)]
    return [round(float(np.percentile(vals, q[0])), 4), round(float(np.percentile(vals, q[1])), 4)]


def rho(a, b):
    return float(spearmanr(a, b).statistic) if len(a) > 10 else np.nan


def evaluate(pred, sel, y, months, pairs, oof, rng, bonferroni=True):
    s = sel & oof
    po, yo, mo, pa = pred[oof], y[oof], months[oof], pairs[oof]
    res = {"candidates": int(oof.sum()), "selected": int(s.sum()), "all_mean": round(float(yo.mean()), 4),
           "selected_mean": round(float(y[s].mean()), 4),
           "selected_ci95": block_ci(lambda ix: y[s][ix].mean(), months[s], rng),
           "rho": round(rho(po, yo), 4),
           "rho_ci95": block_ci(lambda ix: rho(po[ix], yo[ix]), mo, rng, draws=500)}
    if bonferroni:
        res["rho_ci_bonf"] = block_ci(lambda ix: rho(po[ix], yo[ix]), mo, rng, draws=1000, q=BONF)
    res["rho_by_pair"] = {p: round(rho(po[pa == p], yo[pa == p]), 4) for p in FOLDERS}
    res["rho_halves"] = [round(rho(po[mo < MIDPOINT], yo[mo < MIDPOINT]), 4), round(rho(po[mo >= MIDPOINT], yo[mo >= MIDPOINT]), 4)]
    q = np.digitize(po, np.percentile(po, (20, 40, 60, 80)))
    res["by_quintile"] = [round(float(yo[q == k].mean()), 4) for k in range(5)]
    return res


def run(T):
    rng = np.random.default_rng(SEED)
    parts, inputs = [], {}
    for p, f in FOLDERS.items():
        inputs[p] = {s: sha(ART / f / f"raw/m15_{s}.csv.gz") for s in ("bid", "ask")}
        parts.append(candidates(T, p, f))
        print(f"{T} {p}: {len(parts[-1]) // 2} events", flush=True)
    df = pd.concat(parts, ignore_index=True)
    df["t"] = pd.to_datetime(df["t"], utc=True)
    df["label_end"] = pd.to_datetime(df["label_end"], utc=True)
    require_development(list(df["t"] - pd.Timedelta(minutes=15)), list(df["label_end"]))
    times, le = to_np(df["t"]), to_np(df["label_end"])
    months, pairs = df["month"].to_numpy(), df["pair"].to_numpy()
    first = np.datetime64(FOLDS[0][0].replace(tzinfo=None))
    oof = times >= first
    X = df[FEATURES].to_numpy(float)
    y = df["y"].to_numpy()
    yc = np.clip(y, -5, 5)
    G = lambda: HistGradientBoostingRegressor(**GB)
    L = lambda: make_pipeline(SimpleImputer(strategy="median"),
                              QuantileTransformer(n_quantiles=500, output_distribution="normal", subsample=100_000,
                                                  random_state=SEED), Ridge(alpha=1.0))
    rho_req = float(-y[oof].mean() / (1.4 * y[oof].std()))
    report = {"study": "s04c_trigger_compare (D-016)", "trigger": T, "definition": TRIGGERS[T], "inputs": inputs,
              "events": int(df["event_id"].groupby(df["pair"]).nunique().sum()), "candidates": int(len(df)),
              "oof_candidates": int(oof.sum()), "features": FEATURES,
              "cost_mean_R": round(float(-y[oof].mean()), 4), "sd_R": round(float(y[oof].std()), 4),
              "rho_req": round(rho_req, 4), "results": {}}
    print(f"{T}: {len(df)} candidates, oof {int(oof.sum())}, cost {-y[oof].mean():.4f} R, sd {y[oof].std():.3f}, "
          f"rho_req {rho_req:.4f}", flush=True)

    pred_g, sel_g = walk_forward(X, yc, times, le, G)
    report["results"]["G"] = evaluate(pred_g, sel_g, y, months, pairs, oof, rng)
    pred_l, sel_l = walk_forward(X, yc, times, le, L)
    report["results"]["L"] = evaluate(pred_l, sel_l, y, months, pairs, oof, rng, bonferroni=False)
    for k in ("G", "L"):
        r = report["results"][k]
        print(f"  {k}: rho {r['rho']:+.4f} CI {r['rho_ci95']}  selected {r['selected_mean']:+.4f} CI {r['selected_ci95']}", flush=True)
    if T in ("T1", "T2", "T3", "T4", "T5"):          # descriptive: with- vs against-event side
        w = df["with_event"].to_numpy()
        report["by_side"] = {name: {"all_mean": round(float(y[oof & m].mean()), 4),
                                    "rho": round(rho(pred_g[oof & m], y[oof & m]), 4)}
                             for name, m in (("with_event", w == 1), ("against_event", w == -1))}

    perm = np.random.default_rng(SEED + 1)
    null_sel, null_rho = [], []
    for j in range(N_PERM):
        pred, sel = walk_forward(X, yc, times, le, G, shuffle_rng=perm)
        null_sel.append(float(y[sel & oof].mean())); null_rho.append(rho(pred[oof], y[oof]))
        print(f"  null {j + 1}/{N_PERM}: selected {null_sel[-1]:+.4f} rho {null_rho[-1]:+.4f}", flush=True)
    report["null"] = {"selected": [round(v, 4) for v in null_sel], "rho": [round(v, 4) for v in null_rho],
                      "p95_selected": round(float(np.percentile(null_sel, 95)), 4),
                      "p95_rho": round(float(np.percentile(null_rho, 95)), 4)}

    # positive control planted at this trigger's rho_req (shared per event, flips with side d)
    ev_key = pd.factorize(df["pair"] + ":" + df["event_id"].astype(str))[0]
    s = np.random.default_rng(SEED).standard_normal(ev_key.max() + 1)[ev_key] * df["d"].to_numpy()
    target = max(rho_req, 0.01)
    lo_, hi_ = 0.0, 3.0
    for _ in range(40):
        lam = (lo_ + hi_) / 2
        lo_, hi_ = (lam, hi_) if rho(s, y + lam * s) < target else (lo_, lam)
    ypc = y + lam * s
    pred, sel = walk_forward(np.c_[X, s], np.clip(ypc, -5, 5), times, le, G)
    pc = evaluate(pred, sel, ypc, months, pairs, oof, rng, bonferroni=False)
    pc.update(lam=round(float(lam), 4), planted_rho=round(rho(s, ypc), 4), detected=bool(pc["rho_ci95"][0] > 0))
    report["positive_control"] = pc
    print(f"  positive control planted {pc['planted_rho']}: rho {pc['rho']:+.4f} CI {pc['rho_ci95']} -> {pc['detected']}", flush=True)

    g = report["results"]["G"]
    headroom = g["rho"] / rho_req if rho_req > 0 else np.nan
    crit = {"C1_rho_bonferroni_ci": bool(g["rho"] > 0 and g["rho_ci_bonf"][0] > 0),
            "C2_headroom_ge_1": bool(headroom >= 1),
            "C3_beats_null_p95": bool(g["selected_mean"] > report["null"]["p95_selected"]),
            "C4_pairs_5_of_7_and_halves": bool(sum(v > 0 for v in g["rho_by_pair"].values()) >= 5 and all(h > 0 for h in g["rho_halves"])),
            "C5_positive_control": pc["detected"]}
    verdict = ("inconclusive (underpowered)" if not crit["C5_positive_control"]
               else "advances" if all(crit.values()) else "fails")
    report.update(headroom=round(float(headroom), 3), criteria=crit, verdict=verdict)
    out = OUT / T
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(report, indent=2, default=str))
    print(f"\n{T} ({TRIGGERS[T]}): headroom {headroom:.3f} (rho {g['rho']:+.4f} / req {rho_req:.4f})")
    print(f"  quintiles {g['by_quintile']}\n  rho by pair {g['rho_by_pair']}  halves {g['rho_halves']}")
    print(f"  null p95 selected {report['null']['p95_selected']:+.4f}, rho {report['null']['p95_rho']:+.4f}")
    if "by_side" in report:
        print(f"  by side {report['by_side']}")
    print(f"  criteria {crit}\n  VERDICT: {verdict}\nsaved to {out}")


def compare():
    rows = {}
    for T in TRIGGERS:
        f = OUT / T / "summary.json"
        if f.exists():
            r = json.loads(f.read_text())
            g = r["results"]["G"]
            rows[T] = {"definition": r["definition"], "events": r["events"], "oof_candidates": r["oof_candidates"],
                       "cost_R": r["cost_mean_R"], "rho_req": r["rho_req"], "rho": g["rho"], "rho_ci95": g["rho_ci95"],
                       "rho_ci_bonf": g["rho_ci_bonf"], "headroom": r["headroom"], "selected_mean": g["selected_mean"],
                       "null_p95": r["null"]["p95_selected"], "ridge_rho": r["results"]["L"]["rho"],
                       "pc_detected": r["positive_control"]["detected"], "verdict": r["verdict"]}
    (OUT / "compare.json").write_text(json.dumps(rows, indent=2))
    print(f"{'T':<4}{'events':>8}{'cost':>8}{'rho_req':>9}{'rho':>9}{'bonf CI':>20}{'headroom':>10}{'sel':>9}{'null95':>9}{'ridge':>8}  verdict")
    for T, r in sorted(rows.items(), key=lambda kv: -kv[1]["headroom"]):
        print(f"{T:<4}{r['events']:>8}{r['cost_R']:>8.3f}{r['rho_req']:>9.4f}{r['rho']:>+9.4f}{str(r['rho_ci_bonf']):>20}"
              f"{r['headroom']:>10.2f}{r['selected_mean']:>+9.3f}{r['null_p95']:>+9.3f}{r['ridge_rho']:>+8.4f}  {r['verdict']}")


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "T0"
    compare() if arg == "compare" else run(arg)
