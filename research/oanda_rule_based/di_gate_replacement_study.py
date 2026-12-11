"""Can something replace the H4 DI[-2] gate and improve EUR/USD P1/P2?

Each candidate is a pair of per-bar boolean gates: `long` admits a P1 entry and
`short` admits a P2 entry.  One is substituted for the production DI sign; the
no-DI entry decision, stop, target and exit family are unchanged.

OR means "either filter confirms the signal direction"; AND means "both must
agree".  Every result is reported, not just the best.

Run:
    python3 -m research.oanda_rule_based.di_gate_replacement_study --jobs 8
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


def build_gates(frame) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    h4 = frame.series["H4"].values
    plus = np.asarray(h4["adx_plus_di"], float); minus = np.asarray(h4["adx_minus_di"], float)
    adx = np.asarray(h4["adx_main"], float)
    ema50 = np.asarray(h4["ema_50"], float); ema200 = np.asarray(h4["ema_200"], float)
    lwa = np.asarray(h4["lwa_240"], float); macd = np.asarray(h4["macd"], float)
    rsi = np.asarray(h4["rsi"], float); close = frame.h4.close.to_numpy(float)
    spread = plus - minus
    # production uses DI[-2]: shift the H4 series by one completed bar
    spread_prev = np.concatenate(([spread[0]], spread[:-1]))
    slope = np.diff(spread_prev, prepend=spread_prev[0])

    di = spread_prev > 0
    di_s = spread_prev < 0
    e200 = close > ema200
    e200_s = close < ema200
    e50200 = ema50 > ema200
    e50200_s = ema50 < ema200
    macd_p = macd > 0
    macd_n = macd < 0
    rsi_p = rsi > 50
    rsi_n = rsi < 50
    lwa_p = close > lwa
    lwa_n = close < lwa
    strong = adx > 20
    rising = slope > 0
    falling = slope < 0

    raw = {
        "baseline_di": (di, di_s),
        "no_gate": (np.ones(len(close), bool), np.ones(len(close), bool)),
        "ema200": (e200, e200_s),
        "ema50_200": (e50200, e50200_s),
        "macd0": (macd_p, macd_n),
        "rsi50": (rsi_p, rsi_n),
        "lwa240": (lwa_p, lwa_n),
        "di_adx20": (di & strong, di_s & strong),
        "di_slope": (di & rising, di_s & falling),
        "di_or_ema200": (di | e200, di_s | e200_s),
        "di_and_ema200": (di & e200, di_s & e200_s),
        "di_or_macd": (di | macd_p, di_s | macd_n),
        "di_and_macd": (di & macd_p, di_s & macd_n),
        "di_or_rsi50": (di | rsi_p, di_s | rsi_n),
        "di_and_rsi50": (di & rsi_p, di_s & rsi_n),
        "adx20_di_and_ema": (strong & di & e200, strong & di_s & e200_s),
        "di_or_rsi50_or_ema": (di | rsi_p | e200, di_s | rsi_n | e200_s),
    }
    return {k: (map_h4(a, frame), map_h4(b, frame)) for k, (a, b) in raw.items()}


def _work(name: str) -> tuple[str, dict]:
    frame = _G["frame"]
    gl, gs = _G["gates"][name]
    ledger = simulate(frame, "baseline", gate_long=gl, gate_short=gs)
    return name, window_metrics(ledger)


def main() -> None:
    jobs = 8
    if "--jobs" in sys.argv:
        jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    frame = prepare()
    gates = build_gates(frame)
    _G["frame"] = frame; _G["gates"] = gates

    import multiprocessing as mp
    ctx = mp.get_context("fork")
    with ctx.Pool(min(jobs, len(gates))) as pool:
        results = dict(pool.imap_unordered(_work, list(gates), chunksize=1))
    print(f"ran {len(results)} gates in {time.time() - t0:.0f}s", flush=True)

    rows = []
    for name, w in results.items():
        for window, m in w.items():
            rd = m["net_r"] / m["max_dd_r"] if m["max_dd_r"] else 0.0
            rows.append({"gate": name, "window": window, "trades": m["trades"], "net_r": m["net_r"],
                         "net_usd": m["net_usd"], "pf": m["pf"], "dd_r": m["max_dd_r"],
                         "r_per_dd": round(rd, 2), "t": m["t_stat"]})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "gate_replacement.csv", index=False)
    print("\n=== net R ===")
    print(table.pivot(index="gate", columns="window", values="net_r").to_string())
    print("\n=== R/DD ===")
    print(table.pivot(index="gate", columns="window", values="r_per_dd").to_string())
    print("\n=== trades ===")
    print(table.pivot(index="gate", columns="window", values="trades").to_string())
    (OUT / "gate_replacement.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
