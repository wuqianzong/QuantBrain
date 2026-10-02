"""Conditional 50% take-profit when the exit engine leaves its momentum state.

Proposal (2026-09-30): once per trade, when the P1/P2 exit engine reports a
non-momentum, non-initialisation state (P2: Exit, Unct or a take-profit trigger;
P1: Else ATR S1, Else ATR S2 or a trigger) AND open profit is at least 3 x entry
H4 ATR, close 50% at market. The remainder keeps the unchanged exit engine,
which continues to evaluate full-size-equivalent profit.

Pre-registered before any run:
* Full production-faithful replay (``simulate_candidate`` with ``partial_rule``),
  production settings per pair as in ``macd_parameter_study``, MACD 10/21/7.
* Grid: min_atr in {2, 3, 4} x portion in {0.3, 0.5}; 3 ATR / 50% is the proposal.
* Discovery = entries before 2019-01-01, validation = after.
* Adopt for a follow-up only if the proposal (or the best plateau variant) beats
  production net R on BOTH pairs in discovery, its grid neighbours beat
  production on the combined discovery total, and it beats production on BOTH
  pairs in validation. Paired per-trade t is reported for information.

Run: python -m research.oanda_rule_based.conditional_partial_study --grid --workers 2
     python -m research.oanda_rule_based.conditional_partial_study --report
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

OUT = ROOT / "artifacts/p1p2_conditional_partial"
SPLIT = pd.Timestamp("2019-01-01", tz="UTC")
MIN_ATR = (2.0, 3.0, 4.0)
PORTION = (0.3, 0.5)
PROPOSAL = (3.0, 0.5)


def output(pair: str, min_atr: float, portion: float) -> Path:
    return OUT / f"{pair.lower()}_partial_{min_atr:g}atr_{int(portion * 100)}pct.csv.gz"


def run_one(pair: str, min_atr: float, portion: float) -> None:
    path = output(pair, min_atr, portion)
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
        frames.append(simulate_candidate(dataset, scale, partial_rule={"min_atr": min_atr, "portion": portion}, **options))
    trades = pd.concat(frames, ignore_index=True)
    trades.to_csv(path, index=False, compression="gzip")
    print(json.dumps({"pair": pair, "min_atr": min_atr, "portion": portion,
                      "seconds": round(time.time() - started), **metrics(trades)}), flush=True)


def run_grid(workers: int) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    order = [PROPOSAL] + [item for item in itertools.product(MIN_ATR, PORTION) if item != PROPOSAL]
    queue = [(pair, a, p) for a, p in order for pair in JOBS if not output(pair, a, p).exists()]
    running: list[subprocess.Popen] = []
    with (OUT / "grid.log").open("a", encoding="utf-8") as log:
        while queue or running:
            running = [process for process in running if process.poll() is None]
            while queue and len(running) < workers:
                pair, a, p = queue.pop(0)
                running.append(subprocess.Popen(
                    [sys.executable, "-m", "research.oanda_rule_based.conditional_partial_study",
                     "--pair", pair, "--min-atr", str(a), "--portion", str(p)],
                    cwd=ROOT, stdout=log, stderr=subprocess.STDOUT))
            time.sleep(5)


def report() -> None:
    rows, diffs = [], {}
    for pair in JOBS:
        base = pd.read_csv(ledger_path(pair, (10, 21, 7)))
        base["entry_time"] = pd.to_datetime(base.entry_time, utc=True)
        for a, p in itertools.product(MIN_ATR, PORTION):
            path = output(pair, a, p)
            if not path.exists():
                continue
            trades = pd.read_csv(path)
            trades["entry_time"] = pd.to_datetime(trades.entry_time, utc=True)
            merged = base[["entry_time", "net_r"]].merge(trades[["entry_time", "net_r", "partial_taken"]],
                                                         on="entry_time", suffixes=("_base", "_new"))
            for period, mask in (("discovery", merged.entry_time < SPLIT), ("validation", merged.entry_time >= SPLIT),
                                 ("all", merged.entry_time.notna())):
                part = merged[mask]
                d = (part.net_r_new - part.net_r_base).to_numpy()
                sd = d.std(ddof=1) if len(d) > 1 else 0.0
                rows.append({"pair": pair, "min_atr": a, "portion": p, "period": period, "matched": len(part),
                             "unmatched": len(trades) - len(merged) if period == "all" else None,
                             "partials": int(part.partial_taken.sum()), "base_r": part.net_r_base.sum(),
                             "new_r": part.net_r_new.sum(), "diff_r": d.sum(),
                             "paired_t": d.mean() / sd * math.sqrt(len(d)) if sd > 0 else 0.0})
                diffs[(pair, a, p, period)] = d.sum()
    table = pd.DataFrame(rows).round(3)
    table.to_csv(OUT / "summary.csv", index=False)
    with pd.option_context("display.width", 220, "display.max_rows", 200):
        print(table.to_string(index=False))

    def beats(a, p, period):
        return all(diffs.get((pair, a, p, period), -1) > 0 for pair in JOBS)

    def neighbour_total(a, p):
        near = [(x, y) for x, y in itertools.product(MIN_ATR, PORTION)
                if abs(MIN_ATR.index(x) - MIN_ATR.index(a)) + abs(PORTION.index(y) - PORTION.index(p)) == 1]
        return float(np.mean([sum(diffs.get((pair, x, y, "discovery"), 0) for pair in JOBS) for x, y in near]))

    candidates = sorted(
        ((sum(diffs.get((pair, a, p, "discovery"), 0) for pair in JOBS), (a, p))
         for a, p in itertools.product(MIN_ATR, PORTION)
         if beats(a, p, "discovery") and neighbour_total(a, p) > 0),
        reverse=True,
    )
    verdict = {"proposal": list(PROPOSAL), "candidates": [list(item) for _, item in candidates]}
    if candidates:
        best = candidates[0][1]
        verdict.update(selected=list(best), validation_beats_both=beats(*best, "validation"))
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")
    print(json.dumps(verdict, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pair", choices=sorted(JOBS))
    parser.add_argument("--min-atr", type=float)
    parser.add_argument("--portion", type=float)
    parser.add_argument("--grid", action="store_true")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.grid:
        run_grid(args.workers)
    elif args.report:
        report()
    elif args.pair and args.min_atr is not None and args.portion is not None:
        run_one(args.pair, args.min_atr, args.portion)
    else:
        parser.error("use --pair/--min-atr/--portion, --grid, or --report")


if __name__ == "__main__":
    main()
