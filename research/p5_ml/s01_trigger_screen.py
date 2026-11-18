"""s01 entry-trigger screen (decision D-004). Development data only.

Run:  python -m research.p5_ml.s01_trigger_screen
"""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timedelta, timezone

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view as windows

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, bollinger_bands, sma
from quantbrain.strategies.profile5 import profile5_breakout_side
from research.p5_ml.s01_trigger_timing import RAW, ROOT, load
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development, to_utc

OUT = ROOT / "artifacts/p5_ml/s01_trigger_screen"
HORIZONS = (1, 3, 6, 12, 24, 48)
H = 48
SEED = 42
FULL_YEARS = range(2015, 2024)
MECHANISM_HORIZONS = {"T1": (12, 24, 48), "T2": (12, 24, 48), "T3": (6, 12, 24),
                      "T4": (6, 12, 24), "T5": (12, 24, 48), "T6": (12, 24, 48)}
NAMES = {"T1": "fresh breakout", "T2": "squeeze breakout", "T3": "fade 2-sigma",
         "T4": "session-open range break", "T5": "CUSUM 2 ATR", "T6": "all breakouts (current)"}


def arr(series):
    return np.array([np.nan if v is None else v for v in series], dtype=float)


def trailing_percentile(values: np.ndarray, lookback: int, lag: int) -> np.ndarray:
    """Share of the `lookback` bars before (i - lag) that are below values[i - lag]."""
    out = np.full(len(values), np.nan)
    for i in range(lookback + lag, len(values)):
        ref = values[i - lag]
        past = values[i - lag - lookback:i - lag]
        if np.isfinite(ref) and np.isfinite(past).all():
            out[i] = (past < ref).mean()
    return out


