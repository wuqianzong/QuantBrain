"""Compare P5 RSI-mean checkpoint intervals and an every-M15-bar schedule.

The latest 30 completed M15 RSI(14) observations, null mean 60, one-sided 5%
Student/HAC rule, H3 entries, and 1.5-ATR stop remain fixed.  Stop execution
has priority over a close-based RSI decision in the same M15 candle.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_context_gate_experiment import MODERN, PRE, metrics
from research.oanda_profile5.h3_context_gate_panel import INSTRUMENTS
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay
from research.oanda_profile5.timeframe_sweep import _frame


ROOT = Path(__file__).resolve().parents[2]
REPORT = (
    ROOT
    / "artifacts"
    / "oanda_profile5_h3_context_gate"
    / "reports"
    / "rsi_checkpoint_schedule.json"
)
INTERVALS = (0.5, 1.0, 1.5)
WINDOW = 30
REFERENCE_LEVEL = 60.0
HAC_LAGS = 3
T_CRITICAL = 1.6991270265334972


def _periods(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {
        "development_2015_2020": frame[(frame.era == "modern") & (frame.year <= 2020)],
        "recent_2021_2026": frame[(frame.era == "modern") & (frame.year >= 2021)],
        "modern_2015_2026": frame[frame.era == "modern"],
        "pre2015_holdout": frame[frame.era == "pre2015"],
    }


def _summaries(frame: pd.DataFrame, column: str) -> dict[str, dict]:
    result = {name: metrics(group, column) for name, group in _periods(frame).items()}
    result["by_panel"] = {
        name: metrics(group, column) for name, group in frame.groupby("panel_name")
    }
    return result


def _paired_effect(compared: pd.Series, baseline: pd.Series) -> dict[str, float | int]:
    difference = compared.to_numpy(float) - baseline.to_numpy(float)
    standard_deviation = float(difference.std(ddof=1))
    return {
        "trades": int(len(difference)),
        "changed_trades": int((np.abs(difference) > 1e-12).sum()),
        "mean_atr": float(difference.mean()),
        "net_atr": float(difference.sum()),
        "t_statistic": (
            float(difference.mean() / standard_deviation * math.sqrt(len(difference)))
            if standard_deviation > 0
            else 0.0
        ),
    }


def _paired_by_period(compared: pd.DataFrame, baseline: pd.DataFrame, column: str) -> dict:
    joined = baseline[["trade_id", "era", "year", "pnl_cp_0_5_cost"]].rename(
        columns={"pnl_cp_0_5_cost": "baseline"}
    ).merge(
        compared[["trade_id", column]].rename(columns={column: "compared"}),
        on="trade_id",
        validate="one_to_one",
    )
    result = {
        name: _paired_effect(group.compared, group.baseline)
        for name, group in _periods(joined).items()
    }
    result["all_panels"] = _paired_effect(joined.compared, joined.baseline)
    return result


def _checkpoint_flag(rungs: pd.DataFrame, interval: float) -> pd.Series:
    """Mark the first recorded crossing of each interval for every trade."""

    bucket = np.floor((rungs.progress.to_numpy(float) + 1e-12) / interval).astype(int)
    values = pd.Series(bucket, index=rungs.index)
    previous_maximum = values.groupby(rungs.trade_id).cummax().groupby(rungs.trade_id).shift(1).fillna(0)
    newly_crossed = (values >= 1) & (values > previous_maximum)
    return newly_crossed & (rungs.rsi_rejected == 1)


def _rolling_rejections(close: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized latest-30 HAC/Student rejection arrays for long and short."""

    raw_rsi = np.asarray(
        [np.nan if value is None else value for value in rsi(close.tolist(), 14)],
        dtype=float,
    )
    long_reject = np.zeros(len(raw_rsi), dtype=bool)
    short_reject = np.zeros(len(raw_rsi), dtype=bool)
    windows = sliding_window_view(raw_rsi, WINDOW)
    valid = ~np.isnan(windows).any(axis=1)
    valid_windows = windows[valid]
    means = valid_windows.mean(axis=1)
    centered = valid_windows - means[:, None]
    long_run_variance = np.mean(centered * centered, axis=1)
    for lag in range(1, HAC_LAGS + 1):
        weight = 1.0 - lag / (HAC_LAGS + 1.0)
        covariance = np.sum(centered[:, lag:] * centered[:, :-lag], axis=1) / WINDOW
        long_run_variance += 2.0 * weight * covariance
    errors = np.sqrt(np.maximum(long_run_variance, 1e-12) / WINDOW)
    target_indices = np.flatnonzero(valid) + WINDOW - 1
    long_reject[target_indices] = means + T_CRITICAL * errors < REFERENCE_LEVEL
    short_reject[target_indices] = 100.0 - means + T_CRITICAL * errors < REFERENCE_LEVEL
    return long_reject, short_reject


