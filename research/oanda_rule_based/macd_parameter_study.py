"""MACD period study for the two live P1/P2 pairs (EUR/USD, USD/JPY).

Pre-registered before any run (2026-09-30):

* Each pair uses its production configuration; only the MACD fast/slow/signal
  periods change, and they change for every timeframe and for entries and exits
  together, because the live snapshot builder computes one MACD per timeframe.
* Grid: fast {8, 10, 12} x slow {17, 21, 26} x signal {5, 7, 9}; 10/21/7 is
  production.
* Discovery = trades entered before 2019-01-01; validation = 2019-01-01 onward.
  Selection looks at discovery only.
* A variant is a candidate only if, on discovery, its net R beats 10/21/7 on
  BOTH pairs and the mean discovery net R of its grid neighbours (one step in
  any single dimension) also beats 10/21/7 on the combined total. The best
  candidate by combined discovery net R is then read on validation; it is worth
  pursuing only if validation net R also beats 10/21/7 on BOTH pairs. No grid,
  split or rule may change after results are seen.

Run one job:  python -m research.oanda_rule_based.macd_parameter_study --pair EUR_USD --macd 10,21,7
Run the grid: python -m research.oanda_rule_based.macd_parameter_study --grid --workers 2
Report:       python -m research.oanda_rule_based.macd_parameter_study --report
"""
from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import research.oanda_rule_based.backtest as backtest  # noqa: E402
from quantbrain.market import indicators  # noqa: E402
from research.oanda_rule_based.review_threshold_variant import metrics  # noqa: E402
from research.oanda_rule_based.usdjpy_parameter_search import (  # noqa: E402
    instrument_scale,
    simulate_candidate,
)

OUT = ROOT / "artifacts/p1p2_macd_study"
SPLIT = pd.Timestamp("2019-01-01", tz="UTC")
PRODUCTION = (10, 21, 7)
GRID = {"fast": (8, 10, 12), "slow": (17, 21, 26), "signal": (5, 7, 9)}
JOBS: dict[str, list[dict[str, Any]]] = {
    "EUR_USD": [
        {"dataset": "eurusd_2015_2019", "scale": 1.0},
        {"dataset": "eurusd_2019_2026", "scale": 1.0},
    ],
    "USD_JPY": [
        {
            "dataset": "usdjpy_2015_2026",
            "scale": "auto",
            "entry_overrides": {"profile2_require_below_ema200": True, "profile2_trend_rsi_min": 40.0},
            "profile1_exit_threshold_scale": 0.75,
            "profile2_exit_threshold_scale": 1.0,
        }
    ],
}


def ledger_path(pair: str, macd: tuple[int, int, int]) -> Path:
    return OUT / f"{pair.lower()}_macd_{macd[0]}_{macd[1]}_{macd[2]}.csv.gz"


def run_pair(pair: str, macd: tuple[int, int, int]) -> pd.DataFrame:
    fast, slow, signal = macd
    backtest.macd = lambda close, *_: indicators.macd(close, fast, slow, signal)
    frames = []
    for job in JOBS[pair]:
        options = dict(job)
        dataset = options.pop("dataset")
        scale = options.pop("scale")
        scale = instrument_scale(dataset) if scale == "auto" else float(scale)
        frames.append(simulate_candidate(dataset, scale, **options))
    # The EUR/USD datasets meet at SPLIT, so their ledgers never overlap.
    trades = pd.concat(frames, ignore_index=True)
    trades["entry_time"] = pd.to_datetime(trades.entry_time, utc=True)
    return trades.sort_values("entry_time").reset_index(drop=True)


def run_one(pair: str, macd: tuple[int, int, int]) -> None:
    path = ledger_path(pair, macd)
    if path.exists():
        print(f"skip {path.name} (exists)", flush=True)
        return
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.time()
    trades = run_pair(pair, macd)
    trades.to_csv(path, index=False, compression="gzip")
    print(json.dumps({"pair": pair, "macd": macd, "seconds": round(time.time() - started),
                      **metrics(trades)}, default=str), flush=True)


def grid_points() -> list[tuple[int, int, int]]:
    points = list(itertools.product(GRID["fast"], GRID["slow"], GRID["signal"]))
    points.remove(PRODUCTION)
    return [PRODUCTION] + points


