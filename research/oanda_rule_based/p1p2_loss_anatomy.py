"""Where do P1/P2 losses come from on rejected pairs -- entry or exit?

Compares 2015-2020 discovery ledgers (already-opened data only) for the five
rejected pairs against EUR/USD and USD/JPY, per profile:

  entry quality   share of trades whose max favorable excursion (MFE, close-
                  based, in R) never reaches 0.5R / 1R / 2R / 3R
  exit capture    among trades that reached >=2R MFE, how much was kept and
                  how often they closed <= 0 (round trips)
  stop timing     for losers closed at <= -0.5R, whether price then reached
                  entry + 2R within 5 days of the exit ("trend came after the
                  stop"), and whether a stop twice as wide would have survived
                  to see it (price did not touch entry - 2R first)

Initial risk in price units is recovered from each trade's own price move and
net R, with the USD conversion undone for USD-base pairs.

Run: python -m research.oanda_rule_based.p1p2_loss_anatomy
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_profile5.timeframe_sweep import _frame

ROOT = Path(__file__).resolve().parents[2]
OOS = ROOT / "artifacts/oanda_rule_based_oos"
DISCOVERY_END = pd.Timestamp("2021-01-01", tz="UTC")
LOOKAHEAD_BARS = 5 * 24 * 12  # 5 days of M5 bars

PAIRS = {
    "EUR_USD": dict(ledgers=[ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2015_2019.csv.gz",
                             ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2019_2026.csv.gz"],
                    m5=[OOS / "eurusd_2015_2019/raw", ROOT / "artifacts/oanda_rule_based/raw"]),
    "USD_JPY": dict(ledgers=[ROOT / f"artifacts/oanda_rule_based_usdjpy/discovery_scaled_p{p}.csv.gz" for p in (1, 2)],
                    m5=[OOS / "usdjpy/raw"]),
    "USD_CAD": dict(ledgers=[ROOT / f"artifacts/oanda_rule_based_usdcad/discovery_scaled_p{p}.csv.gz" for p in (1, 2)],
                    m5=[OOS / "usdcad/raw"]),
    "AUD_JPY": dict(ledgers=[ROOT / f"artifacts/oanda_rule_based_audjpy/discovery_scaled_p{p}.csv.gz" for p in (1, 2)],
                    m5=[OOS / "audjpy/raw"]),
    "USD_CHF": dict(ledgers=[ROOT / f"artifacts/oanda_rule_based_usdchf/discovery_scaled_p{p}.csv.gz" for p in (1, 2)],
                    m5=[OOS / "usdchf/raw"]),
    "GBP_USD": dict(ledgers=[ROOT / f"artifacts/oanda_rule_based_gbpusd/discovery_scaled_p{p}.csv.gz" for p in (1, 2)],
                    m5=[OOS / "gbpusd/raw"]),
    "AUD_USD": dict(ledgers=[ROOT / f"artifacts/oanda_rule_based_audusd/discovery_scaled_p{p}.csv.gz" for p in (1, 2)],
                    m5=[OOS / "audusd/raw"]),
}


def _load_m5(dirs: list[Path]) -> tuple[pd.DataFrame, pd.DataFrame]:
    bids, asks = [], []
    for d in dirs:
        bids.append(_frame(d / "m5_bid.csv.gz"))
        asks.append(_frame(d / "m5_ask.csv.gz"))
    bid = pd.concat(bids).sort_index()
    ask = pd.concat(asks).sort_index()
    bid = bid[~bid.index.duplicated()]
    ask = ask[~ask.index.duplicated()]
    common = bid.index.intersection(ask.index)
    return bid.loc[common], ask.loc[common]


def _risk_price(row, instrument: str) -> float:
    direction = 1.0 if row.side == "BUY" else -1.0
    move = direction * (row.exit_price - row.entry_price)
    risk = move / row.net_r
    if instrument.startswith("USD_"):
        risk *= row.entry_price / row.exit_price
    return abs(risk)


def _stop_timing(trades: pd.DataFrame, bid: pd.DataFrame, ask: pd.DataFrame, instrument: str) -> dict:
    losers = trades[trades.net_r <= -0.5]
    came_after = survived_2x = 0
    idx = bid.index
    for row in losers.itertuples(index=False):
        risk = _risk_price(row, instrument)
        if not np.isfinite(risk) or risk <= 0:
            continue
        is_buy = row.side == "BUY"
        entry_i = int(idx.searchsorted(row.entry_time, side="left"))
        exit_i = int(idx.searchsorted(row.exit_time, side="left"))
        end_i = min(exit_i + LOOKAHEAD_BARS, len(idx))
        if end_i <= exit_i:
            continue
        # favorable excursion after exit, measured from entry price
        if is_buy:
            after = bid.high.iloc[exit_i:end_i].to_numpy(float)
            reached = np.nonzero(after >= row.entry_price + 2 * risk)[0]
        else:
            after = ask.low.iloc[exit_i:end_i].to_numpy(float)
            reached = np.nonzero(after <= row.entry_price - 2 * risk)[0]
        if len(reached) == 0:
            continue
        came_after += 1
        hit_at = exit_i + int(reached[0])
        # would a stop at 2R have survived from entry until that moment?
        if is_buy:
            adverse = bid.low.iloc[entry_i:hit_at].to_numpy(float) <= row.entry_price - 2 * risk
        else:
            adverse = ask.high.iloc[entry_i:hit_at].to_numpy(float) >= row.entry_price + 2 * risk
        if not adverse.any():
            survived_2x += 1
    n = len(losers)
    return dict(losers=n,
                trend_after_stop=round(came_after / n, 3) if n else None,
                wider_stop_would_catch=round(survived_2x / n, 3) if n else None)


def _summary(t: pd.DataFrame) -> dict:
    r, mfe = t.net_r, t.max_profit_r
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    big = t[mfe >= 2]
    return dict(
        trades=len(t), pf=round(gains / losses, 3) if losses else None, net_r=round(r.sum(), 1),
        win=round((r > 0).mean(), 3),
        mfe_lt_05=round((mfe < 0.5).mean(), 3), mfe_ge_1=round((mfe >= 1).mean(), 3),
        mfe_ge_2=round((mfe >= 2).mean(), 3), mfe_ge_3=round((mfe >= 3).mean(), 3),
        kept_when_ge2=round((big.net_r / big.max_profit_r).mean(), 3) if len(big) else None,
        roundtrip_when_ge2=round((big.net_r <= 0).mean(), 3) if len(big) else None,
        stop_loss_share=round((r <= -0.8).mean(), 3),
        avg_winner=round(r[r > 0].mean(), 2), avg_loser=round(r[r < 0].mean(), 2),
    )


def main() -> None:
    rows = []
    for instrument, cfg in PAIRS.items():
        ledger = pd.concat([pd.read_csv(p) for p in cfg["ledgers"]], ignore_index=True)
        for col in ("entry_time", "exit_time"):
            ledger[col] = pd.to_datetime(ledger[col], utc=True)
        ledger = ledger[ledger.entry_time < DISCOVERY_END].drop_duplicates(["profile", "entry_time"])
        bid, ask = _load_m5(cfg["m5"])
        for profile, t in ledger.groupby("profile"):
            row = dict(pair=instrument, profile=int(profile), **_summary(t), **_stop_timing(t, bid, ask, instrument))
            rows.append(row)
            print(row, flush=True)
    out = pd.DataFrame(rows)
    out.to_csv(ROOT / "artifacts/oanda_rule_based_exit_switch/p1p2_loss_anatomy.csv", index=False)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
