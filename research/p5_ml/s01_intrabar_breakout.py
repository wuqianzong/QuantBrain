"""s01 intrabar breakout study (decision D-013): stop entry at the H1 Bollinger band, filled from M15.

Run:  python -m research.p5_ml.s01_intrabar_breakout
"""

from __future__ import annotations

import json

import numpy as np

from quantbrain.market.indicators import atr, bollinger_bands
from research.p5_ml.s01_fade_final_round import FOLDERS, arr, read_m15
from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development

OUT = ART / "p5_ml/s01_intrabar_breakout"
HOURS = (1, 3, 6, 12)
PRIMARY = 3
SLIP = 0.05
SEED = 42
MIDPOINT = "2019-09"
TEST = np.datetime64(TEST_START.replace(tzinfo=None), "m")


def load(folder):
    bid = {r[0]: r[1:] for r in read_m15(ART / folder / "raw/m15_bid.csv.gz")}
    ask = {r[0]: r[1:] for r in read_m15(ART / folder / "raw/m15_ask.csv.gz")}
    keys = sorted(set(bid) & set(ask))
    t = np.array([np.datetime64(k[:16], "m") for k in keys])
    keep = t + np.timedelta64(15, "m") <= TEST
    keys = [k for k, ok in zip(keys, keep) if ok]
    t = t[keep]
    require_bars_before_test([k[:19] + "Z" for k in keys])
    B = np.array([bid[k] for k in keys]); A = np.array([ask[k] for k in keys])
    return keys, t, B.T, A.T


def analyse(folder):
    keys, t, (bo, bh, bl, bc), (ao, ah, al, ac) = load(folder)
    n = len(keys)
    hour_key = np.array([k[:13] for k in keys])
    starts = np.flatnonzero(np.r_[True, hour_key[1:] != hour_key[:-1]])
    ends = np.r_[starts[1:] - 1, n - 1]
    h_open, h_close = bo[starts], bc[ends]
    h_high = np.maximum.reduceat(bh, starts); h_low = np.minimum.reduceat(bl, starts)
    up, _, lo = (arr(x) for x in bollinger_bands(list(h_close), 20, 2.0))
    a14 = arr(atr(list(h_high), list(h_low), list(h_close), 14))
    mc = (bc + ac) / 2

    def exit_ok(k, x, h):
        return x < n and (t[x] - t[k]) <= np.timedelta64(h * 60 + 120, "m")

    trig, null_rows = [], []
    for j in range(21, len(starts)):
        U, L, u = up[j - 1], lo[j - 1], a14[j - 1]
        if not (np.isfinite(U) and np.isfinite(u) and u > 0 and L < h_open[j] < U):
            continue
        s, e = starts[j], ends[j]
        null_rows.append((s, e, u))
        for k in range(s, e + 1):
            tu, tl = bh[k] >= U, bl[k] <= L
            if tu and tl:
                break
            if not (tu or tl):
                continue
            b = 1 if tu else -1
            spread = ao[k] - bo[k]
            px_bid = max(U, bo[k]) if b == 1 else min(L, bo[k])
            fill = px_bid + spread if b == 1 else px_bid          # long pays the ask, short sells the bid
            fill_mid = px_bid + spread / 2
            res = {"k": k, "b": b, "month": keys[k][:7], "u": u}
            for h in HOURS:
                x = k + 4 * h
                if not exit_ok(k, x, h):
                    res = None; break
                res[f"R{h}"] = ((bc[x] - fill) if b == 1 else (fill - ac[x])) / u
            if res is None:
                break
            res["fill_to_close"] = b * (mc[e] - fill_mid) / u
            xc = e + 12
            res["close_to_3h"] = b * (mc[xc] - mc[e]) / u if exit_ok(e, xc, 3) else np.nan
            res["closed_beyond"] = bool(h_close[j] > U) if b == 1 else bool(h_close[j] < L)
            res["end"] = str(t[k + 4 * max(HOURS)] + np.timedelta64(15, "m"))
            trig.append(res)
            break
    require_development([keys[r["k"]][:19] + "Z" for r in trig], [r["end"] + "Z" for r in trig])

    # null: every M15 bar of the valid hours, both directions, entry at the open
    null = {h: [] for h in HOURS}
    for s, e, u in null_rows:
        for k in range(s, e + 1):
            for h in HOURS:
                x = k + 4 * h
                if exit_ok(k, x, h):
                    null[h].append(((bc[x] - ao[k]) / u + (bo[k] - ac[x]) / u) / 2)
    return trig, {h: float(np.mean(v)) for h, v in null.items()}, len(null_rows)


