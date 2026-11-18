"""s04d exhaustive trigger mining (decision D-017).

Tier 1 (discovery, 2015-01 .. 2019-12 only): raw edge with a Romano-Wolf max-t, and a one-fold gate headroom proxy.
Tier 2 (confirmation, 2020-01 .. 2024-05-02 out-of-fold): the D-016 harness on the mechanically selected configurations.

Run:  OMP_NUM_THREADS=2 python -m research.p5_ml.s04d_trigger_mine mine 0 2      (and 'mine 1 2' in parallel)
      python -m research.p5_ml.s04d_trigger_mine merge
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04d_trigger_mine confirm 0 2   (and 'confirm 1 2')
      python -m research.p5_ml.s04d_trigger_mine report
"""

from __future__ import annotations

import json
import pickle
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingRegressor

from research.p5_ml.s01_fade_final_round import FOLDERS
from research.p5_ml.s01_replication import ART
from research.p5_ml.s03_eurusd_screen import TIMED, calendar_features
from research.p5_ml.s04_p5_features import ohlcv
from research.p5_ml.s04b_walk_forward import GB
from research.p5_ml.s04c_trigger_compare import CAL, FEATURES as F36, SIGNED, bar_features, block_ci, load, rho
from research.p5_ml.split import TEST_START, require_development

OUT = ART / "p5_ml/s04d_trigger_mine"
SEED = 42
HORIZONS = (4, 12, 24, 48)
DISC_END = pd.Timestamp("2020-01-01", tz="UTC")
GATE_SPLIT = pd.Timestamp("2018-01-01", tz="UTC")
EMBARGO = pd.Timedelta(hours=72)
MAX_STALE = np.timedelta64(2, "h")
FEATS = [f for f in F36 if f != "ev_stretch"]
NY = "America/New_York"
USD_SIGN = {"EUR_USD": -1, "GBP_USD": -1, "AUD_USD": -1, "NZD_USD": -1, "USD_JPY": 1, "USD_CAD": 1, "USD_CHF": 1}
N_BOOT = 1000
TOP_GATE, MAX_H_PER_TRIGGER = 12, 2
MIN_TRAIN, MIN_TEST = 2000, 1000
CONFIRM_FOLDS = [(datetime(y, 1, 1, tzinfo=timezone.utc), datetime(y + 1, 1, 1, tzinfo=timezone.utc)) for y in range(2020, 2024)]
CONFIRM_FOLDS.append((datetime(2024, 1, 1, tzinfo=timezone.utc), TEST_START))


# ---------------------------------------------------------------- indicator helpers (vectorised, research-grade)
S = lambda x: pd.Series(x)
sma = lambda x, n: S(x).rolling(n).mean().to_numpy()
ema = lambda x, n: S(x).ewm(span=n, adjust=False).mean().to_numpy()


def lag(x, k=1):
    return np.r_[np.full(k, np.nan), x[:-k]]


def atr(h, l, c, n=14):
    pc = lag(c)
    tr = np.nanmax(np.c_[h - l, np.abs(h - pc), np.abs(l - pc)], axis=1)
    return sma(tr, n)


def rsi(c, n):
    d = np.diff(c, prepend=np.nan)
    up = S(np.where(d > 0, d, 0.0)).ewm(alpha=1 / n, adjust=False).mean()
    dn = S(np.where(d < 0, -d, 0.0)).ewm(alpha=1 / n, adjust=False).mean()
    return (100 - 100 / (1 + up / dn)).to_numpy()


def cross_up(a, b):
    return (lag(a) <= lag(b)) & (a > b)


def cross_dn(a, b):
    return (lag(a) >= lag(b)) & (a < b)


def sig(up, dn):
    b = np.zeros(len(up), int)
    b[np.nan_to_num(up, nan=0).astype(bool)] = 1
    b[np.nan_to_num(dn, nan=0).astype(bool) & (b == 0)] = -1
    b[np.nan_to_num(up, nan=0).astype(bool) & np.nan_to_num(dn, nan=0).astype(bool)] = 0
    return b


