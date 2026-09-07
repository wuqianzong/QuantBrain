"""Compare the ungated Profile 5 2-ATR trend hypothesis across timeframes."""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.brokers.oanda import OandaBroker
from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, bollinger_bands
from quantbrain.strategies.profile5 import profile5_breakout_side
from research.oanda_profile5.pipeline import (
    credentials,
    read_candles,
    rfc3339,
    sha256,
    utc,
    write_candles,
)


DEFAULT_ROOT = Path("artifacts/oanda_profile5")
TIMEFRAMES_MINUTES = {
    "M15": 15,
    "M30": 30,
    "H1": 60,
    "H2": 120,
    "H3": 180,
    "H4": 240,
    "H6": 360,
}
STOP_R = 1.5
TARGET_R = 2.0


def download_m15(root: Path, instrument: str, start: str, end: str) -> None:
    broker = OandaBroker(credentials())
    start_time, end_time = utc(start), utc(end)
    for name, price in (("m15_bid", "B"), ("m15_ask", "A")):
        by_time = {}
        cursor = start_time
        while cursor < end_time:
            boundary = min(cursor + timedelta(days=45), end_time)
            batch = broker.get_candles_between(
                instrument, "M15", rfc3339(cursor), rfc3339(boundary), price
            )
            for candle in batch:
                if candle.complete and start_time <= utc(candle.time) < end_time:
                    by_time[candle.time] = candle
            cursor = boundary
            time.sleep(0.05)
        candles = [by_time[key] for key in sorted(by_time, key=utc)]
        path = root / "raw" / f"{name}.csv.gz"
        write_candles(path, candles)
        print(f"{name}: {len(candles):,} candles -> {path}")


def _frame(path: Path) -> pd.DataFrame:
    candles = read_candles(path)
    return pd.DataFrame(
        {
            "time": pd.to_datetime([item.time for item in candles], utc=True),
            "open": [item.open for item in candles],
            "high": [item.high for item in candles],
            "low": [item.low for item in candles],
            "close": [item.close for item in candles],
            "volume": [item.volume for item in candles],
        }
    ).set_index("time")


