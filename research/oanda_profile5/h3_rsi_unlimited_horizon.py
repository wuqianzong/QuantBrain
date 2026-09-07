"""Compare 48-H3-bar and data-unbounded horizons for the uncapped RSI runner."""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_pipeline import HORIZON_M15_BARS
from research.oanda_profile5.h3_rsi_exit import (
    RSI_PERIOD,
    RSI_WINDOW,
    _metrics,
    reject_rsi_strength,
)
from research.oanda_profile5.h3_rsi_profit_crossing import _directional_window
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_unlimited_horizon.json")
CHECKPOINT_STEP_ATR = 0.50
REFERENCE_LEVEL = 60.0
ALPHA = 0.05


def simulation_bar_count(start: int, data_length: int, maximum_bars: int | None) -> int:
    available = data_length - start
    return available if maximum_bars is None else min(available, maximum_bars)


def _simulate_trade(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    maximum_bars: int | None,
) -> dict[str, Any]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    next_checkpoint = 1
    last_close = float(trade.entry_price)
    bars = simulation_bar_count(start, len(bid), maximum_bars)

    for offset in range(bars):
        bid_bar, ask_bar = bid.iloc[start + offset], ask.iloc[start + offset]
        if is_buy:
            stop_hit = bid_bar.low <= trade.stop_loss
            executable_close = float(bid_bar.close)
        else:
            stop_hit = ask_bar.high >= trade.stop_loss
            executable_close = float(ask_bar.close)
        if stop_hit:
            return {
                "pnl_atr": -1.5,
                "exit_type": "STOP",
                "exit_m15_bar": offset + 1,
                "decision_checkpoint_atr": None,
            }

        last_close = executable_close
        progress = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
        reached = math.floor((progress + 1e-12) / CHECKPOINT_STEP_ATR)
        if reached >= next_checkpoint:
            next_checkpoint = reached + 1
            end = start + offset + 1
            values = rsi_values.iloc[end - RSI_WINDOW : end]
            if len(values) == RSI_WINDOW and values.notna().all():
                rejected, _, _ = reject_rsi_strength(
                    _directional_window(values, trade.side),
                    REFERENCE_LEVEL,
                    ALPHA,
                    "student_t",
                )
                if rejected:
                    return {
                        "pnl_atr": progress,
                        "exit_type": "RSI_EXIT",
                        "exit_m15_bar": offset + 1,
                        "decision_checkpoint_atr": reached * CHECKPOINT_STEP_ATR,
                    }

    progress = direction * (last_close - trade.entry_price) / trade.barrier_atr_h3
    return {
        "pnl_atr": progress,
        "exit_type": "TIMEOUT" if maximum_bars is not None else "CENSORED",
        "exit_m15_bar": bars,
        "decision_checkpoint_atr": None,
    }