def tf_triggers(o, h, l, c):
    """53 triggers on one timeframe's bars. Returns name -> event sign array (0 = no event)."""
    T = {}
    a14 = atr(h, l, c)
    with np.errstate(invalid="ignore", divide="ignore"):
        for n in (10, 20, 50):
            m, sd = sma(c, n), S(c).rolling(n).std(ddof=0).to_numpy()
            for k in (1.5, 2.0, 2.5, 3.0):
                up, lo = m + k * sd, m - k * sd
                T[f"bb{n}_{k}"] = sig((o < up) & (c > up), (o > lo) & (c < lo))
        for N in (10, 20, 55, 100):
            hh, ll = lag(S(h).rolling(N).max().to_numpy()), lag(S(l).rolling(N).min().to_numpy())
            T[f"donch{N}"] = sig((c > hh) & ~(lag(c) > lag(hh)), (c < ll) & ~(lag(c) < lag(ll)))
        e20 = ema(c, 20)
        for mlt in (1.5, 2.0, 3.0):
            up, lo = e20 + mlt * a14, e20 - mlt * a14
            T[f"kelt{mlt}"] = sig((o < up) & (c > up), (o > lo) & (c < lo))
        for n in (7, 14):
            r = rsi(c, n)
            for lo_, hi_ in ((20, 80), (30, 70)):
                T[f"rsi{n}_{lo_}_enter"] = sig(cross_up(r, np.full_like(r, hi_)), cross_dn(r, np.full_like(r, lo_)))
                T[f"rsi{n}_{lo_}_leave"] = sig(cross_up(r, np.full_like(r, lo_)), cross_dn(r, np.full_like(r, hi_)))
        z = np.zeros_like(c)
        m1 = ema(c, 10) - ema(c, 21); s1 = sma(m1, 7)
        m2 = ema(c, 12) - ema(c, 26); s2 = ema(m2, 9)
        T["macd10_signal"], T["macd10_zero"] = sig(cross_up(m1, s1), cross_dn(m1, s1)), sig(cross_up(m1, z), cross_dn(m1, z))
        T["macd12_signal"], T["macd12_zero"] = sig(cross_up(m2, s2), cross_dn(m2, s2)), sig(cross_up(m2, z), cross_dn(m2, z))
        for n in (20, 50, 100, 200):
            s_ = sma(c, n)
            T[f"sma{n}_cross"] = sig(cross_up(c, s_), cross_dn(c, s_))
        for f_, s_ in ((5, 20), (10, 50), (20, 100), (50, 200)):
            a, b = ema(c, f_), ema(c, s_)
            T[f"ema{f_}_{s_}"] = sig(cross_up(a, b), cross_dn(a, b))
        hh14, ll14 = S(h).rolling(14).max().to_numpy(), S(l).rolling(14).min().to_numpy()
        K = 100 * (c - ll14) / (hh14 - ll14)
        D = sma(K, 3)
        T["stoch_x"] = sig(cross_up(K, D) & (D < 20), cross_dn(K, D) & (D > 80))
        m, sd = sma(c, 20), S(c).rolling(20).std(ddof=0).to_numpy()
        bw = 4 * sd / m
        pct = S(bw).rolling(250).rank(pct=True).to_numpy()
        for p in (10, 20):
            sq = lag(S((pct < p / 100).astype(float)).rolling(5).max().to_numpy())
            T[f"squeeze{p}"] = sig((o < m + 2 * sd) & (c > m + 2 * sd) & (sq == 1), (o > m - 2 * sd) & (c < m - 2 * sd) & (sq == 1))
        rng = h - l
        for k in (1.5, 2.0, 3.0):
            big = rng > k * lag(a14)
            T[f"rangex{k}"] = sig(big & (c > o), big & (c < o))
        inside = (lag(h) < lag(h, 2)) & (lag(l) > lag(l, 2))
        T["inside_break"] = sig(inside & (c > lag(h, 2)), inside & (c < lag(l, 2)))
        nr7 = lag(rng) <= lag(S(rng).rolling(7).min().to_numpy())
        T["nr7_break"] = sig(nr7 & (c > lag(h)), nr7 & (c < lag(l)))
        T["engulf"] = sig((lag(c) < lag(o)) & (c > o) & (c >= lag(o)) & (o <= lag(c)),
                          (lag(c) > lag(o)) & (c < o) & (c <= lag(o)) & (o >= lag(c)))
        uw, lw = h - np.maximum(o, c), np.minimum(o, c) - l
        okr = (rng > 0) & (rng >= 0.5 * lag(a14))
        T["pinbar"] = sig(okr & (lw >= 2 / 3 * rng), okr & (uw >= 2 / 3 * rng))
        T["outside"] = sig((h > lag(h)) & (l < lag(l)) & (c > o), (h > lag(h)) & (l < lag(l)) & (c < o))
        dirn = np.sign(np.diff(c, prepend=np.nan))
        for N in (3, 5, 7):
            run_u = S(dirn == 1).rolling(N).sum().to_numpy() == N
            run_d = S(dirn == -1).rolling(N).sum().to_numpy() == N
            T[f"consec{N}"] = sig(run_u & (lag(run_u.astype(float)) != 1), run_d & (lag(run_d.astype(float)) != 1))
    return T