def aggregate(source: pd.DataFrame, minutes: int) -> pd.DataFrame:
    if minutes == 15:
        return source.copy()
    rule = f"{minutes}min"
    values = source.resample(rule, origin="start_day", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    counts = source.close.resample(rule, origin="start_day", label="left", closed="left").count()
    return values[counts == minutes // 15].dropna()


def evaluate(
    m15_bid: pd.DataFrame,
    m15_ask: pd.DataFrame,
    timeframe: str,
    holding_policy: str,
    evaluation_start: pd.Timestamp | None = None,
) -> dict[str, Any]:
    minutes = TIMEFRAMES_MINUTES[timeframe]
    bid = aggregate(m15_bid, minutes)
    ask = aggregate(m15_ask, minutes)
    aligned = bid.index.intersection(ask.index)
    bid, ask = bid.loc[aligned], ask.loc[aligned]
    atr_values = atr(bid.high.tolist(), bid.low.tolist(), bid.close.tolist(), 14)
    upper, _, lower = bollinger_bands(bid.close.tolist(), 20, 2.0)
    base_bid_index = {timestamp: index for index, timestamp in enumerate(m15_bid.index)}
    base_ask_index = {timestamp: index for index, timestamp in enumerate(m15_ask.index)}
    if holding_policy.startswith("fixed-") and holding_policy.endswith("-hours"):
        horizon_hours = int(holding_policy.removeprefix("fixed-").removesuffix("-hours"))
        horizon_m15 = horizon_hours * 60 // 15
    elif holding_policy == "fixed-48-bars":
        horizon_m15 = 48 * minutes // 15
    else:
        raise ValueError(f"unsupported holding_policy: {holding_policy}")
    rows: list[dict[str, Any]] = []

    for index in range(100, len(bid) - 1):
        if evaluation_start is not None and bid.index[index] < evaluation_start:
            continue
        if atr_values[index] is None or upper[index] is None or lower[index] is None:
            continue
        side = profile5_breakout_side(
            float(bid.open.iloc[index]),
            float(bid.close.iloc[index]),
            float(upper[index]),
            float(lower[index]),
        )
        if side is None:
            continue
        is_buy = side is OrderSide.BUY
        entry_time = bid.index[index + 1]
        if entry_time not in base_bid_index or entry_time not in base_ask_index:
            continue
        direction = 1.0 if is_buy else -1.0
        entry = ask.open.iloc[index + 1] if is_buy else bid.open.iloc[index + 1]
        stop = entry - direction * STOP_R * float(atr_values[index])
        target = entry + direction * TARGET_R * float(atr_values[index])
        bid_start, ask_start = base_bid_index[entry_time], base_ask_index[entry_time]
        if bid_start + horizon_m15 > len(m15_bid) or ask_start + horizon_m15 > len(m15_ask):
            continue
        outcome, resolution, ambiguous = 0, None, False
        for offset in range(horizon_m15):
            if bid_start + offset >= len(m15_bid) or ask_start + offset >= len(m15_ask):
                break
            bid_bar = m15_bid.iloc[bid_start + offset]
            ask_bar = m15_ask.iloc[ask_start + offset]
            if is_buy:
                stop_hit, target_hit = bid_bar.low <= stop, bid_bar.high >= target
            else:
                stop_hit, target_hit = ask_bar.high >= stop, ask_bar.low <= target
            if stop_hit or target_hit:
                ambiguous = bool(stop_hit and target_hit)
                outcome = 0 if stop_hit else 1
                resolution = offset + 1
                break
        rows.append(
            {
                "signal_time": bid.index[index],
                "win": outcome,
                "resolution_m15_bars": resolution,
                "ambiguous": ambiguous,
            }
        )

    frame = pd.DataFrame(rows)
    wins, trades = int(frame.win.sum()), len(frame)
    losses = trades - wins
    yearly = []
    for year, group in frame.groupby(frame.signal_time.dt.year):
        year_wins, year_trades = int(group.win.sum()), len(group)
        year_losses = year_trades - year_wins
        yearly.append(
            {
                "year": int(year),
                "trades": year_trades,
                "win_rate": year_wins / year_trades,
                "profit_factor": year_wins * TARGET_R / (year_losses * STOP_R) if year_losses else 99.9,
                "net_atr_units": year_wins * TARGET_R - year_losses * STOP_R,
            }
        )
    return {
        "timeframe": timeframe,
        "timeframe_minutes": minutes,
        "holding_policy": holding_policy,
        "horizon_m15_bars": horizon_m15,
        "trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": wins / trades,
        "profit_factor": wins * TARGET_R / (losses * STOP_R) if losses else 99.9,
        "net_atr_units": wins * TARGET_R - losses * STOP_R,
        "ambiguous_m15_bars": int(frame.ambiguous.sum()),
        "timeouts": int(frame.resolution_m15_bars.isna().sum()),
        "yearly": yearly,
    }


def sweep(root: Path) -> None:
    bid_path, ask_path = root / "raw" / "m15_bid.csv.gz", root / "raw" / "m15_ask.csv.gz"
    bid, ask = _frame(bid_path), _frame(ask_path)
    # Give every candidate the same calendar start after the slowest timeframe
    # has accumulated the strategy's 100-bar warm-up.
    slowest_common = aggregate(bid, max(TIMEFRAMES_MINUTES.values()))
    evaluation_start = slowest_common.index[100]
    results = []
    for timeframe in TIMEFRAMES_MINUTES:
        for holding_policy in ("fixed-48-hours", "fixed-48-bars"):
            if timeframe == "H1" and holding_policy == "fixed-48-bars":
                continue
            result = evaluate(bid, ask, timeframe, holding_policy, evaluation_start)
            results.append(result)
            print(
                f"{timeframe} {holding_policy}: trades={result['trades']} "
                f"win={result['win_rate']:.2%} PF={result['profit_factor']:.3f} "
                f"net={result['net_atr_units']:.1f}"
            )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "strategy": "ungated Profile 5 Bollinger 20/2 breakout",
        "risk": {"stop_atr": STOP_R, "target_atr": TARGET_R},
        "execution": "next signal-timeframe open; buy ask/sell bid; M15 bid/ask exits; stop-first ambiguity",
        "evaluation_start": evaluation_start.isoformat(),
        "raw_data": {
            "bid": {"path": str(bid_path), "sha256": sha256(bid_path), "rows": len(bid)},
            "ask": {"path": str(ask_path), "sha256": sha256(ask_path), "rows": len(ask)},
        },
        "results": sorted(results, key=lambda item: item["profit_factor"], reverse=True),
    }
    path = root / "reports" / "timeframe_sweep.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("download", "sweep", "all"))
    parser.add_argument("--instrument", default="EUR_USD")
    parser.add_argument("--output", default=str(DEFAULT_ROOT))
    parser.add_argument("--start", default="2015-01-01T00:00:00Z")
    parser.add_argument("--end", default="2026-09-06T00:00:00Z")
    args = parser.parse_args()
    root = Path(args.output)
    if args.command in {"download", "all"}:
        download_m15(root, args.instrument, args.start, args.end)
    if args.command in {"sweep", "all"}:
        sweep(root)


if __name__ == "__main__":
    main()