def _every_bar_output(trades: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict] = []
    for name in MODERN + PRE:
        selected = trades[trades.trade_id.str.startswith(f"{name}|")].copy()
        selected["decision_time"] = pd.to_datetime(selected.decision_time, utc=True)
        m15_bid = _frame(ROOT / INSTRUMENTS[name][0] / "raw" / "m15_bid.csv.gz")
        m15_ask = _frame(ROOT / INSTRUMENTS[name][0] / "raw" / "m15_ask.csv.gz")
        common = m15_bid.index.intersection(m15_ask.index)
        m15_bid, m15_ask = m15_bid.loc[common], m15_ask.loc[common]
        positions = {timestamp: position for position, timestamp in enumerate(common)}
        long_reject, short_reject = _rolling_rejections(m15_bid.close.to_numpy(float))
        bid_low = m15_bid.low.to_numpy(float)
        bid_close = m15_bid.close.to_numpy(float)
        ask_high = m15_ask.high.to_numpy(float)
        ask_close = m15_ask.close.to_numpy(float)

        for trade in selected.itertuples(index=False):
            start = positions[trade.decision_time]
            is_buy = trade.side == "BUY"
            stop_hits = (
                bid_low[start:] <= trade.stop_loss
                if is_buy
                else ask_high[start:] >= trade.stop_loss
            )
            stop_offsets = np.flatnonzero(stop_hits)
            stop_offset = int(stop_offsets[0]) if len(stop_offsets) else len(common) - start
            rejects = long_reject if is_buy else short_reject
            rejection_offsets = np.flatnonzero(rejects[start : start + stop_offset])
            if len(rejection_offsets):
                offset = int(rejection_offsets[0])
                executable = bid_close[start + offset] if is_buy else ask_close[start + offset]
                direction = 1.0 if is_buy else -1.0
                pnl = direction * (executable - trade.entry_price) / trade.barrier_atr_h3
                exit_type = "RSI_EXIT"
                exit_bar = offset + 1
            else:
                pnl = -1.5
                exit_type = "STOP"
                exit_bar = stop_offset + 1
            rows.append(
                {
                    "trade_id": trade.trade_id,
                    "instrument": trade.instrument,
                    "era": trade.era,
                    "year": trade.year,
                    "panel_name": name,
                    "pnl_every_bar": pnl,
                    "exit_type_every_bar": exit_type,
                    "exit_m15_bar_every_bar": exit_bar,
                    "cost_delta": trade.pnl_cost_atr - trade.pnl_gross_atr,
                }
            )
        print(f"prepared every-bar outcomes for {name}: {len(selected):,} trades", flush=True)
    output = pd.DataFrame(rows)
    output["pnl_every_bar_cost"] = output.pnl_every_bar + output.cost_delta
    return output.sort_values("trade_id")


def main() -> None:
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)].copy()
    outputs: dict[str, pd.DataFrame] = {}
    policies: dict[str, dict] = {}

    for interval in INTERVALS:
        label = f"cp_{interval:.1f}".replace(".", "_")
        flag = _checkpoint_flag(rungs, interval)
        output = replay(rungs, trades, flag, label)
        output["panel_name"] = output.trade_id.str.split("|", n=1).str[0]
        output = output.sort_values("trade_id")
        outputs[label] = output
        first_exit = (
            rungs.assign(exit_flag=flag)
            .loc[lambda frame: frame.exit_flag]
            .sort_values(["trade_id", "rung"])
            .drop_duplicates("trade_id")
        )
        policies[label] = {
            "interval_atr": interval,
            "summaries": _summaries(output, f"pnl_{label}_cost"),
            "exited_trades": int(first_exit.trade_id.nunique()),
            "exit_rate": float(first_exit.trade_id.nunique() / len(trades)),
            "mean_exit_rung_atr": float(first_exit.progress.mean()),
            "median_exit_bar_m15": float(first_exit.bars.median()),
        }

    every_bar = _every_bar_output(trades)
    outputs["every_bar"] = every_bar
    exited = every_bar.exit_type_every_bar == "RSI_EXIT"
    policies["every_bar"] = {
        "interval_atr": None,
        "summaries": _summaries(every_bar, "pnl_every_bar_cost"),
        "exited_trades": int(exited.sum()),
        "exit_rate": float(exited.mean()),
        "mean_exit_progress_atr": float(every_bar.loc[exited, "pnl_every_bar"].mean()),
        "median_exit_bar_m15": float(every_bar.loc[exited, "exit_m15_bar_every_bar"].median()),
    }

    baseline = outputs["cp_0_5"]
    for label in ("cp_1_0", "cp_1_5", "every_bar"):
        column = f"pnl_{label}_cost"
        policies[label]["paired_vs_cp_0_5"] = _paired_by_period(
            outputs[label], baseline, column
        )

    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "entry": "frozen Profile 5 H3 breakout",
            "stop_atr": 1.5,
            "indicator": "latest 30 completed M15 directional RSI(14) observations",
            "test": "mean + one-sided 5% Student/HAC margin below 60",
            "schedules": "new +0.5/+1.0/+1.5 ATR interval, or every completed M15 bar",
            "execution": "broker stop before same-bar close-based RSI decision",
            "costs": "embedded bid/ask spread plus frozen per-trade slippage/financing proxy",
        },
        "policies": policies,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for label, policy in policies.items():
        print(f"\n{label}")
        for period, value in policy["summaries"].items():
            if period == "by_panel":
                continue
            print(
                f"  {period}: PF={value['pf']:.3f} mean={value['mean']:+.3f} "
                f"net={value['net']:+.1f} DD={value['max_dd']:.1f}"
            )
    print(f"\nsaved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