def htf_bars(bid, unit):
    wall = bid.index.tz_convert(NY).tz_localize(None)
    start = (wall - pd.Timedelta(hours=17)).floor(unit) + pd.Timedelta(hours=17)
    end = start + pd.Timedelta(unit)
    key = start.tz_localize(NY, ambiguous="NaT", nonexistent="shift_forward").tz_convert("UTC")
    endk = end.tz_localize(NY, ambiguous="NaT", nonexistent="shift_forward").tz_convert("UTC")
    ok = key.notna() & endk.notna()
    bars = ohlcv(bid[ok], key[ok])
    ends = pd.Series(endk[ok], index=key[ok]).groupby(level=0).first()
    bars["end"] = ends.reindex(bars.index).to_numpy()
    return bars


# ---------------------------------------------------------------- per-pair context: labels, features, events
def pair_context(pair, folder, cal, loaded=None, keep=None):
    bid, ask, h1, h4 = loaded if loaded is not None else load(folder)
    F, side, ok, I1, a1, h1_end = bar_features(h1, h4)
    n = len(h1)
    m_start = bid.index.tz_convert(None).to_numpy()
    e = np.searchsorted(m_start, h1_end)
    e_c = np.clip(e, 0, len(m_start) - 1)
    entry_ok = (e < len(m_start)) & (m_start[e_c] == h1_end)
    bo, bc, ao, ac = bid["open"].to_numpy(), bid["close"].to_numpy(), ask["open"].to_numpy(), ask["close"].to_numpy()
    test_np = np.datetime64(TEST_START.replace(tzinfo=None))
    Y, LE = {}, {}
    for H in HORIZONS:
        # exit after H trading hours = 4H M15 bars (weekend skipped); guard against data holes
        x = e + 4 * H - 1
        x_c = np.clip(x, 0, len(m_start) - 1)
        span = m_start[x_c] + np.timedelta64(15, "m") - h1_end
        valid = (entry_ok & ok & (x < len(m_start)) & (span <= np.timedelta64(H + 52, "h"))
                 & (m_start[x_c] + np.timedelta64(15, "m") <= test_np))
        LE[H] = m_start[x_c] + np.timedelta64(15, "m")
        with np.errstate(invalid="ignore"):
            Y[(1, H)] = np.where(valid, (bc[x_c] - ao[e_c]) / a1, np.nan)
            Y[(-1, H)] = np.where(valid, (bo[e_c] - ac[x_c]) / a1, np.nan)
    t_utc = pd.DatetimeIndex(h1_end).tz_localize("UTC")
    base = F.copy()
    base["hour"], base["dow"] = t_utc.hour, t_utc.weekday
    base["spread_atr"] = np.where(entry_ok, (ao[e_c] - bo[e_c]) / a1, np.nan)
    calf = calendar_features(pd.DataFrame({"t": t_utc, "b": np.ones(n)}), *pair.split("_"))
    X = {}
    for d in (1, -1):
        Xd = base.copy()
        for col in SIGNED:
            Xd[col] = d * Xd[col]
        for col, vals in side[d].items():
            Xd[col] = vals
        for col in CAL:
            Xd[col] = calf[col].to_numpy() * (d if col == "A4_surprise_signed" else 1)
        X[d] = Xd[[f for f in FEATS if f != "with_event"]].to_numpy(float)

    # triggers
    o, hh, ll, c = (h1[x].to_numpy() for x in ("open", "high", "low", "close"))
    trig = {f"H1_{k}": v for k, v in tf_triggers(o, hh, ll, c).items()}
    pos = pd.Series(np.arange(n), index=pd.DatetimeIndex(h1_end))
    for unit, name in (("4h", "H4"), ("1D", "D1")):
        B = htf_bars(bid, unit)
        B = B[pd.DatetimeIndex(B["end"]) <= TEST_START]
        j2i = pos.reindex(pd.DatetimeIndex(B["end"]).tz_convert(None)).to_numpy()
        have = np.isfinite(j2i)
        for k, v in tf_triggers(*(B[x].to_numpy() for x in ("open", "high", "low", "close"))).items():
            b = np.zeros(n, int)
            b[j2i[have].astype(int)] = v[have]
            trig[f"{name}_{k}"] = b
    trig.update(h1_special(pair, h1, h1_end, c, o, hh, ll, I1, cal))
    T0 = np.zeros(n, int)
    T0[pd.DatetimeIndex(h1_end).hour % 4 == 0] = 1
    trig["REF_T0_every4h"] = T0
    if keep is not None:
        trig = {k: v for k, v in trig.items() if k in keep}
    t_month = pd.DatetimeIndex(h1_end).strftime("%Y-%m").to_numpy()
    return {"pair": pair, "t": h1_end, "month": t_month, "Y": Y, "LE": LE, "X": X, "trig": trig, "c": c, "a1": a1, "ok": ok,
            "bb20_2": tf_triggers(o, hh, ll, c)["bb20_2.0"]}


