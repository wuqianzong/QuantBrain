"""Compare the second-opinion (state-machine veto) design against the pure
rule-managed exit baseline on the identical 442-trade frozen cohort: overall
metrics, tail-robustness (PF after removing the 20 best trades), and
year-by-year stability including the untouched 2026 partial year.

Run: python -m research.oanda_rule_based.exit_second_opinion_analysis
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd

from research.oanda_rule_based.exit_regime_switch import ERAS, _load_cohort

OUT = Path("artifacts/oanda_rule_based_exit_switch")


def _metrics(values: pd.Series) -> dict[str, Any]:
    values = values.astype(float)
    if values.empty:
        return {"trades": 0}
    gains = float(values[values > 0].sum())
    losses = float(-values[values < 0].sum())
    equity = values.cumsum()
    drawdown = equity - equity.cummax()
    sd = float(values.std(ddof=1)) if len(values) > 1 else 0.0
    return {
        "trades": int(len(values)),
        "win_rate": float((values > 0).mean()),
        "profit_factor": gains / losses if losses else 99.9,
        "net_r": float(values.sum()),
        "sharpe": float(values.mean() / sd) if sd else 0.0,
        "max_dd_r": float(-drawdown.min()),
        "t_stat": float(values.mean() / sd * math.sqrt(len(values))) if sd else 0.0,
    }


def _pf_ex_top_n(values: pd.Series, n: int = 20) -> float:
    values = values.astype(float).sort_values(ascending=False)
    trimmed = values.iloc[n:]
    gains = float(trimmed[trimmed > 0].sum())
    losses = float(-trimmed[trimmed < 0].sum())
    return gains / losses if losses else 99.9


def _load_variant(name: str) -> pd.DataFrame:
    frame = pd.read_csv(OUT / f"trades_second_opinion{name}.csv.gz")
    frame["entry_time"] = pd.to_datetime(frame.entry_time, utc=True)
    frame["year"] = frame.entry_time.dt.year
    return frame


def main() -> None:
    cohorts = [
        _load_cohort(cfg["cohort"]).assign(era=name) for name, cfg in ERAS.items()
    ]
    baseline = pd.concat(cohorts, ignore_index=True)
    baseline["year"] = baseline.entry_time.dt.year

    variants = {"rsi_reclassify": _load_variant("")}
    always_path = OUT / "trades_second_opinion_always_reclassify.csv.gz"
    if always_path.exists():
        variants["always_reclassify"] = _load_variant("_always_reclassify")

    print(f"baseline trades: {len(baseline)}")
    for label, frame in variants.items():
        print(f"\n{label} exit reasons:\n", frame.exit_reason.value_counts().to_string())
        print(f"{label}: trades with >=1 reclassification: {(frame.reclassifications > 0).sum()} / {len(frame)}, "
              f"total reclassifications: {frame.reclassifications.sum()}, total non_trending_bars: {frame.non_trending_bars.sum()}")

    print("\n=== Overall ===")
    base_m = _metrics(baseline.net_r)
    base_m["pf_ex_top20"] = _pf_ex_top_n(baseline.net_r)
    print("pure_rule_exit:   ", base_m)
    variant_metrics = {}
    for label, frame in variants.items():
        m = _metrics(frame.switch_r)
        m["pf_ex_top20"] = _pf_ex_top_n(frame.switch_r)
        variant_metrics[label] = m
        print(f"{label:>12}:", m)

    print("\n=== Year by year (net_r sum / PF) ===")
    all_years = sorted(set(baseline.year).union(*[set(f.year) for f in variants.values()]))
    rows = []
    for year in all_years:
        row = {"year": year}
        b = baseline[baseline.year == year].net_r
        b_m = _metrics(b)
        row["n_base"], row["pf_base"], row["netr_base"] = (
            b_m.get("trades", 0),
            round(b_m.get("profit_factor", float("nan")), 3) if b_m.get("trades") else None,
            round(b_m.get("net_r", 0.0), 2),
        )
        for label, frame in variants.items():
            s = frame[frame.year == year].switch_r
            s_m = _metrics(s)
            row[f"pf_{label}"] = round(s_m.get("profit_factor", float("nan")), 3) if s_m.get("trades") else None
            row[f"netr_{label}"] = round(s_m.get("net_r", 0.0), 2)
        rows.append(row)
    year_frame = pd.DataFrame(rows)
    print(year_frame.to_string(index=False))


if __name__ == "__main__":
    main()
