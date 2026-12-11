"""Step 1: correlation and lead-lag structure of candidate pairs versus EUR/USD.

Runs cheap price-only analysis (no strategy), so it can be executed before any
heavy replay.  Outputs a JSON + printed tables under
`artifacts/oanda_rule_based/cross_pair_gate/`.

Run:
    python3 -m research.oanda_rule_based.cross_pair_correlation
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import (
    PAIRS,
    ROOT,
    daily_close,
    load_m15,
    load_m5_bid,
)

OUT = ROOT / "artifacts/oanda_rule_based/cross_pair_gate"
BASE = "EUR_USD"
SPLITS = {
    "full": ("2015-04-01", "2026-09-04"),
    "discovery": ("2015-04-01", "2021-01-01"),
    "validation": ("2021-01-01", "2026-09-04"),
}


def _returns(series: pd.Series) -> pd.Series:
    return np.log(series).diff().dropna()


def _window(series: pd.Series, start: str, end: str) -> pd.Series:
    return series[(series.index >= pd.Timestamp(start, tz="UTC")) & (series.index < pd.Timestamp(end, tz="UTC"))]


def _corr(a: pd.Series, b: pd.Series) -> float:
    joined = pd.concat([a, b], axis=1, join="inner").dropna()
    if len(joined) < 30:
        return float("nan")
    return float(joined.iloc[:, 0].corr(joined.iloc[:, 1]))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    daily: dict[str, pd.Series] = {}
    m5_ret: dict[str, pd.Series] = {}
    for symbol in PAIRS:
        frame = load_m5_bid(symbol) if PAIRS[symbol]["m5_dirs"] else None
        if frame is not None and len(frame):
            daily[symbol] = _returns(daily_close(frame))
            m5_ret[symbol] = _returns(frame.close)
        else:
            m15 = load_m15(symbol)
            daily[symbol] = _returns(daily_close(m15))

    rows: list[dict] = []
    for symbol in PAIRS:
        if symbol == BASE:
            continue
        row: dict[str, object] = {"pair": symbol, "has_m5": bool(PAIRS[symbol]["m5_dirs"])}
        for name, (start, end) in SPLITS.items():
            row[f"daily_{name}"] = round(_corr(_window(daily[BASE], start, end), _window(daily[symbol], start, end)), 3)
            if symbol in m5_ret:
                row[f"m5_{name}"] = round(_corr(_window(m5_ret[BASE], start, end), _window(m5_ret[symbol], start, end)), 3)
            else:
                row[f"m5_{name}"] = None
        rows.append(row)

    table = pd.DataFrame(rows).sort_values("daily_full", key=lambda s: s.abs(), ascending=False)
    print("\n=== EUR/USD correlation (log returns) ===")
    print(table.to_string(index=False))

    # Lead-lag: corr(EUR/USD[t], pair[t-k]) at daily and 5-minute scale.
    leadlag: dict[str, dict] = {}
    for symbol in PAIRS:
        if symbol == BASE:
            continue
        entry: dict[str, object] = {}
        for scale, series_map, lags in (
            ("daily", daily, range(-5, 6)),
            ("m5", m5_ret, range(-6, 7)),
        ):
            if symbol not in series_map:
                continue
            base = _window(series_map[BASE], *SPLITS["full"])
            other = _window(series_map[symbol], *SPLITS["full"])
            joined = pd.concat([base.rename("b"), other.rename("o")], axis=1, join="inner").dropna()
            if len(joined) < 100:
                continue
            values = {}
            for k in lags:
                # k > 0: pair leads EUR/USD by k bars
                values[k] = round(float(joined["b"].corr(joined["o"].shift(k))), 4)
            entry[scale] = values
        leadlag[symbol] = entry

    print("\n=== EUR/USD lead-lag (positive k = pair leads EUR/USD) ===")
    for symbol, entry in leadlag.items():
        parts = []
        for scale in ("daily", "m5"):
            if scale in entry:
                vals = entry[scale]
                best_k = max(vals, key=lambda k: abs(vals[k]))
                parts.append(f"{scale}: best k={best_k:+d} r={vals[best_k]:+.3f} | k=0 r={vals.get(0, float('nan')):+.3f}")
        print(f"{symbol:<9} " + " || ".join(parts))

    payload = {
        "splits": SPLITS,
        "correlation": table.to_dict(orient="records"),
        "leadlag": leadlag,
    }
    (OUT / "correlation.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nwrote {OUT / 'correlation.json'}")


if __name__ == "__main__":
    main()