def h1_special(pair, h1, h1_end, c, o, hh, ll, I1, cal):
    n = len(c)
    T = {}
    t = pd.DatetimeIndex(h1_end).tz_localize("UTC")
    start = h1.index
    wall = start.tz_convert(NY).tz_localize(None)
    day = (wall - pd.Timedelta(hours=17)).floor("1D")
    week = (day - pd.to_timedelta((day.dayofweek + 1) % 7, unit="D"))          # week starting Sunday (shifted clock)
    for key, name in ((day, "prevday"), (week, "prevweek")):
        g = pd.DataFrame({"k": key, "h": hh, "l": ll})
        agg = g.groupby("k").agg(h=("h", "max"), l=("l", "min"))
        prev = agg.shift(1)
        PH, PL = prev["h"].reindex(key).to_numpy(), prev["l"].reindex(key).to_numpy()
        up, dn = (c > PH), (c < PL)
        grp = pd.Series(np.asarray(key))
        prior_up = S(up.astype(int)).groupby(grp).cumsum().to_numpy() - up.astype(int)
        prior_dn = S(dn.astype(int)).groupby(grp).cumsum().to_numpy() - dn.astype(int)
        T[f"H1_{name}_break"] = sig(up & (prior_up == 0), dn & (prior_dn == 0))
    step = 1.0 if "JPY" in pair else 0.01
    fl = np.floor(c / step)
    T["H1_bigfigure"] = sig(fl > lag(fl), fl < lag(fl))
    hr = start.tz_convert("UTC").hour.to_numpy()
    date = start.tz_convert("UTC").floor("1D")
    g = pd.DataFrame({"d": date, "h": np.where(hr < 7, hh, np.nan), "l": np.where(hr < 7, ll, np.nan)})
    ar = g.groupby("d").agg(h=("h", "max"), l=("l", "min"))
    AH, AL = ar["h"].reindex(date).to_numpy(), ar["l"].reindex(date).to_numpy()
    win = (hr >= 7) & (hr <= 11)
    up, dn = win & (c > AH), win & (c < AL)
    grp = pd.Series(np.asarray(date))
    pu = S(up.astype(int)).groupby(grp).cumsum().to_numpy() - up.astype(int)
    pd_ = S(dn.astype(int)).groupby(grp).cumsum().to_numpy() - dn.astype(int)
    T["H1_asian_break"] = sig(up & (pu == 0), dn & (pd_ == 0))
    for h_, name in ((7, "london_open"), (13, "ny_open"), (15, "london_fix"), (0, "tokyo")):
        T[f"H1_{name}_bar"] = sig((hr == h_) & (c > o), (hr == h_) & (c < o))
    gap = np.r_[False, np.diff(start.tz_convert(None).to_numpy()) > np.timedelta64(24, "h")]
    T["H1_week_gap"] = sig(gap & (o > lag(c)), gap & (o < lag(c)))
    mon = start.tz_convert("UTC").strftime("%Y-%m").to_numpy()
    dkey = start.tz_convert("UTC").strftime("%Y-%m-%d").to_numpy()
    last_day = pd.Series(dkey).groupby(mon).transform("max").to_numpy() == dkey
    mstart_c = pd.Series(o).groupby(mon).transform("first").to_numpy()
    me = last_day & (hr == 15)
    T["H1_month_end_fix"] = sig(me & (c > mstart_c), me & (c < mstart_c))
    hi = cal[cal["Currency"].isin(pair.split("_"))]
    rt = pd.DatetimeIndex(hi["time_utc"])
    post_t = np.unique((rt.floor("1h") + pd.Timedelta(hours=1)).tz_convert(None).to_numpy())
    pre_t = np.unique((rt.floor("1h") - pd.Timedelta(hours=1)).tz_convert(None).to_numpy())   # bar ending >= 1-2 h before
    is_post, is_pre = np.isin(h1_end, post_t), np.isin(h1_end, pre_t)
    T["H1_post_release"] = sig(is_post & (c > o), is_post & (c < o))
    r24 = c - lag(c, 24)
    T["H1_pre_release"] = sig(is_pre & (r24 > 0), is_pre & (r24 < 0))
    return T


