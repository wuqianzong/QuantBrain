"""Development-only cross-sectional currency momentum for Profile 7."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from research.oanda_profile5.pipeline import rfc3339
from research.oanda_profile5.timeframe_sweep import aggregate
from research.oanda_profile7.backtest import (
    ADVERSE_FINANCING_RATE,
    SLIPPAGE_PIPS_PER_SIDE,
    SOURCES,
    _load,
    metrics,
)


OUTPUT = Path("artifacts/oanda_profile7/reports/development_xsmom.json")
START = pd.Timestamp("2015-01-01", tz="UTC")
END = pd.Timestamp("2021-01-01", tz="UTC")
HORIZONS = {"one_month": 120, "three_month": 360, "six_month": 720}
# True means buying the pair buys the named non-USD currency.
CURRENCY_MAP = {
    "EUR_USD": ("EUR", True), "GBP_USD": ("GBP", True),
    "AUD_USD": ("AUD", True), "NZD_USD": ("NZD", True),
    "USD_JPY": ("JPY", False), "USD_CAD": ("CAD", False),
    "USD_CHF": ("CHF", False),
}


def _market() -> tuple[pd.DatetimeIndex, dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    bids: dict[str, pd.DataFrame] = {}
    asks: dict[str, pd.DataFrame] = {}
    common: pd.DatetimeIndex | None = None
    for instrument, (root, _) in SOURCES.items():
        m15_bid, m15_ask = _load(root)
        bid, ask = aggregate(m15_bid, 240), aggregate(m15_ask, 240)
        aligned = bid.index.intersection(ask.index)
        bids[instrument], asks[instrument] = bid.loc[aligned], ask.loc[aligned]
        common = aligned if common is None else common.intersection(aligned)
    assert common is not None
    return common, {key: value.loc[common] for key, value in bids.items()}, {key: value.loc[common] for key, value in asks.items()}


def simulate(horizon: int) -> pd.DataFrame:
    common, bids, asks = _market()
    month = common.tz_localize(None).to_period("M")
    first_by_month = pd.Series(range(len(common)), index=common).groupby(month).first().tolist()
    decision_positions = [int(value) for value in first_by_month if START <= common[int(value)] <= END]
    active: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []

    def close_leg(instrument: str, timestamp: pd.Timestamp, index: int) -> None:
        leg = active.pop(instrument)
        side = int(leg["side"])
        raw_exit = float(bids[instrument].open.iloc[index] if side > 0 else asks[instrument].open.iloc[index])
        slippage = SLIPPAGE_PIPS_PER_SIDE * SOURCES[instrument][1]
        exit_price = raw_exit - side * slippage
        days = max((timestamp - leg["entry_time"]).total_seconds() / 86400.0, 0.0)
        price_return = side * (exit_price / leg["entry_price"] - 1.0)
        financing_return = days * ADVERSE_FINANCING_RATE / 365.0
        rows.append({
            "instrument": instrument, "currency": CURRENCY_MAP[instrument][0],
            "entry_time": leg["entry_time"], "exit_time": timestamp,
            "side": "BUY" if side > 0 else "SELL", "holding_days": days,
            "net_return": (price_return + financing_return) / 4.0,
        })

    for index in decision_positions:
        timestamp = common[index]
        if index <= horizon:
            continue
        desired: dict[str, int] = {}
        if timestamp < END:
            scores: list[tuple[float, str]] = []
            for instrument, (currency, pair_buys_currency) in CURRENCY_MAP.items():
                current = float(bids[instrument].close.iloc[index - 1])
                past = float(bids[instrument].close.iloc[index - 1 - horizon])
                currency_return = current / past - 1.0 if pair_buys_currency else past / current - 1.0
                scores.append((currency_return, instrument))
            scores.sort()
            for _, instrument in scores[:2]:
                desired[instrument] = -1 if CURRENCY_MAP[instrument][1] else 1
            for _, instrument in scores[-2:]:
                desired[instrument] = 1 if CURRENCY_MAP[instrument][1] else -1
        for instrument in list(active):
            if desired.get(instrument) != active[instrument]["side"]:
                close_leg(instrument, timestamp, index)
        for instrument, side in desired.items():
            if instrument in active:
                continue
            slippage = SLIPPAGE_PIPS_PER_SIDE * SOURCES[instrument][1]
            raw_entry = float(asks[instrument].open.iloc[index] if side > 0 else bids[instrument].open.iloc[index])
            active[instrument] = {
                "side": side, "entry_time": timestamp,
                "entry_price": raw_entry + side * slippage,
            }
    return pd.DataFrame(rows)


def result_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    renamed = frame.rename(columns={"net_return": "net_pnl_atr"})
    result = metrics(renamed)
    result["net_return"] = result.pop("net_atr")
    result["mean_leg_return"] = result.pop("mean_atr")
    result["median_leg_return"] = result.pop("median_atr")
    return result


def run(output: Path = OUTPUT) -> dict[str, Any]:
    candidates: dict[str, Any] = {}
    for name, horizon in HORIZONS.items():
        trades = simulate(horizon)
        candidates[name] = {
            "formation_h4_bars": horizon,
            "combined": result_metrics(trades),
            "by_instrument": {key: result_metrics(value) for key, value in trades.groupby("instrument")},
            "by_entry_year": {str(key): result_metrics(value) for key, value in trades.groupby(trades.entry_time.dt.year)},
        }
        value = candidates[name]["combined"]
        print(f"{name}: legs={value['trades']} PF={value['profit_factor']:.3f} portfolio_net={value['net_return']:.3%}")
    report = {
        "schema_version": 1, "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "DEVELOPMENT_ONLY_NO_DEPLOYMENT",
        "hypothesis": "Monthly long top-two and short bottom-two non-USD currencies ranked by own USD-value momentum.",
        "candidates": candidates,
        "selection_rule": "Advance only if PF >= 1.15, positive portfolio net return, and at least 5 of 6 entry years positive; otherwise reject the family.",
        "deployment_changed": False,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    run()
