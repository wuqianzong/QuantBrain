"""Two-leg straddle: buy and sell simultaneously, take profit at +1 ATR.

Structure analysed
------------------
Open a long at the ask and a short at the bid at the same time, same size.
The pair is delta-neutral: if both legs are closed at the same moment the
combined P&L is exactly minus the round-trip spread, regardless of price.

The interesting version closes the first leg to reach +1 ATR and then manages
the other leg.  That is equivalent to a mean-reversion trade entered at the
+1 ATR extreme:

    reversion target = original entry   (the losing leg breaks even)
    continuation stop = extreme +/- 1 ATR (the losing leg is -2 ATR)

so the total P&L is

    reversion first:  +1 ATR - 2 spreads
    continuation first: -1 ATR - 2 spreads

Break-even needs a reversion probability of 0.5 + spread/ATR.  At H4 ATR this
is a small hurdle; at M5 ATR the spread is a large fraction of 1 ATR and the
hurdle approaches 1.

This script measures the actual reversion probability and the resulting
expectancy, before and after cost, at H4 and M5 ATR scales.

Run:
    python3 -m research.oanda_rule_based.straddle_atr_test
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare

OUT = ROOT / "artifacts/oanda_rule_based/straddle"
PIP = 0.0001
LIMIT = 5760  # 20 days max for the full first-passage test


def run(open_, high, low, close, bid, ask, atr, sample, limit=LIMIT):
    n = len(close)
    rows = []
    for b in sample:
        if b + 2 >= n or not np.isfinite(atr[b]) or atr[b] <= 0:
            continue
        mid = (bid[b] + ask[b]) / 2.0
        up, dn = mid + atr[b], mid - atr[b]
        direction = None
        j_hit = None
        for j in range(b + 1, min(b + limit, n)):
            hit_up, hit_dn = high[j] >= up, low[j] <= dn
            if hit_up and hit_dn:
                direction = "up" if close[j] >= open_[j] else "down"
                j_hit = j
                break
            if hit_up:
                direction, j_hit = "up", j
                break
            if hit_dn:
                direction, j_hit = "down", j
                break
        if direction is None:
            continue
        extreme = up if direction == "up" else dn
        cont = extreme + atr[b] if direction == "up" else extreme - atr[b]
        outcome = "timeout"
        for k in range(j_hit + 1, min(b + limit, n)):
            if direction == "up":
                if low[k] <= mid:          # losing short recovers to entry
                    outcome = "revert"
                    break
                if high[k] >= cont:        # move continues
                    outcome = "continue"
                    break
            else:
                if high[k] >= mid:
                    outcome = "revert"
                    break
                if low[k] <= cont:
                    outcome = "continue"
                    break
        # P&L in ATR units, from the +1 ATR extreme onward
        if outcome == "revert":
            mtm = 0.0
        elif outcome == "continue":
            mtm = -2.0
        else:
            px = (bid[k] + ask[k]) / 2.0
            loser = (mid - atr[b]) if direction == "up" else (mid + atr[b])
            mtm = (loser - px) / atr[b] if direction == "up" else (px - loser) / atr[b]
        rows.append({"direction": direction, "outcome": outcome,
                     "total_atr": 1.0 + mtm, "atr_pips": atr[b] / PIP})
    return pd.DataFrame(rows)


def summarise(d: pd.DataFrame, spread_pips: float) -> dict:
    if d.empty:
        return {"n": 0}
    cost = 2.0 * spread_pips / d.atr_pips          # two spreads, in ATR units
    net = d.total_atr - cost
    sd = net.std(ddof=1)
    return {
        "n": len(d),
        "revert": round(float((d.outcome == "revert").mean()), 3),
        "continue": round(float((d.outcome == "continue").mean()), 3),
        "timeout": round(float((d.outcome == "timeout").mean()), 3),
        "gross_atr": round(float(d.total_atr.mean()), 3),
        "cost_atr": round(float(cost.mean()), 3),
        "net_atr": round(float(net.mean()), 3),
        "t": round(float(net.mean() / sd * len(net) ** 0.5), 2) if sd > 0 else 0.0,
        "median_atr_pips": round(float(d.atr_pips.median()), 1),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    bo = frame.bid.open.to_numpy(float)
    bh = frame.bid.high.to_numpy(float)
    bl = frame.bid.low.to_numpy(float)
    bc = frame.bid.close.to_numpy(float)
    ac = frame.ask.close.to_numpy(float)
    valid = frame.bar_h4 >= 0
    h4_atr = np.asarray(frame.series["H4"].values["atr"], dtype=float)[frame.bar_h4.astype(int)]
    m5_atr = np.asarray(frame.series["M5"].values["atr"], dtype=float)
    sample = np.flatnonzero(valid)[::288]  # one entry per day, avoids overlap bias

    results = {}
    for label, atr in (("H4 ATR", h4_atr), ("M5 ATR", m5_atr)):
        d = run(bo, bh, bl, bc, bc, ac, atr, sample)
        d.to_csv(OUT / f"{label.replace(' ', '_').lower()}.csv", index=False)
        results[label] = d
        print(f"\n=== straddle, 1 ATR = {label} ===")
        for spread in (0.8, 1.5, 2.5):
            print(f"  spread {spread} pips: {summarise(d, spread)}")

    # Analytical break-even reversion probability, for reference.
    print("\n=== break-even reversion probability = 0.5 + spread/ATR ===")
    for label, atr in (("H4 ATR", h4_atr), ("M5 ATR", m5_atr)):
        med = float(np.nanmedian(atr[sample]) / PIP)
        print(f"  {label}: median {med:.1f} pips -> breakeven revert "
              f"{0.5 + 0.8/med:.3f} (0.8 pip) / {0.5 + 1.5/med:.3f} (1.5 pip) / {0.5 + 2.5/med:.3f} (2.5 pip)")

    (OUT / "summary.json").write_text(json.dumps(
        {k: summarise(v, 1.5) for k, v in results.items()}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
