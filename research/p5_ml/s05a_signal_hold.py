"""s05a hold while the 1-day signal persists, checked daily (decision D-023).

Run:  python -m research.p5_ml.s05a_signal_hold rows        (per-candidate gross forecast and financing)
      python -m research.p5_ml.s05a_signal_hold precheck    (target-free: hold lengths from the scores alone)
      python -m research.p5_ml.s05a_signal_hold pnl         (M15 bid/ask P&L of X0 and X1, portfolio, C1/C2/C3/C5)
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from research.p5_ml.s01_replication import ART
from research.p5_ml.s04c_trigger_compare import bar_features
from research.p5_ml.s04e_powered_retest import CROSSES, FOLDS, MAJORS, load_stitched, scored_mask
from research.p5_ml.s04f_test import load as load_cache
from research.p5_ml.s04g_execution import cost_offset, load_labels
from research.p5_ml.s04h_selection import OUT as H_OUT
from research.p5_ml.s04e_powered_retest import SEED
from research.p5_ml.s04i_regime_exit import FIN_RATE, SLIP, d1_atr, rollovers
from research.p5_ml.s04i_stage1 import boot_sharpe, load_marks, sharpe
from research.p5_ml.split import TEST_START

OUT = ART / "p5_ml/s05a_signal_hold"
PAIRS = MAJORS + CROSSES
P10 = 1                                  # column of the fold training 90th percentile in score_E1.npz thr
DAY, MAX_HOLD = np.timedelta64(24, "h"), np.timedelta64(240, "h")
MIN_MEAN_HOLD_H = 36.0
ns = lambda x: np.asarray(x).astype("datetime64[ns]")


# ---------------------------------------------------------------- per-candidate inputs

def rows():
    """E1 score, P10 threshold, gross forecast (score + E1 cost offset, per fold) and next-24 h financing in H1 R."""
    c, L = load_cache(), load_labels()
    z = np.load(H_OUT / "score_E1.npz")
    score, thr = z["score"], z["thr"][:, P10]
    times, le = c["t"], c["le"]
    gross = np.full(len(score), np.nan)
    for s, e in FOLDS:
        s_, e_ = np.datetime64(s.replace(tzinfo=None)), np.datetime64(e.replace(tzinfo=None))
        tr = le <= s_ - np.timedelta64(72, "h")
        te = (times >= s_) & (times < e_)
        gross[te] = score[te] + cost_offset("e1", L, c, tr, te)[te]
    fin_night = np.full(len(score), np.nan)
    key_c = pd.Series(c["pair"]).astype(str).to_numpy() + "|" + ns(times).astype(np.int64).astype(str)
    for p in PAIRS:
        bid, ask, h1, h4 = load_stitched(p)
        _, _, _, _, a1, h1_end = bar_features(h1, h4)
        m = bid.index.tz_convert(None).to_numpy()
        e = np.clip(np.searchsorted(m, h1_end), 0, len(m) - 1)
        mid = (bid["open"].to_numpy()[e] + ask["open"].to_numpy()[e]) / 2
        ok = m[e] == h1_end
        lk = pd.Series(FIN_RATE / 365 * mid[ok] / a1[ok], index=p + "|" + ns(h1_end[ok]).astype(np.int64).astype(str))
        r = np.flatnonzero(c["pair"] == p)
        fin_night[r] = lk.reindex(key_c[r]).to_numpy()
        print(f"rows {p}", flush=True)
    t_ns = ns(times)
    fin24 = fin_night * rollovers(t_ns, t_ns + DAY)
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "rows.npz", score=score, thr=thr, gross=gross, fin_night=fin_night, fin24=fin24)
    have = np.isfinite(score)
    print(f"scored candidates {have.sum()}, gross-score offset median {np.nanmedian(gross[have] - score[have]):.4f}, "
          f"fin24 median {np.nanmedian(fin24[have]):.4f} R", flush=True)


def pair_frames(c, Z):
    """Per pair: sorted decision times and per-side arrays (index 0 = buy, 1 = sell)."""
    sc = scored_mask(c["t"], c["pair"])
    out = {}
    for p in PAIRS:
        r = np.flatnonzero(c["pair"] == p)
        t = ns(c["t"][r])
        T = np.unique(t)
        k = np.searchsorted(T, t)
        side = np.where(c["d"][r] == 1, 0, 1)
        A = {f: np.full((len(T), 2), np.nan) for f in ("score", "thr", "gross", "fin24")}
        idx = np.full((len(T), 2), -1)
        scd = np.zeros((len(T), 2), bool)
        for f in A:
            A[f][k, side] = Z[f][r]
        idx[k, side] = r
        scd[k, side] = sc[r]
        A["qual"] = np.isfinite(A["score"]) & (A["score"] >= A["thr"]) & scd
        A["idx"], A["T"] = idx, T
        out[p] = A
    return out


# ---------------------------------------------------------------- exit rules (decision times only; no prices)

def run_rule(A, rule, stop_fn=None):
    """rule: 'X0' (24 h close), 'X1' (daily check), 'N1' (check every 4 h), 'N2' (daily, stricter hold: gross >= med)."""
    T, q, s = A["T"], A["qual"], A["score"]
    trades = []
    pos = None
    for i, t in enumerate(T):
        if pos is not None and pos.get("stop") is not None and pos["stop"] <= t:      # disaster stop fired before t
            trades.append({"i0": pos["i0"], "i1": -1, "side": pos["side"], "entry": pos["entry"], "exit": pos["stop"],
                           "reason": "stop", "checks": pos["checks"], "stop_px": pos["stop_px"]})
            pos = None
        if pos is not None and t >= pos["next"]:
            h = pos["side"]
            if rule == "X0" or t >= pos["entry"] + MAX_HOLD:
                reason = "time" if rule == "X0" else "max_hold"
            elif q[i, 1 - h]:
                reason = "opposite"
            else:
                g, f = A["gross"][i, h], A["fin24"][i, h]
                ok = np.isfinite(g) and np.isfinite(f) and g > f and (rule != "N2" or g >= A["gmed"][i, h])
                reason = None if ok else "signal"
            if reason is None:
                if rule == "N1":
                    pos["next"] = t + np.timedelta64(4, "h")
                else:
                    k = int((t - pos["entry"]) // DAY) + 1
                    pos["next"] = pos["entry"] + k * DAY
                pos["checks"] += 1
            else:
                trades.append({"i0": pos["i0"], "i1": i, "side": h, "entry": pos["entry"], "exit": t, "reason": reason,
                               "checks": pos["checks"]})
                pos = None
        if pos is None and q[i].any():
            h = int(np.argmax(np.where(q[i], s[i], -np.inf)))
            pos_next = t + (np.timedelta64(4, "h") if rule == "N1" else DAY)
            pos = {"side": h, "entry": t, "next": pos_next, "i0": i, "checks": 0}
            if stop_fn is not None:
                pos["stop"], pos["stop_px"] = stop_fn(i, h)
    return trades


def summarise(tr):
    df = pd.DataFrame(tr)
    hold = (df["exit"] - df["entry"]) / np.timedelta64(1, "h")
    yrs = (df["entry"].max() - df["entry"].min()) / np.timedelta64(1, "D") / 365.25
    return {"trades": int(len(df)), "per_year": round(len(df) / yrs, 1),
            "hold_mean_h": round(float(hold.mean()), 1), "hold_median_h": round(float(hold.median()), 1),
            "hold_q": {q: round(float(hold.quantile(q)), 1) for q in (0.1, 0.25, 0.75, 0.9)},
            "share_one_day": round(float((hold < 25).mean()), 3), "share_ge_3d": round(float((hold >= 72).mean()), 3),
            "share_max_hold": round(float((df["reason"] == "max_hold").mean()), 3),
            "reasons": {k: round(float(v), 3) for k, v in df["reason"].value_counts(normalize=True).items()},
            "days_in_market": round(float(hold.sum() / 24), 0)}


def precheck():
    c = load_cache()
    Z = dict(np.load(OUT / "rows.npz"))
    F = pair_frames(c, Z)
    # N2 stricter hold: fold training median of the gross forecast (training rows: exit <= fold start - 72 h)
    gmed = np.full(len(Z["gross"]), np.nan)
    for s, e in FOLDS:
        s_, e_ = np.datetime64(s.replace(tzinfo=None)), np.datetime64(e.replace(tzinfo=None))
        te = (c["t"] >= s_) & (c["t"] < e_)
        prev = (c["t"] < s_) & np.isfinite(Z["gross"])      # gross forecasts exist only out of fold; use earlier folds
        gmed[te] = np.median(Z["gross"][prev]) if prev.any() else np.nan
    for p, A in F.items():
        g = np.full((len(A["T"]), 2), np.nan)
        m = A["idx"] >= 0
        g[m] = gmed[A["idx"][m]]
        A["gmed"] = g
    rep = {"study": "s05a pre-check (D-023)", "rules": {}}
    for rule in ("X0", "X1", "N1", "N2"):
        allt = []
        for p, A in F.items():
            allt += [dict(x, pair=p) for x in run_rule(A, rule)]
        rep["rules"][rule] = summarise(allt)
        if rule == "X1":
            df = pd.DataFrame(allt)
            hold = (df["exit"] - df["entry"]) / np.timedelta64(1, "h")
            yr = pd.DatetimeIndex(df["entry"]).year
            rep["X1_by_period"] = {f"{a}-{b}": round(float(hold[(yr >= a) & (yr <= b)].mean()), 1)
                                   for a, b in ((2010, 2014), (2015, 2019), (2020, 2024))}
            rep["X1_hold_hist_days"] = {int(k): int(v) for k, v in
                                        np.floor(hold / 24 + 1e-9).clip(upper=10).value_counts().sort_index().items()}
        print(rule, json.dumps(rep["rules"][rule]), flush=True)
    x0, x1 = rep["rules"]["X0"], rep["rules"]["X1"]
    rep["round_trips_saved_vs_X0"] = round(1 - x1["trades"] / x0["trades"], 3)
    rep["stop"] = bool(x1["hold_mean_h"] < MIN_MEAN_HOLD_H)
    rep["note"] = "decision times only: the disaster stop (needs prices) is not applied in the pre-check"
    (OUT / "precheck.json").write_text(json.dumps(rep, indent=2, default=str))
    print("X1 by period mean hold h", rep["X1_by_period"], "hist days", rep["X1_hold_hist_days"])
    print("round trips saved vs X0", rep["round_trips_saved_vs_X0"], "| STOP" if rep["stop"] else "| continue")


# ---------------------------------------------------------------- P&L stage

STOP_D1 = 3.0
SCAN = np.timedelta64(250, "h")


def pair_trades(p, A, rules):
    """Run each rule on one pair with the disaster stop, and price every trade on M15 bid/ask."""
    bid, ask, h1, h4 = load_stitched(p)
    _, _, _, _, a1, h1_end = bar_features(h1, h4)
    m = bid.index.tz_convert(None).to_numpy().astype("datetime64[ns]")
    lim = np.searchsorted(m, ns(np.datetime64(TEST_START.replace(tzinfo=None))))
    bo, bl, ao, ah = (x.to_numpy() for x in (bid["open"], bid["low"], ask["open"], ask["high"]))
    a1_at = pd.Series(a1, index=ns(h1_end))
    T = A["T"]
    ad = d1_atr(bid, T)
    bar = np.clip(np.searchsorted(m, T), 0, len(m) - 1)

    def stop_fn(i, h):
        e = bar[i]
        if not np.isfinite(ad[i]) or ad[i] <= 0:
            return None, None
        j1 = min(np.searchsorted(m, T[i] + SCAN), lim)
        if h == 0:
            px0 = ao[e]; stop = px0 - STOP_D1 * ad[i]
            hit = np.flatnonzero(bl[e:j1] <= stop)
        else:
            px0 = bo[e]; stop = px0 + STOP_D1 * ad[i]
            hit = np.flatnonzero(ah[e:j1] >= stop)
        if not len(hit):
            return None, None
        k = e + hit[0]
        spr = ao[k] - bo[k]
        fill = (min(stop, bo[k]) - SLIP * spr) if h == 0 else (max(stop, ao[k]) + SLIP * spr)
        return m[k] + np.timedelta64(15, "m"), fill

    out = {}
    for rule in rules:
        tr = run_rule(A, rule, stop_fn)
        rows_ = []
        for x in tr:
            e = bar[x["i0"]]
            if m[e] != T[x["i0"]]:
                continue
            d = 1 if x["side"] == 0 else -1
            px_in = ao[e] if d == 1 else bo[e]
            if x["reason"] == "stop":
                px_out = x["stop_px"]
            else:
                k = min(np.searchsorted(m, x["exit"]), len(m) - 1)
                px_out = bo[k] if d == 1 else ao[k]
            a = a1_at.get(ns(T[x["i0"]]), np.nan)
            mid_e = (bo[e] + ao[e]) / 2
            nights = int(rollovers(ns(T[x["i0"]]), ns(x["exit"])))
            fin = nights * FIN_RATE / 365 * mid_e / a
            rows_.append({"pair": p, "rule": rule, "side": d, "entry": T[x["i0"]], "exit": x["exit"], "reason": x["reason"],
                          "a1": a, "mid_e": mid_e, "spread_in": (ao[e] - bo[e]) / 2 / a,
                          "net_spread": d * (px_out - px_in) / a, "fin": fin, "nights": nights,
                          "y": d * (px_out - px_in) / a - fin, "idx0": int(A["idx"][x["i0"], x["side"]])})
        out[rule] = rows_
    return out


def daily_pnl(df, M):
    """D-022b marks: mid closes at 21:00 UTC weekdays; each trade's marks sum to its y."""
    days = np.arange(np.datetime64("2010-01-01"), np.datetime64(TEST_START.replace(tzinfo=None)).astype("datetime64[D]") + 1)
    days = days[np.is_busday(days)]
    pnl = np.zeros(len(days))
    for p, g in df.groupby("pair"):
        mk = M[p]
        mt = mk["day"].astype("datetime64[ns]") + np.timedelta64(21, "h")
        for r in g.itertuples():
            k0 = np.searchsorted(mt, ns(r.entry), side="right")
            k1 = min(np.searchsorted(mt, ns(r.exit), side="left"), len(mt) - 1)
            cum = np.nan_to_num(r.side * (mk["mark"][k0:k1] - r.mid_e) / r.a1 - r.spread_in, nan=0.0)
            inc = np.r_[np.diff(np.r_[0.0, cum]), r.y - (cum[-1] if len(cum) else 0.0)]
            dd = mk["day"][k0:k1 + 1]
            di = np.searchsorted(days, dd)
            ok = (di < len(days)) & (days[np.clip(di, 0, len(days) - 1)] == dd)
            np.add.at(pnl, di[ok], inc[ok])
    return pd.Series(pnl, index=pd.DatetimeIndex(days))


