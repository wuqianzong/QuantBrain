"""Compare Profile 5's RSI runner with the unchanged P1/P2 exit families.

The experiment reuses frozen Profile 5 H3 entries and replays the legacy
uptrend family for BUY positions and downtrend family for SELL positions on
real OANDA M5 bid/ask bars.  It is intentionally limited to datasets for which
M5 bars already exist; approximating the trade timeframe with M15 would change
the strategy being tested.

Run: python -m research.oanda_profile5.h3_rule_based_exit_comparison
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    SellProfitTrack,
    UptrendExitFamily,
)
from research.oanda_profile5.timeframe_sweep import _frame, aggregate
from research.oanda_rule_based.backtest import (
    HistoricalSnapshots,
    _h4_indices,
    _latest_closed,
    _prepare_scope,
    _scope_name,
)
from research.oanda_rule_based.exit_overlay_harness import DATASETS


ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "artifacts" / "oanda_profile5_h3_context_gate" / "panel"
OUT = ROOT / "artifacts" / "oanda_profile5_h3_rule_exit"
UNITS = 1_000.0
SLIPPAGE_PIPS_PER_SIDE = 0.1

PANEL_NAMES = {
    "eurusd_2020_2025": "EUR_USD",
    "eurusd_2015_2019": "EUR_USD",
    "gbpusd_2020_2025": "GBP_USD",
    "audusd_2020_2025": "AUD_USD",
}


@dataclass
class ActiveTrade:
    trade_id: int
    side: OrderSide
    entry_time: pd.Timestamp
    entry_h4_index: int
    entry_price: float
    initial_stop: float
    stop_loss: float
    take_profit: float
    atr_h3: float
    benchmark_rsi_atr: float
    track: SellProfitTrack = field(default_factory=SellProfitTrack)
    last_reason: str = "initial"
    decisions: int = 0


def _load_entries(dataset: str) -> pd.DataFrame:
    cfg = DATASETS[dataset]
    frame = pd.read_csv(PANEL / f"panel_{PANEL_NAMES[dataset]}.csv.gz")
    frame["decision_time"] = pd.to_datetime(frame.decision_time, utc=True)
    start, end = pd.Timestamp(cfg["start"], tz="UTC"), pd.Timestamp(cfg["end"], tz="UTC")
    frame = frame[(frame.decision_time >= start) & (frame.decision_time < end)].copy()
    frame = frame[frame.exit_type.ne("CENSORED")].sort_values("decision_time").reset_index(drop=True)
    frame["trade_id"] = range(len(frame))
    return frame


def _metrics(frame: pd.DataFrame, pnl_column: str) -> dict[str, Any]:
    if frame.empty:
        return {"trades": 0}
    pnl = frame[pnl_column].astype(float)
    gains, losses = float(pnl[pnl > 0].sum()), float(-pnl[pnl < 0].sum())
    equity = pnl.cumsum()
    drawdown = equity - equity.cummax()
    return {
        "trades": int(len(frame)),
        "win_rate": float((pnl > 0).mean()),
        "profit_factor": gains / losses if losses else 99.9,
        "net_atr": float(pnl.sum()),
        "mean_atr": float(pnl.mean()),
        "median_atr": float(pnl.median()),
        "maximum_drawdown_atr": float(-drawdown.min()),
    }


def simulate_dataset(dataset: str) -> pd.DataFrame:
    cfg = DATASETS[dataset]
    instrument = str(cfg["instrument"])
    entries = _load_entries(dataset)
    bid = _frame(cfg["m5"] / "m5_bid.csv.gz")
    ask = _frame(cfg["m5"] / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    missing_entry_times = entries.loc[~entries.decision_time.isin(common), "decision_time"]
    if not missing_entry_times.empty:
        print(
            f"{dataset}: excluding {len(missing_entry_times)} entries without an exact M5 opening bar: "
            + ", ".join(timestamp.isoformat() for timestamp in missing_entry_times),
            flush=True,
        )
        entries = entries[entries.decision_time.isin(common)].copy()
    m15 = _frame(cfg["m15"])
    m30 = aggregate(m15, 30)
    h4 = _frame(cfg["h4"])
    start = pd.Timestamp(cfg["start"], tz="UTC")
    end = pd.Timestamp(cfg["end"], tz="UTC")
    warmup = start - pd.Timedelta(days=400)
    bid, ask = bid[(bid.index >= warmup) & (bid.index < end)], ask[(ask.index >= warmup) & (ask.index < end)]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15, m30, h4 = (f[(f.index >= warmup) & (f.index < end)] for f in (m15, m30, h4))
    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15, "M15"),
        "M30": HistoricalSnapshots(m30, "M30"),
        "H4": HistoricalSnapshots(h4, "H4"),
    }
    _prepare_scope(series["M30"])
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    slip = SLIPPAGE_PIPS_PER_SIDE * 0.0001
    active: list[ActiveTrade] = []
    results: list[dict[str, Any]] = []
    by_time = {t: g for t, g in entries.groupby("decision_time", sort=False)}
    first = max(260, int(common.searchsorted(start, side="left")))

    def close(position: ActiveTrade, timestamp: pd.Timestamp, raw_price: float, reason: str) -> None:
        direction = 1.0 if position.side is OrderSide.BUY else -1.0
        gross_atr = direction * (raw_price - position.entry_price) / position.atr_h3
        cost_atr = gross_atr - 2.0 * slip / position.atr_h3
        results.append({
            "dataset": dataset,
            "instrument": instrument,
            "trade_id": position.trade_id,
            "side": position.side.value,
            "entry_time": position.entry_time,
            "exit_time": timestamp,
            "entry_price": position.entry_price,
            "exit_price": raw_price,
            "initial_stop": position.initial_stop,
            "final_stop": position.stop_loss,
            "gross_atr": gross_atr,
            "cost_atr": cost_atr,
            "benchmark_rsi_atr": position.benchmark_rsi_atr,
            "holding_hours": (timestamp - position.entry_time).total_seconds() / 3600.0,
            "exit_reason": reason,
            "family_decisions": position.decisions,
        })

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        if timestamp >= end:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        m30_index = _latest_closed(m30.index, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        if min(m15_index, m30_index, h4_index) < 259:
            continue

        new_entries = by_time.get(timestamp)
        if new_entries is not None:
            for row in new_entries.itertuples(index=False):
                side = OrderSide.BUY if row.side == "BUY" else OrderSide.SELL
                active.append(ActiveTrade(
                    int(row.trade_id), side, timestamp, current_h4,
                    float(row.entry_price), float(row.stop_loss), float(row.stop_loss),
                    math.inf if side is OrderSide.BUY else -math.inf,
                    float(row.barrier_atr_h3), float(row.pnl_gross_atr),
                ))
        if not active:
            continue

        scope_name = _scope_name(series["M30"], m30_index)
        snapshots = {
            "M5": series["M5"].snapshot(base_index),
            "M15": series["M15"].snapshot(m15_index),
            "H4": series["H4"].snapshot(h4_index),
        }
        if scope_name == "M30":
            snapshots["M30"] = series["M30"].snapshot(m30_index)
        context = ExitFamilyContext(snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"])
        bid_bar, ask_bar = bid.iloc[base_index], ask.iloc[base_index]
        survivors: list[ActiveTrade] = []

        for position in active:
            is_buy = position.side is OrderSide.BUY
            stop_hit = float(bid_bar.low) <= position.stop_loss if is_buy else float(ask_bar.high) >= position.stop_loss
            target_hit = float(bid_bar.high) >= position.take_profit if is_buy else float(ask_bar.low) <= position.take_profit
            if stop_hit:
                raw = min(float(bid_bar.open), position.stop_loss) if is_buy else max(float(ask_bar.open), position.stop_loss)
                close(position, timestamp, raw, f"protective_stop:{position.last_reason}")
                continue
            if target_hit:
                raw = max(float(bid_bar.open), position.take_profit) if is_buy else min(float(ask_bar.open), position.take_profit)
                close(position, timestamp, raw, "take_profit")
                continue

            executable = float(bid_bar.close if is_buy else ask_bar.close)
            direction = 1.0 if is_buy else -1.0
            profit = direction * (executable - position.entry_price) * UNITS
            managed = ManagedPosition(
                str(position.trade_id), instrument, position.side,
                73834 if is_buy else 63834,
                position.entry_price, float(bid_bar.close), profit,
                position.stop_loss, position.take_profit,
                max(0, current_h4 - position.entry_h4_index),
            )
            if is_buy:
                decision = up_exit.evaluate(managed, context)
            else:
                decision, position.track = down_exit.evaluate(managed, context, position.track)
            if decision is None:
                survivors.append(position)
                continue
            position.decisions += 1
            if decision.close_immediately:
                close(position, timestamp, executable, decision.reason)
                continue
            position.stop_loss = decision.stop_loss
            position.take_profit = decision.take_profit
            position.last_reason = decision.reason
            survivors.append(position)
        active = survivors

    if active:
        final_index = min(len(common) - 1, int(common.searchsorted(end, side="left") - 1))
        timestamp = common[final_index]
        for position in active:
            raw = float(bid.iloc[final_index].close if position.side is OrderSide.BUY else ask.iloc[final_index].close)
            close(position, timestamp, raw, "end_of_test")
    result = pd.DataFrame(results).sort_values("trade_id").reset_index(drop=True)
    if len(result) != len(entries):
        raise RuntimeError(f"{dataset}: expected {len(entries)} results, got {len(result)}")
    return result


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    requested = sys.argv[1:] or list(DATASETS)
    unknown = set(requested) - set(DATASETS)
    if unknown:
        raise SystemExit(f"unknown dataset(s): {', '.join(sorted(unknown))}")
    for dataset in requested:
        print(f"replaying {dataset} ...", flush=True)
        result = simulate_dataset(dataset)
        result.to_csv(OUT / f"trades_{dataset}.csv.gz", index=False, compression="gzip")
    all_results = []
    dataset_report = {}
    for dataset in DATASETS:
        path = OUT / f"trades_{dataset}.csv.gz"
        if not path.exists():
            raise RuntimeError(f"missing result {path}; run the full experiment first")
        result = pd.read_csv(path)
        all_results.append(result)
        dataset_report[dataset] = {
            "rule_exit_gross": _metrics(result, "gross_atr"),
            "rule_exit_after_slippage": _metrics(result, "cost_atr"),
            "current_rsi_gross": _metrics(result, "benchmark_rsi_atr"),
            "exit_reasons": result.exit_reason.value_counts().to_dict(),
        }
        print(dataset, dataset_report[dataset], flush=True)
    combined = pd.concat(all_results, ignore_index=True)
    combined.to_csv(OUT / "trades_all.csv.gz", index=False, compression="gzip")
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "question": "What happens when Profile 5 H3 entries use the P1/P2 rule-based exits?",
        "scope": "Exact replay where existing OANDA M5 bid/ask data is available",
        "assumptions": {
            "entries": "Frozen Profile 5 H3 Bollinger breakout entries; 1.5 H3 ATR initial stop",
            "buy_exit": "Unchanged 73834 uptrend exit family",
            "sell_exit": "Unchanged 63834 downtrend exit family",
            "decision_clock": "Every completed M5 bar with completed M15/M30/H4 context",
            "position_size": UNITS,
            "risk_multiplier": 1.0,
            "slippage_pips_per_side": SLIPPAGE_PIPS_PER_SIDE,
            "financing": "not included in either policy",
            "entries_evaluated_independently": True,
        },
        "combined": {
            "rule_exit_gross": _metrics(combined, "gross_atr"),
            "rule_exit_after_slippage": _metrics(combined, "cost_atr"),
            "current_rsi_gross": _metrics(combined, "benchmark_rsi_atr"),
            "exit_reasons": combined.exit_reason.value_counts().to_dict(),
            "by_side_rule_after_slippage": {
                side: _metrics(group, "cost_atr") for side, group in combined.groupby("side")
            },
            "by_side_current_rsi": {
                side: _metrics(group, "benchmark_rsi_atr") for side, group in combined.groupby("side")
            },
        },
        "datasets": dataset_report,
        "limitations": [
            "Only EUR/USD, GBP/USD and AUD/USD periods with existing M5 data are included.",
            "One AUD/USD entry at 2020-07-29T21:00:00Z was excluded because the M5 archive has no exact opening bar.",
            "The legacy families contain account-currency profit thresholds and fixed price offsets; results depend on 1,000-unit sizing.",
            "This is completed-bar OANDA replay, not MetaTrader tick/event parity.",
        ],
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
