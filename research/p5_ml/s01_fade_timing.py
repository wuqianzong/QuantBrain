"""s01 fade timing study (decision D-007): when should the gate be asked?

Run:  python -m research.p5_ml.s01_fade_timing
"""

from __future__ import annotations

import csv
import json
from datetime import timedelta

import numpy as np

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, bollinger_bands
from quantbrain.strategies.profile5 import profile5_breakout_side
from research.p5_ml.s01_replication import ART, PAIRS, m15_to_h1, sha
from research.p5_ml.s01_trigger_timing import load
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development, to_utc

OUT = ART / "p5_ml/s01_fade_timing"
HORIZONS = (1, 3, 6, 12, 24, 48)
H = 48
SEED = 42
MIDPOINT = "2019-09"  # halves of the development period (2015-01 .. 2024-05)
TIMINGS = {
    "F0": "fade at breakout close",
    "F1": "fade when price closes back inside the band (<= 6 bars)",
    "F2": "fade after the first counter candle (<= 6 bars)",
    "F3": "fade repeat breakouts only",
    "F4": "fade only if close is > 0.5 ATR beyond the band",
    "F5": "limit fade 0.5 ATR beyond the breakout close (<= 6 bars)",
}


def arr(series):
    return np.array([np.nan if v is None else v for v in series], dtype=float)


def analyse(bid_rows, ask_rows):
    times = sorted(set(bid_rows) & set(ask_rows), key=to_utc)
    times = [t for t in times if to_utc(t) + timedelta(hours=1) <= TEST_START]
    require_bars_before_test(to_utc(t) + timedelta(hours=1) for t in times)
    n = len(times)
    bo, bh, bl, bc = np.array([bid_rows[t] for t in times]).T
    ao, ah, al, ac = np.array([ask_rows[t] for t in times]).T
    up, _, lo = (arr(s) for s in bollinger_bands(list(bc), 20, 2.0))
    a14 = arr(atr(list(bh), list(bl), list(bc), 14))
    month = np.array([t[:7] for t in times])
    ok = np.isfinite(a14) & (a14 > 0) & np.isfinite(up)

    def outcome(d, e, price, unit):
        if e + H - 1 >= n:
            return None
        if d == 1:
            mv = [(bc[e + h - 1] - price) / unit for h in HORIZONS]
            mfe = (bh[e:e + H].max() - price) / unit
            mae = (price - bl[e:e + H].min()) / unit
            mae6 = (price - bl[e:e + 6].min()) / unit
        else:
            mv = [(price - ac[e + h - 1]) / unit for h in HORIZONS]
            mfe = (price - al[e:e + H].min()) / unit
            mae = (ah[e:e + H].max() - price) / unit
            mae6 = (ah[e:e + 6].max() - price) / unit
        return mv, mfe, mae, mae6

    def at_open(d, e):
        return ao[e] if d == 1 else bo[e]

    ev = {k: [] for k in TIMINGS}   # (decision bar, entry bar, outcome)
    last = {1: -10**9, -1: -10**9}
    for i in range(n - 1):
        if not ok[i]:
            continue
        side = profile5_breakout_side(bo[i], bc[i], up[i], lo[i])
        if side is None:
            continue
        b = 1 if side is OrderSide.BUY else -1   # breakout direction
        d = -b                                    # fade direction
        repeat = i - last[b] <= 24
        last[b] = i
        unit = a14[i]

        def add(key, j, e, price, unit_=None):
            res = outcome(d, e, price, unit_ if unit_ is not None else a14[j])
            if res and ok[j]:
                ev[key].append((j, e, res))

        add("F0", i, i + 1, at_open(d, i + 1))
        if repeat:
            add("F3", i, i + 1, at_open(d, i + 1))
        beyond = (bc[i] - up[i]) if b == 1 else (lo[i] - bc[i])
        if beyond > 0.5 * unit:
            add("F4", i, i + 1, at_open(d, i + 1))
        for k in range(i + 1, min(i + 7, n - 1)):
            if not ok[k]:
                break
            if (b == 1 and bc[k] < up[k]) or (b == -1 and bc[k] > lo[k]):
                add("F1", k, k + 1, at_open(d, k + 1)); break
        for k in range(i + 1, min(i + 7, n - 1)):
            if (b == 1 and bc[k] < bo[k]) or (b == -1 and bc[k] > bo[k]):
                add("F2", k, k + 1, at_open(d, k + 1)); break
        level = bc[i] + 0.5 * unit * b
        for k in range(i + 1, min(i + 7, n)):
            if b == 1 and bh[k] >= level:      # sell limit, fills on the bid
                add("F5", i, k, max(bo[k], level), unit); break
            if b == -1 and al[k] <= level:     # buy limit, fills on the ask
                add("F5", i, k, min(ao[k], level), unit); break

    for rows in ev.values():
        require_development([times[j] for j, _, _ in rows], [to_utc(times[e + H - 1]) + timedelta(hours=1) for _, e, _ in rows])

    # null: every valid bar, both directions, entry at next open
    m = n - H
    idx = np.flatnonzero(ok[:m])
    null = np.concatenate([
        np.stack([(bc[idx + h] - ao[idx + 1]) / a14[idx] for h in HORIZONS], 1),
        np.stack([(bo[idx + 1] - ac[idx + h]) / a14[idx] for h in HORIZONS], 1),
    ]).mean(0)
    breakouts = sum(1 for i in range(n - 1) if ok[i] and profile5_breakout_side(bo[i], bc[i], up[i], lo[i]) is not None)
    out = {"null": null, "breakouts": breakouts, "timings": {}}
    for key, rows in ev.items():
        mv = np.array([r[0] for _, _, r in rows])
        out["timings"][key] = {
            "excess_rows": mv - null, "raw_rows": mv, "months": month[[j for j, _, _ in rows]],
            "mfe": np.array([r[1] for *_, r in rows]), "mae": np.array([r[2] for *_, r in rows]),
            "mae6": np.array([r[3] for *_, r in rows]),
        }
    return out