def main() -> None:
    bid_rows, ask_rows = load("h1_bid.csv.gz"), load("h1_ask.csv.gz")
    times = sorted(set(bid_rows) & set(ask_rows), key=to_utc)
    times = [t for t in times if to_utc(t) + timedelta(hours=1) <= TEST_START]
    require_bars_before_test(to_utc(t) + timedelta(hours=1) for t in times)
    stamps = [to_utc(t) for t in times]
    n = len(times)
    bo, bh, bl, bc = np.array([bid_rows[t] for t in times]).T
    ao, ah, al, ac = np.array([ask_rows[t] for t in times]).T
    up, mid, lo = (arr(s) for s in bollinger_bands(list(bc), 20, 2.0))
    a14 = arr(atr(list(bh), list(bl), list(bc), 14))
    sma100 = arr(sma(list(bc), 100))
    hour = np.array([s.hour for s in stamps])
    year = np.array([s.year for s in stamps])
    month = np.array([t[:7] for t in times])
    date = np.array([t[:10] for t in times])
    half = (np.arange(n) >= n // 2).astype(int)

    # ---- outcomes for every signal bar i and both directions (entry at i+1 open) ----
    m = n - H  # signal bars with a full 48-bar window after entry: i + 48 <= n - 1
    idx = np.arange(m)
    unit = a14[:m]
    ok = np.isfinite(unit) & (unit > 0) & np.isfinite(up[:m]) & np.isfinite(sma100[:m])
    entry = {1: ao[1:m + 1], -1: bo[1:m + 1]}
    moves = {
        1: np.stack([(bc[idx + h] - entry[1]) / unit for h in HORIZONS], 1),
        -1: np.stack([(entry[-1] - ac[idx + h]) / unit for h in HORIZONS], 1),
    }
    wbh, wbl = windows(bh[1:], H)[:m], windows(bl[1:], H)[:m]
    wah, wal = windows(ah[1:], H)[:m], windows(al[1:], H)[:m]
    mfe = {1: (wbh.max(1) - entry[1]) / unit, -1: (entry[-1] - wal.min(1)) / unit}
    mae = {1: (entry[1] - wbl.min(1)) / unit, -1: (wah.max(1) - entry[-1]) / unit}
    mae6 = {1: (entry[1] - wbl[:, :6].min(1)) / unit, -1: (wah[:, :6].max(1) - entry[-1]) / unit}

    # ---- triggers: lists of (signal bar, direction) ----
    events: dict[str, list[tuple[int, int]]] = {k: [] for k in NAMES}
    bw = (up - lo) / mid
    bw_pct = trailing_percentile(bw, 500, 1)
    last = {1: -10**9, -1: -10**9}
    for i in range(m):
        if not ok[i]:
            continue
        side = profile5_breakout_side(bo[i], bc[i], up[i], lo[i])
        if side is None:
            continue
        d = 1 if side is OrderSide.BUY else -1
        events["T6"].append((i, d))
        events["T3"].append((i, -d))
        if i - last[d] > 24:
            events["T1"].append((i, d))
        last[d] = i
        if np.isfinite(bw_pct[i]) and bw_pct[i] < 0.2:
            events["T2"].append((i, d))
    # T4: session-open break of the 00:00-06:59 UTC range
    asia: dict[str, tuple[float, float, int]] = {}
    done: set[tuple[str, int]] = set()
    for i in range(n):
        if hour[i] < 7:
            hi, lw, cnt = asia.get(date[i], (-np.inf, np.inf, 0))
            asia[date[i]] = (max(hi, bh[i]), min(lw, bl[i]), cnt + 1)
        elif hour[i] < 17 and i < m and ok[i] and date[i] in asia and asia[date[i]][2] >= 5:
            hi, lw, _ = asia[date[i]]
            for d, hit in ((1, bc[i] > hi), (-1, bc[i] < lw)):
                if hit and (date[i], d) not in done:
                    done.add((date[i], d))
                    events["T4"].append((i, d))
    # T5: symmetric CUSUM on close-to-close changes, threshold 2 x ATR(14)
    s_pos = s_neg = 0.0
    for i in range(1, m):
        r = bc[i] - bc[i - 1]
        s_pos, s_neg = max(0.0, s_pos + r), min(0.0, s_neg + r)
        if not ok[i]:
            continue
        if s_pos >= 2 * a14[i]:
            events["T5"].append((i, 1)); s_pos = s_neg = 0.0
        elif s_neg <= -2 * a14[i]:
            events["T5"].append((i, -1)); s_pos = s_neg = 0.0

    for key, ev in events.items():
        require_development([times[i] for i, _ in ev], [stamps[i + H] + timedelta(hours=1) for i, _ in ev])

    # ---- null N0: every valid bar, both directions ----
    valid = np.flatnonzero(ok)
    n0 = np.concatenate([moves[1][valid], moves[-1][valid]])
    n0_mean = n0.mean(0)
    n0_dir = {d: moves[d][valid].mean(0) for d in (1, -1)}
    n0_year = {y: np.concatenate([moves[1][valid][year[valid] == y], moves[-1][valid][year[valid] == y]]).mean(0)
               for y in FULL_YEARS}
    n0_ratio = np.concatenate([mfe[1][valid], mfe[-1][valid]]).mean() / np.concatenate([mae[1][valid], mae[-1][valid]]).mean()
    n0_mae6 = np.concatenate([mae6[1][valid], mae6[-1][valid]]).mean()

    # ---- C5 opportunities: +4 ATR before -1 ATR within 48 bars, from close j ----
    opp = {1: np.zeros(m, bool), -1: np.zeros(m, bool)}
    for j in valid:
        c, a = bc[j], a14[j]
        for d in (1, -1):
            for k in range(j + 1, j + 1 + H):
                fav = bh[k] >= c + 4 * a if d == 1 else bl[k] <= c - 4 * a
                adv = bl[k] <= c - a if d == 1 else bh[k] >= c + a
                if adv:
                    break
                if fav:
                    opp[d][j] = True
                    break
    starts = {d: np.flatnonzero(opp[d] & ~np.r_[False, opp[d][:-1]]) for d in (1, -1)}

    rng = np.random.default_rng(SEED)
    month_keys = np.unique(month[valid])

    def block_ci(values: np.ndarray, mons: np.ndarray) -> tuple[float, float]:
        groups = {k: np.flatnonzero(mons == k) for k in month_keys}
        draws = []
        for _ in range(2000):
            pick = np.concatenate([groups[k] for k in rng.choice(month_keys, len(month_keys))])
            if len(pick):
                draws.append(values[pick].mean())
        return float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))

    OUT.mkdir(parents=True, exist_ok=True)
    report = []
    h24 = HORIZONS.index(24)
    for key, ev in events.items():
        i_arr = np.array([i for i, _ in ev]); d_arr = np.array([d for _, d in ev])
        mv = np.stack([moves[d][i] for i, d in ev])
        ex = mv.mean(0) - n0_mean
        ci = {h: [round(float(v - n0_mean[HORIZONS.index(h)]), 4) for v in block_ci(mv[:, HORIZONS.index(h)], month[i_arr])]
              for h in (12, 24)}
        f = np.array([mfe[d][i] for i, d in ev]); a = np.array([mae[d][i] for i, d in ev])
        a6 = np.array([mae6[d][i] for i, d in ev])
        prev = {1: -10**9, -1: -10**9}; overlap = 0
        for i, d in ev:
            overlap += i - prev[d] <= H; prev[d] = i
        recall, lift = {}, {}
        for d in (1, -1):
            trig = np.zeros(m, bool); trig[i_arr[d_arr == d]] = True
            hit = np.array([trig[max(0, s - 3):s + 1].any() for s in starts[d]])
            p = trig[valid].mean()
            recall[d] = hit.mean(); lift[d] = hit.mean() / (1 - (1 - p) ** 4)
        years = {y: float(mv[year[i_arr] == y, h24].mean() - n0_year[y][h24]) for y in FULL_YEARS if (year[i_arr] == y).any()}
        by_dir = {d: float(mv[d_arr == d, h24].mean() - n0_dir[d][h24]) for d in (1, -1)}
        session = np.digitize(hour[i_arr], [7, 12, 17])
        atr_pct = trailing_percentile(a14, 500, 0)[i_arr]
        atr_bucket = np.digitize(atr_pct, [1 / 3, 2 / 3])
        trend = (np.sign(bc[i_arr] - sma100[i_arr]) == d_arr).astype(int)
        splits = {}
        for name, bucket in (("session", session), ("atr_regime", atr_bucket), ("trend_agree", trend)):
            labels = sorted(set(bucket.tolist()))
            full = {int(b): float(mv[bucket == b, h24].mean()) for b in labels}
            halves = [{int(b): mv[(bucket == b) & (half[i_arr] == hh), h24].mean() for b in labels} for hh in (0, 1)]
            stable = all(np.isfinite(list(hv.values())).all() for hv in halves) and \
                max(halves[0], key=halves[0].get) == max(halves[1], key=halves[1].get) and \
                min(halves[0], key=halves[0].get) == min(halves[1], key=halves[1].get)
            splits[name] = {"bucket_mean_R_h24": {k: round(v, 3) for k, v in full.items()},
                            "spread": round(max(full.values()) - min(full.values()), 3), "order_stable_in_both_halves": bool(stable)}
        mech = MECHANISM_HORIZONS[key]
        passed = {
            "C3": bool(all(ex[HORIZONS.index(h)] > 0 for h in mech) and (ci[12][0] > 0 or ci[24][0] > 0)),
            "C6": len(ev) >= 1000,
            "C8": sum(v > 0 for v in years.values()) >= 6,
        }
        report.append({
            "id": key, "name": NAMES[key], "events": len(ev),
            "excess": {f"h{h}": round(float(e), 4) for h, e in zip(HORIZONS, ex)},
            "excess_ci95": {f"h{h}": v for h, v in ci.items()},
            "mfe_mae_ratio": round(float(f.mean() / a.mean()), 3), "null_mfe_mae_ratio": round(float(n0_ratio), 3),
            "mae6": round(float(a6.mean()), 3), "null_mae6": round(float(n0_mae6), 3),
            "recall_4atr": {("long" if d == 1 else "short"): round(float(recall[d]), 3) for d in (1, -1)},
            "lift_4atr": {("long" if d == 1 else "short"): round(float(lift[d]), 2) for d in (1, -1)},
            "overlap_48": round(overlap / len(ev), 3),
            "years_positive_h24": f"{sum(v > 0 for v in years.values())}/{len(years)}",
            "excess_by_year_h24": {y: round(v, 3) for y, v in years.items()},
            "excess_by_direction_h24": {"long": round(by_dir[1], 3), "short": round(by_dir[-1], 3)},
            "c7_splits": splits, "pass": passed, "goes_forward": all(passed.values()),
        })
        with open(OUT / f"events_{key}.csv", "w", newline="") as handle:
            w = csv.writer(handle)
            w.writerow(["signal_time", "direction"] + [f"R_h{h}" for h in HORIZONS] + ["MFE48", "MAE48", "MAE6"])
            for (i, d), row, x, y, z in zip(ev, mv, f, a, a6):
                w.writerow([times[i], d] + [round(v, 5) for v in row] + [round(x, 5), round(y, 5), round(z, 5)])

    (OUT / "summary.json").write_text(json.dumps({
        "study": "s01_trigger_screen (D-004)", "test_start": TEST_START.isoformat(),
        "development_bars": n, "first_bar": times[0], "last_bar": times[-1], "seed": SEED,
        "inputs": {k: hashlib.sha256((RAW / k).read_bytes()).hexdigest() for k in ("h1_bid.csv.gz", "h1_ask.csv.gz")},
        "null_mean_R": {f"h{h}": round(float(v), 4) for h, v in zip(HORIZONS, n0_mean)},
        "opportunity_starts": {"long": int(len(starts[1])), "short": int(len(starts[-1]))},
        "triggers": report,
    }, indent=2))

    print(f"development bars {n} ({times[0][:10]} .. {times[-1][:16]}); null mean R h24 {n0_mean[h24]:.3f}")
    print(f"opportunity starts (+4 ATR before -1 ATR): long {len(starts[1])}, short {len(starts[-1])}")
    print(f"{'id':<4}{'events':>7}{'ovl48':>7}" + "".join(f"{'x'+str(h):>8}" for h in HORIZONS)
          + f"{'CI x12':>17}{'CI x24':>17}{'MFE/MAE':>9}{'MAE6':>6}{'lift L/S':>11}{'yrs+':>6}{'L/S x24':>13}  pass")
    for r in report:
        print(f"{r['id']:<4}{r['events']:>7}{r['overlap_48']:>7.2f}"
              + "".join(f"{r['excess'][f'h{h}']:>8.3f}" for h in HORIZONS)
              + f"{str(r['excess_ci95']['h12']):>17}{str(r['excess_ci95']['h24']):>17}"
              + f"{r['mfe_mae_ratio']:>9.3f}{r['mae6']:>6.2f}"
              + f"{r['lift_4atr']['long']:>6.2f}/{r['lift_4atr']['short']:<4.2f}{r['years_positive_h24']:>6}"
              + f"{r['excess_by_direction_h24']['long']:>7.3f}/{r['excess_by_direction_h24']['short']:<6.3f}"
              + f" {'FORWARD' if r['goes_forward'] else 'no'} {r['pass']}")
    print(f"null: MFE/MAE {n0_ratio:.3f}, MAE6 {n0_mae6:.2f}")
    print("C7 splits (bucket mean R h24; stable order in both halves?)")
    for r in report:
        print(f"  {r['id']}: " + "; ".join(f"{k} {v['bucket_mean_R_h24']} spread {v['spread']} stable={v['order_stable_in_both_halves']}"
                                    for k, v in r["c7_splits"].items()))
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
