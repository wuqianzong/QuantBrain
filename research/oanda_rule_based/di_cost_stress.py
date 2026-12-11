"""Cost stress: does the DI gate's lower trade count matter at realistic slippage?

The 2021-2026 comparison has no-DI ahead on net USD by about $36 at 0.1 pip
per-side slippage, with 98 extra trades.  This re-runs both variants at higher
per-side slippage and reports the breakeven level where the extra trades stop
paying for themselves.

The bid/ask spread is already inside the historical candles; this stress adds
only slippage on top.

Run:
    python3 -m research.oanda_rule_based.di_cost_stress --jobs 8
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, simulate

OUT = ROOT / "artifacts/oanda_rule_based/di_session"
LEVELS = (0.1, 0.5, 1.0, 2.0, 3.0)
WINDOWS = {
    "full": ("2015-01-01", "2027-01-01"),
    "2021-now": ("2021-01-01", "2026-09-04"),
    "2024-2026": ("2024-01-01", "2026-09-04"),
}
_G: dict = {}


def _work(task: tuple[str, float]) -> tuple[tuple[str, float], pd.DataFrame]:
    mode, level = task
    return task, simulate(_G["frame"], mode, slippage_pips=level)


def metrics(ledger: pd.DataFrame, start: str, end: str) -> dict:
    d = ledger[(pd.to_datetime(ledger.entry_time, utc=True) >= start)
               & (pd.to_datetime(ledger.entry_time, utc=True) < end)]
    r = d.net_r.astype(float)
    eq = r.cumsum()
    dd = float(-(eq - eq.cummax()).min()) if len(r) else 0.0
    gains = float(d.net_usd[d.net_usd > 0].sum())
    losses = float(-d.net_usd[d.net_usd < 0].sum())
    sd = float(r.std(ddof=1)) if len(r) > 1 else 0.0
    return {
        "trades": len(r), "net_usd": round(float(d.net_usd.sum()), 2), "net_r": round(float(r.sum()), 2),
        "pf": round(gains / losses, 3) if losses else 99.9, "dd_r": round(dd, 2),
        "r_per_trade": round(float(r.mean()), 3) if len(r) else 0.0,
        "r_per_dd": round(float(r.sum()) / dd, 2) if dd else 0.0,
        "t": round(float(r.mean() / sd * len(r) ** 0.5), 2) if sd > 0 else 0.0,
    }


def main() -> None:
    jobs = 8
    if "--jobs" in sys.argv:
        jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
    t0 = time.time()
    frame = prepare()
    _G["frame"] = frame
    tasks = [(mode, level) for mode in ("baseline", "no_di") for level in LEVELS]

    import multiprocessing as mp

    ctx = mp.get_context("fork")
    with ctx.Pool(min(jobs, len(tasks))) as pool:
        results = dict(pool.imap_unordered(_work, tasks, chunksize=1))
    print(f"ran {len(results)} replays in {time.time() - t0:.0f}s", flush=True)

    rows = []
    for (mode, level), ledger in sorted(results.items()):
        for window, (start, end) in WINDOWS.items():
            rows.append({"variant": "DI gate" if mode == "baseline" else "no DI",
                         "slippage_pips": level, "window": window, **metrics(ledger, start, end)})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "cost_stress.csv", index=False)
    for window in WINDOWS:
        print(f"\n=== {window} ===")
        print(table[table.window == window].to_string(index=False))

    # Breakeven slippage: interpolate where net USD crosses.
    print("\n=== net USD gap (no DI minus DI gate) by slippage ===")
    gap = table.pivot_table(index="slippage_pips", columns=["window", "variant"], values="net_usd")
    print(gap.round(1).to_string())
    (OUT / "cost_stress.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
