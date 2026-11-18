"""s01 final fade timing round (decision D-008). Development data only.

Step B chooses the timeframe (with F0), steps A/C/D test timing variants on
it against F0 with Bonferroni-corrected paired tests, step E reports gate
headroom.

Run:  python -m research.p5_ml.s01_fade_final_round
"""

from __future__ import annotations

import csv
import gzip
import json
from datetime import datetime, timedelta, timezone

import numpy as np

from quantbrain.market.indicators import atr, bollinger_bands, sma
from research.p5_ml.s01_replication import ART, PAIRS, sha
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development

OUT = ART / "p5_ml/s01_fade_final_round"
FOLDERS = {"EUR_USD": "oanda_profile5", **{p: f"oanda_profile5_{f}" for p, f in PAIRS.items()}}
TIMEFRAMES = {"M30": 30, "H1": 60, "H2": 120, "H4": 240}
HORIZONS = (1, 3, 6, 12, 24, 48)
K12, K24 = HORIZONS.index(12), HORIZONS.index(24)
H = 48
SEED = 42
MIDPOINT = "2019-09"
VARIANTS = {"F1": "close back inside <= 6 bars", "F2": "first counter candle <= 6 bars",
            "F3": "repeat breakouts", "F6": "repeat, then close back inside <= 6 bars",
            "F7": "repeat breakouts, 2.5 sigma", "F8": "repeat breakouts, 3 sigma"}
BONFERRONI_Q = (0.4, 99.6)  # 99.2% two-sided interval


