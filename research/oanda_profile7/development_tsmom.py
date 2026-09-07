"""Bounded development comparison of three Profile 7 time-series momentum speeds."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.domain import OrderSide
from research.oanda_profile5.pipeline import rfc3339
from research.oanda_profile5.timeframe_sweep import aggregate
from research.oanda_profile7.backtest import (
    ADVERSE_FINANCING_RATE,
    SLIPPAGE_PIPS_PER_SIDE,
    SOURCES,
    _load,
    metrics,
)


OUTPUT = Path("artifacts/oanda_profile7/reports/development_tsmom.json")
# Six complete H4 bars approximate one FX trading day.  These are fixed,
# coarse economic alternatives rather than an optimizer grid.
HORIZON_FAMILIES = {
    "fast_2w_1m_3m": (60, 120, 360),
    "balanced_1m_2m_4m": (120, 240, 480),
    "slow_1m_3m_6m": (120, 360, 720),
}
DEVELOPMENT_START = pd.Timestamp("2015-01-01", tz="UTC")
DEVELOPMENT_END = pd.Timestamp("2021-01-01", tz="UTC")


def majority_direction(closes: pd.Series, horizons: tuple[int, int, int]) -> pd.Series:
    votes = sum((closes / closes.shift(period) - 1.0).apply(lambda value: 1 if value > 0 else (-1 if value < 0 else 0)) for period in horizons)
    return votes.apply(lambda value: 1 if value > 0 else -1)


def simulate_regime(
    instrument: str,
    root: Path,
    pip_size: float,
    horizons: tuple[int, int, int],
    start: pd.Timestamp = DEVELOPMENT_START,
    end: pd.Timestamp = DEVELOPMENT_END,
    rebalance: str = "every_h4",
) -> pd.DataFrame:
    m15_bid, m15_ask = _load(root)
    bid, ask = aggregate(m15_bid, 240), aggregate(m15_ask, 240)
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    direction = majority_direction(bid.close, horizons)
    direction.iloc[: max(horizons)] = 0
    if rebalance != "every_h4":
        sampled = pd.Series(float("nan"), index=direction.index)
        if rebalance == "weekly":
            keys = direction.index.to_period("W")
        elif rebalance == "monthly":
            keys = direction.index.to_period("M")
        else:
            raise ValueError(f"unsupported rebalance cadence: {rebalance}")
        first_positions = pd.Series(range(len(direction)), index=direction.index).groupby(keys).first()
        for position in first_positions:
            sampled.iloc[int(position)] = direction.iloc[int(position)]
        direction = sampled.ffill().fillna(0).astype(int)
    # A completed H4 signal is executable only at the next H4 open.
    execution_direction = direction.shift(1).fillna(0).astype(int)
    slippage = SLIPPAGE_PIPS_PER_SIDE * pip_size
    rows: list[dict[str, Any]] = []
    active_direction = 0
    entry_time: pd.Timestamp | None = None
    entry_price = 0.0
    entry_volatility = 0.0
    returns = bid.close.pct_change()
    rolling_volatility = returns.rolling(120).std()

    for index, timestamp in enumerate(common):
        if timestamp < start:
            continue
        desired = int(execution_direction.iloc[index]) if timestamp < end else 0
        if desired == active_direction:
            if timestamp >= end and active_direction == 0:
                break
            continue
        if active_direction and entry_time is not None:
            is_buy = active_direction > 0
            raw_exit = float(bid.open.iloc[index] if is_buy else ask.open.iloc[index])
            exit_price = raw_exit - active_direction * slippage
            days = max((timestamp - entry_time).total_seconds() / 86400.0, 0.0)
            # Normalize by entry price so instruments are comparable; this is
            # the return unit used for the continuous volatility-scaled family.
            price_return = active_direction * (exit_price / entry_price - 1.0)
            financing_return = days * ADVERSE_FINANCING_RATE / 365.0
            rows.append({
                "instrument": instrument,
                "entry_time": entry_time,
                "exit_time": timestamp,
                "side": OrderSide.BUY.value if is_buy else OrderSide.SELL.value,
                "holding_days": days,
                "entry_volatility_h4": entry_volatility,
                "net_return": price_return + financing_return,
            })
        active_direction = desired
        if desired:
            raw_entry = float(ask.open.iloc[index] if desired > 0 else bid.open.iloc[index])
            entry_price = raw_entry + desired * slippage
            entry_time = timestamp
            value = rolling_volatility.iloc[index - 1] if index else float("nan")
            entry_volatility = float(value) if pd.notna(value) else 0.0
        else:
            entry_time = None
        if timestamp >= end:
            break
    return pd.DataFrame(rows)


def run_cadence_correction(output: Path = Path("artifacts/oanda_profile7/reports/development_tsmom_cadence.json")) -> dict[str, Any]:
    candidates = {
        "slow_majority_weekly": ((120, 360, 720), "weekly"),
        "slow_majority_monthly": ((120, 360, 720), "monthly"),
        "classic_12m_monthly": ((1440, 1440, 1440), "monthly"),
    }
    results: dict[str, Any] = {}
    for name, (horizons, cadence) in candidates.items():
        frames = [
            simulate_regime(instrument, root, pip, horizons, rebalance=cadence)
            for instrument, (root, pip) in SOURCES.items()
        ]
        combined = pd.concat(frames, ignore_index=True)
        results[name] = {
            "h4_return_horizons": list(horizons),
            "rebalance": cadence,
            "combined": return_metrics(combined),
            "by_instrument": {key: return_metrics(value) for key, value in combined.groupby("instrument")},
            "by_year": {str(key): return_metrics(value) for key, value in combined.groupby(combined.entry_time.dt.year)},
        }
        value = results[name]["combined"]
        print(f"{name}: trades={value['trades']} PF={value['profit_factor']:.3f} net={value['net_return']:.4%}")
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "DEVELOPMENT_ONLY_NO_DEPLOYMENT",
        "reason": "Bounded correction because every-H4 refresh made a nominal month-scale signal turn over every 6-9 days.",
        "candidates": results,
        "selection_rule": "A candidate may advance only with combined PF >= 1.15, positive results in at least 5 of 7 markets and 5 of 6 entry years; otherwise reject Profile 7 time-series momentum.",
        "deployment_changed": False,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def return_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    renamed = frame.rename(columns={"net_return": "net_pnl_atr"})
    result = metrics(renamed)
    result["net_return"] = result.pop("net_atr")
    result["mean_return"] = result.pop("mean_atr")
    result["median_return"] = result.pop("median_atr")
    return result


def run(output: Path = OUTPUT) -> dict[str, Any]:
    families: dict[str, Any] = {}
    for family, horizons in HORIZON_FAMILIES.items():
        frames = [simulate_regime(name, root, pip, horizons) for name, (root, pip) in SOURCES.items()]
        combined = pd.concat(frames, ignore_index=True)
        families[family] = {
            "h4_return_horizons": list(horizons),
            "combined": return_metrics(combined),
            "by_instrument": {name: return_metrics(group) for name, group in combined.groupby("instrument")},
            "by_year": {str(year): return_metrics(group) for year, group in combined.groupby(combined.entry_time.dt.year)},
        }
        value = families[family]["combined"]
        print(f"{family}: trades={value['trades']} PF={value['profit_factor']:.3f} net={value['net_return']:.4%}")
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "DEVELOPMENT_ONLY_NO_DEPLOYMENT",
        "period": {"start": str(DEVELOPMENT_START), "end_exclusive": str(DEVELOPMENT_END)},
        "costs": {"spread": "embedded bid/ask", "slippage_pips_per_side": SLIPPAGE_PIPS_PER_SIDE, "adverse_annual_financing_rate": ADVERSE_FINANCING_RATE},
        "families": families,
        "selection_rule": "A family may advance only with combined PF >= 1.15, positive results in at least 5 of 7 markets and 5 of 6 entry years; otherwise reject the family.",
        "deployment_changed": False,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    run_cadence_correction()