def add_cross_pair(ctxs):
    """USD factor, residual and breadth triggers, aligned on common H1 end times."""
    idx = sorted(set.intersection(*(set(cx["t"]) for cx in ctxs)))
    idx = np.array(idx)
    R, BB = {}, {}
    for cx in ctxs:
        p = cx["pair"]
        s = pd.Series(USD_SIGN[p] * (cx["c"] - lag(cx["c"], 24)) / cx["a1"], index=cx["t"])
        R[p] = s.reindex(idx).to_numpy()
        BB[p] = pd.Series(USD_SIGN[p] * cx["bb20_2"], index=cx["t"]).reindex(idx).to_numpy()
    M = np.nanmean(np.c_[[R[p] for p in R]], axis=0)
    z = lambda x: ((S(x) - S(x).rolling(500).mean()) / S(x).rolling(500).std()).to_numpy()
    zu = z(M)
    breadth_up = np.nansum(np.c_[[BB[p] == 1 for p in BB]], axis=0)
    breadth_dn = np.nansum(np.c_[[BB[p] == -1 for p in BB]], axis=0)
    usd_dir = sig(cross_up(zu, np.full_like(zu, 2.0)), cross_dn(zu, np.full_like(zu, -2.0)))
    br_dir = sig(breadth_up >= 4, breadth_dn >= 4)
    for cx in ctxs:
        p = cx["pair"]
        zr = z(R[p] - M)
        res_dir = sig(cross_up(zr, np.full_like(zr, 2.0)), cross_dn(zr, np.full_like(zr, -2.0)))
        pos = pd.Series(np.arange(len(cx["t"])), index=cx["t"]).reindex(idx).to_numpy().astype(int)
        for name, v in (("X_usd_factor_z2", usd_dir), ("X_residual_z2", res_dir), ("X_breadth4", br_dir)):
            b = np.zeros(len(cx["t"]), int)
            b[pos] = USD_SIGN[p] * v                    # USD direction -> pair direction
            cx["trig"][name] = b


def load_all():
    cal = pd.read_csv(ART / "p5_ml/s02_data/calendar_clean.csv.gz")
    cal = cal[cal["time_quality"].isin(TIMED) & (cal["impact"] == "High")].copy()
    cal["time_utc"] = pd.to_datetime(cal["time_utc"], utc=True, format="ISO8601")
    ctxs = []
    for p, f in FOLDERS.items():
        ctxs.append(pair_context(p, f, cal))
        print(f"loaded {p}: {len(ctxs[-1]['t'])} H1 bars, {len(ctxs[-1]['trig'])} triggers", flush=True)
    add_cross_pair(ctxs)
    return ctxs


def event_rows(ctxs, name, H, start, end):
    """Both-side candidates for one trigger/horizon inside [start, end) (by label end)."""
    out = {k: [] for k in ("X", "y", "d", "b", "t", "le", "month", "pair")}
    s_np, e_np = np.datetime64(start.replace(tzinfo=None)), np.datetime64(end.replace(tzinfo=None))
    for cx in ctxs:
        b = cx["trig"][name]
        i = np.flatnonzero(b != 0)
        i = i[np.isfinite(cx["Y"][(1, H)][i]) & (cx["t"][i] >= s_np) & (cx["LE"][H][i] <= e_np)]
        for d in (1, -1):
            out["X"].append(np.c_[cx["X"][d][i], d * b[i]])
            out["y"].append(cx["Y"][(d, H)][i]); out["d"].append(np.full(len(i), d)); out["b"].append(b[i])
            out["t"].append(cx["t"][i]); out["le"].append(cx["LE"][H][i]); out["month"].append(cx["month"][i]); out["pair"].append(np.full(len(i), cx["pair"]))
    return {k: np.concatenate(v) for k, v in out.items()}


