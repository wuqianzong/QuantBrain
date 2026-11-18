"""s04e power-up re-test of the frozen D-017 shortlist (decision D-018). Development data only.

Run:  python -m research.p5_ml.s04e_powered_retest audit                 (spread / coverage audit, no outcomes)
      OMP_NUM_THREADS=2 python -m research.p5_ml.s04e_powered_retest run 0 2   (and 'run 1 2' in parallel)
      python -m research.p5_ml.s04e_powered_retest report
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from research.p5_ml.s01_fade_final_round import FOLDERS
from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.s03_eurusd_screen import TIMED
from research.p5_ml.s04_p5_features import h4_key, ohlcv, read_m15
from research.p5_ml.s04b_walk_forward import GB
from research.p5_ml.s04c_trigger_compare import N_PERM, block_ci, rho
from research.p5_ml.s04d_trigger_mine import event_rows, pair_context
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development

OUT = ART / "p5_ml/s04e_powered_retest"
SEED = 42
START = pd.Timestamp("2007-01-01", tz="UTC")
PEG = (pd.Timestamp("2011-09-06", tz="UTC"), pd.Timestamp("2015-02-16", tz="UTC"))   # floor + one month after removal
MAJORS = list(FOLDERS)
CROSSES = ["EUR_JPY", "GBP_JPY", "EUR_GBP", "AUD_JPY", "EUR_CHF", "EUR_AUD", "EUR_CAD", "AUD_NZD"]
SHORTLIST = [("H4_macd10_zero", 48), ("H1_inside_break", 48), ("H1_rsi7_30_leave", 48), ("H1_bigfigure", 48),
             ("H1_kelt2.0", 48), ("H1_kelt3.0", 48), ("H4_donch100", 48), ("H4_bb10_2.0", 48), ("H1_rsi7_20_enter", 48),
             ("H1_macd12_zero", 24), ("H4_outside", 48), ("H1_donch10", 48)]
REFERENCE = [("REF_T0_every4h", 24), ("REF_T0_every4h", 48)]
N_TESTS = len(SHORTLIST)
BONF = (100 * 0.05 / N_TESTS / 2, 100 - 100 * 0.05 / N_TESTS / 2)
FOLDS = [(datetime(y, 1, 1, tzinfo=timezone.utc), datetime(y + 1, 1, 1, tzinfo=timezone.utc)) for y in range(2010, 2024)]
FOLDS.append((datetime(2024, 1, 1, tzinfo=timezone.utc), TEST_START))


def sources(pair):
    if pair in MAJORS:
        return [ART / f"oanda_history/{pair.lower()}_m15_2005_2014", ART / FOLDERS[pair] / "raw"]
    return [ART / f"oanda_history/{pair.lower()}_m15_2005_2026"]


def placeholder(df):
    """Weekend filler candles: flat, tick volume <= 1, between Friday 21:00 and Sunday 21:00 UTC."""
    wd, hr = df.index.weekday, df.index.hour
    weekend = (wd == 5) | ((wd == 4) & (hr >= 21)) | ((wd == 6) & (hr < 21))
    return weekend & (df["high"] == df["low"]) & (df["volume"] <= 1)


def load_stitched(pair):
    parts = {}
    for side in ("bid", "ask"):
        frames = [read_m15(d / f"m15_{side}.csv.gz") for d in sources(pair)]
        if len(frames) == 2:                                   # pre-2015 file, then the core file from 2015-01-01
            frames[0] = frames[0][frames[0].index < pd.Timestamp("2015-01-01", tz="UTC")]
            frames[1] = frames[1][frames[1].index >= pd.Timestamp("2015-01-01", tz="UTC")]
        df = pd.concat(frames)
        parts[side] = df[~df.index.duplicated()].sort_index()
    bid, ask = parts["bid"], parts["ask"]
    bid = bid[~placeholder(bid)]                          # D-018 deviation: OANDA 2011 weekend filler candles
    if pair == "EUR_CHF":                                 # D-018 deviation: SNB 1.20 floor, pegged market (ATR ~ 0)
        bid = bid[(bid.index < PEG[0]) | (bid.index >= PEG[1])]
    idx = bid.index.intersection(ask.index)
    idx = idx[(idx >= START) & (idx + pd.Timedelta(minutes=15) <= TEST_START)]
    bid, ask = bid.loc[idx], ask.loc[idx]
    h1 = ohlcv(bid, bid.index.floor("1h"))
    h1 = h1[h1.index + pd.Timedelta(hours=1) <= TEST_START]
    key4 = h4_key(bid.index)
    h4 = ohlcv(bid[key4.notna()], key4[key4.notna()])
    h4 = h4[h4.index + pd.Timedelta(hours=4) <= TEST_START]
    require_bars_before_test(list(h1.index + pd.Timedelta(hours=1)))
    return bid, ask, h1, h4


def load_calendar():
    cal = pd.read_csv(ART / "p5_ml/s02_data/calendar_clean.csv.gz")
    cal = cal[cal["time_quality"].isin(TIMED) & (cal["impact"] == "High")].copy()
    cal["time_utc"] = pd.to_datetime(cal["time_utc"], utc=True, format="ISO8601")
    return cal


def audit():
    """Coverage and spread by year; no outcome is read."""
    rows, inputs = {}, {}
    for p in MAJORS + CROSSES:
        bid, ask, h1, _ = load_stitched(p)
        inputs[p] = {str(d): {s: sha(d / f"m15_{s}.csv.gz") for s in ("bid", "ask")} for d in sources(p)}
        sp = (ask["open"] - bid["open"])
        pip = 0.01 if "JPY" in p else 0.0001
        tr = (h1["high"] - h1["low"]).rolling(14).mean().reindex(bid.index.floor("1h")).to_numpy()
        yr = bid.index.year
        liquid = (bid.index.hour >= 7) & (bid.index.hour < 17)
        g = pd.DataFrame({"y": yr, "pips": sp.to_numpy() / pip, "atr": sp.to_numpy() / tr, "liq": liquid})
        by = g[g["liq"]].groupby("y").agg(med_pips=("pips", "median"), share_mode=("pips", lambda x: x.round(1).value_counts(normalize=True).iloc[0]),
                                          med_spread_atr=("atr", "median"))
        rows[p] = {"bars": int(len(bid)), "first": str(bid.index[0]), "last": str(bid.index[-1]),
                   "max_gap_h": round(float(np.diff(bid.index.to_numpy()).max() / np.timedelta64(1, "h")), 1),
                   "by_year": by.round(3).to_dict(orient="index")}
        print(f"{p}: {len(bid)} M15 bars {bid.index[0].date()}..{bid.index[-1].date()}  max gap {rows[p]['max_gap_h']} h", flush=True)
        print("   median spread pips (07-17 UTC) by year: " + " ".join(f"{y}:{v['med_pips']:.1f}" for y, v in rows[p]["by_year"].items()))
        print("   share at modal spread:              " + " ".join(f"{y}:{v['share_mode']:.2f}" for y, v in rows[p]["by_year"].items()))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "audit.json").write_text(json.dumps({"inputs": inputs, "pairs": rows}, indent=2, default=str))


def load_all(keep):
    cal = load_calendar()
    ctxs = []
    for p in MAJORS + CROSSES:
        ctxs.append(pair_context(p, None, cal, loaded=load_stitched(p), keep=keep))
        print(f"loaded {p}: {len(ctxs[-1]['t'])} H1 bars", flush=True)
    return ctxs


def scored_mask(times, pairs):
    yr = pd.DatetimeIndex(times).year.to_numpy()
    major = np.isin(pairs, MAJORS)
    return (yr >= 2010) & ~(major & (yr >= 2015) & (yr <= 2019))


def wf(X, y, times, le, shuffle=None):
    pred = np.full(len(X), np.nan); sel = np.zeros(len(X), bool)
    for s, e in FOLDS:
        s_, e_ = np.datetime64(s.replace(tzinfo=None)), np.datetime64(e.replace(tzinfo=None))
        tr = le <= s_ - np.timedelta64(72, "h")
        te = (times >= s_) & (times < e_)
        yt = y[tr].copy()
        if shuffle is not None:
            shuffle.shuffle(yt)
        m = HistGradientBoostingRegressor(**GB).fit(X[tr], yt)
        pred[te] = m.predict(X[te]); sel[te] = pred[te] >= np.percentile(m.predict(X[tr]), 80)
    return pred, sel


def test_config(ctxs, name, H, reference=False):
    ev = event_rows(ctxs, name, H, START, TEST_START)
    times, le, X, y, months, pairs = ev["t"], ev["le"], ev["X"], ev["y"], ev["month"], ev["pair"]
    require_development(list(pd.DatetimeIndex(times).tz_localize("UTC") - pd.Timedelta(hours=1)),
                        list(pd.DatetimeIndex(le).tz_localize("UTC")))
    yc = np.clip(y, -5, 5)
    sc = scored_mask(times, pairs)
    rng = np.random.default_rng(SEED)
    req = float(-y[sc].mean() / (1.4 * y[sc].std()))
    pred, sel = wf(X, yc, times, le)
    po, yo, mo, pa = pred[sc], y[sc], months[sc], pairs[sc]
    mid = np.sort(np.unique(mo))[len(np.unique(mo)) // 2]
    s = sel & sc
    g = {"trigger": name, "horizon": H, "candidates_all": int(len(y)), "candidates_scored": int(sc.sum()),
         "cost_R": round(float(-yo.mean()), 4), "sd_R": round(float(yo.std()), 3), "rho_req": round(req, 4),
         "rho": round(rho(po, yo), 4), "rho_ci95": block_ci(lambda ix: rho(po[ix], yo[ix]), mo, rng, draws=500),
         "rho_ci_bonf": block_ci(lambda ix: rho(po[ix], yo[ix]), mo, rng, draws=1000, q=BONF),
         "selected_mean": round(float(y[s].mean()), 4), "selected_ci95": block_ci(lambda ix: y[s][ix].mean(), months[s], rng),
         "rho_by_pair": {p: round(rho(po[pa == p], yo[pa == p]), 4) for p in MAJORS + CROSSES},
         "half_split": mid, "rho_halves": [round(rho(po[mo < mid], yo[mo < mid]), 4), round(rho(po[mo >= mid], yo[mo >= mid]), 4)],
         "rho_majors": round(rho(po[np.isin(pa, MAJORS)], yo[np.isin(pa, MAJORS)]), 4),
         "rho_crosses": round(rho(po[np.isin(pa, CROSSES)], yo[np.isin(pa, CROSSES)]), 4),
         "rho_all_oof_secondary": round(rho(pred[np.isfinite(pred)], y[np.isfinite(pred)]), 4)}
    q = np.digitize(po, np.percentile(po, (20, 40, 60, 80)))
    g["by_quintile"] = [round(float(yo[q == k].mean()), 4) for k in range(5)]
    print(f"  {name} h{H}: scored {sc.sum()} rho {g['rho']:+.4f} CI {g['rho_ci95']} req {req:.4f} "
          f"selected {g['selected_mean']:+.4f}", flush=True)
    if reference:
        return g
    perm = np.random.default_rng(SEED + 1)
    nulls = []
    for _ in range(N_PERM):
        pn, sn = wf(X, yc, times, le, shuffle=perm)
        nulls.append(float(y[sn & sc].mean()))
    g["null_p95_selected"] = round(float(np.percentile(nulls, 95)), 4)
    key = pd.factorize(pd.Series(pairs).astype(str) + pd.Series(times.astype(str)))[0]
    sgn = np.random.default_rng(SEED).standard_normal(key.max() + 1)[key] * ev["d"]
    lo_, hi_ = 0.0, 3.0
    for _ in range(40):
        lam = (lo_ + hi_) / 2
        lo_, hi_ = (lam, hi_) if rho(sgn[sc], (y + lam * sgn)[sc]) < max(req, 0.01) else (lo_, lam)
    ypc = y + lam * sgn
    ppc, _ = wf(np.c_[X, sgn], np.clip(ypc, -5, 5), times, le)
    g["pc_planted"] = round(rho(sgn[sc], ypc[sc]), 4)
    g["pc_rho"] = round(rho(ppc[sc], ypc[sc]), 4)
    g["pc_rho_ci95"] = block_ci(lambda ix: rho(ppc[sc][ix], ypc[sc][ix]), mo, rng, draws=500)
    headroom = g["rho"] / req if req > 0 else np.nan
    crit = {"C1": bool(g["rho"] > 0 and g["rho_ci_bonf"][0] > 0), "C2": bool(headroom >= 1),
            "C3": bool(g["selected_mean"] > g["null_p95_selected"]),
            "C4": bool(sum(v > 0 for v in g["rho_by_pair"].values()) >= 10 and all(h > 0 for h in g["rho_halves"])),
            "C5": bool(g["pc_rho_ci95"][0] > 0)}
    verdict = "advances" if all(crit.values()) else ("inconclusive (underpowered)" if not crit["C5"] else "fails")
    g.update(headroom=round(float(headroom), 3), criteria=crit, verdict=verdict)
    print(f"  -> headroom {headroom:.2f} null95 {g['null_p95_selected']:+.4f} pc {g['pc_rho']:+.4f} {g['pc_rho_ci95']} "
          f"pairs+ {sum(v > 0 for v in g['rho_by_pair'].values())}/15 halves {g['rho_halves']} {crit} {verdict}", flush=True)
    return g


def run(part, nparts):
    jobs = SHORTLIST[part::nparts] + (REFERENCE if part == 0 else [])
    ctxs = load_all({n for n, _ in jobs})
    (OUT / "configs").mkdir(parents=True, exist_ok=True)
    for name, H in jobs:
        g = test_config(ctxs, name, H, reference=name.startswith("REF_"))
        (OUT / "configs" / f"{name}_h{H}.json").write_text(json.dumps(g, indent=2, default=str))


def report():
    rows = [json.loads(f.read_text()) for f in sorted((OUT / "configs").glob("*.json"))]
    print(f"{'config':<26}{'scored':>8}{'cost':>7}{'req':>8}{'rho':>9}{'bonf CI':>20}{'headr':>7}{'sel':>8}{'null95':>8}"
          f"{'pc':>8}{'pairs+':>7}{'maj':>8}{'crs':>8}  verdict")
    for r in sorted(rows, key=lambda r: -(r.get("headroom") or -9)):
        print(f"{r['trigger'] + ' h' + str(r['horizon']):<26}{r['candidates_scored']:>8}{r['cost_R']:>7.3f}{r['rho_req']:>8.4f}"
              f"{r['rho']:>+9.4f}{str(r['rho_ci_bonf']):>20}{(r.get('headroom') or r['rho'] / r['rho_req']):>7.2f}"
              f"{r['selected_mean']:>+8.3f}{r.get('null_p95_selected', float('nan')):>+8.3f}{r.get('pc_rho', float('nan')):>+8.4f}"
              f"{sum(v > 0 for v in r['rho_by_pair'].values()):>5}/15{r['rho_majors']:>+8.4f}{r['rho_crosses']:>+8.4f}  {r.get('verdict', 'reference')}")
    (OUT / "compare.json").write_text(json.dumps(rows, indent=2, default=str))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "audit":
        audit()
    elif cmd == "run":
        run(int(sys.argv[2]), int(sys.argv[3]))
    else:
        report()
