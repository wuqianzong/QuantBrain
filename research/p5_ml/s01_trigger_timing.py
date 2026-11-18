"""s01 study: is the fresh H1 Bollinger breakout a good moment to ask the gate?

The study uses no exit rule. It measures the signed move after entry, in units
of the signal bar's H1 ATR, at fixed horizons. Spread is included: longs buy
the ask and sell the bid, and shorts do the reverse. It reads development data
only (decision D-003).

Entry timings compared:
  A  breakout       enter at the next bar's open after every breakout (current rule)
  D  fresh only     A, but only if no same-side breakout in the previous 24 bars
  R  repeats        the breakouts that D removes
  C1 retest band    limit order at the broken band level, valid for 12 bars
  C2 retest middle  limit order at the 20-bar middle band, valid for 24 bars
  N0 cost null      every bar, both directions (what spread alone costs)
  N1 trend null     every bar, in the direction of close vs the middle band

Run:  python -m research.p5_ml.s01_trigger_timing
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
from datetime import timedelta
from pathlib import Path

import numpy as np

from quantbrain.market.indicators import atr, bollinger_bands
from quantbrain.strategies.profile5 import profile5_breakout_side
from quantbrain.domain import OrderSide
from research.p5_ml.split import TEST_START, require_bars_before_test, require_development, to_utc

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "artifacts/oanda_profile5/raw"
OUT = ROOT / "artifacts/p5_ml/s01_trigger_timing"
HORIZONS = (1, 3, 6, 12, 24, 48)
MAX_H = max(HORIZONS)
FRESH_LOOKBACK = 24
SEED = 42


def load(name: str) -> dict[str, tuple[float, float, float, float]]:
    rows = {}
    with gzip.open(RAW / name, "rt") as handle:
        for row in csv.DictReader(handle):
            if row["complete"].lower() == "true":
                rows[row["time"]] = tuple(float(row[k]) for k in ("open", "high", "low", "close"))
    return rows


def main() -> None:
    bid_rows, ask_rows = load("h1_bid.csv.gz"), load("h1_ask.csv.gz")
    times = sorted(set(bid_rows) & set(ask_rows), key=to_utc)
    # Development data only: keep bars that close by the test start.
    times = [t for t in times if to_utc(t) + timedelta(hours=1) <= TEST_START]
    require_bars_before_test(to_utc(t) + timedelta(hours=1) for t in times)
    bid = np.array([bid_rows[t] for t in times])
    ask = np.array([ask_rows[t] for t in times])
    bo, bh, bl, bc = bid.T
    ao, ah, al, ac = ask.T
    n = len(times)
    up, mid, lo = (np.array([np.nan if v is None else v for v in s]) for s in bollinger_bands(list(bc), 20, 2.0))
    a14 = np.array([np.nan if v is None else v for v in atr(list(bh), list(bl), list(bc), 14)])
    month = np.array([t[:7] for t in times])

    def outcome(direction: int, entry_bar: int, entry_price: float, signal_bar: int):
        """Signed move in ATR units at each horizon, plus MFE and MAE over MAX_H bars."""
        unit = a14[signal_bar]
        last = entry_bar + MAX_H - 1
        if last >= n or not unit > 0:
            return None
        if direction == 1:
            moves = [(bc[entry_bar + h - 1] - entry_price) / unit for h in HORIZONS]
            mfe = (bh[entry_bar:last + 1].max() - entry_price) / unit
            mae = (entry_price - bl[entry_bar:last + 1].min()) / unit
        else:
            moves = [(entry_price - ac[entry_bar + h - 1]) / unit for h in HORIZONS]
            mfe = (entry_price - al[entry_bar:last + 1].min()) / unit
            mae = (ah[entry_bar:last + 1].max() - entry_price) / unit
        return moves, mfe, mae, last

    groups: dict[str, list] = {k: [] for k in ("A", "D", "R", "C1", "C2", "N0", "N1")}
    tried = {"C1": 0, "C2": 0}
    last_side_bar = {1: -10**9, -1: -10**9}
    for i in range(n - 1):
        if np.isnan(up[i]) or np.isnan(a14[i]):
            continue
        side = profile5_breakout_side(bo[i], bc[i], up[i], lo[i])
        if side is not None:
            d = 1 if side is OrderSide.BUY else -1
            fresh = i - last_side_bar[d] > FRESH_LOOKBACK
            last_side_bar[d] = i
            entry = ao[i + 1] if d == 1 else bo[i + 1]
            res = outcome(d, i + 1, entry, i)
            if res:
                groups["A"].append((i, res))
                groups["D" if fresh else "R"].append((i, res))
            for key, level, window in (("C1", up[i] if d == 1 else lo[i], 12), ("C2", mid[i], 24)):
                tried[key] += 1
                for j in range(i + 1, min(i + 1 + window, n)):
                    if d == 1 and al[j] <= level:
                        fill = min(ao[j], level)
                    elif d == -1 and bh[j] >= level:
                        fill = max(bo[j], level)
                    else:
                        continue
                    res = outcome(d, j, fill, i)
                    if res:
                        groups[key].append((i, res))
                    break
        # Nulls, for every bar with indicators: enter at the next open.
        for d in (1, -1):
            res = outcome(d, i + 1, ao[i + 1] if d == 1 else bo[i + 1], i)
            if res:
                groups["N0"].append((i, res))
                if (d == 1) == (bc[i] > mid[i]):
                    groups["N1"].append((i, res))

    # Every row's whole window must precede the test start.
    for key, rows in groups.items():
        require_development(
            [times[i] for i, _ in rows],
            [to_utc(times[r[3]]) + timedelta(hours=1) for _, r in rows],
        )

    rng = np.random.default_rng(SEED)

    def month_block_ci(values: np.ndarray, months: np.ndarray) -> tuple[float, float]:
        keys = np.unique(months)
        idx = {k: np.flatnonzero(months == k) for k in keys}
        means = []
        for _ in range(1000):
            pick = np.concatenate([idx[k] for k in rng.choice(keys, len(keys))])
            means.append(values[pick].mean())
        return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))

    OUT.mkdir(parents=True, exist_ok=True)
    summary = []
    for key, rows in groups.items():
        moves = np.array([r[0] for _, r in rows])
        mons = month[[i for i, _ in rows]]
        line = {"group": key, "rows": len(rows)}
        if key in tried:
            line["fill_rate"] = round(len(rows) / tried[key], 3)
        for k, h in enumerate(HORIZONS):
            line[f"mean_R_h{h}"] = round(float(moves[:, k].mean()), 4)
            line[f"win_h{h}"] = round(float((moves[:, k] > 0).mean()), 3)
        if key not in ("N0", "N1"):  # nulls are too large to bootstrap quickly; their means are precise
            for h in (12, 48):
                lo_ci, hi_ci = month_block_ci(moves[:, HORIZONS.index(h)], mons)
                line[f"ci95_h{h}"] = [round(lo_ci, 4), round(hi_ci, 4)]
        line["median_MFE_48"] = round(float(np.median([r[1] for _, r in rows])), 3)
        line["median_MAE_48"] = round(float(np.median([r[2] for _, r in rows])), 3)
        summary.append(line)
        with open(OUT / f"rows_{key}.csv", "w", newline="") as handle:
            w = csv.writer(handle)
            w.writerow(["signal_time"] + [f"R_h{h}" for h in HORIZONS] + ["MFE_48", "MAE_48"])
            for i, r in rows:
                w.writerow([times[i]] + [round(x, 5) for x in r[0]] + [round(r[1], 5), round(r[2], 5)])

    manifest = {
        "study": "s01_trigger_timing",
        "test_start": TEST_START.isoformat(),
        "development_bars": n,
        "first_bar": times[0],
        "last_bar": times[-1],
        "inputs": {name: hashlib.sha256((RAW / name).read_bytes()).hexdigest() for name in ("h1_bid.csv.gz", "h1_ask.csv.gz")},
        "seed": SEED,
        "summary": summary,
    }
    (OUT / "summary.json").write_text(json.dumps(manifest, indent=2))

    print(f"development bars {n}: {times[0][:16]} .. {times[-1][:16]}")
    head = f"{'group':<5}{'rows':>7}{'fill':>6}" + "".join(f"{'h'+str(h):>8}" for h in HORIZONS) + f"{'MFE48':>7}{'MAE48':>7}   95% CI h12 / h48"
    print("mean signed move after spread, in signal-bar ATR units")
    print(head)
    for s in summary:
        print(
            f"{s['group']:<5}{s['rows']:>7}{s.get('fill_rate', ''):>6}"
            + "".join(f"{s[f'mean_R_h{h}']:>8.3f}" for h in HORIZONS)
            + f"{s['median_MFE_48']:>7.2f}{s['median_MAE_48']:>7.2f}   {s.get('ci95_h12', '')} / {s.get('ci95_h48', '')}"
        )
    print("win rate (share > 0)")
    for s in summary:
        print(f"{s['group']:<5}" + "".join(f"{s[f'win_h{h}']:>8.3f}" for h in HORIZONS))
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