def _run(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
    maximum_bars: int | None,
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(
            trade,
            positions[trade.decision_time],
            bid,
            ask,
            rsi_values,
            maximum_bars,
        )
        rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
    return pd.DataFrame(rows)


def _holding_summary(results: pd.DataFrame) -> dict[str, Any]:
    hours = results.exit_m15_bar * 0.25
    return {
        "trades": len(results),
        "median_hours": float(hours.median()),
        "p90_hours": float(hours.quantile(0.90)),
        "p95_hours": float(hours.quantile(0.95)),
        "p99_hours": float(hours.quantile(0.99)),
        "maximum_hours": float(hours.max()),
        "over_144_hours": int((hours > 144.0).sum()),
        "over_30_days": int((hours > 24.0 * 30.0).sum()),
    }


def _safe_metrics(results: pd.DataFrame) -> dict[str, Any] | None:
    return _metrics(results) if len(results) else None


def _period_report(results: pd.DataFrame, censored_are_realized: bool) -> dict[str, Any]:
    output = {}
    periods = {
        "all_2015_2026": results,
        "development_2015_2020": results[results.year <= 2020],
        "recent_2021_2026": results[results.year >= 2021],
    }
    for name, frame in periods.items():
        resolved = frame if censored_are_realized else frame[frame.exit_type != "CENSORED"]
        output[name] = {
            "metrics": _safe_metrics(resolved),
            "holding": _holding_summary(resolved),
            "censored_trades": int((frame.exit_type == "CENSORED").sum()),
        }
        if not censored_are_realized:
            output[name]["mark_to_market_including_censored"] = _safe_metrics(frame)
    return output


def _pnl_tail(results: pd.DataFrame) -> dict[str, Any]:
    resolved = results[results.exit_type != "CENSORED"]
    pnl = resolved.pnl_atr
    return {
        "p95_atr": float(pnl.quantile(0.95)),
        "p99_atr": float(pnl.quantile(0.99)),
        "maximum_atr": float(pnl.max()),
        "above_2_atr": int((pnl > 2.0).sum()),
        "above_5_atr": int((pnl > 5.0).sum()),
        "above_10_atr": int((pnl > 10.0).sum()),
    }


def _yearly_metrics(results: pd.DataFrame) -> dict[str, Any]:
    return {
        str(year): _metrics(group)
        for year, group in results.groupby("year", sort=True)
    }


def _extension_effect(capped: pd.DataFrame, unlimited: pd.DataFrame) -> dict[str, Any]:
    output = {}
    periods = {
        "all_2015_2026": capped.index,
        "development_2015_2020": capped.index[capped.year <= 2020],
        "recent_2021_2026": capped.index[capped.year >= 2021],
    }
    for name, period_index in periods.items():
        timed_out_index = period_index[capped.loc[period_index, "exit_type"] == "TIMEOUT"]
        before = capped.loc[timed_out_index]
        after = unlimited.loc[timed_out_index]
        output[name] = {
            "extended_trades": len(after),
            "pnl_at_144_hours_atr": float(before.pnl_atr.sum()),
            "final_unlimited_pnl_atr": float(after.pnl_atr.sum()),
            "incremental_pnl_atr": float((after.pnl_atr - before.pnl_atr).sum()),
            "final_exit_types": {
                str(exit_type): int(count)
                for exit_type, count in after.exit_type.value_counts().items()
            },
            "profitable_at_144_hours": int((before.pnl_atr > 0).sum()),
            "profitable_at_final_exit": int((after.pnl_atr > 0).sum()),
            "maximum_final_pnl_atr": float(after.pnl_atr.max()) if len(after) else None,
            "maximum_holding_hours": (
                float((after.exit_m15_bar * 0.25).max()) if len(after) else None
            ),
        }
    return output


def analyze(source: Path, dataset: Path, report_path: Path) -> dict[str, Any]:
    candidates = pd.read_csv(dataset)
    candidates["decision_time"] = pd.to_datetime(candidates.decision_time, utc=True)
    candidates["year"] = pd.to_datetime(candidates.signal_time, utc=True).dt.year
    bid = _frame(source / "raw" / "m15_bid.csv.gz")
    ask = _frame(source / "raw" / "m15_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    rsi_values = pd.Series(rsi(bid.close.to_list(), RSI_PERIOD), index=bid.index, dtype=float)
    positions = {timestamp: index for index, timestamp in enumerate(common)}

    capped = _run(
        candidates, bid, ask, rsi_values, positions, HORIZON_M15_BARS
    )
    unlimited = _run(candidates, bid, ask, rsi_values, positions, None)
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": {
            "take_profit": None,
            "stop_loss_atr": -1.5,
            "profit_checkpoints": "every newly reached +0.5 ATR executable close",
            "rsi_gate": "reject mean direction-aligned RSI >= 60 at nominal 5% Student-t",
            "capped_horizon": "48 H3 bars / 144 hours",
            "unlimited_horizon": "until RSI exit, stop, or historical data end",
        },
        "dataset": {
            "path": str(dataset),
            "sha256": sha256(dataset),
            "rows": len(candidates),
            "last_m15_bar": str(common[-1]),
        },
        "horizon_48_h3_bars": {
            "periods": _period_report(capped, censored_are_realized=True),
            "pnl_tail": _pnl_tail(capped),
            "yearly_metrics": _yearly_metrics(capped),
        },
        "unlimited_horizon": {
            "periods": _period_report(unlimited, censored_are_realized=False),
            "pnl_tail_resolved_only": _pnl_tail(unlimited),
            "yearly_metrics_resolved_only": _yearly_metrics(
                unlimited[unlimited.exit_type != "CENSORED"]
            ),
        },
        "effect_of_extending_48_bar_timeouts": _extension_effect(capped, unlimited),
        "limitations": [
            "Data-end positions are censored and excluded from realized metrics.",
            "Unlimited holding introduces financing and rollover costs not included here.",
            "Longer holding increases candidate overlap and portfolio exposure, also not modeled.",
            "The recent period has already been inspected in prior H3 studies.",
            "M15 data supports close checkpoints, not exact tick-level checkpoint decisions.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, results in (("48_h3_bars", capped), ("unlimited", unlimited)):
        resolved = results[results.exit_type != "CENSORED"]
        all_metrics = _metrics(resolved)
        recent_metrics = _metrics(resolved[resolved.year >= 2021])
        holding = _holding_summary(resolved)
        print(
            f"{name}: all PF={all_metrics['profit_factor']:.3f} "
            f"net={all_metrics['net_atr_units']:.1f}; recent PF={recent_metrics['profit_factor']:.3f} "
            f"net={recent_metrics['net_atr_units']:.1f}; p99 hold={holding['p99_hours']:.1f}h "
            f"censored={(results.exit_type == 'CENSORED').sum()}"
        )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    analyze(Path(args.source), Path(args.dataset), Path(args.report))


if __name__ == "__main__":
    main()
