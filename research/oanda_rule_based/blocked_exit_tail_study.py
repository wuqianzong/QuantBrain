"""Can the exit hold more of the right tail on DI-blocked trades?

The entry leg has failed: no filter separates the winners.  This tests the
second leg of the trend-following identity, E = p*W - (1-p)*L.  If the exit can
raise the payoff ratio W/L enough, the same near-coin-flip entries become
profitable.

Variants on the DI-blocked cohort only (mode blocked_all, 1000 units):
    production        current exit engine
    ignore_tp         fixed take-profit barrier disabled, family still manages
    ignore_tp_trail3  as above plus a 3-ATR trailing stop once +3R is reached
    ignore_tp_trail2  2-ATR trailing stop once +3R is reached
    production_trail3 trailing only, take-profit still active

Run:
    python3 -m research.oanda_rule_based.blocked_exit_tail_study --jobs 5
"""
from __future__ import annotations

import json
import sys
import time

import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, simulate, window_metrics

OUT = ROOT / "artifacts/oanda_rule_based/blocked_tail"
_G: dict = {}
WINDOWS = {"discovery": ("2015-04-01", "2021-01-01"),
           "validation": ("2021-01-01", "2024-01-01"),
           "untouched": ("2024-01-01", "2026-09-04"),
           "pooled": ("2015-01-01", "2027-01-01")}


def payoff(ledger: pd.DataFrame) -> dict:
    r = ledger.net_r.astype(float)
    if len(r) == 0:
        return {}
    win, loss = r[r > 0], r[r <= 0]
    return {
        "n": len(r), "win": round(float((r > 0).mean()), 3),
        "avgW": round(float(win.mean()), 2) if len(win) else 0.0,
        "avgL": round(float(loss.mean()), 2) if len(loss) else 0.0,
        "payoff": round(float(win.mean() / -loss.mean()), 2) if len(win) and len(loss) else 0.0,
        "mean": round(float(r.mean()), 3), "total": round(float(r.sum()), 1),
    }


def _work(task):
    name, opts = task
    return name, simulate(_G["frame"], "blocked_all", **opts)


def main() -> None:
    jobs = 5
    if "--jobs" in sys.argv:
        jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    _G["frame"] = prepare()
    tasks = [
        ("production", {}),
        ("ignore_tp", {"ignore_take_profit": True}),
        ("ignore_tp_trail3", {"ignore_take_profit": True, "trail_atr": 3.0, "trail_from_r": 3.0}),
        ("ignore_tp_trail2", {"ignore_take_profit": True, "trail_atr": 2.0, "trail_from_r": 3.0}),
        ("production_trail3", {"trail_atr": 3.0, "trail_from_r": 3.0}),
    ]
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
            sub = led[(pd.to_datetime(led.entry_time, utc=True) >= s) & (pd.to_datetime(led.entry_time, utc=True) < e)]
            p = payoff(sub)
            m = w.get(window, {})
            rows.append({"variant": name, "window": window, **p,
                         "net_r": m.get("net_r"), "max_dd_r": m.get("max_dd_r")})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "tail_summary.csv", index=False)
    print("\n=== blocked cohort, exit variants ===")
    print(table.to_string(index=False))
    (OUT / "tail.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