# ---------------------------------------------------------------- tier 1
def mine(part, nparts):
    ctxs = load_all()
    names = sorted(ctxs[0]["trig"])
    mine_names = names[part::nparts]
    disc0 = pd.Timestamp("2015-01-01", tz="UTC")
    months = sorted({m for cx in ctxs for m in cx["month"] if "2015-01" <= m <= "2019-12"})
    mi = {m: j for j, m in enumerate(months)}
    raw, gate = {}, {}
    for q, name in enumerate(mine_names):
        for H in HORIZONS:
            ev = event_rows(ctxs, name, H, disc0, DISC_END)
            require_development(list(pd.DatetimeIndex(ev["t"]).tz_localize("UTC") - pd.Timedelta(hours=1)),
                                list(pd.DatetimeIndex(ev["le"]).tz_localize("UTC")))
            withm = ev["d"] == ev["b"]
            for sname, m in (("with", withm), ("against", ~withm)):
                Ssum, Ncnt = np.zeros(len(months)), np.zeros(len(months))
                np.add.at(Ssum, [mi[x] for x in ev["month"][m]], ev["y"][m])
                np.add.at(Ncnt, [mi[x] for x in ev["month"][m]], 1)
                per_pair = {p: float(ev["y"][m & (ev["pair"] == p)].mean()) if (m & (ev["pair"] == p)).any() else np.nan for p in FOLDERS}
                raw[(name, H, sname)] = {"S": Ssum, "N": Ncnt, "per_pair": per_pair}
            # gate proxy (one fold)
            tr = ev["le"] <= np.datetime64((GATE_SPLIT - EMBARGO).tz_localize(None))
            te = ev["t"] >= np.datetime64(GATE_SPLIT.tz_localize(None))
            res = {"n_train": int(tr.sum()), "n_test": int(te.sum())}
            if tr.sum() >= MIN_TRAIN and te.sum() >= MIN_TEST:
                model = HistGradientBoostingRegressor(**GB).fit(ev["X"][tr], np.clip(ev["y"][tr], -5, 5))
                p_ = model.predict(ev["X"][te])
                yt = ev["y"][te]
                req = -yt.mean() / (1.4 * yt.std())
                r = rho(p_, yt)
                thr = np.percentile(model.predict(ev["X"][tr]), 80)
                res.update(rho=r, rho_req=req, headroom=r / req if req > 0 else np.nan, cost=-yt.mean(),
                           selected_mean=float(yt[p_ >= thr].mean()) if (p_ >= thr).any() else np.nan)
            gate[(name, H)] = res
        print(f"[part {part}] {q + 1}/{len(mine_names)} {name}: "
              + " ".join(f"h{H} n{gate[(name, H)]['n_test']} hr {gate[(name, H)].get('headroom', np.nan):+.2f}" for H in HORIZONS), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / f"tier1_part{part}.pkl", "wb") as fh:
        pickle.dump({"months": months, "raw": raw, "gate": gate}, fh)
    print(f"saved part {part}")