def read_m15(path):
    rows = []
    with gzip.open(path, "rt") as handle:
        for r in csv.DictReader(handle):
            if r["complete"].lower() == "true":
                rows.append((r["time"], float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"])))
    return rows


def aggregate(rows, minutes):
    """UTC-aligned buckets of `minutes`: first open, max high, min low, last close."""
    out: dict[str, list] = {}
    for t, o, h, l, c in rows:
        hour, minute = int(t[11:13]), int(t[14:16])
        total = (hour * 60 + minute) // minutes * minutes
        key = f"{t[:11]}{total // 60:02d}:{total % 60:02d}"
        bar = out.get(key)
        if bar is None:
            out[key] = [o, h, l, c]
        else:
            bar[1] = max(bar[1], h); bar[2] = min(bar[2], l); bar[3] = c
    return out


def start_time(key: str) -> datetime:
    return datetime.strptime(key, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)


def arr(series):
    return np.array([np.nan if v is None else v for v in series], dtype=float)


def analyse(bid_m15, ask_m15, minutes, want_variants: bool):
    bid, ask = aggregate(bid_m15, minutes), aggregate(ask_m15, minutes)
    step = timedelta(minutes=minutes)
    keys = sorted(set(bid) & set(ask))
    keys = [k for k in keys if start_time(k) + step <= TEST_START]
    require_bars_before_test(start_time(k) + step for k in keys)
    n = len(keys)
    bo, bh, bl, bc = np.array([bid[k] for k in keys]).T
    ao, ah, al, ac = np.array([ask[k] for k in keys]).T
    a14 = arr(atr(list(bh), list(bl), list(bc), 14))
    s100 = arr(sma(list(bc), 100))
    bands = {s: tuple(arr(x) for x in bollinger_bands(list(bc), 20, s)) for s in (2.0, 2.5, 3.0)}
    up, _, lo = bands[2.0]
    month = np.array([k[:7] for k in keys])
    hour = np.array([int(k[11:13]) for k in keys])
    ok = np.isfinite(a14) & (a14 > 0) & np.isfinite(up) & np.isfinite(s100)

    # ATR regime: percentile of ATR among the previous 500 bars (causal)
    atr_pct = np.full(n, np.nan)
    for i in range(500, n):
        atr_pct[i] = (a14[i - 500:i] < a14[i]).mean()

    def outcome(d, e, unit):
        if e + H - 1 >= n:
            return None
        price = ao[e] if d == 1 else bo[e]
        if d == 1:
            mv = [(bc[e + h - 1] - price) / unit for h in HORIZONS]
            mae6 = (price - bl[e:e + 6].min()) / unit
        else:
            mv = [(price - ac[e + h - 1]) / unit for h in HORIZONS]
            mae6 = (ah[e:e + 6].max() - price) / unit
        return mv, mae6

    events = {k: [] for k in ["F0", *VARIANTS]}

    def add(key, i, j, d):
        """i = breakout bar, j = decision bar, entry at j + 1."""
        if not ok[j]:
            return
        res = outcome(d, j + 1, a14[j])
        if res is None:
            return
        u, l_ = bands[2.0][0][i], bands[2.0][2][i]
        overshoot = ((bc[i] - u) if d == -1 else (l_ - bc[i])) / a14[i]
        events[key].append({"j": j, "e": j + 1, "d": d, "mv": res[0], "mae6": res[1], "hour": hour[j],
                            "atr_pct": atr_pct[j], "trend": int(np.sign(bc[j] - s100[j]) == d), "overshoot": overshoot})

    for sigma, keys_for in ((2.0, ("F0", "F1", "F2", "F3", "F6")), (2.5, ("F7",)), (3.0, ("F8",))):
        if not want_variants and sigma != 2.0:
            continue
        u_arr, _, l_arr = bands[sigma]
        last = {1: -10**9, -1: -10**9}
        for i in range(n - 1):
            if not ok[i]:
                continue
            if bo[i] < u_arr[i] and bc[i] > u_arr[i]:
                b = 1
            elif bo[i] > l_arr[i] and bc[i] < l_arr[i]:
                b = -1
            else:
                continue
            d = -b
            repeat = i - last[b] <= 24
            last[b] = i
            if sigma == 2.0:
                add("F0", i, i, d)
                if not want_variants:
                    continue
                if repeat:
                    add("F3", i, i, d)
                back = next((k for k in range(i + 1, min(i + 7, n - 1))
                             if (b == 1 and bc[k] < up[k]) or (b == -1 and bc[k] > lo[k])), None)
                if back is not None:
                    add("F1", i, back, d)
                    if repeat:
                        add("F6", i, back, d)
                counter = next((k for k in range(i + 1, min(i + 7, n - 1))
                                if (b == 1 and bc[k] < bo[k]) or (b == -1 and bc[k] > bo[k])), None)
                if counter is not None:
                    add("F2", i, counter, d)
            elif repeat:
                add("F7" if sigma == 2.5 else "F8", i, i, d)

    for rows in events.values():
        require_development([keys[r["j"]] + "Z" for r in rows],
                            [start_time(keys[r["e"] + H - 1]) + step for r in rows])
    m = n - H
    idx = np.flatnonzero(ok[:m])
    null = np.concatenate([
        np.stack([(bc[idx + h] - ao[idx + 1]) / a14[idx] for h in HORIZONS], 1),
        np.stack([(bo[idx + 1] - ac[idx + h]) / a14[idx] for h in HORIZONS], 1),
    ]).mean(0)
    for key, rows in events.items():
        for r in rows:
            r["month"] = month[r["j"]]
            r["mv"] = np.array(r["mv"])
            r["ex"] = r["mv"] - null
    return {"bars": n, "null": null, "events": events}


def pooled(results, key):
    rows = [r for p in results for r in results[p]["events"][key]]
    ex = np.array([r["ex"] for r in rows]) if rows else np.zeros((0, len(HORIZONS)))
    raw = np.array([r["mv"] for r in rows]) if rows else np.zeros((0, len(HORIZONS)))
    months = np.array([r["month"] for r in rows])
    return rows, ex, raw, months


def boot(values_by_key: dict, months_by_key: dict, rng, q=(2.5, 97.5), draws=2000):
    """Joint month resampling. values_by_key maps name -> 1-D array; returns per-name CI, plus
    the CI of (first - second) when two names are given."""
    all_months = np.unique(np.concatenate(list(months_by_key.values())))
    idx = {k: {m: np.flatnonzero(months_by_key[k] == m) for m in all_months} for k in values_by_key}
    out = {k: [] for k in values_by_key}
    diff = []
    for _ in range(draws):
        pick = rng.choice(all_months, len(all_months))
        means = {}
        for k, v in values_by_key.items():
            sel = np.concatenate([idx[k][m] for m in pick])
            means[k] = v[sel].mean()
            out[k].append(means[k])
        if len(values_by_key) == 2:
            a, b = list(values_by_key)
            diff.append(means[a] - means[b])
    ci = {k: [round(float(np.percentile(v, q[0])), 4), round(float(np.percentile(v, q[1])), 4)] for k, v in out.items()}
    if diff:
        ci["diff"] = [round(float(np.percentile(diff, q[0])), 4), round(float(np.percentile(diff, q[1])), 4)]
    return ci


def main() -> None:
    rng = np.random.default_rng(SEED)
    m15 = {p: (read_m15(ART / f / "raw/m15_bid.csv.gz"), read_m15(ART / f / "raw/m15_ask.csv.gz")) for p, f in FOLDERS.items()}
    inputs = {p: {s: sha(ART / f / f"raw/m15_{s}.csv.gz") for s in ("bid", "ask")} for p, f in FOLDERS.items()}
    report = {"study": "s01_fade_final_round (D-008)", "test_start": TEST_START.isoformat(), "seed": SEED, "inputs": inputs}

    # ---- Step B: timeframe, using F0 ----
    step_b = {}
    by_tf = {}
    for tf, minutes in TIMEFRAMES.items():
        res = {p: analyse(b, a, minutes, want_variants=False) for p, (b, a) in m15.items()}
        by_tf[tf] = res
        rows, ex, raw, months = pooled(res, "F0")
        ci = boot({"ex": ex[:, K12], "raw": raw[:, K12]}, {"ex": months, "raw": months}, rng)
        per_pair = {p: float(np.mean([r["ex"][K12] for r in res[p]["events"]["F0"]])) for p in res}
        rule = {"excess_ci_excludes_0": bool(ex[:, K12].mean() > 0 and ci["ex"][0] > 0),
                "positive_5_of_7": sum(v > 0 for v in per_pair.values()) >= 5, "events_2000": len(rows) >= 2000}
        step_b[tf] = {"events": len(rows), "net_R_h12": round(float(raw[:, K12].mean()), 4), "net_R_h12_ci95": ci["raw"],
                      "net_R_h24": round(float(raw[:, K24].mean()), 4),
                      "excess_h12": round(float(ex[:, K12].mean()), 4), "excess_h12_ci95": ci["ex"],
                      "pairs_positive": f"{sum(v > 0 for v in per_pair.values())}/7",
                      "per_pair_excess_h12": {p: round(v, 4) for p, v in per_pair.items()},
                      "null_R_h12": {p: round(float(res[p]["null"][K12]), 4) for p in res},
                      "rule": rule, "qualifies": all(rule.values())}
    qualified = [tf for tf in TIMEFRAMES if step_b[tf]["qualifies"]]
    chosen_tf = max(qualified, key=lambda tf: step_b[tf]["net_R_h12"]) if qualified else "H1"
    report["step_B_timeframe"] = {"results": step_b, "qualified": qualified, "chosen": chosen_tf}

    print("STEP B - timeframe (F0), development data, 7 pairs; R in that timeframe's ATR, 12 bars")
    print(f"{'tf':<5}{'events':>8}{'net12':>9}{'net12 CI':>20}{'net24':>8}{'excess12':>10}{'excess CI':>20}{'pairs+':>8}  qualifies")
    for tf, s in step_b.items():
        print(f"{tf:<5}{s['events']:>8}{s['net_R_h12']:>9.3f}{str(s['net_R_h12_ci95']):>20}{s['net_R_h24']:>8.3f}"
              f"{s['excess_h12']:>10.3f}{str(s['excess_h12_ci95']):>20}{s['pairs_positive']:>8}  {s['qualifies']}")
    print(f"chosen timeframe: {chosen_tf}\n")

    # ---- Steps A/C/D: variants on the chosen timeframe ----
    res = {p: analyse(b, a, TIMEFRAMES[chosen_tf], want_variants=True) for p, (b, a) in m15.items()}
    _, ex0, raw0, mon0 = pooled(res, "F0")
    step_a = {}
    for v in VARIANTS:
        rows, ex, raw, months = pooled(res, v)
        if len(rows) == 0:
            step_a[v] = {"events": 0, "qualifies": False}
            continue
        ci = boot({v: ex[:, K12], "F0": ex0[:, K12]}, {v: months, "F0": mon0}, rng, q=BONFERRONI_Q)
        per_pair = {p: float(np.mean([r["ex"][K12] for r in res[p]["events"][v]])) if res[p]["events"][v] else float("nan") for p in res}
        rule = {"diff_ci_above_0": bool(ci["diff"][0] > 0), "positive_5_of_7": sum(x > 0 for x in per_pair.values()) >= 5,
                "events_2000": len(rows) >= 2000}
        step_a[v] = {"name": VARIANTS[v], "events": len(rows), "excess_h12": round(float(ex[:, K12].mean()), 4),
                     "excess_h12_ci992": ci[v], "diff_vs_F0_h12": round(float(ex[:, K12].mean() - ex0[:, K12].mean()), 4),
                     "diff_vs_F0_ci992": ci["diff"], "net_R_h12": round(float(raw[:, K12].mean()), 4),
                     "mae6": round(float(np.mean([r["mae6"] for r in rows])), 3),
                     "pairs_positive": f"{sum(x > 0 for x in per_pair.values())}/7",
                     "per_pair_excess_h12": {p: round(x, 4) for p, x in per_pair.items()},
                     "rule": rule, "qualifies": all(rule.values())}
    winners = [v for v in VARIANTS if step_a[v]["qualifies"]]
    chosen_timing = max(winners, key=lambda v: step_a[v]["excess_h12"]) if winners else "F0"
    f0_mae6 = float(np.mean([r["mae6"] for p in res for r in res[p]["events"]["F0"]]))
    report["step_ACD_variants"] = {"timeframe": chosen_tf, "F0": {"events": len(ex0), "excess_h12": round(float(ex0[:, K12].mean()), 4),
                                   "net_R_h12": round(float(raw0[:, K12].mean()), 4), "mae6": round(f0_mae6, 3)},
                                   "variants": step_a, "qualified": winners, "chosen": chosen_timing}
    print(f"STEPS A/C/D - variants on {chosen_tf} vs F0 (paired, 99.2% CI, 12 bars)")
    print(f"F0: events {len(ex0)}, excess {ex0[:, K12].mean():+.3f}, net {raw0[:, K12].mean():+.3f}, MAE6 {f0_mae6:.2f}")
    print(f"{'id':<4}{'events':>8}{'excess12':>10}{'diff vs F0':>12}{'diff CI 99.2%':>20}{'net12':>8}{'MAE6':>6}{'pairs+':>8}  qualifies")
    for v, s in step_a.items():
        if s["events"] == 0:
            print(f"{v:<4}       0"); continue
        print(f"{v:<4}{s['events']:>8}{s['excess_h12']:>10.3f}{s['diff_vs_F0_h12']:>12.3f}{str(s['diff_vs_F0_ci992']):>20}"
              f"{s['net_R_h12']:>8.3f}{s['mae6']:>6.2f}{s['pairs_positive']:>8}  {s['qualifies']}")
    print(f"chosen timing: {chosen_timing}\n")

    # ---- Step E: gate headroom ----
    step_e = {}
    for key in sorted({"F0", chosen_timing}):
        rows = [r for p in res for r in res[p]["events"][key]]
        ex = np.array([r["ex"][K12] for r in rows])
        half = np.array([r["month"] >= MIDPOINT for r in rows])
        over = np.array([r["overshoot"] for r in rows])
        cuts = np.nanpercentile(over, [100 / 3, 200 / 3])
        splits = {
            "session_utc": np.digitize([r["hour"] for r in rows], [7, 12, 17]),
            "atr_regime": np.where(np.isfinite([r["atr_pct"] for r in rows]),
                                   np.digitize(np.nan_to_num([r["atr_pct"] for r in rows]), [1 / 3, 2 / 3]), -1),
            "trend_agree": np.array([r["trend"] for r in rows]),
            "overshoot_tercile": np.digitize(over, cuts),
        }
        step_e[key] = {}
        for name, bucket in splits.items():
            labels = sorted(b for b in set(bucket.tolist()) if b >= 0)
            full = {int(b): float(ex[bucket == b].mean()) for b in labels}
            halves = [{int(b): float(ex[(bucket == b) & (half == h)].mean()) for b in labels} for h in (False, True)]
            stable = (max(halves[0], key=halves[0].get) == max(halves[1], key=halves[1].get)
                      and min(halves[0], key=halves[0].get) == min(halves[1], key=halves[1].get))
            step_e[key][name] = {"bucket_excess_h12": {k: round(v, 3) for k, v in full.items()},
                                 "bucket_counts": {int(b): int((bucket == b).sum()) for b in labels},
                                 "spread": round(max(full.values()) - min(full.values()), 3),
                                 "order_stable_both_halves": bool(stable)}
    report["step_E_headroom"] = step_e
    print("STEP E - gate headroom (excess at 12 bars by bucket; stable order in both halves?)")
    for key, splits in step_e.items():
        for name, s in splits.items():
            print(f"  {key} {name}: {s['bucket_excess_h12']} spread {s['spread']} stable={s['order_stable_both_halves']}")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2))
    print(f"\nsaved to {OUT}")


if __name__ == "__main__":
    main()
