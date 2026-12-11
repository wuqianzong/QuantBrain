"""Candidate DI-index switches: what does each one actually change?

Runs the handful of session/index variants that the sweep flagged and diffs
their trade set against the production baseline by entry time, inside the
session being changed.  The 'changed' trades are the ones the switch adds
(positive contribution) and removes (negative contribution); their net R is
the switch's direct effect, before position-slot interactions.

Run:
    python3 -m research.oanda_rule_based.di_index_candidates --jobs 5
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, simulate
from research.oanda_rule_based.di_index_session_study import di_sign_series
from research.oanda_rule_based.di_session_study import session_labels

OUT = ROOT / "artifacts/oanda_rule_based/di_session"
CANDIDATES = [("ASIA", 1), ("ASIA", 3), ("EUROPE", 3), ("EUROPE", 5), ("US", 3)]
_G: dict = {}


def _work(cand: tuple[str, int]) -> tuple[tuple[str, int], pd.DataFrame]:
    session, k = cand
    frame = _G["frame"]
    mask = _G["labels"] == session
    ledger = simulate(frame, "baseline", di_sign_override=_G["signs"][k], di_override_mask=mask)
    return cand, ledger


def main() -> None:
    jobs = 5
    if "--jobs" in sys.argv:
        jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
    t0 = time.time()
    frame = prepare()
    labels = session_labels(pd.Series(frame.common, index=range(frame.n))).to_numpy()
    _G["frame"] = frame
    _G["labels"] = labels
    _G["signs"] = {k: di_sign_series(frame, k) for k in (1, 3, 5)}

    import multiprocessing as mp

    ctx = mp.get_context("fork")
    with ctx.Pool(min(jobs, len(CANDIDATES))) as pool:
        results = dict(pool.imap_unordered(_work, CANDIDATES, chunksize=1))
    print(f"ran {len(results)} candidates in {time.time() - t0:.0f}s", flush=True)

    base = pd.read_csv(OUT / "baseline.csv.gz", parse_dates=["entry_time"])
    base["entry_time"] = pd.to_datetime(base["entry_time"], utc=True)
    base_keys = set(base.entry_time)

    rows = []
    for (session, k), ledger in results.items():
        ledger = ledger.assign(session=session_labels(ledger["entry_time"]).values)
        ledger.to_csv(OUT / f"cand_{session}_k{k}.csv.gz", index=False)
        for window, (start, end) in {
            "discovery": ("2015-04-01", "2021-01-01"),
            "validation": ("2021-01-01", "2024-01-01"),
            "untouched": ("2024-01-01", "2026-09-04"),
            "pooled": ("2015-01-01", "2027-01-01"),
        }.items():
            var = ledger[(ledger.entry_time >= start) & (ledger.entry_time < end) & (ledger.session == session)]
            bas = base[(base.entry_time >= start) & (base.entry_time < end) & (base.session == session)]
            var_keys = set(var.entry_time)
            added = var[~var.entry_time.isin(base_keys)]
            removed = bas[~bas.entry_time.isin(var_keys)]
            changed = pd.concat([added.net_r, -removed.net_r])
            sd = changed.std(ddof=1)
            t = float(changed.mean() / sd * len(changed) ** 0.5) if len(changed) > 2 and sd > 0 else 0.0
            rows.append({
                "session": session, "k": k, "window": window,
                "baseline_trades": len(bas), "variant_trades": len(var),
                "added_n": len(added), "added_r": round(float(added.net_r.sum()), 2),
                "removed_n": len(removed), "removed_r": round(float(removed.net_r.sum()), 2),
                "net_changed_r": round(float(changed.sum()), 2),
                "net_per_changed": round(float(changed.mean()), 3) if len(changed) else 0.0,
                "t": round(t, 2),
                "baseline_r_per_trade": round(float(bas.net_r.mean()), 3),
                "variant_r_per_trade": round(float(var.net_r.mean()), 3),
            })
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "di_index_candidates.csv", index=False)
    print("\n=== changed-trade decomposition ===")
    print(table.to_string(index=False))


if __name__ == "__main__":
    main()