def block_ci(values, months, rng, draws=2000):
    um = np.unique(months)
    groups = {m: np.flatnonzero(months == m) for m in um}
    out = [values[np.concatenate([groups[m] for m in rng.choice(um, len(um))])].mean() for _ in range(draws)]
    return [round(float(np.percentile(out, 2.5)), 4), round(float(np.percentile(out, 97.5)), 4)]


def main() -> None:
    rng = np.random.default_rng(SEED)
    rows, nulls, hours, inputs = [], {}, {}, {}
    for p, f in FOLDERS.items():
        inputs[p] = {s: sha(ART / f / f"raw/m15_{s}.csv.gz") for s in ("bid", "ask")}
        trig, nulls[p], hours[p] = analyse(f)
        for r in trig:
            r["pair"] = p
            r.update({f"X{h}": r[f"R{h}"] - nulls[p][h] for h in HOURS})
        rows += trig
        print(f"{p}: {len(trig)} triggers from {hours[p]} eligible hours", flush=True)
    pairs = np.array([r["pair"] for r in rows]); months = np.array([r["month"] for r in rows])
    R = {h: np.array([r[f"R{h}"] for r in rows]) for h in HOURS}
    X = {h: np.array([r[f"X{h}"] for r in rows]) for h in HOURS}
    rp = R[PRIMARY]
    per_pair = {p: round(float(rp[pairs == p].mean()), 4) for p in FOLDERS}
    halves = [round(float(rp[months < MIDPOINT].mean()), 4), round(float(rp[months >= MIDPOINT].mean()), 4)]
    ci = block_ci(rp, months, rng)
    crit = {"net_ci_above_0": bool(rp.mean() > 0 and ci[0] > 0), "pairs_5_of_7": sum(v > 0 for v in per_pair.values()) >= 5,
            "both_halves": all(v > 0 for v in halves)}
    beyond = np.array([r["closed_beyond"] for r in rows])
    f2c = np.array([r["fill_to_close"] for r in rows]); c3 = np.array([r["close_to_3h"] for r in rows])
    report = {
        "study": "s01_intrabar_breakout (D-013)", "seed": SEED, "inputs": inputs, "triggers": len(rows),
        "eligible_hours": hours, "null_R": {p: {f"h{h}": round(v, 4) for h, v in nv.items()} for p, nv in nulls.items()},
        "net_R": {f"h{h}": round(float(R[h].mean()), 4) for h in HOURS},
        "net_R_with_extra_slippage": {f"h{h}": round(float(R[h].mean() - SLIP), 4) for h in HOURS},
        "excess": {f"h{h}": round(float(X[h].mean()), 4) for h in HOURS},
        "excess_ci95": {f"h{h}": block_ci(X[h], months, rng) for h in HOURS},
        "primary": {"horizon_h": PRIMARY, "net_R": round(float(rp.mean()), 4), "ci95": ci, "per_pair": per_pair,
                    "halves": halves, "criteria": crit, "passes": all(crit.values())},
        "too_late": {
            "closed_beyond_share": round(float(beyond.mean()), 3),
            "closed_beyond": {"fill_to_close": round(float(f2c[beyond].mean()), 4), "close_to_3h": round(float(np.nanmean(c3[beyond])), 4),
                              "net_R3": round(float(rp[beyond].mean()), 4)},
            "closed_back_inside": {"fill_to_close": round(float(f2c[~beyond].mean()), 4), "close_to_3h": round(float(np.nanmean(c3[~beyond])), 4),
                                   "net_R3": round(float(rp[~beyond].mean()), 4)}},
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, default=str))

    print(f"\n{len(rows)} intrabar triggers, 7 pairs, development data; R in H1 ATR, breakout direction")
    print("net R     " + "  ".join(f"h{h} {report['net_R'][f'h{h}']:+.4f}" for h in HOURS))
    print("excess    " + "  ".join(f"h{h} {report['excess'][f'h{h}']:+.4f} {report['excess_ci95'][f'h{h}']}" for h in HOURS))
    print(f"+{SLIP} slip " + "  ".join(f"h{h} {report['net_R_with_extra_slippage'][f'h{h}']:+.4f}" for h in HOURS))
    pr = report["primary"]
    print(f"PRIMARY net R3 {pr['net_R']:+.4f} CI {pr['ci95']} halves {pr['halves']} -> {'PASS' if pr['passes'] else 'fail'} {pr['criteria']}")
    print(f"   per pair {pr['per_pair']}")
    tl = report["too_late"]
    print(f"too late? closed beyond {tl['closed_beyond_share']:.0%}: {tl['closed_beyond']} | back inside: {tl['closed_back_inside']}")
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
