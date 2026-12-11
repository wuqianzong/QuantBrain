"""Can a DI-slope recovery save trades blocked by the DI[-2] sign gate?

`di_slope` in the replacement screen was DI sign AND slope agrees, i.e. a
stricter gate.  This tests the opposite direction: admit a blocked trade when
the DI spread slope is turning toward the signal direction.

    di_or_slope       DI sign agrees OR slope agrees
    di_or_slope_0.5   same, requiring slope magnitude > 0.5 DI points
    di_or_slope_1.0   same, requiring slope magnitude > 1.0
    slope_only        slope agrees, regardless of DI sign

Reported per window, plus the incremental trades relative to the production
baseline and their standalone P&L.

Run:
    python3 -m research.oanda_rule_based.di_slope_recovery_study --jobs 6
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, simulate, window_metrics

OUT = ROOT / "artifacts/oanda_rule_based/di_gate"
_G: dict = {}


def map_h4(values: np.ndarray, frame) -> np.ndarray:
    idx = frame.bar_h4.astype(int)
    out = np.zeros(frame.n, dtype=bool)
    ok = idx >= 0
    out[ok] = values[idx[ok]]
    return out


def build(frame):
    h4 = frame.series["H4"].values
    plus = np.asarray(h4["adx_plus_di"], float); minus = np.asarray(h4["adx_minus_di"], float)
    spread = plus - minus
    spread_prev = np.concatenate(([spread[0]], spread[:-1]))   # DI[-2]
    slope = np.diff(spread_prev, prepend=spread_prev[0])
    di = spread_prev > 0
    di_s = spread_prev < 0
    raw = {
        "baseline_di": (di, di_s),
        "di_or_slope": (di | (slope > 0), di_s | (slope < 0)),
        "di_or_slope_0.5": (di | (slope > 0.5), di_s | (slope < -0.5)),
        "di_or_slope_1.0": (di | (slope > 1.0), di_s | (slope < -1.0)),
        "slope_only": (slope > 0, slope < 0),
        "di_slope_and": (di & (slope > 0), di_s & (slope < 0)),
    }
    return {k: (map_h4(a, frame), map_h4(b, frame)) for k, (a, b) in raw.items()}


def _work(name):
    frame = _G["frame"]
    gl, gs = _G["gates"][name]
    return name, simulate(frame, "baseline", gate_long=gl, gate_short=gs)


def main() -> None:
    jobs = 6
    if "--jobs" in sys.argv:
        jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    frame = prepare()
    gates = build(frame)
    _G["frame"] = frame; _G["gates"] = gates
    import multiprocessing as mp
    ctx = mp.get_context("fork")
    with ctx.Pool(min(jobs, len(gates))) as pool:
        results = dict(pool.imap_unordered(_work, list(gates), chunksize=1))
    print(f"ran {len(results)} variants in {time.time()-t0:.0f}s", flush=True)

    base = results["baseline_di"]
    base_keys = set(base.entry_time)
    rows = []
    for name, led in results.items():
        for window, m in window_metrics(led).items():
            rd = m["net_r"] / m["max_dd_r"] if m["max_dd_r"] else 0.0
            rows.append({"variant": name, "window": window, "trades": m["trades"], "net_r": m["net_r"],
                         "pf": m["pf"], "dd_r": m["max_dd_r"], "r_per_dd": round(rd, 2), "t": m["t_stat"]})
        # incremental trades vs baseline, all windows
        extra = led[~led.entry_time.isin(base_keys)]
        for window, (s, e) in {"discovery": ("2015-04-01", "2021-01-01"),
                               "validation": ("2021-01-01", "2024-01-01"),
                               "untouched": ("2024-01-01", "2026-09-04")}.items():
            x = extra[(pd.to_datetime(extra.entry_time, utc=True) >= s) & (pd.to_datetime(extra.entry_time, utc=True) < e)]
            if len(x):
                rows.append({"variant": name + " (incremental)", "window": window, "trades": len(x),
                             "net_r": round(float(x.net_r.sum()), 2), "pf": None,
                             "dd_r": None, "r_per_dd": None,
                             "t": round(float(x.net_r.mean() / x.net_r.std(ddof=1) * len(x) ** 0.5), 2) if len(x) > 1 else 0.0})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "di_slope_recovery.csv", index=False)
    print("\n=== full variants ===")
    print(table[~table.variant.str.contains("incremental")].to_string(index=False))
    print("\n=== incremental trades vs baseline ===")
    print(table[table.variant.str.contains("incremental")].to_string(index=False))
    (OUT / "di_slope_recovery.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
