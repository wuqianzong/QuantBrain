"""Are DI-blocked signals suitable for a mean-reversion entry?

Blocked signals are stretched: blocked P1 fires about +2.3 M5 ATR above SMA25
with RSI ~65; blocked P2 fires about -2.3 ATR below SMA25 with RSI ~35.  That
is the classic mean-reversion location, so this tests an actual MR design
rather than the fixed 48h fade:

    blocked P1 -> SELL the overbought extension, target SMA25
    blocked P2 -> BUY  the oversold extension,  target SMA25
    stop        = k x M5 ATR beyond entry
    time exit   = 12h or 24h

It also runs the same MR rule on *any* bar with the same stretch, without the
blocked-signal condition, so the signal's contribution can be isolated.

Conservative intrabar rule: if a bar contains both the target and the stop,
the stop is assumed to hit first.

Run:
    python3 -m research.oanda_rule_based.blocked_meanrev_test
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare
from research.oanda_rule_based.blocked_trend_study import first_of_run

OUT = ROOT / "artifacts/oanda_rule_based/blocked_trend"
PIP = 0.0001
SLIP = 0.1 * PIP
WINDOWS = {
    "discovery": ("2015-04-01", "2021-01-01"),
    "validation": ("2021-01-01", "2024-01-01"),
    "untouched": ("2024-01-01", "2026-09-04"),
    "pooled": ("2015-01-01", "2027-01-01"),
}


def simulate_mr(bars, short: bool, target, stop, atr, bh, bl, bc, ah, al, ac, horizon, times) -> pd.DataFrame:
    """Walk forward each event until target, stop, or time exit."""
    n = len(bc)
    rows = []
    for i, b in enumerate(bars):
        if b + horizon >= n:
            continue
        if short:
            entry = bc[b] - SLIP
            tp, sl = target[i], stop[i]
            hit_tp = hit_sl = False
            exit_price, exit_kind = None, None
            for j in range(b + 1, b + horizon + 1):
                if ah[j] >= sl:
                    exit_price, exit_kind, hit_sl = sl, "stop", True
                    break
                if al[j] <= tp:
                    exit_price, exit_kind, hit_tp = tp, "target", True
                    break
            if exit_price is None:
                exit_price, exit_kind = ac[b + horizon] + SLIP, "time"
        else:
            entry = ac[b] + SLIP
            tp, sl = target[i], stop[i]
            hit_tp = hit_sl = False
            exit_price, exit_kind = None, None
            for j in range(b + 1, b + horizon + 1):
                if bl[j] <= sl:
                    exit_price, exit_kind, hit_sl = sl, "stop", True
                    break
                if bh[j] >= tp:
                    exit_price, exit_kind, hit_tp = tp, "target", True
                    break
            if exit_price is None:
                exit_price, exit_kind = bc[b + horizon] - SLIP, "time"
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        move = (entry - exit_price) if short else (exit_price - entry)
        rows.append({"time": times[b], "net_r": move / risk, "exit": exit_kind})
    return pd.DataFrame(rows)


def _stats(r: pd.Series) -> dict:
    if len(r) < 5:
        return {"n": len(r)}
    sd = float(r.std(ddof=1))
    return {
        "n": len(r),
        "mean_r": round(float(r.mean()), 3),
        "net_r": round(float(r.sum()), 1),
        "t": round(float(r.mean() / sd * len(r) ** 0.5), 2) if sd > 0 else 0.0,
    }


def main() -> None:
    frame = prepare()
    m5 = frame.series["M5"].values
    sma = np.asarray(m5["sma_25"], float)
    rsi = np.asarray(m5["rsi"], float)
    atr = np.asarray(m5["atr"], float)
    bid, ask = frame.bid, frame.ask
    bh, bl, bc = (bid[c].to_numpy(float) for c in ("high", "low", "close"))
    ah, al, ac = (ask[c].to_numpy(float) for c in ("high", "low", "close"))
    times = pd.DatetimeIndex(frame.common)
    valid = frame.bar_h4 >= 0
    z = (bc - sma) / atr

    p1_blocked = first_of_run(((frame.nd1_code > 0) & (frame.di_sign <= 0)) & valid)
    p2_blocked = first_of_run(((frame.nd2_code > 0) & (frame.di_sign >= 0)) & valid)
    # Same stretch, no blocked-signal condition: every bar in a fresh stretch run.
    p1_any = first_of_run((z > 1.5) & (rsi > 60) & valid)
    p2_any = first_of_run((z < -1.5) & (rsi < 40) & valid)

    rows = []
    for label, bars, short in (
        ("P1 blocked", p1_blocked, True),
        ("P2 blocked", p2_blocked, False),
        ("any stretch z>1.5 rsi>60", p1_any, True),
        ("any stretch z<-1.5 rsi<40", p2_any, False),
    ):
        for k in (1.0, 2.0, 3.0):
            for horizon, hname in ((144, "12h"), (288, "24h")):
                if short:
                    target = sma[bars]
                    stop = bc[bars] - SLIP + k * atr[bars]
                else:
                    target = sma[bars]
                    stop = ac[bars] + SLIP - k * atr[bars]
                # target must be on the profitable side
                ok = (target < bc[bars]) if short else (target > ac[bars])
                use = bars[ok]
                if len(use) < 20:
                    continue
                tgt = target[ok]
                stp = stop[ok]
                led = simulate_mr(use, short, tgt, stp, atr[use], bh, bl, bc, ah, al, ac, horizon, times)
                for window, (start, end) in WINDOWS.items():
                    sub = led[(led.time >= start) & (led.time < end)]
                    st = _stats(sub.net_r)
                    if "n" not in st or st.get("n", 0) < 10:
                        continue
                    rows.append({
                        "signal": label, "stop_k_atr": k, "horizon": hname, "window": window,
                        "trades": st["n"], "mean_r": st["mean_r"], "net_r": st["net_r"], "t": st["t"],
                        "target_hit": round(float((sub.exit == "target").mean()), 3),
                        "stop_hit": round(float((sub.exit == "stop").mean()), 3),
                        "time_exit": round(float((sub.exit == "time").mean()), 3),
                    })
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "meanrev_test.csv", index=False)
    print("\n=== mean-reversion design on blocked signals (target = SMA25) ===")
    show = table[table.signal.str.startswith("P1") | table.signal.str.startswith("P2")]
    print(show.to_string(index=False))
    print("\n=== same MR rule without the blocked condition ===")
    print(table[table.signal.str.startswith("any")].to_string(index=False))


if __name__ == "__main__":
    main()