def main() -> None:
    sources = {"EUR_USD": (load("h1_bid.csv.gz"), load("h1_ask.csv.gz"))}
    inputs = {"EUR_USD": {f: sha(ART / "oanda_profile5/raw" / f) for f in ("h1_bid.csv.gz", "h1_ask.csv.gz")}}
    for pair, folder in PAIRS.items():
        raw = ART / f"oanda_profile5_{folder}/raw"
        sources[pair] = (m15_to_h1(raw / "m15_bid.csv.gz"), m15_to_h1(raw / "m15_ask.csv.gz"))
        inputs[pair] = {f: sha(raw / f) for f in ("m15_bid.csv.gz", "m15_ask.csv.gz")}
    results = {p: analyse(*s) for p, s in sources.items()}
    pairs = list(results)
    k12 = HORIZONS.index(12)
    rng = np.random.default_rng(SEED)
    summary = {}
    for key in TIMINGS:
        rows = np.concatenate([results[p]["timings"][key]["excess_rows"] for p in pairs])
        raw = np.concatenate([results[p]["timings"][key]["raw_rows"] for p in pairs])
        mons = np.concatenate([results[p]["timings"][key]["months"] for p in pairs])
        keys = np.unique(mons)
        groups = {g: np.flatnonzero(mons == g) for g in keys}
        draws = [rows[np.concatenate([groups[g] for g in rng.choice(keys, len(keys))]), k12].mean() for _ in range(2000)]
        ci = [round(float(np.percentile(draws, q)), 4) for q in (2.5, 97.5)]
        per_pair = {p: round(float(results[p]["timings"][key]["excess_rows"][:, k12].mean()), 4) for p in pairs}
        halves = [round(float(rows[(mons < MIDPOINT) if h == 0 else (mons >= MIDPOINT), k12].mean()), 4) for h in (0, 1)]
        mfe = np.concatenate([results[p]["timings"][key]["mfe"] for p in pairs])
        mae = np.concatenate([results[p]["timings"][key]["mae"] for p in pairs])
        mae6 = np.concatenate([results[p]["timings"][key]["mae6"] for p in pairs])
        pooled = rows.mean(0)
        rule = {
            "1_ci_excludes_0": bool(pooled[k12] > 0 and ci[0] > 0),
            "2_positive_5_of_7": sum(v > 0 for v in per_pair.values()) >= 5,
            "3_both_halves_positive": all(h > 0 for h in halves),
            "4_at_least_2000_events": len(rows) >= 2000,
        }
        total_breakouts = sum(results[p]["breakouts"] for p in pairs)
        summary[key] = {
            "name": TIMINGS[key], "events": int(len(rows)), "share_of_breakouts": round(len(rows) / total_breakouts, 3),
            "excess": {f"h{h}": round(float(v), 4) for h, v in zip(HORIZONS, pooled)},
            "excess_ci95_h12": ci, "per_pair_excess_h12": per_pair, "halves_excess_h12": halves,
            "raw_mean_R_after_spread": {f"h{h}": round(float(v), 4) for h, v in zip(HORIZONS, raw.mean(0))},
            "mfe_mae_ratio": round(float(mfe.mean() / mae.mean()), 3), "mae6": round(float(mae6.mean()), 3),
            "rule": rule, "eligible": all(rule.values()),
        }
    eligible = sorted((k for k in summary if summary[k]["eligible"]),
                      key=lambda k: (-summary[k]["excess"]["h12"], -summary[k]["events"]))
    choice = eligible[0] if eligible else "F0"
    if len(eligible) > 1 and summary[eligible[0]]["excess"]["h12"] - summary[eligible[1]]["excess"]["h12"] <= 0.01:
        tied = [k for k in eligible if summary[eligible[0]]["excess"]["h12"] - summary[k]["excess"]["h12"] <= 0.01]
        choice = max(tied, key=lambda k: summary[k]["events"])
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps({
        "study": "s01_fade_timing (D-007)", "test_start": TEST_START.isoformat(), "seed": SEED, "inputs": inputs,
        "null_mean_R": {p: {f"h{h}": round(float(v), 4) for h, v in zip(HORIZONS, r["null"])} for p, r in results.items()},
        "timings": summary, "eligible": eligible, "chosen": choice,
    }, indent=2))
    for key, s in summary.items():
        with open(OUT / f"per_pair_{key}.csv", "w", newline="") as handle:
            w = csv.writer(handle); w.writerow(["pair", "excess_h12"])
            for p, v in s["per_pair_excess_h12"].items():
                w.writerow([p, v])

    print("pooled over 7 pairs, development data; excess over every-bar null in ATR units")
    print(f"{'id':<4}{'events':>7}{'share':>7}" + "".join(f"{'x'+str(h):>8}" for h in HORIZONS)
          + f"{'CI x12':>18}{'pairs+':>7}{'halves x12':>17}{'net12':>8}{'MFE/MAE':>8}{'MAE6':>6}  eligible")
    for k, s in summary.items():
        print(f"{k:<4}{s['events']:>7}{s['share_of_breakouts']:>7.2f}" + "".join(f"{s['excess'][f'h{h}']:>8.3f}" for h in HORIZONS)
              + f"{str(s['excess_ci95_h12']):>18}{sum(v > 0 for v in s['per_pair_excess_h12'].values()):>5}/7"
              + f"{str(s['halves_excess_h12']):>17}{s['raw_mean_R_after_spread']['h12']:>8.3f}{s['mfe_mae_ratio']:>8.3f}{s['mae6']:>6.2f}"
              + f"  {'YES' if s['eligible'] else 'no'} {[n for n, v in s['rule'].items() if not v]}")
    print("per-pair excess at 12 bars:")
    for k, s in summary.items():
        print(f"  {k}: " + ", ".join(f"{p[:3]}{p[4:]} {v:+.3f}" for p, v in s["per_pair_excess_h12"].items()))
    print(f"eligible: {eligible}  chosen: {choice}")
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
