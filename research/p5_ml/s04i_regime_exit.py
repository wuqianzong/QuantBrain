"""s04i regime choice at entry with path-dependent exits (decision D-022, revised; D-022a: exits in D1 ATR).
Stage 0: simulator and structure check.

Run:  python -m research.p5_ml.s04i_regime_exit stage0
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from research.p5_ml.s01_replication import ART
from quantbrain.market.indicators import atr
from research.p5_ml.s01_fade_final_round import arr
from research.p5_ml.s04_p5_features import NY, h4_key, ohlcv
from research.p5_ml.s04c_trigger_compare import bar_features
from research.p5_ml.s04e_powered_retest import CROSSES, MAJORS, SEED, load_stitched, scored_mask
from research.p5_ml.split import TEST_START

OUT = ART / "p5_ml/s04i_regime_exit"
FIN_RATE = 0.02                    # adverse annual financing on notional, every side (profile-7 convention)
SLIP = 0.5                         # stop fills worsened by half the bar's spread
CENTRAL = {"tf_stop": 2.0, "tf_trail": 3.0, "tf_limit": 120, "mr_stop": 2.0, "mr_limit": 24, "mr_min": 0.5}
OPTIONS = [("TF", 1), ("TF", -1), ("MR", 1), ("MR", -1)]
REASONS = ("stop", "target", "time")
ZERO_PAIRS, ZERO_SEEDS = ("EUR_USD", "USD_JPY", "GBP_USD", "AUD_USD"), (1, 2)
RHO_GO = 0.06


# ---------------------------------------------------------------- bars

def frames(bid, ask):
    h1 = ohlcv(bid, bid.index.floor("1h"))
    h1 = h1[h1.index + pd.Timedelta(hours=1) <= TEST_START]
    key4 = h4_key(bid.index)
    h4 = ohlcv(bid[key4.notna()], key4[key4.notna()])
    h4 = h4[h4.index + pd.Timedelta(hours=4) <= TEST_START]
    return h1, h4


def surrogate(bid, ask, rng):
    """Flip each M15 mid bar about its open (p = 1/2) and each inter-bar gap (p = 1/2), in log price; add real spreads."""
    mo, mh, ml, mc = (np.log((bid[k].to_numpy() + ask[k].to_numpy()) / 2) for k in ("open", "high", "low", "close"))
    s = rng.choice([-1.0, 1.0], len(mo))
    g = rng.choice([-1.0, 1.0], len(mo))
    body, up, dn = mc - mo, mh - mo, ml - mo
    gap = np.r_[0.0, mo[1:] - mc[:-1]]
    move = s * body
    new_o = mo[0] + np.cumsum(g * gap + np.r_[0.0, move[:-1]])
    new_c = new_o + move
    new_h = new_o + np.where(s > 0, up, -dn)
    new_l = new_o + np.where(s > 0, dn, -up)
    half = {k: (ask[k].to_numpy() - bid[k].to_numpy()) / 2 for k in ("open", "close")}
    hh = (half["open"] + half["close"]) / 2
    out = {}
    for side, sg in (("bid", -1), ("ask", 1)):
        df = pd.DataFrame({"open": np.exp(new_o) + sg * half["open"], "high": np.exp(new_h) + sg * hh,
                           "low": np.exp(new_l) + sg * hh, "close": np.exp(new_c) + sg * half["close"],
                           "volume": bid["volume"].to_numpy()}, index=bid.index)
        out[side] = df
    return out["bid"], out["ask"]


def d1_atr(bid, t):
    """D1 ATR(14) on the New York 17:00 day (as h4_key), from the last day closed at or before each t (D-022a)."""
    wall = bid.index.tz_convert(NY).tz_localize(None)
    day = (wall - pd.Timedelta(hours=17)).floor("D")
    d1 = ohlcv(bid, day)
    d1 = d1[bid.groupby(day).size().reindex(d1.index).to_numpy() >= 48]        # drop stub days (weekend fillers)
    a = arr(atr(list(d1["high"]), list(d1["low"]), list(d1["close"]), 14))
    end = (d1.index + pd.Timedelta(days=1, hours=17)).tz_localize(NY, ambiguous="NaT", nonexistent="shift_forward")
    end = end.tz_convert("UTC").tz_localize(None).to_numpy()
    k = np.searchsorted(end, t, side="right") - 1
    return np.where(k >= 0, a[np.clip(k, 0, None)], np.nan)


# ---------------------------------------------------------------- simulator

def rollovers(t0, t1):
    """Financing nights between entry t0 and exit t1 (21:00 UTC rollovers; Wednesday counts 3)."""
    day = np.timedelta64(1, "D")
    first = (t0 - np.timedelta64(21, "h")).astype("datetime64[D]") + day          # first rollover day index after t0
    last = (t1 - np.timedelta64(21, "h")).astype("datetime64[D]")                 # last rollover day at or before t1
    stop = np.maximum(last + day, first)
    weekdays = np.busday_count(first, stop)                          # weekday rollovers only (weekend charged on Wednesday)
    weds = np.busday_count(first, stop, weekmask="0010000")
    return weekdays + 2 * weds


def simulate(bid, ask, cfg):
    h1, h4 = frames(bid, ask)
    _, _, ok, _, a1, h1_end = bar_features(h1, h4)
    sma20 = h1["close"].rolling(20).mean().to_numpy()
    hc = h1["close"]
    er72 = (hc.diff(72).abs() / hc.diff().abs().rolling(72).sum()).to_numpy()        # as s04f er72, on this path
    m = bid.index.tz_convert(None).to_numpy()
    bo, bh, bl, bc = (bid[k].to_numpy() for k in ("open", "high", "low", "close"))
    ao, ah, al, ac = (ask[k].to_numpy() for k in ("open", "high", "low", "close"))
    n = len(m)
    e = np.searchsorted(m, h1_end)
    e_c = np.clip(e, 0, n - 1)
    ad = d1_atr(bid, h1_end)                                                         # D-022a: the ATR unit is D1
    keep = (pd.DatetimeIndex(h1_end).hour % 4 == 0) & ok & (e < n) & (m[e_c] == h1_end) & np.isfinite(sma20) \
        & np.isfinite(ad) & (ad > 0)
    e, a, t, mu = e_c[keep], ad[keep], h1_end[keep], sma20[keep]
    mid_e = (bo[e] + ao[e]) / 2
    fin_night = FIN_RATE / 365 * mid_e / a
    test_np = np.datetime64(TEST_START.replace(tzinfo=None))
    res = {"t": t, "a1": a1[keep], "ad": a, "er72": er72[keep]}
    for fam, d in OPTIONS:
        entry = ao[e] if d == 1 else bo[e]
        stop0 = cfg[f"{fam.lower()}_stop"]
        limit = cfg[f"{fam.lower()}_limit"] * 4
        stop = entry - d * stop0 * a
        best = entry.copy()
        tgt = mu if fam == "MR" else np.full(len(e), np.nan)
        avail = np.ones(len(e), bool) if fam == "TF" else d * (mu - entry) >= cfg["mr_min"] * a
        alive = avail.copy()
        fill = np.full(len(e), np.nan); xi = np.full(len(e), -1); reason = np.full(len(e), -1)
        for k in range(limit):
            j = e + k
            inb = j < n
            jj = np.clip(j, 0, n - 1)
            act = alive & inb
            if not act.any():
                break
            spr = ao[jj] - bo[jj]
            if d == 1:
                hit_s = act & (bl[jj] <= stop)
                px_s = np.minimum(stop, bo[jj]) - SLIP * spr
                hit_t = act & ~hit_s & (k > 0) & (bh[jj] >= tgt) if fam == "MR" else np.zeros(len(e), bool)
                px_t = np.maximum(tgt, bo[jj]) if fam == "MR" else px_s
                px_x = bc[jj]
            else:
                hit_s = act & (ah[jj] >= stop)
                px_s = np.maximum(stop, ao[jj]) + SLIP * spr
                hit_t = act & ~hit_s & (k > 0) & (al[jj] <= tgt) if fam == "MR" else np.zeros(len(e), bool)
                px_t = np.minimum(tgt, ao[jj]) if fam == "MR" else px_s
                px_x = ac[jj]
            hit_x = act & ~hit_s & ~hit_t & (k == limit - 1)
            for hit, px, r in ((hit_s, px_s, 0), (hit_t, px_t, 1), (hit_x, px_x, 2)):
                fill[hit], xi[hit], reason[hit] = px[hit], jj[hit], r
            alive &= ~(hit_s | hit_t | hit_x)
            if fam == "TF":                       # trail updated at bar close, applied from the next bar
                if d == 1:
                    best = np.where(act, np.maximum(best, bh[jj]), best)
                    stop = np.where(act, np.maximum(stop, best - cfg["tf_trail"] * a), stop)
                else:
                    best = np.where(act, np.minimum(best, al[jj]), best)
                    stop = np.where(act, np.minimum(stop, best + cfg["tf_trail"] * a), stop)
        done = xi >= 0
        x_end = np.where(done, m[np.clip(xi, 0, n - 1)] + np.timedelta64(15, "m"), np.datetime64("NaT"))
        span_ok = done & ((x_end - t) <= np.timedelta64(limit // 4 + 100, "h")) & (x_end <= test_np)
        valid = avail & span_ok
        net = np.where(valid, d * (fill - entry) / a, np.nan)
        nights = np.where(valid, rollovers(t, np.where(valid, x_end, t)), 0)
        xc = np.clip(xi, 0, n - 1)
        # exit half-spread where the fill happened: bar open for gap fills, bar close for time exits,
        # mean of open and close half-spreads for fills inside the bar (stop or target touched by high/low)
        h_open, h_close = (ao[xc] - bo[xc]) / 2, (ac[xc] - bc[xc]) / 2
        at_open = np.isclose(fill + np.where(reason == 0, d * SLIP * (ao[xc] - bo[xc]), 0.0), bo[xc] if d == 1 else ao[xc])
        half_x = np.where(reason == 2, h_close, np.where(at_open, h_open, (h_open + h_close) / 2)) / a
        tag = f"{fam}{'+' if d == 1 else '-'}"
        res[tag] = {"valid": valid, "net": net, "fin": np.where(valid, nights * fin_night, np.nan),
                    "reason": np.where(valid, reason, -1), "exit": x_end,
                    "hold_h": np.where(valid, (x_end - t) / np.timedelta64(1, "h"), np.nan),
                    "spread_cost": np.where(valid, (ao[e] - bo[e]) / 2 / a + half_x
                                            + np.where(reason == 0, SLIP * (ao[xc] - bo[xc]) / a, 0.0), np.nan)}
    return res


# ---------------------------------------------------------------- stage 0

def option_stats(r, sc):
    v = r["valid"] & sc
    reasons = r["reason"][v]
    return {"n": int(v.sum()), "net_spread": round(float(r["net"][v].mean()), 4),
            "se": round(float(r["net"][v].std() / np.sqrt(v.sum())), 4),
            "spread_cost": round(float(r["spread_cost"][v].mean()), 4), "financing": round(float(r["fin"][v].mean()), 4),
            "net_all_costs": round(float((r["net"][v] - r["fin"][v]).mean()), 4),
            "win_rate": round(float((r["net"][v] > 0).mean()), 3), "hold_h": round(float(r["hold_h"][v].mean()), 1),
            "sd": round(float(r["net"][v].std()), 3),
            "rho_req": round(float((r["spread_cost"][v] + r["fin"][v]).mean() / (1.4 * r["net"][v].std())), 4),
            "exit_mix": {REASONS[i]: round(float((reasons == i).mean()), 3) for i in range(3)}}


FAMILIES = {"TF": ("TF+", "TF-"), "MR": ("MR+", "MR-")}


def drift_neutral(paths):
    """D-022b: per family, the per-path average of the buy and sell means; se across paths; tol max(2 se, 0.01 R)."""
    res = {}
    for fam, (b, s) in FAMILIES.items():
        x = np.array([(p[b] + p[s]) / 2 for p in paths])
        mu, se = float(x.mean()), float(x.std(ddof=1) / np.sqrt(len(x)))
        res[fam] = {"paths": len(x), "stat": round(mu, 4), "path_se": round(se, 4),
                    "buy": round(float(np.mean([p[b] for p in paths])), 4),
                    "sell": round(float(np.mean([p[s] for p in paths])), 4),
                    "ok": bool(abs(mu) <= max(2 * se, 0.01))}
    return res


def zero_spread_check():
    """D-022a required test: surrogate mid prices with zero spread and no slippage; mean gross must be ~0."""
    global SLIP
    slip, SLIP = SLIP, 0.0
    paths = []
    try:
        for p in ZERO_PAIRS:
            bid, ask = load_stitched(p)[:2]
            for seed in ZERO_SEEDS:
                sb, sa = surrogate(bid, ask, np.random.default_rng(seed))
                mid = (sb[["open", "high", "low", "close"]] + sa[["open", "high", "low", "close"]]) / 2
                mid["volume"] = sb["volume"]
                r = simulate(mid, mid.copy(), CENTRAL)
                sc = scored_mask(r["t"], np.full(len(r["t"]), p))
                paths.append({o: float(r[o]["net"][r[o]["valid"] & sc].mean()) for o in ("TF+", "TF-", "MR+", "MR-")})
            print(f"zero-spread {p} done", flush=True)
    finally:
        SLIP = slip
    return drift_neutral(paths)


def stage0():
    OUT.mkdir(parents=True, exist_ok=True)
    zero = zero_spread_check()
    print("zero-spread check", json.dumps(zero), flush=True)
    rng = np.random.default_rng(SEED)
    rows = {"real": [], "surrogate": []}
    for p in MAJORS + CROSSES:
        bid, ask = load_stitched(p)[:2]
        for kind, (b, a_) in (("real", (bid, ask)), ("surrogate", surrogate(bid, ask, rng))):
            r = simulate(b, a_, CENTRAL)
            r["pair"] = np.full(len(r["t"]), p)
            rows[kind].append(r)
            if kind == "real":
                np.savez_compressed(OUT / f"labels_central_{p}.npz",
                                    **{"t": r["t"], "a1": r["a1"], "ad": r["ad"]},
                                    **{f"{o}_{k}": v for o in ("TF+", "TF-", "MR+", "MR-") for k, v in r[o].items()})
        print(f"{p}: {len(rows['real'][-1]['t'])} decisions", flush=True)
    rep = {"study": "s04i stage 0 (D-022, D-022a D1 ATR)", "config": CENTRAL, "options": {}, "zero_spread_check": zero}
    cat = {}
    for kind in rows:
        R = rows[kind]
        t = np.concatenate([r["t"] for r in R]); pr = np.concatenate([r["pair"] for r in R])
        sc = scored_mask(t, pr)
        cat[kind] = {"sc": sc, "er": np.concatenate([r["er72"] for r in R])}
        for o in ("TF+", "TF-", "MR+", "MR-"):
            r = {k: np.concatenate([x[o][k] for x in R]) for k in R[0][o]}
            cat[kind][o] = r
            rep["options"].setdefault(o, {})[kind] = option_stats(r, sc)
    # simulator check (D-022b): per surrogate path (pair), net + spread cost, drift-neutral by family
    paths = []
    for r in rows["surrogate"]:
        v = scored_mask(r["t"], r["pair"])
        paths.append({o: float((r[o]["net"] + r[o]["spread_cost"])[r[o]["valid"] & v].mean()) for o in FAMILIES["TF"] + FAMILIES["MR"]})
    check = drift_neutral(paths)
    rep["simulator_check"] = check
    rep["simulator_ok"] = all(v["ok"] for v in check.values()) and all(v["ok"] for v in zero.values())
    rho = {o: rep["options"][o]["real"]["rho_req"] for o in ("TF+", "TF-", "MR+", "MR-")}
    rep["go_stage1"] = bool(rep["simulator_ok"] and min(rho.values()) <= RHO_GO)
    # structure: gross (mid) move by er72 quintile, each path's own er72, quintile edges from real scored rows
    edges = np.nanpercentile(cat["real"]["er"][cat["real"]["sc"]], (20, 40, 60, 80))
    struct = {}
    for o in ("TF+", "TF-", "MR+", "MR-"):
        out = {}
        for kind in ("real", "surrogate"):
            r, sc = cat[kind][o], cat[kind]["sc"]
            q = np.digitize(cat[kind]["er"], edges)
            ok_ = r["valid"] & sc & np.isfinite(cat[kind]["er"])
            out[kind] = [round(float((r["net"] + r["spread_cost"])[ok_ & (q == k)].mean()), 4) for k in range(5)]
        struct[o] = {"gross_by_er_quintile": out,
                     "real_minus_surrogate": [round(a - b, 4) for a, b in zip(out["real"], out["surrogate"])]}
    rep["structure"] = struct
    (OUT / "stage0.json").write_text(json.dumps(rep, indent=2, default=str))
    for o, v in rep["options"].items():
        for kind, s in v.items():
            print(f"{o} {kind:<9} n {s['n']:>7} net(spread) {s['net_spread']:+.4f} ±{s['se']:.4f} spread {s['spread_cost']:.4f} "
                  f"fin {s['financing']:.4f} net(all) {s['net_all_costs']:+.4f} win {s['win_rate']} hold {s['hold_h']}h "
                  f"sd {s['sd']} rho_req {s['rho_req']} exits {s['exit_mix']}")
    print("simulator check", json.dumps(check), "OK" if rep["simulator_ok"] else "FAILED")
    print("go stage 1:", rep["go_stage1"])
    for o, v in struct.items():
        print(f"{o} gross by er72 quintile real {v['gross_by_er_quintile']['real']} surrogate "
              f"{v['gross_by_er_quintile']['surrogate']} diff {v['real_minus_surrogate']}")


if __name__ == "__main__":
    {"stage0": stage0}[sys.argv[1]]()
