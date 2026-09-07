"""Reproduce published FX-fixing reversals on OANDA development data."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from research.oanda_profile5.pipeline import rfc3339
from research.oanda_profile7.backtest import SLIPPAGE_PIPS_PER_SIDE, SOURCES, _load, metrics
from research.oanda_profile7.development_xsmom import CURRENCY_MAP


OUTPUT = Path("artifacts/oanda_profile7/reports/development_fix_reversal.json")
NEW_YORK = ZoneInfo("America/New_York")
TOKYO = ZoneInfo("Asia/Tokyo")
UTC = timezone.utc
START_DATE = date(2015, 1, 1)
END_DATE = date(2021, 1, 1)


def utc_timestamp(day: date, clock: time, zone: ZoneInfo) -> pd.Timestamp:
    return pd.Timestamp(datetime.combine(day, clock, zone).astimezone(UTC))


def _leg(
    instrument: str,
    foreign_direction: int,
    entry_time: pd.Timestamp,
    exit_time: pd.Timestamp,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    pip_size: float,
    label: str,
) -> dict[str, Any] | None:
    if entry_time not in bid.index or exit_time not in bid.index:
        return None
    pair_buys_foreign = CURRENCY_MAP[instrument][1]
    pair_side = foreign_direction if pair_buys_foreign else -foreign_direction
    slippage = SLIPPAGE_PIPS_PER_SIDE * pip_size
    raw_entry = float(ask.loc[entry_time, "open"] if pair_side > 0 else bid.loc[entry_time, "open"])
    raw_exit = float(bid.loc[exit_time, "open"] if pair_side > 0 else ask.loc[exit_time, "open"])
    entry = raw_entry + pair_side * slippage
    exit_price = raw_exit - pair_side * slippage
    midpoint_entry = (float(bid.loc[entry_time, "open"]) + float(ask.loc[entry_time, "open"])) / 2.0
    midpoint_exit = (float(bid.loc[exit_time, "open"]) + float(ask.loc[exit_time, "open"])) / 2.0
    gross_return = pair_side * (midpoint_exit / midpoint_entry - 1.0)
    return {
        "instrument": instrument,
        "currency": CURRENCY_MAP[instrument][0],
        "entry_time": entry_time,
        "exit_time": exit_time,
        "side": "BUY" if pair_side > 0 else "SELL",
        "window": label,
        "holding_days": (exit_time - entry_time).total_seconds() / 86400.0,
        "gross_mid_return": gross_return,
        "net_return": pair_side * (exit_price / entry - 1.0),
    }


def simulate() -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for instrument, (root, pip_size) in SOURCES.items():
        bid, ask = _load(root)
        midpoint = (bid.close + ask.close) / 2.0
        realized_volatility = midpoint.pct_change().pow(2).rolling(96).sum().pow(0.5).shift(1)
        high_volatility_threshold = (
            realized_volatility.rolling(96 * 60, min_periods=96 * 20).quantile(0.75).shift(1)
        )
        day = START_DATE
        while day < END_DATE:
            if day.weekday() < 5:
                # Published Europe reversal: short foreign currency 02:00-
                # 08:15 ET, then long it 11:00-17:00 ET.  The source reports
                # JPY as the sole post-London exception, so that leg is absent
                # by design rather than removed after inspection.
                pre = _leg(
                    instrument, -1,
                    utc_timestamp(day, time(2, 0), NEW_YORK),
                    utc_timestamp(day, time(8, 15), NEW_YORK),
                    bid, ask, pip_size, "pre_ecb",
                )
                if pre is not None:
                    pre["high_volatility"] = bool(
                        realized_volatility.get(pre["entry_time"], float("nan"))
                        >= high_volatility_threshold.get(pre["entry_time"], float("nan"))
                    )
                    rows.append(pre)
                if instrument != "USD_JPY":
                    post = _leg(
                        instrument, 1,
                        utc_timestamp(day, time(11, 0), NEW_YORK),
                        utc_timestamp(day, time(17, 0), NEW_YORK),
                        bid, ask, pip_size, "post_london",
                    )
                    if post is not None:
                        post["high_volatility"] = bool(
                            realized_volatility.get(post["entry_time"], float("nan"))
                            >= high_volatility_threshold.get(post["entry_time"], float("nan"))
                        )
                        rows.append(post)

                # Published Tokyo reversal.  A 09:55 JST fix cannot be
                # represented exactly by M15 candles; 10:00 JST is the first
                # executable bar after it.  The post window ends at 02:00 ET.
                next_day = day + timedelta(days=1)
                pre_tokyo = _leg(
                    instrument, -1,
                    utc_timestamp(day, time(17, 0), NEW_YORK),
                    utc_timestamp(next_day, time(10, 0), TOKYO),
                    bid, ask, pip_size, "pre_tokyo",
                )
                if pre_tokyo is not None:
                    pre_tokyo["high_volatility"] = bool(
                        realized_volatility.get(pre_tokyo["entry_time"], float("nan"))
                        >= high_volatility_threshold.get(pre_tokyo["entry_time"], float("nan"))
                    )
                    rows.append(pre_tokyo)
                post_tokyo = _leg(
                    instrument, 1,
                    utc_timestamp(next_day, time(10, 0), TOKYO),
                    utc_timestamp(next_day, time(2, 0), NEW_YORK),
                    bid, ask, pip_size, "post_tokyo",
                )
                if post_tokyo is not None:
                    post_tokyo["high_volatility"] = bool(
                        realized_volatility.get(post_tokyo["entry_time"], float("nan"))
                        >= high_volatility_threshold.get(post_tokyo["entry_time"], float("nan"))
                    )
                    rows.append(post_tokyo)
            day += timedelta(days=1)
    return pd.DataFrame(rows).sort_values(["entry_time", "instrument", "window"])


def result_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    renamed = frame.rename(columns={"net_return": "net_pnl_atr"})
    result = metrics(renamed)
    result["net_return"] = result.pop("net_atr")
    result["mean_return"] = result.pop("mean_atr")
    result["median_return"] = result.pop("median_atr")
    return result


def gross_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    return result_metrics(frame.drop(columns=["net_return"]).rename(columns={"gross_mid_return": "net_return"}))


def run(output: Path = OUTPUT) -> dict[str, Any]:
    trades = simulate()
    high_volatility = trades[trades.high_volatility]
    windows = {key: result_metrics(value) for key, value in trades.groupby("window")}
    by_year = {str(key): result_metrics(value) for key, value in trades.groupby(trades.entry_time.dt.year)}
    by_instrument = {key: result_metrics(value) for key, value in trades.groupby("instrument")}
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(UTC)),
        "status": "DEVELOPMENT_ONLY_NO_DEPLOYMENT",
        "source_hypothesis": "Krohn, Mueller and Whelan fixing-reversal windows, adapted from five-minute to first executable M15 timestamps.",
        "period": {"start": str(START_DATE), "end_exclusive": str(END_DATE)},
        "costs": {"spread": "full OANDA historical bid/ask", "slippage_pips_per_side": SLIPPAGE_PIPS_PER_SIDE},
        "combined": result_metrics(trades),
        "combined_gross_mid": gross_metrics(trades),
        "by_window": windows,
        "by_window_gross_mid": {key: gross_metrics(value) for key, value in trades.groupby("window")},
        "by_instrument": by_instrument,
        "by_year": by_year,
        "high_volatility_gate": {
            "definition": "trailing 24-hour M15 realized volatility at entry is at or above its causal trailing 60-day 75th percentile",
            "combined": result_metrics(high_volatility),
            "by_window": {key: result_metrics(value) for key, value in high_volatility.groupby("window")},
            "by_instrument": {key: result_metrics(value) for key, value in high_volatility.groupby("instrument")},
            "by_year": {str(key): result_metrics(value) for key, value in high_volatility.groupby(high_volatility.entry_time.dt.year)},
        },
        "selection_rule": "Advance only if combined PF >= 1.10, every included window PF > 1.0, at least 5 of 7 instruments PF > 1.0, and at least 5 of 6 calendar years net positive.",
        "deployment_changed": False,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    combined = report["combined"]
    print(f"combined: trades={combined['trades']} PF={combined['profit_factor']:.3f} net={combined['net_return']:.3%}")
    for name, value in windows.items():
        print(f"{name}: trades={value['trades']} PF={value['profit_factor']:.3f} net={value['net_return']:.3%}")
    return report


if __name__ == "__main__":
    run()