def run_grid(workers: int) -> None:
    queue = [(pair, macd) for macd in grid_points() for pair in JOBS if not ledger_path(pair, macd).exists()]
    running: list[subprocess.Popen] = []
    log = (OUT / "grid.log").open("a", encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    while queue or running:
        running = [process for process in running if process.poll() is None]
        while queue and len(running) < workers:
            pair, macd = queue.pop(0)
            command = [sys.executable, "-m", "research.oanda_rule_based.macd_parameter_study",
                       "--pair", pair, "--macd", ",".join(map(str, macd))]
            running.append(subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT))
        time.sleep(5)
    log.close()


def split_metrics(trades: pd.DataFrame) -> dict[str, dict[str, Any]]:
    when = pd.to_datetime(trades.entry_time, utc=True)
    return {"discovery": metrics(trades[when < SPLIT]), "validation": metrics(trades[when >= SPLIT])}


def report() -> None:
    table_rows = []
    net: dict[tuple[tuple[int, int, int], str, str], float] = {}
    for macd in grid_points():
        for pair in JOBS:
            path = ledger_path(pair, macd)
            if not path.exists():
                continue
            for period, values in split_metrics(pd.read_csv(path)).items():
                net[(macd, pair, period)] = values.get("net_r", 0.0)
                table_rows.append({"macd": "/".join(map(str, macd)), "pair": pair, "period": period, **values})
    pd.DataFrame(table_rows).to_csv(OUT / "summary.csv", index=False)
    pairs = list(JOBS)
    points = [macd for macd in grid_points() if all((macd, pair, "discovery") in net for pair in pairs)]

    def total(macd, period):
        return sum(net[(macd, pair, period)] for pair in pairs)

    def near(macd):
        return [other for other in points if other != macd and sum(
            abs(GRID[key].index(a) - GRID[key].index(b)) for key, a, b in zip(GRID, macd, other)) == 1]

    base = PRODUCTION
    rows = []
    for macd in points:
        neighbours = near(macd)
        rows.append({
            "macd": "/".join(map(str, macd)),
            **{f"disc_{pair[:3]}": round(net[(macd, pair, "discovery")] - net[(base, pair, "discovery")], 1) for pair in pairs},
            **{f"val_{pair[:3]}": round(net[(macd, pair, "validation")] - net[(base, pair, "validation")], 1) for pair in pairs},
            "disc_total": round(total(macd, "discovery"), 1),
            "val_total": round(total(macd, "validation"), 1),
            "neighbour_disc_mean": round(float(np.mean([total(o, "discovery") for o in neighbours])), 1),
            "beats_both_disc": all(net[(macd, pair, "discovery")] > net[(base, pair, "discovery")] for pair in pairs),
            "plateau": float(np.mean([total(o, "discovery") for o in neighbours])) > total(base, "discovery"),
            "beats_both_val": all(net[(macd, pair, "validation")] > net[(base, pair, "validation")] for pair in pairs),
        })
    grid = pd.DataFrame(rows).sort_values("disc_total", ascending=False)
    grid.to_csv(OUT / "grid_net_r.csv", index=False)
    with pd.option_context("display.width", 220, "display.max_rows", 60):
        print(f"production 10/21/7 net R  discovery: " + ", ".join(f"{pair} {net[(base, pair, 'discovery')]:+.1f}" for pair in pairs)
              + "  validation: " + ", ".join(f"{pair} {net[(base, pair, 'validation')]:+.1f}" for pair in pairs))
        print("(disc_/val_ columns are differences versus production)")
        print(grid.to_string(index=False))
    production = "/".join(map(str, PRODUCTION))
    candidates = grid[grid.beats_both_disc & grid.plateau & (grid.macd != production)]
    verdict = {"production": production, "candidates": candidates.macd.tolist()}
    if not candidates.empty:
        best = candidates.iloc[0]
        verdict.update(selected=best.macd, validation_beats_both=bool(best.beats_both_val),
                       discovery_total=float(best.disc_total), validation_total=float(best.val_total))
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")
    print(json.dumps(verdict, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pair", choices=sorted(JOBS))
    parser.add_argument("--macd", help="fast,slow,signal")
    parser.add_argument("--grid", action="store_true")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.grid:
        run_grid(args.workers)
    elif args.report:
        report()
    elif args.pair and args.macd:
        run_one(args.pair, tuple(int(value) for value in args.macd.split(",")))
    else:
        parser.error("use --pair/--macd, --grid, or --report")


if __name__ == "__main__":
    main()
