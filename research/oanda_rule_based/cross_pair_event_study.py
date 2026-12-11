"""Step 4: information content of pair-B signals for EUR/USD forward returns.

Supporting diagnostic for the gate study.  It asks whether a correlated pair's
P1/P2 signal carries directional information about EUR/USD, and whether that
information concentrates on the cohort EUR/USD's DI gate currently rejects.

No trading simulation: event-time forward returns only, in pips, direction
adjusted (positive = the mapped EUR/USD direction was right).

Run:
    python3 -m research.oanda_rule_based.cross_pair_event_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT, load_m5_bid
from research.oanda_rule_based.cross_pair_gate_study import PAIR_SIGN, confirmation_arrays, prepare
from research.oanda_rule_based.cross_pair_signals import build_window

OUT = ROOT / "artifacts/oanda_rule_based/cross_pair_gate"
HORIZONS = (1, 3, 6, 12, 24, 48, 96, 288)  # M5 bars: 5m .. 24h
START, END = "2015-04-01", "2026-09-04"
PIP = 0.0001


def _events(signal: np.ndarray) -> np.ndarray:
    """First bar of each contiguous signal run."""
    prev = np.concatenate(([False], signal[:-1]))
    return np.flatnonzero(signal & ~prev)


def _forward(prices: np.ndarray, bars: np.ndarray, horizon: int) -> np.ndarray:
    idx = bars + horizon
    ok = idx < len(prices)
    out = np.full(len(bars), np.nan)
    out[ok] = (prices[idx[ok]] - prices[bars[ok]]) / PIP
    return out


def _stats(values: np.ndarray) -> dict:
    v = values[np.isfinite(values)]
    if len(v) < 5:
        return {"n": int(len(v)), "mean": None, "t": None}
    return {
        "n": int(len(v)),
        "mean": round(float(v.mean()), 2),
        "t": round(float(v.mean() / (v.std(ddof=1) / np.sqrt(len(v)))), 2) if v.std(ddof=1) > 0 else None,
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    bid = load_m5_bid("EUR_USD")[["close"]]
    bid = bid.reindex(frame.common)
    close = bid.close.to_numpy(dtype=float)

    # Unconditional forward returns (all valid EUR/USD bars) for reference.
    valid = np.flatnonzero(frame.bar_h4 >= 0)
    unconditional = {h: _stats(_forward(close, valid, h)) for h in HORIZONS}

    # EUR/USD own-signal cohorts: no-DI signals split by whether DI passed.
    nd1 = np.flatnonzero(frame.nd1_code > 0)
    nd2 = np.flatnonzero(frame.nd2_code > 0)
    own = {}
    for label, bars, direction in (
        ("own_p1_all", nd1, 1),
        ("own_p2_all", nd2, -1),
    ):
        own[label] = {h: _stats(direction * _forward(close, bars, h)) for h in HORIZONS}
    blocked1 = nd1[frame.di_sign[nd1] <= 0]
    blocked2 = nd2[frame.di_sign[nd2] >= 0]
    own["own_p1_di_blocked"] = {h: _stats(_forward(close, blocked1, h)) for h in HORIZONS}
    own["own_p2_di_blocked"] = {h: _stats(-_forward(close, blocked2, h)) for h in HORIZONS}

    pair_rows = []
    for symbol in PAIR_SIGN:
        sign = PAIR_SIGN[symbol]
        b = build_window(symbol, START, END)
        p1 = _events(b["p1_code"] > 0)
        p2 = _events(b["p2_code"] > 0)
        ts = frame.common.to_numpy(dtype="datetime64[ns]")
        for label, bars, direction in (
            ("P1", p1, sign),
            ("P2", p2, -sign),
        ):
            mapped = np.searchsorted(ts, b["ts"][bars], side="left")
            mapped = np.unique(mapped[mapped < frame.n])
            row = {"pair": symbol, "signal": label, "events": int(len(mapped))}
            for h in HORIZONS:
                st = _stats(direction * _forward(close, mapped, h))
                row[f"h{h}"] = st["mean"]
                row[f"t{h}"] = st["t"]
            pair_rows.append(row)

    # Do pair-B signals concentrate on EUR/USD's DI-blocked cohort?
    overlap = []
    for symbol in PAIR_SIGN:
        last_buy, last_sell = confirmation_arrays(frame, symbol)
        for lag in (0, 3):
            for cohort, bars, direction, want_buy in (
                ("blocked_p1", blocked1, 1, True),
                ("blocked_p2", blocked2, -1, False),
            ):
                ref = last_buy[bars] if want_buy else last_sell[bars]
                confirmed = bars - ref <= lag
                if confirmed.sum() == 0:
                    continue
                fwd = direction * _forward(close, bars[confirmed], 24)
                overlap.append({
                    "pair": symbol, "lag": lag, "cohort": cohort,
                    "confirmed_n": int(confirmed.sum()), "cohort_n": int(len(bars)),
                    "share": round(float(confirmed.mean()), 3),
                    "h24_mean": _stats(fwd)["mean"], "h24_t": _stats(fwd)["t"],
                })

    payload = {
        "horizons_bars": HORIZONS,
        "unconditional": unconditional,
        "eurusd_own": own,
        "pair_signals": pair_rows,
        "overlap": overlap,
    }
    (OUT / "event_study.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print("\n=== unconditional EUR/USD forward return (pips) ===")
    print(pd.DataFrame([{"h": h, **unconditional[h]} for h in HORIZONS]).to_string(index=False))

    print("\n=== own-signal cohorts (direction-adjusted pips) ===")
    rows = []
    for label, by_h in own.items():
        row = {"cohort": label}
        for h in HORIZONS:
            row[f"h{h}"] = by_h[h]["mean"]
        rows.append(row)
    print(pd.DataFrame(rows).to_string(index=False))

    print("\n=== pair-B signal -> EUR/USD direction-adjusted forward return (pips) ===")
    table = pd.DataFrame(pair_rows)
    print(table[["pair", "signal", "events"] + [f"h{h}" for h in HORIZONS]].to_string(index=False))

    print("\n=== share of DI-blocked EUR/USD cohort confirmed by pair B (24h forward) ===")
    print(pd.DataFrame(overlap).to_string(index=False))


if __name__ == "__main__":
    main()
