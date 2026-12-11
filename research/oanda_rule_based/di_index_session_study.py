"""Find the best H4 DI[-k] lookback for each market session.

Production reads H4 DI[-2].  This sweeps k = 1..6 and asks whether the best
lookback differs by the session in which the entry occurs.

Variants
    baseline        DI[-2] everywhere (production)
    global:k        DI[-k] everywhere
    session:S,k     DI[-k] for entries in session S, DI[-2] everywhere else

Attribution is by entry time, using the DST-aware session definition from
`di_session_study`.  The per-session table reports R per trade for trades
entered in that session only, so a session-specific variant is judged on the
cohort it actually changes.

Exploratory scan: k and session are selected by looking at discovery, then
checked against validation and untouched.  Multiple comparisons apply.

Run:
    python3 -m research.oanda_rule_based.di_index_session_study --jobs 6
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, simulate
from research.oanda_rule_based.di_session_study import SESSIONS, WINDOWS, _metrics, session_labels

OUT = ROOT / "artifacts/oanda_rule_based/di_session"
KS = (1, 2, 3, 4, 5, 6)
_G: dict = {}


def di_sign_series(frame, k: int) -> np.ndarray:
    """Sign of H4 DI[-k] at each M5 bar. k=1 is the most recent completed H4 bar."""
    pdi = np.asarray(frame.series["H4"].values["adx_plus_di"], dtype=float)
    mdi = np.asarray(frame.series["H4"].values["adx_minus_di"], dtype=float)
    bar = frame.bar_h4.astype(int)
    offset = bar - (k - 1)
    ok = (bar >= 0) & (offset >= 0)
    clipped = np.clip(offset, 0, len(pdi) - 1)
    diff = pdi[clipped] - mdi[clipped]
    out = np.zeros(frame.n, dtype=np.int8)
    out[ok] = np.where(diff[ok] > 0, 1, np.where(diff[ok] < 0, -1, 0))
    return out


def _work(task: tuple[str, str | None, int]) -> tuple[tuple[str, str | None, int], pd.DataFrame]:
    frame = _G["frame"]
    if task[0] == "baseline":
        return task, simulate(frame, "baseline")
    kind, session, k = task
    if kind == "global":
        mask = np.ones(frame.n, dtype=bool)
    else:
        mask = _G["labels"] == session
    return task, simulate(frame, "baseline", di_sign_override=_G["signs"][k], di_override_mask=mask)


def main() -> None:
    jobs = 6
    if "--jobs" in sys.argv:
        jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    frame = prepare()
    times = pd.Series(frame.common, index=range(frame.n))
    labels = session_labels(times).to_numpy()
    _G["frame"] = frame
    _G["labels"] = labels
    _G["signs"] = {k: di_sign_series(frame, k) for k in KS}
    print(f"prepared {frame.n:,} bars in {time.time() - t0:.0f}s", flush=True)

    tasks = [("baseline", None, 2)]
    tasks += [("global", None, k) for k in KS if k != 2]
    tasks += [("session", s, k) for s in ("ASIA", "EUROPE", "US") for k in KS if k != 2]

    import multiprocessing as mp

    ledgers: dict = {}
    ctx = mp.get_context("fork")
    with ctx.Pool(min(jobs, len(tasks))) as pool:
        for task, ledger in pool.imap_unordered(_work, tasks, chunksize=1):
            ledgers[task] = ledger
            print(f"done {task}", flush=True)

    rows = []
    for task, ledger in ledgers.items():
        kind, session, k = task
        ledger = ledger.assign(session=session_labels(ledger["entry_time"]).values)
        for window, (start, end) in WINDOWS.items():
            sub = ledger[(pd.to_datetime(ledger.entry_time, utc=True) >= start)
                         & (pd.to_datetime(ledger.entry_time, utc=True) < end)]
            m = _metrics(sub.net_r.astype(float), sub.net_usd.astype(float))
            rows.append({"variant": kind, "session": session, "k": k, "window": window, "scope": "all", **m})
            if session is not None:
                part = sub[sub.session == session]
                m2 = _metrics(part.net_r.astype(float), part.net_usd.astype(float))
                rows.append({"variant": kind, "session": session, "k": k, "window": window, "scope": session, **m2})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "di_index_scan.csv", index=False)
    (OUT / "di_index_scan.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")

    # Best k per session from the discovery cohort the variant actually changes.
    print("\n=== R/trade of the changed session, by DI lookback k ===")
    for s in ("ASIA", "EUROPE", "US"):
        sub = table[(table.variant == "session") & (table.session == s) & (table.scope == s)]
        base = table[(table.variant == "baseline") & (table.scope == "all")]
        piv = sub.pivot(index="k", columns="window", values="r_per_trade").sort_index()
        b = {w: float(base[base.window == w].r_per_trade.iloc[0]) for w in WINDOWS}
        print(f"\n--- {s} ---")
        print(piv.to_string())
        print("all-session baseline:", {w: round(b[w], 3) for w in WINDOWS})

    print("\n=== global DI lookback sweep (all trades) ===")
    g = table[(table.variant.isin(["baseline", "global"])) & (table.scope == "all")]
    print(g.pivot_table(index=["variant", "k"], columns="window", values="r_per_trade").to_string())

    print("\n=== global DI lookback sweep, R/DD ===")
    g2 = g.assign(r_per_dd=np.where(g.max_dd_r > 0, g.net_r / g.max_dd_r, 0.0).round(2))
    print(g2.pivot_table(index=["variant", "k"], columns="window", values="r_per_dd").to_string())
    print(f"\ndone in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
