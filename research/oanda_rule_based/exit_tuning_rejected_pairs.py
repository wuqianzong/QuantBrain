"""Pre-registered exit tuning for the rejected pairs (2026-09-30).

Scope: only profiles whose entries showed a positive edge in 2015-2020
(entry_lab): AUD/JPY P1, AUD/USD P1, USD/CHF P1, GBP/USD P2, USD/CAD P2.
An exit cannot create expectancy from entries without an edge, so the other
rejected profiles are not tuned.

Grid (discovery 2015-2020 only), one knob at a time from the default:
  exit_threshold_scale     0.5, 0.75, [1.0 default], 1.5, 2.0
  processed_extrema_groups [2 default], 3, 4   (uncertain-branch stop depth)

Selection rule, per profile, fixed before any run:
  keep the default unless a setting
    1. beats the default's discovery net R by >= +5R,
    2. has discovery PF >= 1.15,
    3. sits on a plateau: its adjacent grid values are also net positive,
    4. stays net positive after removing its 3 best trades.
  Among qualifying settings choose the highest net R.

Confirmation is only possible where untouched data remains:
  AUD/USD P1 -> validation 2021-2023, then test 2024-2026
  USD/CHF P1 -> test 2024-2026 (its validation window was already seen)
  AUD/JPY P1, GBP/USD P2, USD/CAD P2 -> no untouched data; in-sample only

Usage:
  python -m research.oanda_rule_based.exit_tuning_rejected_pairs run      # 2 workers max
  python -m research.oanda_rule_based.exit_tuning_rejected_pairs report
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/oanda_rule_based_entry_lab"
PROFILES = [("audjpy", 1), ("audusd", 1), ("usdchf", 1), ("gbpusd", 2), ("usdcad", 2)]
SCALES = [0.5, 0.75, 1.0, 1.5, 2.0]
GROUPS = [2, 3, 4]
MAX_WORKERS = 2


def _ledger(pair: str, name: str) -> Path:
    return ROOT / f"artifacts/oanda_rule_based_{pair}/{name}.csv.gz"


def _name(profile: int, knob: str, value) -> str:
    return f"exgrid_p{profile}_{knob}{value}"


def _jobs() -> list[tuple[str, list[str]]]:
    jobs = []
    for pair, profile in PROFILES:
        module = f"research.oanda_rule_based.{pair}_parameter_search"
        for s in SCALES:
            if s == 1.0:
                continue
            name = _name(profile, "scale", s)
            if not _ledger(pair, name).exists():
                jobs.append((name, [sys.executable, "-m", module, "--name", name, "--profiles", str(profile),
                                    f"--profile{profile}-exit-threshold-scale", str(s), "--end", "2021-01-01"]))
        for g in GROUPS:
            if g == 2:
                continue
            name = _name(profile, "groups", g)
            if not _ledger(pair, name).exists():
                jobs.append((name, [sys.executable, "-m", module, "--name", name, "--profiles", str(profile),
                                    "--exit-json", json.dumps({"processed_extrema_groups": g}), "--end", "2021-01-01"]))
    return jobs


def run() -> None:
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    jobs = _jobs()
    print(f"{len(jobs)} runs queued, {MAX_WORKERS} workers", flush=True)

    def one(job):
        name, cmd = job
        res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
        tail = (res.stdout or res.stderr).strip().splitlines()[-1:] if (res.stdout or res.stderr) else [""]
        print(f"[{'ok' if res.returncode == 0 else 'FAIL'}] {cmd[2].split('.')[-1]} {name}: {tail[0][:160]}", flush=True)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        list(pool.map(one, jobs))


def _metrics(path: Path) -> dict:
    t = pd.read_csv(path)
    r = t.net_r
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    ex3 = r.sort_values(ascending=False).iloc[3:].sum()
    return dict(trades=len(t), pf=round(gains / losses, 3) if losses else 99.0,
                net_r=round(r.sum(), 2), ex_best3=round(ex3, 2))


def report() -> None:
    rows, picks = [], []
    for pair, profile in PROFILES:
        grid = {}
        base = _metrics(_ledger(pair, f"discovery_scaled_p{profile}"))
        for s in SCALES:
            path = _ledger(pair, f"discovery_scaled_p{profile}") if s == 1.0 else _ledger(pair, _name(profile, "scale", s))
            grid[("scale", s)] = _metrics(path)
        for g in GROUPS:
            path = _ledger(pair, f"discovery_scaled_p{profile}") if g == 2 else _ledger(pair, _name(profile, "groups", g))
            grid[("groups", g)] = _metrics(path)
        best, best_net = None, None
        for (knob, value), m in grid.items():
            values = SCALES if knob == "scale" else GROUPS
            i = values.index(value)
            neigh = [grid[(knob, values[j])] for j in (i - 1, i + 1) if 0 <= j < len(values)]
            plateau = all(n["net_r"] > 0 for n in neigh)
            ok = (m["net_r"] - base["net_r"] >= 5.0 and m["pf"] >= 1.15 and plateau and m["ex_best3"] > 0)
            rows.append(dict(pair=pair, profile=profile, knob=knob, value=value, **m,
                             vs_default=round(m["net_r"] - base["net_r"], 2), plateau=plateau, qualifies=ok))
            if ok and (best_net is None or m["net_r"] > best_net):
                best, best_net = (knob, value), m["net_r"]
        picks.append(dict(pair=pair, profile=profile, default_net_r=base["net_r"], default_pf=base["pf"],
                          selected=f"{best[0]}={best[1]}" if best else "keep default",
                          selected_net_r=best_net))
    g = pd.DataFrame(rows)
    p = pd.DataFrame(picks)
    g.to_csv(OUT / "exit_tuning_grid.csv", index=False)
    p.to_csv(OUT / "exit_tuning_selection.csv", index=False)
    pd.set_option("display.width", 250)
    print(g.to_string(index=False))
    print("\n=== SELECTION (pre-registered rule) ===")
    print(p.to_string(index=False))


if __name__ == "__main__":
    {"run": run, "report": report}[sys.argv[1]]()
