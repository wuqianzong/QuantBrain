"""Can the counter-drift after DI-blocked P1 signals be captured?

The 48h path study found blocked P1 signals are followed by a small move
*against* the BUY signal (-7.95 pips at 48h, t = -2.45), while blocked P2 shows
no such effect.  This script tests the obvious capture: fade the blocked
signal, hold for 48 hours, with and without a protective stop.

The test is event-level, not portfolio-level: each blocked event is treated as
an independent trade.  That overstates how many could be taken (blocked
signals cluster), so a non-overlapping subset is also reported.  If the edge
is not positive even under this generous assumption, it is not worth a
portfolio simulation.

Run:
    python3 -m research.oanda_rule_based.blocked_capture_test
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.blocked_trend_study import H, PIP, first_of_run, forward_max, forward_min
from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare
from research.oanda_rule_based.di_session_study import session_labels

OUT = ROOT / "artifacts/oanda_rule_based/blocked_trend"
WINDOWS = {
    "discovery": ("2015-04-01", "2021-01-01"),
    "validation": ("2021-01-01", "2024-01-01"),
    "untouched": ("2024-01-01", "2026-09-04"),
    "pooled": ("2015-01-01", "2027-01-01"),
}
SLIP = 0.1 * PIP


def _trade(entry, exit_price, risk, long: bool) -> float:
    move = (exit_price - entry) if long else (entry - exit_price)
    return move / risk


def main() -> None:
    frame = prepare()
    bid, ask = frame.bid, frame.ask
    bh, bl, bc = (bid[c].to_numpy(float) for c in ("high", "low", "close"))
    ah, al, ac = (ask[c].to_numpy(float) for c in ("high", "low", "close"))
    fmax_ask, fmin_ask = forward_max(ah, H), forward_min(al, H)
    fmin_bid, fmax_bid = forward_min(bl, H), forward_max(bh, H)
    valid = frame.bar_h4 >= 0
    sessions = session_labels(pd.Series(frame.common, index=range(frame.n))).to_numpy()
    times = pd.DatetimeIndex(frame.common)

    p1 = first_of_run((frame.nd1_code > 0) & (frame.di_sign <= 0) & valid)
    p2 = first_of_run((frame.nd2_code > 0) & (frame.di_sign >= 0) & valid)
    p1 = p1[p1 + H < frame.n]
    p2 = p2[p2 + H < frame.n]

    rows = []
    detail = []
    for label, bars, profile, long in (("P1 blocked -> fade SHORT", p1, 1, False),
                                       ("P2 blocked -> fade LONG", p2, 2, True)):
        if profile == 1:
            entry = bc[bars] - SLIP                     # sell at bid
            risk = np.abs(frame.nd1_entry[bars] - frame.nd1_stop[bars])
            stop_hit = fmax_ask[bars] >= (entry + risk)
            stop_price = entry + risk
            time_exit = ac[np.minimum(bars + H, frame.n - 1)] + SLIP
        else:
            entry = ac[bars] + SLIP                     # buy at ask
            risk = np.abs(frame.nd2_entry[bars] - frame.nd2_stop[bars])
            stop_hit = fmin_bid[bars] <= (entry - risk)
            stop_price = entry - risk
            time_exit = bc[np.minimum(bars + H, frame.n - 1)] - SLIP
        no_stop_r = np.array([_trade(entry[i], time_exit[i], risk[i], long) for i in range(len(bars))])
        stop_r = np.where(stop_hit, _trade(entry, stop_price, risk, long), no_stop_r)
        for name, r in (("no_stop", no_stop_r), ("stop_1R", stop_r)):
            detail.append(pd.DataFrame({
                "cohort": label, "rule": name, "time": times[bars], "session": sessions[bars],
                "net_r": r,
            }))

    d = pd.concat(detail, ignore_index=True)
    for window, (start, end) in WINDOWS.items():
        sub = d[(d.time >= start) & (d.time < end)]
        for (cohort, rule), part in sub.groupby(["cohort", "rule"]):
            r = part.net_r.astype(float)
            sd = r.std(ddof=1)
            rows.append({
                "cohort": cohort, "rule": rule, "window": window, "n": len(r),
                "mean_r": round(float(r.mean()), 3),
                "net_r": round(float(r.sum()), 2),
                "win": round(float((r > 0).mean()), 3),
                "t": round(float(r.mean() / sd * len(r) ** 0.5), 2) if sd > 0 else 0.0,
            })
    table = pd.DataFrame(rows)
    print("\n=== fading blocked signals, event-level (independent trades) ===")
    print(table.to_string(index=False))

    # Non-overlapping subset: greedy, at least H bars apart, keeps the result honest.
    nrows = []
    for label, bars in (("P1 blocked -> fade SHORT", p1), ("P2 blocked -> fade LONG", p2)):
        keep = []
        last = -10**9
        for b in bars:
            if b - last >= H:
                keep.append(b)
                last = b
        keep = np.array(keep)
        if len(keep) < 10:
            continue
        profile = 1 if "P1" in label else 2
        if profile == 1:
            entry = bc[keep] - SLIP
            risk = np.abs(frame.nd1_entry[keep] - frame.nd1_stop[keep])
            stop_hit = fmax_ask[keep] >= entry + risk
            stop_price = entry + risk
            time_exit = ac[np.minimum(keep + H, frame.n - 1)] + SLIP
        else:
            entry = ac[keep] + SLIP
            risk = np.abs(frame.nd2_entry[keep] - frame.nd2_stop[keep])
            stop_hit = fmin_bid[keep] <= entry - risk
            stop_price = entry - risk
            time_exit = bc[np.minimum(keep + H, frame.n - 1)] - SLIP
        no_stop = np.array([_trade(entry[i], time_exit[i], risk[i], profile == 2) for i in range(len(keep))])
        with_stop = np.where(stop_hit, _trade(entry, stop_price, risk, profile == 2), no_stop)
        for rule, r in (("no_stop", no_stop), ("stop_1R", with_stop)):
            sd = r.std(ddof=1)
            nrows.append({"cohort": label, "rule": rule, "n": len(r), "mean_r": round(float(r.mean()), 3),
                          "net_r": round(float(r.sum()), 2), "win": round(float((r > 0).mean()), 3),
                          "t": round(float(r.mean() / sd * len(r) ** 0.5), 2) if sd > 0 else 0.0})
    print("\n=== non-overlapping subset (>= 48h apart) ===")
    print(pd.DataFrame(nrows).to_string(index=False))

    (OUT / "capture_event_level.csv").write_text(table.to_csv(index=False), encoding="utf-8")
    (OUT / "capture_nonoverlap.csv").write_text(pd.DataFrame(nrows).to_csv(index=False), encoding="utf-8")


if __name__ == "__main__":
    main()
