"""Build the broker-native ground-truth dataset for OANDA Profile 5 H3."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import METATRADER_INDICATOR_CONTRACT, atr, bollinger_bands
from quantbrain.strategies.profile5 import (
    PROFILE5_BOLLINGER_DEVIATIONS,
    PROFILE5_BOLLINGER_PERIOD,
    PROFILE5_STOP_ATR_MULTIPLE,
    PROFILE5_TARGET_ATR_MULTIPLE,
    profile5_breakout_side,
)
from quantbrain.strategies.profile5_h3 import (
    PROFILE5_H3_CONTEXT_GRANULARITY,
    PROFILE5_H3_HORIZON_BARS,
    PROFILE5_H3_PRIMARY_GRANULARITY,
    PROFILE5_H3_SCHEMA,
    PROFILE5_H3_STRATEGY_ID,
)
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame, aggregate


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_OUTPUT = Path("artifacts/oanda_profile5_h3")
H3_MINUTES = 180
H12_MINUTES = 720
M15_MINUTES = 15
HORIZON_M15_BARS = PROFILE5_H3_HORIZON_BARS * H3_MINUTES // M15_MINUTES


def _write_frame(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.rename_axis("time").to_csv(path, compression="gzip")


def _label(
    side: OrderSide,
    stop_loss: float,
    take_profit: float,
    future_bid: pd.DataFrame,
    future_ask: pd.DataFrame,
) -> tuple[int, int | None, bool]:
    for offset in range(min(HORIZON_M15_BARS, len(future_bid), len(future_ask))):
        bid, ask = future_bid.iloc[offset], future_ask.iloc[offset]
        if side is OrderSide.BUY:
            stop_hit, target_hit = bid.low <= stop_loss, bid.high >= take_profit
        else:
            stop_hit, target_hit = ask.high >= stop_loss, ask.low <= take_profit
        if stop_hit or target_hit:
            return (0 if stop_hit else 1), offset + 1, bool(stop_hit and target_hit)
    return 0, None, False


def build(source: Path, output: Path, instrument: str) -> dict[str, Any]:
    source_bid = source / "raw" / "m15_bid.csv.gz"
    source_ask = source / "raw" / "m15_ask.csv.gz"
    m15_bid, m15_ask = _frame(source_bid), _frame(source_ask)
    m15_index = m15_bid.index.intersection(m15_ask.index)
    m15_bid, m15_ask = m15_bid.loc[m15_index], m15_ask.loc[m15_index]

    h3_bid, h3_ask = aggregate(m15_bid, H3_MINUTES), aggregate(m15_ask, H3_MINUTES)
    h3_index = h3_bid.index.intersection(h3_ask.index)
    h3_bid, h3_ask = h3_bid.loc[h3_index], h3_ask.loc[h3_index]
    h12_bid = aggregate(m15_bid, H12_MINUTES)
    derived = {
        "h3_bid": output / "raw" / "h3_bid.csv.gz",
        "h3_ask": output / "raw" / "h3_ask.csv.gz",
        "h12_bid": output / "raw" / "h12_bid.csv.gz",
    }
    _write_frame(derived["h3_bid"], h3_bid)
    _write_frame(derived["h3_ask"], h3_ask)
    _write_frame(derived["h12_bid"], h12_bid)

    atr_values = atr(h3_bid.high.tolist(), h3_bid.low.tolist(), h3_bid.close.tolist(), 14)
    upper, middle, lower = bollinger_bands(
        h3_bid.close.tolist(), PROFILE5_BOLLINGER_PERIOD, PROFILE5_BOLLINGER_DEVIATIONS
    )
    m15_positions = {timestamp: index for index, timestamp in enumerate(m15_index)}
    rows: list[dict[str, Any]] = []

    for index in range(100, len(h3_bid) - 1):
        if atr_values[index] is None or upper[index] is None or lower[index] is None:
            continue
        side = profile5_breakout_side(
            float(h3_bid.open.iloc[index]),
            float(h3_bid.close.iloc[index]),
            float(upper[index]),
            float(lower[index]),
        )
        if side is None:
            continue
        decision_time = h3_bid.index[index + 1]
        start = m15_positions.get(decision_time)
        if start is None or start + HORIZON_M15_BARS > len(m15_index):
            continue
        entry_price = (
            float(h3_ask.open.iloc[index + 1])
            if side is OrderSide.BUY
            else float(h3_bid.open.iloc[index + 1])
        )
        barrier_atr = float(atr_values[index])
        direction = 1.0 if side is OrderSide.BUY else -1.0
        signal_open = float(h3_bid.open.iloc[index])
        signal_high = float(h3_bid.high.iloc[index])
        signal_low = float(h3_bid.low.iloc[index])
        signal_close = float(h3_bid.close.iloc[index])
        signal_band = float(upper[index] if side is OrderSide.BUY else lower[index])
        breakout_atr = direction * (signal_close - signal_band) / barrier_atr
        candle_range = max(signal_high - signal_low, 1e-12)
        recent_atr = [float(value) for value in atr_values[max(0, index - 99) : index + 1] if value is not None]
        band_width = float(upper[index] - lower[index])
        previous_band_width = float(upper[index - 1] - lower[index - 1])
        recent_volume = h3_bid.volume.iloc[max(0, index - 19) : index + 1]
        path_10 = sum(
            abs(float(h3_bid.close.iloc[position] - h3_bid.close.iloc[position - 1]))
            for position in range(index - 9, index + 1)
        )
        stop_loss = entry_price - direction * PROFILE5_STOP_ATR_MULTIPLE * barrier_atr
        take_profit = entry_price + direction * PROFILE5_TARGET_ATR_MULTIPLE * barrier_atr
        label, resolution, ambiguous = _label(
            side,
            stop_loss,
            take_profit,
            m15_bid.iloc[start : start + HORIZON_M15_BARS],
            m15_ask.iloc[start : start + HORIZON_M15_BARS],
        )
        label_end_index = start + (resolution - 1 if resolution else HORIZON_M15_BARS - 1)
        rows.append(
            {
                "signal_time": h3_bid.index[index].isoformat(),
                "decision_time": decision_time.isoformat(),
                "label_end_time": m15_index[label_end_index].isoformat(),
                "side": side.value,
                "signal_open": signal_open,
                "signal_high": signal_high,
                "signal_low": signal_low,
                "signal_close": signal_close,
                "signal_band": signal_band,
                "breakout_atr": breakout_atr,
                "body_atr": abs(signal_close - signal_open) / barrier_atr,
                "range_atr": candle_range / barrier_atr,
                "directional_close_location": (
                    (signal_close - signal_low) / candle_range
                    if side is OrderSide.BUY
                    else (signal_high - signal_close) / candle_range
                ),
                "entry_gap_atr": direction * (entry_price - signal_close) / barrier_atr,
                "band_width_atr": band_width / barrier_atr,
                "band_expansion_atr": (band_width - previous_band_width) / barrier_atr,
                "directional_bb_mid_slope_3_atr": direction
                * float(middle[index] - middle[index - 3])
                / barrier_atr,
                "atr_percentile_100": sum(value <= barrier_atr for value in recent_atr)
                / len(recent_atr),
                "atr_ratio_3": barrier_atr
                / max(float(atr_values[index - 3]), 1e-12),
                "directional_return_3_atr": direction
                * float(signal_close - h3_bid.close.iloc[index - 3])
                / barrier_atr,
                "directional_return_8_atr": direction
                * float(signal_close - h3_bid.close.iloc[index - 8])
                / barrier_atr,
                "efficiency_10": abs(
                    signal_close - float(h3_bid.close.iloc[index - 10])
                )
                / max(path_10, 1e-12),
                "volume_ratio_20": float(h3_bid.volume.iloc[index])
                / max(float(recent_volume.median()), 1e-12),
                "entry_price": entry_price,
                "barrier_atr_h3": barrier_atr,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "LABEL": label,
                "resolution_m15_bars": resolution or "",
                "ambiguous_m15_bar": ambiguous,
            }
        )

    frame = pd.DataFrame(rows).sort_values("signal_time")
    dataset = output / "features" / "profile5_oanda_h3_candidates.csv.gz"
    dataset.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(dataset, index=False, compression="gzip")
    wins, trades = int(frame.LABEL.sum()), len(frame)
    losses = trades - wins
    dated = frame.assign(year=pd.to_datetime(frame.signal_time, utc=True).dt.year)
    yearly = []
    for year, group in dated.groupby("year"):
        year_wins, year_trades = int(group.LABEL.sum()), len(group)
        year_losses = year_trades - year_wins
        yearly.append(
            {
                "year": int(year),
                "trades": year_trades,
                "wins": year_wins,
                "win_rate": year_wins / year_trades,
                "implied_profit_factor": (
                    year_wins * PROFILE5_TARGET_ATR_MULTIPLE
                    / (year_losses * PROFILE5_STOP_ATR_MULTIPLE)
                    if year_losses
                    else 99.9
                ),
            }
        )
    report = {
        "schema_version": 2,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY_NO_MODEL",
        "broker": "OANDA",
        "instrument": instrument,
        "strategy_id": PROFILE5_H3_STRATEGY_ID,
        "strategy_schema": PROFILE5_H3_SCHEMA,
        "indicator_contract": METATRADER_INDICATOR_CONTRACT,
        "primary_granularity": PROFILE5_H3_PRIMARY_GRANULARITY,
        "context_granularity_reserved_for_feature_research": PROFILE5_H3_CONTEXT_GRANULARITY,
        "entry_rule": "fresh Bollinger 20/2 close breakout on a completed H3 bid candle",
        "candidate_diagnostics": [
            "breakout_atr",
            "body_atr",
            "range_atr",
            "directional_close_location",
            "entry_gap_atr",
            "band_width_atr",
            "band_expansion_atr",
            "directional_bb_mid_slope_3_atr",
            "atr_percentile_100",
            "atr_ratio_3",
            "directional_return_3_atr",
            "directional_return_8_atr",
            "efficiency_10",
            "volume_ratio_20",
        ],
        "execution": "next H3 open; BUY enters ASK/exits BID; SELL enters BID/exits ASK",
        "label": {
            "stop_atr_multiple": PROFILE5_STOP_ATR_MULTIPLE,
            "target_atr_multiple": PROFILE5_TARGET_ATR_MULTIPLE,
            "horizon_h3_bars": PROFILE5_H3_HORIZON_BARS,
            "horizon_hours": PROFILE5_H3_HORIZON_BARS * 3,
            "exit_resolution": "M15",
            "same_bar_policy": "STOP_FIRST",
        },
        "source": {
            "m15_bid": {"path": str(source_bid), "sha256": sha256(source_bid)},
            "m15_ask": {"path": str(source_ask), "sha256": sha256(source_ask)},
        },
        "derived": {
            name: {"path": str(path), "sha256": sha256(path)} for name, path in derived.items()
        },
        "dataset": {
            "path": str(dataset),
            "sha256": sha256(dataset),
            "rows": trades,
            "first_signal": frame.signal_time.iloc[0],
            "last_signal": frame.signal_time.iloc[-1],
        },
        "baseline": {
            "trades": trades,
            "wins": wins,
            "losses": losses,
            "win_rate": wins / trades,
            "implied_profit_factor": (
                wins * PROFILE5_TARGET_ATR_MULTIPLE
                / (losses * PROFILE5_STOP_ATR_MULTIPLE)
                if losses
                else 99.9
            ),
            "ambiguous_m15_bars": int(frame.ambiguous_m15_bar.sum()),
            "timeouts": int((frame.resolution_m15_bars == "").sum()),
            "yearly": yearly,
        },
        "promotion": {
            "model_connected": False,
            "runtime_enabled": False,
            "order_submission_enabled": False,
        },
    }
    report_path = output / "reports" / "dataset_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["baseline"], indent=2))
    print(f"Saved {dataset}")
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build",))
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--instrument", default="EUR_USD")
    args = parser.parse_args()
    build(Path(args.source), Path(args.output), args.instrument)


if __name__ == "__main__":
    main()