def merge():
    parts = [pickle.load(open(f, "rb")) for f in sorted(OUT.glob("tier1_part*.pkl"))]
    months = parts[0]["months"]
    raw = {k: v for p in parts for k, v in p["raw"].items()}
    gate = {k: v for p in parts for k, v in p["gate"].items()}
    keys = [k for k in raw if raw[k]["N"].sum() >= 200]
    Smat = np.array([raw[k]["S"] for k in keys]); Nmat = np.array([raw[k]["N"] for k in keys])
    mean = Smat.sum(1) / Nmat.sum(1)
    rng = np.random.default_rng(SEED)
    W = np.array([np.bincount(rng.integers(0, len(months), len(months)), minlength=len(months)) for _ in range(N_BOOT)])
    with np.errstate(invalid="ignore", divide="ignore"):
        boot = (W @ Smat.T) / (W @ Nmat.T)                    # N_BOOT x configs
    se = np.nanstd(boot, axis=0)
    tstat = mean / se
    maxt = np.nanmax((boot - mean) / se, axis=1)
    crit = float(np.percentile(maxt, 95))
    rows = []
    for j, k in enumerate(keys):
        name, H, sname = k
        g = gate.get((name, H), {})
        pp = raw[k]["per_pair"]
        rows.append({"trigger": name, "horizon": H, "side": sname, "events": int(Nmat[j].sum()), "mean_net_R": mean[j],
                     "t": tstat[j], "rw_significant": bool(tstat[j] > crit and mean[j] > 0),
                     "pairs_positive": int(sum(v > 0 for v in pp.values() if np.isfinite(v))),
                     "gate_rho": g.get("rho"), "gate_rho_req": g.get("rho_req"), "gate_headroom": g.get("headroom"),
                     "gate_selected_mean": g.get("selected_mean"), "gate_n_test": g.get("n_test")})
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "tier1.csv", index=False)
    gdf = df[df["side"] == "with"].dropna(subset=["gate_headroom"]).sort_values("gate_headroom", ascending=False)
    gdf = gdf[~gdf["trigger"].str.startswith("REF_")]
    picks, per = [], {}
    for _, r in gdf.iterrows():
        if per.get(r["trigger"], 0) >= MAX_H_PER_TRIGGER:
            continue
        picks.append({"trigger": r["trigger"], "horizon": int(r["horizon"]), "why": "gate", "proxy_headroom": round(float(r["gate_headroom"]), 3)})
        per[r["trigger"]] = per.get(r["trigger"], 0) + 1
        if len(picks) == TOP_GATE:
            break
    for _, r in df[df["rw_significant"]].iterrows():
        picks.append({"trigger": r["trigger"], "horizon": int(r["horizon"]), "why": f"raw_{r['side']}",
                      "disc_mean_R": round(float(r["mean_net_R"]), 4)})
    sel = {"rw_critical_t": round(crit, 3), "n_configs": len(keys), "picks": picks}
    (OUT / "tier2_selection.json").write_text(json.dumps(sel, indent=2))
    ref = df[df["trigger"] == "REF_T0_every4h"][["horizon", "side", "mean_net_R", "gate_rho", "gate_rho_req", "gate_headroom"]]
    print(f"{len(keys)} raw configs; Romano-Wolf 95% critical t = {crit:.2f}; significant: {int(df['rw_significant'].sum())}")
    print("\nTop raw t (any side):")
    print(df.sort_values("t", ascending=False).head(15)[["trigger", "horizon", "side", "events", "mean_net_R", "t", "pairs_positive"]].to_string(index=False))
    print("\nTop gate headroom proxy:")
    print(gdf.head(25)[["trigger", "horizon", "gate_n_test", "gate_rho", "gate_rho_req", "gate_headroom", "gate_selected_mean"]].to_string(index=False))
    print("\nreference T0:\n" + ref.to_string(index=False))
    print(f"\nheadroom proxy distribution (with-side rows): median {gdf['gate_headroom'].median():.2f}, "
          f"share >= 1: {(gdf['gate_headroom'] >= 1).mean():.2%} of {len(gdf)}")
    print(f"\ntier 2 picks ({len(picks)}): {picks}")


