"""H4 spike as an extra P1/P2 entry family (research only).

Proposal (2026-09-30): a closed H4 bar whose body is at least k x the previous
H4 ATR arms a signal in its direction. While armed, wait for the production
M5/M15 entry timing (``_identify_entry``) in that direction and enter at market,
relaxing some H4 gates because the spike itself is H4 evidence. Stop, target
and exit family are production (BUY -> Profile 1 exits, SELL -> Profile 2).
Production entries keep priority; the spike family only trades when production
did not, one position at a time, at most one trade per spike.
See ``simulate_candidate(spike_rule=...)``.

Pre-registered before any run:
* Production settings per pair as in ``macd_parameter_study`` (MACD 10/21/7);
  the baseline is that study's production ledger.
* Grid: k in {1.5, 2.0} x window in {3, 6} H4 bars x relax in
  {"coarse" (skip the H4 coarse gates, keep RSI bands), "coarse_rsi" (skip both)}.
  The scope gate is not a lever: it accepts both M30 and H4 scopes.
* Discovery = entries before 2019-01-01, validation = after.
* A variant is a candidate if on discovery (1) combined net R beats production
  on BOTH pairs, (2) the spike-family trades alone have mean net R > 0 on BOTH
  pairs, and (3) its neighbours (one step in k or window, same relax) improve
  the combined discovery total on average. The best candidate by combined
  discovery improvement is read on validation and is worth pursuing only if it
  beats production on BOTH pairs there. No grid, split or rule changes after
  results are seen.

Run: python -m research.oanda_rule_based.h4_spike_entry_study --grid --workers 2
     python -m research.oanda_rule_based.h4_spike_entry_study --report
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.oanda_rule_based.macd_parameter_study import JOBS, ledger_path  # noqa: E402
from research.oanda_rule_based.review_threshold_variant import metrics  # noqa: E402
from research.oanda_rule_based.usdjpy_parameter_search import (  # noqa: E402
    instrument_scale,
    simulate_candidate,
)

OUT = ROOT / "artifacts/p1p2_h4_spike_entry"
SPLIT = pd.Timestamp("2019-01-01", tz="UTC")
K_VALUES = (1.5, 2.0)
WINDOWS = (3, 6)
RELAX = ("coarse", "coarse_rsi")


def output(pair: str, k: float, window: int, relax: str) -> Path:
    return OUT / f"{pair.lower()}_spike_k{k:g}_w{window}_{relax}.csv.gz"


def run_one(pair: str, k: float, window: int, relax: str) -> None:
    path = output(pair, k, window, relax)
    if path.exists():
        return
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.time()
    frames = []
    for job in JOBS[pair]:
        options = dict(job)
        dataset = options.pop("dataset")
        scale = options.pop("scale")
        scale = instrument_scale(dataset) if scale == "auto" else float(scale)
        frames.append(simulate_candidate(dataset, scale, spike_rule={"k": k, "window": window, "relax": relax}, **options))
    trades = pd.concat(frames, ignore_index=True)
    trades.to_csv(path, index=False, compression="gzip")
    spike = trades[trades.family == "spike"]
    print(json.dumps({"pair": pair, "k": k, "window": window, "relax": relax,
                      "seconds": round(time.time() - started), "spike_trades": len(spike),
                      "spike_net_r": round(float(spike.net_r.sum()), 2), **metrics(trades)}, default=str), flush=True)


def run_grid(workers: int) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    queue = [(pair, k, w, r) for r, k, w in itertools.product(RELAX, K_VALUES, WINDOWS)
             for pair in JOBS if not output(pair, k, w, r).exists()]
    running: list[subprocess.Popen] = []
    with (OUT / "grid.log").open("a", encoding="utf-8") as log:
        while queue or running:
            running = [process for process in running if process.poll() is None]
            while queue and len(running) < workers:
                pair, k, w, r = queue.pop(0)
                running.append(subprocess.Popen(
                    [sys.executable, "-m", "research.oanda_rule_based.h4_spike_entry_study",
                     "--pair", pair, "--k", str(k), "--window", str(w), "--relax", r],
                    cwd=ROOT, stdout=log, stderr=subprocess.STDOUT))
            time.sleep(5)


def split(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    when = pd.to_datetime(frame.entry_time, utc=True)
    return {"discovery": frame[when < SPLIT], "validation": frame[when >= SPLIT]}


def t_stat(r: pd.Series) -> float:
    return float(r.mean() / r.std(ddof=1) * math.sqrt(len(r))) if len(r) > 2 and r.std(ddof=1) > 0 else 0.0


def report() -> None:
    base = {pair: split(pd.read_csv(ledger_path(pair, (10, 21, 7)))) for pair in JOBS}
    rows, gain, spike_mean = [], {}, {}
    for relax, k, window in itertools.product(RELAX, K_VALUES, WINDOWS):
        for pair in JOBS:
            path = output(pair, k, window, relax)
            if not path.exists():
                continue
            for period, frame in split(pd.read_csv(path)).items():
                spike = frame[frame.family == "spike"]
                production = frame[frame.family != "spike"]
                gain[(relax, k, window, pair, period)] = frame.net_r.sum() - base[pair][period].net_r.sum()
                spike_mean[(relax, k, window, pair, period)] = spike.net_r.mean() if len(spike) else 0.0
                rows.append({"relax": relax, "k": k, "window": window, "pair": pair, "period": period,
                             "total_r": round(frame.net_r.sum(), 1),
                             "vs_production_r": round(gain[(relax, k, window, pair, period)], 1),
                             "spike_trades": len(spike), "spike_mean_r": round(float(spike_mean[(relax, k, window, pair, period)]), 3),
                             "spike_t": round(t_stat(spike.net_r), 2),
                             "production_trades": len(production), "production_r": round(production.net_r.sum(), 1),
                             "baseline_trades": len(base[pair][period]),
                             "t_all": round(t_stat(frame.net_r), 2),
                             "max_dd_r": round(float((np.maximum.accumulate(frame.net_r.cumsum()) - frame.net_r.cumsum()).max()), 1)})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "summary.csv", index=False)
    with pd.option_context("display.width", 240, "display.max_rows", 200):
        for pair in JOBS:
            print(f"production {pair}: discovery {base[pair]['discovery'].net_r.sum():+.1f}R "
                  f"({len(base[pair]['discovery'])} trades), validation {base[pair]['validation'].net_r.sum():+.1f}R "
                  f"({len(base[pair]['validation'])} trades)")
        print(table.to_string(index=False))

    def neighbours(relax, k, window):
        return [(relax, kk, ww) for kk, ww in itertools.product(K_VALUES, WINDOWS)
                if abs(K_VALUES.index(kk) - K_VALUES.index(k)) + abs(WINDOWS.index(ww) - WINDOWS.index(window)) == 1]

    def total(relax, k, window, period):
        return sum(gain.get((relax, k, window, pair, period), -1e9) for pair in JOBS)

    candidates = []
    for relax, k, window in itertools.product(RELAX, K_VALUES, WINDOWS):
        if not all((relax, k, window, pair, "discovery") in gain for pair in JOBS):
            continue
        beats = all(gain[(relax, k, window, pair, "discovery")] > 0 for pair in JOBS)
        spike_ok = all(spike_mean[(relax, k, window, pair, "discovery")] > 0 for pair in JOBS)
        near = neighbours(relax, k, window)
        plateau = float(np.mean([total(*item, "discovery") for item in near])) > 0
        if beats and spike_ok and plateau:
            candidates.append((total(relax, k, window, "discovery"), [relax, k, window]))
    verdict: dict = {"candidates": [item for _, item in sorted(candidates, reverse=True)]}
    if candidates:
        best = sorted(candidates, reverse=True)[0][1]
        verdict.update(selected=best, validation_gain={pair: round(gain[(*best, pair, "validation")], 2) for pair in JOBS},
                       validation_beats_both=all(gain[(*best, pair, "validation")] > 0 for pair in JOBS))
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")
    print(json.dumps(verdict, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pair", choices=sorted(JOBS))
    parser.add_argument("--k", type=float)
    parser.add_argument("--window", type=int)
    parser.add_argument("--relax", choices=RELAX)
    parser.add_argument("--grid", action="store_true")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.grid:
        run_grid(args.workers)
    elif args.report:
        report()
    elif args.pair and args.k is not None and args.window and args.relax:
        run_one(args.pair, args.k, args.window, args.relax)
    else:
        parser.error("use --pair/--k/--window/--relax, --grid, or --report")


if __name__ == "__main__":
    main()
