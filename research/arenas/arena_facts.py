"""Measured facts for the arena model (read-only).

For every OANDA instrument on the practice account:
* group (the arena it belongs to), type, margin rate, history start;
* costs: a live bid/ask snapshot (normal-hours spread when the market is
  open), the median D1-close spread (taken at the rollover, so conservative),
  and the financing markup = -(longRate + shortRate) / 2 (the part of
  financing that does not depend on direction);
* movement, 2021-01-01 to 2026-09-05: daily volatility, median daily range,
  and tail behaviour (share of days beyond 5 sigma, worst day in sigma);
* cost to move: spread plus 7 calendar days of financing markup, divided by
  the typical 5-day move (daily volatility x sqrt(5)), for a one-week hold.
Per group: medians, and the effective number of independent instruments from
the eigenvalues of the 2015-2026 daily-return correlation matrix.

Run: set -a; source .env; set +a
     python -m research.arenas.arena_facts
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
UNIVERSE = ROOT / "artifacts" / "oanda_universe_d1"
OUT = ROOT / "artifacts" / "arenas"
RECENT = ("2021-01-01", "2026-09-06")
CORR_FROM = "2015-01-01"

MAJORS = {"EUR_USD", "GBP_USD", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF", "USD_JPY"}
G10 = {"USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "NOK", "SEK"}
PEGGED = {"USD_HKD", "EUR_DKK", "USD_DKK", "AUD_HKD", "CAD_HKD", "CHF_HKD", "EUR_HKD", "GBP_HKD", "NZD_HKD", "HKD_JPY"}
GROUPS = {
    "metals_core": {"XAU_USD", "XAG_USD"},
    "metals_industrial_pgm": {"XPT_USD", "XPD_USD", "XCU_USD"},
    "energy": {"WTICO_USD", "BCO_USD", "NATGAS_USD"},
    "agriculture": {"CORN_USD", "WHEAT_USD", "SOYBN_USD", "SUGAR_USD"},
    "indices_major": {"SPX500_USD", "NAS100_USD", "US30_USD", "DE30_EUR", "UK100_GBP", "JP225_USD", "EU50_EUR"},
    "indices_other": {"US2000_USD", "AU200_AUD", "CH20_CHF", "FR40_EUR", "NL25_EUR", "ESPIX_EUR", "SG30_SGD",
                      "HK33_HKD", "CHINAH_HKD", "CN50_USD", "JP225Y_JPY"},
    "bonds": {"USB02Y_USD", "USB05Y_USD", "USB10Y_USD", "USB30Y_USD", "DE10YB_EUR", "UK10YB_GBP"},
    "crypto": {"BTC_USD", "ETH_USD", "LTC_USD", "BCH_USD"},
}


def group_of(name: str) -> str:
    for group, members in GROUPS.items():
        if name in members:
            return group
    if name.startswith(("XAU_", "XAG_")):
        return "metals_crosses"
    if name in MAJORS:
        return "fx_majors"
    if name in PEGGED:
        return "fx_pegged"
    base, quote = name.split("_")
    return "fx_g10_crosses" if base in G10 and quote in G10 else "fx_exotics"


def d1(name: str) -> pd.DataFrame:
    b = pd.read_csv(UNIVERSE / "raw" / f"{name}_d1_bid.csv.gz")
    a = pd.read_csv(UNIVERSE / "raw" / f"{name}_d1_ask.csv.gz")
    m = b.merge(a, on="time", suffixes=("_b", "_a"))
    m["time"] = pd.to_datetime(m.time, utc=True)
    m = m.set_index("time").sort_index()
    out = pd.DataFrame({"close": (m.close_b + m.close_a) / 2, "high": (m.high_b + m.high_a) / 2,
                        "low": (m.low_b + m.low_a) / 2, "spread": m.close_a - m.close_b})
    return out[~out.index.duplicated()]


def live_spreads(names: list[str]) -> dict[str, dict]:
    from quantbrain.brokers.oanda import OandaBroker
    from research.oanda_profile5.pipeline import credentials

    config = credentials()
    if config.environment != "practice" or config.allow_order_submission:
        raise RuntimeError("use read-only practice credentials")
    broker = OandaBroker(config)
    out = {}
    for start in range(0, len(names), 40):
        context = broker.get_pricing_context(names[start:start + 40])
        for price in context["prices"]:
            bid, ask = float(price["bids"][0]["price"]), float(price["asks"][0]["price"])
            out[price["instrument"]] = {"live_spread_bps": (ask - bid) / ((ask + bid) / 2) * 1e4,
                                        "tradeable": bool(price.get("tradeable", False))}
    return out


def effective_n(returns: pd.DataFrame) -> float:
    corr = returns.dropna(how="all").corr().fillna(0).to_numpy()
    if corr.shape[0] < 2:
        return float(corr.shape[0])
    eig = np.clip(np.linalg.eigvalsh(corr), 0, None)
    return float(eig.sum() ** 2 / (eig ** 2).sum())


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    meta = json.loads((UNIVERSE / "instruments.json").read_text())
    names = sorted(meta)
    snapshot_time = datetime.now(timezone.utc).isoformat()
    live = live_spreads(names)
    rows, daily_returns = [], {}
    for name in names:
        frame = d1(name)
        ret = np.log(frame.close).diff()
        daily_returns[name] = ret[ret.index >= pd.Timestamp(CORR_FROM, tz="UTC")]
        recent = frame[(frame.index >= pd.Timestamp(RECENT[0], tz="UTC")) & (frame.index < pd.Timestamp(RECENT[1], tz="UTC"))]
        r = np.log(recent.close).diff().dropna()
        vol = float(r.std())
        info = meta[name]
        markup_pct = -(float(info["longRate"]) + float(info["shortRate"])) / 2 * 100
        lv = live.get(name, {})
        spread_d1 = float((recent.spread / recent.close).median() * 1e4)
        spread = lv["live_spread_bps"] if lv.get("tradeable") else spread_d1
        move_5d = vol * math.sqrt(5) * 1e4
        cost_week = spread + 7 / 365 * markup_pct * 100
        rows.append({
            "instrument": name, "group": group_of(name), "type": info["type"],
            "history_start": frame.index[0].date().isoformat(), "margin_rate": float(info["marginRate"]),
            "live_spread_bps": round(lv.get("live_spread_bps", float("nan")), 2), "live_tradeable": lv.get("tradeable"),
            "d1_close_spread_bps": round(spread_d1, 2), "financing_markup_pct_yr": round(markup_pct, 2),
            "long_rate_pct": round(float(info["longRate"]) * 100, 2), "short_rate_pct": round(float(info["shortRate"]) * 100, 2),
            "daily_vol_bps": round(vol * 1e4, 1), "median_range_bps": round(float(((recent.high - recent.low) / recent.close).median() * 1e4), 1),
            "share_days_beyond_5sd": round(float((r.abs() > 5 * vol).mean()), 4),
            "worst_day_sd": round(float(r.abs().max() / vol), 1) if vol > 0 else None,
            "cost_week_bps": round(cost_week, 2), "move_week_bps": round(move_5d, 1),
            "cost_to_move_week": round(cost_week / move_5d, 4) if move_5d > 0 else None,
        })
    table = pd.DataFrame(rows).sort_values(["group", "cost_to_move_week"])
    table.to_csv(OUT / "instrument_facts.csv", index=False)
    returns = pd.DataFrame(daily_returns)
    groups = []
    for group, part in table.groupby("group"):
        members = part.instrument.tolist()
        groups.append({
            "group": group, "instruments": len(members),
            "effective_independent": round(effective_n(returns[members]), 1),
            "median_live_spread_bps": round(float(part.live_spread_bps.median()), 2),
            "median_markup_pct_yr": round(float(part.financing_markup_pct_yr.median()), 2),
            "median_daily_vol_bps": round(float(part.daily_vol_bps.median()), 1),
            "median_cost_to_move_week": round(float(part.cost_to_move_week.median()), 4),
            "best_cost_to_move_week": round(float(part.cost_to_move_week.min()), 4),
            "median_share_beyond_5sd": round(float(part.share_days_beyond_5sd.median()), 4),
            "earliest_history": part.history_start.min(),
        })
    summary = pd.DataFrame(groups).sort_values("median_cost_to_move_week")
    summary.to_csv(OUT / "group_facts.csv", index=False)
    (OUT / "snapshot.json").write_text(json.dumps({"live_spread_snapshot_utc": snapshot_time}), encoding="utf-8")
    with pd.option_context("display.width", 250, "display.max_rows", 200, "display.max_columns", 30):
        print("snapshot", snapshot_time)
        print(summary.to_string(index=False))
        print(table[["instrument", "group", "history_start", "live_spread_bps", "live_tradeable", "d1_close_spread_bps",
                     "financing_markup_pct_yr", "daily_vol_bps", "cost_to_move_week", "share_days_beyond_5sd"]].to_string(index=False))


if __name__ == "__main__":
    main()
