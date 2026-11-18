"""s01 cross-pair replication of the entry triggers (decision D-005).

Run:  python -m research.p5_ml.s01_replication
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
from datetime import timedelta

import numpy as np

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, bollinger_bands, sma
from quantbrain.strategies.profile5 import profile5_breakout_side
from research.p5_ml.s01_trigger_timing import ROOT, load
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development, to_utc

ART = ROOT / "artifacts"
OUT = ART / "p5_ml/s01_replication"
PAIRS = {"GBP_USD": "gbpusd", "USD_JPY": "usdjpy", "AUD_USD": "audusd",
         "NZD_USD": "nzdusd", "USD_CAD": "usdcad", "USD_CHF": "usdchf"}
HORIZONS = (1, 3, 6, 12, 24, 48)
H = 48
SEED = 42
FULL_YEARS = range(2015, 2024)
KEY_H = {"T1": 24, "T3": 12, "T6": 24, "T7": 24}
MECH_H = {"T1": (12, 24, 48), "T3": (6, 12, 24), "T6": (12, 24, 48), "T7": (12, 24, 48)}


def m15_to_h1(path) -> dict[str, tuple[float, float, float, float]]:
    """Aggregate complete M15 candles into UTC-hour H1 candles (D-005)."""
    hours: dict[str, list] = {}
    with gzip.open(path, "rt") as handle:
        for row in csv.DictReader(handle):
            if row["complete"].lower() != "true":
                continue
            o, h, l, c = (float(row[k]) for k in ("open", "high", "low", "close"))
            key = row["time"][:13] + ":00:00.000000000Z"
            bar = hours.get(key)
            if bar is None:
                hours[key] = [o, h, l, c]
            else:
                bar[1] = max(bar[1], h); bar[2] = min(bar[2], l); bar[3] = c
    return {k: tuple(v) for k, v in hours.items()}


def arr(series):
    return np.array([np.nan if v is None else v for v in series], dtype=float)


def analyse(bid_rows, ask_rows):
    times = sorted(set(bid_rows) & set(ask_rows), key=to_utc)
    times = [t for t in times if to_utc(t) + timedelta(hours=1) <= TEST_START]
    require_bars_before_test(to_utc(t) + timedelta(hours=1) for t in times)
    n = len(times)
    bo, bh, bl, bc = np.array([bid_rows[t] for t in times]).T
    ao, ah, al, ac = np.array([ask_rows[t] for t in times]).T
    up, mid, lo = (arr(s) for s in bollinger_bands(list(bc), 20, 2.0))
    a14 = arr(atr(list(bh), list(bl), list(bc), 14))
    s100 = arr(sma(list(bc), 100))
    year = np.array([int(t[:4]) for t in times])
    month = np.array([t[:7] for t in times])
    m = n - H
    idx = np.arange(m)
    unit = a14[:m]
    ok = np.isfinite(unit) & (unit > 0) & np.isfinite(up[:m]) & np.isfinite(s100[:m])
    moves = {
        1: np.stack([(bc[idx + h] - ao[1:m + 1]) / unit for h in HORIZONS], 1),
        -1: np.stack([(bo[1:m + 1] - ac[idx + h]) / unit for h in HORIZONS], 1),
    }
    events = {k: [] for k in KEY_H}
    last = {1: -10**9, -1: -10**9}
    for i in range(m):
        if not ok[i]:
            continue
        side = profile5_breakout_side(bo[i], bc[i], up[i], lo[i])
        if side is None:
            continue
        d = 1 if side is OrderSide.BUY else -1
        events["T6"].append((i, d)); events["T3"].append((i, -d))
        if i - last[d] > 24:
            events["T1"].append((i, d))
            if np.sign(bc[i] - s100[i]) == d:
                events["T7"].append((i, d))
        last[d] = i
    for ev in events.values():
        require_development([times[i] for i, _ in ev], [to_utc(times[i + H]) + timedelta(hours=1) for i, _ in ev])
    valid = np.flatnonzero(ok)
    null_all = np.concatenate([moves[1][valid], moves[-1][valid]]).mean(0)
    null_year = {y: np.concatenate([moves[1][valid][year[valid] == y], moves[-1][valid][year[valid] == y]]).mean(0)
                 for y in FULL_YEARS}
    result = {"bars": n, "first": times[0], "last": times[-1], "null": null_all, "triggers": {}}
    for key, ev in events.items():
        mv = np.stack([moves[d][i] for i, d in ev])
        i_arr = np.array([i for i, _ in ev])
        yrs = {y: float(mv[year[i_arr] == y, HORIZONS.index(KEY_H[key])].mean() - null_year[y][HORIZONS.index(KEY_H[key])])
               for y in FULL_YEARS if (year[i_arr] == y).any()}
        result["triggers"][key] = {"excess_rows": mv - null_all, "months": month[i_arr],
                                   "excess": mv.mean(0) - null_all, "events": len(ev),
                                   "years_positive": f"{sum(v > 0 for v in yrs.values())}/{len(yrs)}"}
    return result


def build_check() -> dict:
    """D-005 gate: M15-built H1 must match native EUR/USD H1 on >= 99% of bars."""
    raw = ART / "oanda_profile5/raw"
    report = {}
    for side in ("bid", "ask"):
        built = m15_to_h1(raw / f"m15_{side}.csv.gz")
        native = load(f"h1_{side}.csv.gz")
        common = [t for t in native if t in built and to_utc(t) < TEST_START]
        match = sum(all(abs(a - b) <= 1e-5 for a, b in zip(built[t], native[t])) for t in common)
        report[side] = {"native_bars": sum(to_utc(t) < TEST_START for t in native), "common": len(common),
                        "match_share": round(match / len(common), 5)}
    report["passed"] = all(report[s]["match_share"] >= 0.99 for s in ("bid", "ask"))
    return report


def sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    check = build_check()
    print("H1-from-M15 build check on EUR/USD:", check)
    if not check["passed"]:
        raise SystemExit("build check failed: M15-built H1 does not match native H1")
    results, inputs = {}, {}
    eur_raw = ART / "oanda_profile5/raw"
    results["EUR_USD"] = analyse(load("h1_bid.csv.gz"), load("h1_ask.csv.gz"))
    for pair, folder in PAIRS.items():
        raw = ART / f"oanda_profile5_{folder}/raw"
        inputs[pair] = {f: sha(raw / f) for f in ("m15_bid.csv.gz", "m15_ask.csv.gz")}
        results[pair] = analyse(m15_to_h1(raw / "m15_bid.csv.gz"), m15_to_h1(raw / "m15_ask.csv.gz"))
    inputs["EUR_USD"] = {f: sha(eur_raw / f) for f in ("h1_bid.csv.gz", "h1_ask.csv.gz")}

    rng = np.random.default_rng(SEED)
    summary = {}
    print(f"\nexcess over every-bar null, ATR units (key horizon in brackets); EUR/USD shown, not counted")
    for key in KEY_H:
        k = HORIZONS.index(KEY_H[key])
        rows = np.concatenate([results[p]["triggers"][key]["excess_rows"] for p in PAIRS])
        mons = np.concatenate([results[p]["triggers"][key]["months"] for p in PAIRS])
        keys = np.unique(mons)
        groups = {g: np.flatnonzero(mons == g) for g in keys}
        draws = [rows[np.concatenate([groups[g] for g in rng.choice(keys, len(keys))]), k].mean() for _ in range(2000)]
        ci = (float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5)))
        pooled = rows.mean(0)
        per_pair = {p: float(results[p]["triggers"][key]["excess"][k]) for p in PAIRS}
        rule = {
            "1_pooled_ci_excludes_0": bool(pooled[k] > 0 and ci[0] > 0),
            "2_positive_in_4_of_6": sum(v > 0 for v in per_pair.values()) >= 4,
            "3_pooled_positive_at_mechanism_horizons": bool(all(pooled[HORIZONS.index(h)] > 0 for h in MECH_H[key])),
        }
        summary[key] = {
            "key_horizon": KEY_H[key], "pooled_events": int(len(rows)),
            "pooled_excess": {f"h{h}": round(float(v), 4) for h, v in zip(HORIZONS, pooled)},
            "pooled_ci95_key": [round(ci[0], 4), round(ci[1], 4)],
            "per_pair_excess_key": {p: round(v, 4) for p, v in per_pair.items()},
            "per_pair_events": {p: results[p]["triggers"][key]["events"] for p in PAIRS},
            "per_pair_years_positive_key": {p: results[p]["triggers"][key]["years_positive"] for p in PAIRS},
            "eurusd_excess_key": round(float(results["EUR_USD"]["triggers"][key]["excess"][k]), 4),
            "rule": rule, "replicates": all(rule.values()),
        }
        s = summary[key]
        print(f"\n{key} [h{KEY_H[key]}] pooled {s['pooled_events']} events: "
              + " ".join(f"h{h}={v:+.3f}" for h, v in zip(HORIZONS, pooled))
              + f"  CI95 key {s['pooled_ci95_key']}  -> {'REPLICATES' if s['replicates'] else 'does not replicate'} {rule}")
        for p in PAIRS:
            print(f"   {p}: excess {per_pair[p]:+.3f}  events {s['per_pair_events'][p]:>5}  years+ {s['per_pair_years_positive_key'][p]}")
        print(f"   (EUR_USD: {s['eurusd_excess_key']:+.3f})")
    print("\nnull mean R at 24 bars (spread cost) per pair: "
          + ", ".join(f"{p} {results[p]['null'][HORIZONS.index(24)]:+.3f}" for p in results))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps({
        "study": "s01_replication (D-005)", "test_start": TEST_START.isoformat(), "seed": SEED,
        "build_check": check, "inputs": inputs,
        "bars": {p: [r["bars"], r["first"], r["last"]] for p, r in results.items()},
        "null_mean_R": {p: {f"h{h}": round(float(v), 4) for h, v in zip(HORIZONS, r["null"])} for p, r in results.items()},
        "triggers": summary,
    }, indent=2))
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
