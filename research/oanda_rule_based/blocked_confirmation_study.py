"""Watchlist confirmation for DI-blocked entries.

When a P1/P2 signal is blocked by DI, do not discard it.  Tag it, wait for a
confirmation, then enter.  This tests the confirmations that the data can
support without new machinery:

    di_flip     the H4 DI sign flips to agree with the blocked signal
    breakout    price closes beyond the blocked signal bar's extreme
    both        DI agrees AND price has broken out
    delay_12    enter 12 H4 bars later if the setup direction is still intact

For each blocked signal the study reports how often the confirmation occurs,
and then the +3R hit rate and terminal move measured from the confirmation bar
versus from the original bar.  If confirmation raises the hit rate materially,
it is worth a full portfolio simulation; if not, the watchlist adds only delay
and cost.

Run:
    python3 -m research.oanda_rule_based.blocked_confirmation_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.blocked_trend_study import first_of_run
from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare

OUT = ROOT / "artifacts/oanda_rule_based/blocked_watchlist"
H4 = 48
WINDOW_H4 = 24          # confirmation must arrive within ~4 trading days
HORIZON_H4 = 60         # trend yardstick after entry
PIP = 0.0001


def _forward_max(values: np.ndarray, window: int) -> np.ndarray:
    return pd.Series(values[::-1]).rolling(window, min_periods=1).max().to_numpy()[::-1]


def _forward_min(values: np.ndarray, window: int) -> np.ndarray:
    return pd.Series(values[::-1]).rolling(window, min_periods=1).min().to_numpy()[::-1]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    f = prepare()
    bc = f.bid.close.to_numpy(float); bh = f.bid.high.to_numpy(float); bl = f.bid.low.to_numpy(float)
    ac = f.ask.close.to_numpy(float); ah = f.ask.high.to_numpy(float); al = f.ask.low.to_numpy(float)
    di = f.di_sign.astype(int)
    valid = f.bar_h4 >= 0
    span = WINDOW_H4 * H4
    horizon = HORIZON_H4 * H4
    fmax_bid = _forward_max(bh, horizon)
    fmin_ask = _forward_min(al, horizon)

    rows = []
    for label, mask, prof in (
        ("P1 blocked", (f.nd1_code > 0) & (f.di_sign <= 0), 1),
        ("P2 blocked", (f.nd2_code > 0) & (f.di_sign >= 0), 2),
    ):
        bars = first_of_run(mask & valid)
        bars = bars[(bars + horizon < f.n)]
        direction = 1 if prof == 1 else -1
        for b in bars:
            end = min(b + span, f.n - horizon - 1)
            di_flip = brk = None
            for j in range(b + 1, end + 1):
                if di_flip is None and di[j] == direction:
                    di_flip = j
                if brk is None:
                    if direction > 0 and bh[j] > bh[b]:
                        brk = j
                    elif direction < 0 and bl[j] < bl[b]:
                        brk = j
                if di_flip is not None and brk is not None:
                    break
            both = max(di_flip, brk) if (di_flip is not None and brk is not None) else None
            delay = b + 12 * H4 if b + 12 * H4 + horizon < f.n else None

            for rule, c in (("immediate", b), ("di_flip", di_flip), ("breakout", brk),
                            ("both", both), ("delay_12", delay)):
                if c is None or c + horizon >= f.n or not valid[c]:
                    continue
                if prof == 1:
                    entry = ac[c]
                    risk = abs(f.nd1_entry[b] - f.nd1_stop[b])
                    mfe = (fmax_bid[c] - entry) / risk
                    term = (bc[min(c + horizon, f.n - 1)] - entry) / risk
                else:
                    entry = bc[c]
                    risk = abs(f.nd2_entry[b] - f.nd2_stop[b])
                    mfe = (entry - fmin_ask[c]) / risk
                    term = (entry - ac[min(c + horizon, f.n - 1)]) / risk
                if risk <= 0:
                    continue
                rows.append({"cohort": label, "rule": rule, "blocked_bar": int(b),
                             "entry_bar": int(c), "lag_h4": round((c - b) / H4, 1),
                             "mfe_R": float(mfe), "term_R": float(term)})

    d = pd.DataFrame(rows)
    d.to_csv(OUT / "watchlist_detail.csv.gz", index=False)
    n_blocked = {c: int((d[d.cohort == c].rule == "immediate").sum()) for c in d.cohort.unique()}

    summary = []
    for cohort, g in d.groupby("cohort"):
        base_n = n_blocked[cohort]
        for rule, h in g.groupby("rule"):
            if len(h) < 10:
                continue
            sd = h.term_R.std(ddof=1)
            summary.append({
                "cohort": cohort, "rule": rule, "n": len(h),
                "confirm_rate": round(len(h) / base_n, 3) if rule != "immediate" else 1.0,
                "mean_lag_h4": round(float(h.lag_h4.mean()), 1) if rule != "immediate" else 0.0,
                "reach_1R": round(float((h.mfe_R >= 1).mean()), 3),
                "reach_2R": round(float((h.mfe_R >= 2).mean()), 3),
                "reach_3R": round(float((h.mfe_R >= 3).mean()), 3),
                "mean_mfe_R": round(float(h.mfe_R.mean()), 2),
                "mean_term_R": round(float(h.term_R.mean()), 3),
                "term_t": round(float(h.term_R.mean() / sd * len(h) ** 0.5), 2) if sd > 0 else 0.0,
            })
    table = pd.DataFrame(summary)
    table.to_csv(OUT / "watchlist_summary.csv", index=False)
    print(table.to_string(index=False))
    (OUT / "summary.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