def rule_stats(c, df, daily, rng):
    ys = df["y"].to_numpy()
    mo_all = np.sort(np.unique(c["month"][scored_mask(c["t"], c["pair"])]))
    mid = pd.Period(str(mo_all[len(mo_all) // 2])[:7], "M")
    dm = daily.index.to_period("M")
    tm = pd.DatetimeIndex(df["entry"]).to_period("M")
    yr = pd.DatetimeIndex(df["entry"]).year.to_numpy()
    dyr = daily.index.year
    n_years = len(daily) / 260
    by_pair = df.groupby("pair")["y"].agg(["size", "mean"])
    big = by_pair[by_pair["size"] >= 50]
    hold = (df["exit"] - df["entry"]) / np.timedelta64(1, "h")
    mo = pd.DatetimeIndex(df["entry"]).to_period("M").to_numpy()
    um = np.unique(mo)
    g = {k: np.flatnonzero(mo == k) for k in um}
    tci = np.percentile([ys[np.concatenate([g[k] for k in rng.choice(um, len(um))])].mean() for _ in range(1000)], (2.5, 97.5))
    return {"n": int(len(df)), "per_year": round(len(df) / n_years, 1),
            "sharpe": round(sharpe(daily.to_numpy()), 3), "sharpe_ci95": boot_sharpe([daily], rng, sharpe, q=(2.5, 97.5)),
            "sharpe_halves": [round(sharpe(daily[dm < mid].to_numpy()), 3), round(sharpe(daily[dm >= mid].to_numpy()), 3)],
            "halves_n": [int((tm < mid).sum()), int((tm >= mid).sum())],
            "trade_mean": round(float(ys.mean()), 4), "trade_ci95": [round(float(v), 4) for v in tci],
            "trade_mean_before_fin": round(float(df["net_spread"].mean()), 4),
            "cost": {"spread_in": round(float(df["spread_in"].mean()), 4), "financing": round(float(df["fin"].mean()), 4),
                     "nights": round(float(df["nights"].mean()), 2)},
            "hold_mean_h": round(float(hold.mean()), 1),
            "reasons": {k: round(float(v), 3) for k, v in df["reason"].value_counts(normalize=True).items()},
            "pairs_big": int(len(big)), "pairs_big_positive": int((big["mean"] > 0).sum()),
            "by_pair": {p: [int(r["size"]), round(float(r["mean"]), 4)] for p, r in by_pair.iterrows()},
            "by_year": {int(k): [int((yr == k).sum()), round(float(ys[yr == k].mean()), 4), round(float(daily[dyr == k].sum()), 1)]
                        for k in np.unique(yr)},
            "by_period": {f"{a}-{b}": {"trades": int(((yr >= a) & (yr <= b)).sum()),
                                      "trade_mean": round(float(ys[(yr >= a) & (yr <= b)].mean()), 4),
                                      "sharpe": round(sharpe(daily[(dyr >= a) & (dyr <= b)].to_numpy()), 3)}
                          for a, b in ((2010, 2014), (2015, 2019), (2020, 2024))},
            "by_side": {int(s_): [int((df["side"] == s_).sum()), round(float(df.loc[df["side"] == s_, "y"].mean()), 4)] for s_ in (1, -1)},
            "total_R": round(float(daily.sum()), 1), "sum_y": round(float(ys.sum()), 1)}


def pnl():
    c = load_cache()
    Z = dict(np.load(OUT / "rows.npz"))
    F = pair_frames(c, Z)
    rules = ("X0", "X1")
    allr = {r: [] for r in rules}
    for p, A in F.items():
        res = pair_trades(p, A, rules)
        for r in rules:
            allr[r] += res[r]
        print(f"pnl {p}: " + " ".join(f"{r} {len(res[r])}" for r in rules), flush=True)
    M = load_marks()
    rng = np.random.default_rng(SEED)
    rep = {"study": "s05a P&L stage (D-023)", "rules": {}}
    daily = {}
    for r in rules:
        df = pd.DataFrame(allr[r])
        df.to_pickle(OUT / f"trades_{r}.pkl")
        daily[r] = daily_pnl(df, M)
        daily[r].to_csv(OUT / f"daily_{r}.csv")
        rep["rules"][r] = rule_stats(c, df, daily[r], rng)
    x1 = rep["rules"]["X1"]
    paired = boot_sharpe([daily["X1"], daily["X0"]], rng, lambda a, b: sharpe(a) - sharpe(b), q=(2.5, 97.5))
    rep["X1_minus_X0"] = {"sharpe_diff": round(x1["sharpe"] - rep["rules"]["X0"]["sharpe"], 3), "paired_ci95": paired}
    rep["criteria"] = {"C1": bool(x1["sharpe"] > 0 and x1["sharpe_ci95"][0] > 0), "C2": bool(paired[0] > 0),
                       "C3": bool(all(h > 0 for h in x1["sharpe_halves"]) and x1["pairs_big"] > 0
                                  and x1["pairs_big_positive"] >= 2 / 3 * x1["pairs_big"]),
                       "C5": bool(x1["per_year"] >= 100 and min(x1["halves_n"]) >= 300)}
    rep["d021_P10_trade_mean"] = 0.011
    (OUT / "pnl.json").write_text(json.dumps(rep, indent=2, default=str))
    for r in rules:
        s_ = rep["rules"][r]
        print(f"{r}: n {s_['n']} ({s_['per_year']}/yr) Sharpe {s_['sharpe']:+.3f} ci95 {s_['sharpe_ci95']} halves {s_['sharpe_halves']} "
              f"trade {s_['trade_mean']:+.4f} {s_['trade_ci95']} before-fin {s_['trade_mean_before_fin']:+.4f} cost {s_['cost']} "
              f"hold {s_['hold_mean_h']}h reasons {s_['reasons']} pairs+ {s_['pairs_big_positive']}/{s_['pairs_big']} "
              f"periods {s_['by_period']} sides {s_['by_side']} total {s_['total_R']} sum_y {s_['sum_y']}")
    print("X1 - X0", rep["X1_minus_X0"], "criteria", rep["criteria"])


if __name__ == "__main__":
    {"rows": rows, "precheck": precheck, "pnl": pnl}[sys.argv[1]]()
