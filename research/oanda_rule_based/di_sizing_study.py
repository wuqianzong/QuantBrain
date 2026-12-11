"""Position sizing: DI-gated trades at 1000 units, DI-blocked trades at a fraction.

Tests the proposal directly through the exit engine: admit every DI-blocked
trade as well, but size it smaller.  The combined portfolio is replayed with
one position at a time, so the extra trades compete for the slot exactly as
they would live.

Variants
    baseline          DI gate, 1000 units (production)
    combined_<u>      no gate; DI-admitted trades 1000 units, DI-blocked <u>
    no_gate_1000      no gate, everything 1000 units (reference)

Reports net USD, USD drawdown, profit factor, net R and R/DD per window.

Run:
    python3 -m research.oanda_rule_based.di_sizing_study --jobs 5
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, simulate, window_metrics
from research.oanda_rule_based.review_threshold_variant import metrics as raw_metrics

OUT = ROOT / "artifacts/oanda_rule_based/di_sizing"
WINDOWS = {
    "discovery": ("2015-04-01", "2021-01-01"),
    "validation": ("2021-01-01", "2024-01-01"),
    "untouched": ("2024-01-01", "2026-09-04"),
    "pooled": ("2015-01-01", "2027-01-01"),
}
_G: dict = {}


def _work(task):
    name, blocked = task
    frame = _G["frame"]
    if name == "baseline":
        return name, simulate(frame, "baseline", units=1000.0)
    if name == "no_gate_1000":
        return name, simulate(frame, "no_di", units=1000.0)
    return name, simulate(frame, "no_di", size_by_di=True, units=1000.0, units_blocked=blocked)


def usd_metrics(ledger: pd.DataFrame, start: str, end: str) -> dict:
    d = ledger[(pd.to_datetime(ledger.entry_time, utc=True) >= start)
               & (pd.to_datetime(ledger.entry_time, utc=True) < end)].sort_values("exit_time")
    pnl = d.net_usd.astype(float)
    if len(pnl) == 0:
        return {"trades": 0, "net_usd": 0.0, "pf": 0.0, "dd_usd": 0.0}
    eq = pnl.cumsum()
    dd = float(-(eq - eq.cummax()).min())
    gains = float(pnl[pnl > 0].sum()); losses = float(-pnl[pnl < 0].sum())
    return {"trades": len(pnl), "net_usd": round(float(pnl.sum()), 2),
            "pf": round(gains / losses, 3) if losses else 99.9, "dd_usd": round(dd, 2)}


def main() -> None:
    jobs = 5
    if "--jobs" in sys.argv:
        jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    frame = prepare()
    _G["frame"] = frame
    tasks = [("baseline", None), ("no_gate_1000", None),
             ("combined_250", 250.0), ("combined_500", 500.0), ("combined_750", 750.0), ("combined_1000", 1000.0)]
    import multiprocessing as mp
    ctx = mp.get_context("fork")
    with ctx.Pool(min(jobs, len(tasks))) as pool:
        results = dict(pool.imap_unordered(_work, tasks, chunksize=1))
    print(f"ran {len(results)} variants in {time.time()-t0:.0f}s", flush=True)

    rows = []
    for name, led in results.items():
        led.to_csv(OUT / f"{name}.csv.gz", index=False)
        w = window_metrics(led)
        for window, (s, e) in WINDOWS.items():
            if window == "pooled":
                rm = raw_metrics(led)
                m = {"trades": rm.get("trades", 0), "net_r": rm.get("net_r", 0.0), "max_dd_r": rm.get("max_dd_r", 0.0)}
            else:
                m = w[window]
            u = usd_metrics(led, s, e)
            rows.append({"variant": name, "window": window, "trades": m["trades"],
                         "net_usd": u["net_usd"], "dd_usd": u["dd_usd"], "pf_usd": u["pf"],
                         "net_r": m["net_r"], "dd_r": m["max_dd_r"],
                         "r_per_dd": round(m["net_r"] / m["max_dd_r"], 2) if m["max_dd_r"] else 0.0})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "sizing_summary.csv", index=False)
    for window in WINDOWS:
        print(f"\n=== {window} ===")
        print(table[table.window == window].to_string(index=False))
    (OUT / "sizing.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