# ---------------------------------------------------------------- tier 2
def confirm(part, nparts):
    from research.p5_ml.s04c_trigger_compare import N_PERM
    sel = json.loads((OUT / "tier2_selection.json").read_text())["picks"]
    n_tests = len(sel)
    q = (100 * 0.05 / n_tests / 2, 100 - 100 * 0.05 / n_tests / 2)
    ctxs = load_all()
    for pk in sel[part::nparts]:
        name, H = pk["trigger"], pk["horizon"]
        tag = f"{name}_h{H}_{pk['why']}"
        ev = event_rows(ctxs, name, H, pd.Timestamp("2015-01-01", tz="UTC"), TEST_START)
        times, le = ev["t"], ev["le"]
        require_development(list(pd.DatetimeIndex(times).tz_localize("UTC") - pd.Timedelta(hours=1)),
                            list(pd.DatetimeIndex(le).tz_localize("UTC")))
        X, y, months, pairs = ev["X"], ev["y"], ev["month"], ev["pair"]
        yc = np.clip(y, -5, 5)

        def wf(Xm, ym, shuffle=None):
            pred = np.full(len(Xm), np.nan); sel_ = np.zeros(len(Xm), bool)
            for s, e in CONFIRM_FOLDS:
                s_, e_ = np.datetime64(s.replace(tzinfo=None)), np.datetime64(e.replace(tzinfo=None))
                tr = le <= s_ - np.timedelta64(72, "h")
                te = (times >= s_) & (times < e_)
                yt = ym[tr].copy()
                if shuffle is not None:
                    shuffle.shuffle(yt)
                mdl = HistGradientBoostingRegressor(**GB).fit(Xm[tr], yt)
                pred[te] = mdl.predict(Xm[te]); sel_[te] = pred[te] >= np.percentile(mdl.predict(Xm[tr]), 80)
            return pred, sel_

        oof = times >= np.datetime64("2020-01-01")
        rng = np.random.default_rng(SEED)
        req = float(-y[oof].mean() / (1.4 * y[oof].std()))
        pred, sl = wf(X, yc)
        s = sl & oof
        po, yo, mo, pa = pred[oof], y[oof], months[oof], pairs[oof]
        g = {"candidates": int(oof.sum()), "rho": round(rho(po, yo), 4), "rho_req": round(req, 4),
             "rho_ci_bonf": block_ci(lambda ix: rho(po[ix], yo[ix]), mo, rng, draws=1000, q=q),
             "selected_mean": round(float(y[s].mean()), 4), "selected_ci95": block_ci(lambda ix: y[s][ix].mean(), months[s], rng),
             "rho_by_pair": {p: round(rho(po[pa == p], yo[pa == p]), 4) for p in FOLDERS},
             "rho_halves": [round(rho(po[mo < "2022-03"], yo[mo < "2022-03"]), 4), round(rho(po[mo >= "2022-03"], yo[mo >= "2022-03"]), 4)]}
        perm = np.random.default_rng(SEED + 1)
        nulls = []
        for _ in range(N_PERM):
            pn, sn = wf(X, yc, shuffle=perm)
            nulls.append(float(y[sn & oof].mean()))
        g["null_p95_selected"] = round(float(np.percentile(nulls, 95)), 4)
        # positive control: one signal per event, shared by its two sides
        key = pd.factorize(pd.Series(pairs).astype(str) + pd.Series(times.astype(str)))[0]
        sgn = np.random.default_rng(SEED).standard_normal(key.max() + 1)[key] * ev["d"]
        lo_, hi_ = 0.0, 3.0
        for _ in range(40):
            lam = (lo_ + hi_) / 2
            lo_, hi_ = (lam, hi_) if rho(sgn, y + lam * sgn) < max(req, 0.01) else (lo_, lam)
        ypc = y + lam * sgn
        ppc, _ = wf(np.c_[X, sgn], np.clip(ypc, -5, 5))
        g["pc_rho_ci95"] = block_ci(lambda ix: rho(ppc[oof][ix], ypc[oof][ix]), mo, rng, draws=500)
        headroom = g["rho"] / req if req > 0 else np.nan
        crit = {"C1": bool(g["rho"] > 0 and g["rho_ci_bonf"][0] > 0), "C2": bool(headroom >= 1),
                "C3": bool(g["selected_mean"] > g["null_p95_selected"]),
                "C4": bool(sum(v > 0 for v in g["rho_by_pair"].values()) >= 5 and all(h > 0 for h in g["rho_halves"])),
                "C5": bool(g["pc_rho_ci95"][0] > 0)}
        if pk["why"].startswith("raw_"):
            side = ev["d"] == ev["b"] if pk["why"] == "raw_with" else ev["d"] != ev["b"]
            m = side & oof
            pp = {p: float(y[m & (pairs == p)].mean()) for p in FOLDERS}
            g["raw_mean"] = round(float(y[m].mean()), 4)
            g["raw_ci95"] = block_ci(lambda ix: y[m][ix].mean(), months[m], rng)
            g["raw_pairs_positive"] = sum(v > 0 for v in pp.values())
            crit["R"] = bool(g["raw_mean"] > 0 and g["raw_ci95"][0] > 0 and g["raw_pairs_positive"] >= 5)
        verdict = "confirmed" if (all(crit[c] for c in ("C1", "C2", "C3", "C4", "C5")) or crit.get("R")) else \
            ("inconclusive (underpowered)" if not crit["C5"] else "fails")
        g.update(headroom=round(float(headroom), 3), criteria=crit, verdict=verdict, pick=pk)
        out = OUT / "tier2"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{tag}.json").write_text(json.dumps(g, indent=2, default=str))
        print(f"[confirm {part}] {tag}: rho {g['rho']:+.4f} req {req:.4f} headroom {headroom:.2f} bonf {g['rho_ci_bonf']} "
              f"sel {g['selected_mean']:+.3f} null95 {g['null_p95_selected']:+.3f} pc {g['pc_rho_ci95']} "
              + (f"raw {g['raw_mean']:+.3f} {g['raw_ci95']} " if "raw_mean" in g else "") + f"-> {verdict}", flush=True)


def report():
    rows = [json.loads(f.read_text()) for f in sorted((OUT / "tier2").glob("*.json"))]
    for r in sorted(rows, key=lambda r: -r["headroom"]):
        pk = r["pick"]
        print(f"{pk['trigger']:<28} h{pk['horizon']:<3} {pk['why']:<12} rho {r['rho']:+.4f} req {r['rho_req']:.4f} "
              f"headroom {r['headroom']:+.2f} sel {r['selected_mean']:+.3f} null95 {r['null_p95_selected']:+.3f} {r['criteria']} {r['verdict']}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "mine":
        mine(int(sys.argv[2]), int(sys.argv[3]))
    elif cmd == "merge":
        merge()
    elif cmd == "confirm":
        confirm(int(sys.argv[2]), int(sys.argv[3]))
    else:
        report()
