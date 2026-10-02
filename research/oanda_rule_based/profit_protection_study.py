"""Profit-protection overlays for the two live P1/P2 pairs, replayed on M5 paths.

Question: trades often reach ~2 ATR of open profit, retrace, and either run
again or never recover. Would a partial take-profit and/or a breakeven stop,
layered on the unchanged production exit, have earned more?

Method (path replay, fixed before any run on 2026-09-30):
* Input: the production-faithful 10/21/7 trade ledgers from
  ``macd_parameter_study`` (EUR/USD 442 trades, USD/JPY 311 trades).
* Each trade's own M5 bid/ask path is scanned from the bar after entry to the
  bar before its original exit. BUY exits read bid, SELL exits read ask.
* Partial take-profit at D x entry H4 ATR closes fraction P with a limit fill
  at the level. The remainder exits exactly where the original trade exited,
  which assumes the exit engine keeps evaluating full-size-equivalent profit.
* Breakeven stop armed once open profit reaches T x ATR (from the next bar)
  closes the whole remainder at the entry fill minus 0.1 pip slippage.
* Knock-on effects on later entries are ignored; a promoted candidate must
  still pass a full replay before any production change.

Grid:
  A breakeven only: T in {1, 1.5, 2, 2.5, 3, 4} ATR
  B partial only:   D in {1.5, 2, 3, 4, 5, 6} ATR x P in {0.2, 0.3, 0.5}
  C partial + breakeven armed at the partial level: D in {2, 3, 4} x P in {0.3, 0.5}
  D the proposed ladder 2/4/6/8 ATR at 30/30/30/10%, with and without breakeven at 2 ATR

Decision rule: discovery = entries before 2019-01-01, validation = after.
A variant is a candidate only if on discovery it beats production net R on
BOTH pairs and its grid neighbours (same family, one step in D, P or T) beat
production on the combined total. The best candidate by combined discovery
net R is then read on validation and is worth a full replay only if it also
beats production on BOTH pairs there. Paired t on per-trade R differences is
reported for information.

Run: python -m research.oanda_rule_based.profit_protection_study
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/p1p2_profit_protection"
SPLIT = pd.Timestamp("2019-01-01", tz="UTC")
SLIP_PIPS = 0.1
UNITS = 1000.0
LEDGERS = {
    "EUR_USD": ROOT / "artifacts/p1p2_macd_study/eur_usd_macd_10_21_7.csv.gz",
    "USD_JPY": ROOT / "artifacts/p1p2_macd_study/usd_jpy_macd_10_21_7.csv.gz",
}
M5 = {
    "EUR_USD": [ROOT / "artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw", ROOT / "artifacts/oanda_rule_based/raw"],
    "USD_JPY": [ROOT / "artifacts/oanda_rule_based_oos/usdjpy/raw"],
}


@dataclass(frozen=True)
class Variant:
    name: str
    family: str
    partials: tuple[tuple[float, float], ...] = ()
    breakeven_atr: float | None = None


def variants() -> list[Variant]:
    items = [Variant("production", "production")]
    for t in (1.0, 1.5, 2.0, 2.5, 3.0, 4.0):
        items.append(Variant(f"breakeven@{t:g}ATR", "A", breakeven_atr=t))
    for d in (1.5, 2.0, 3.0, 4.0, 5.0, 6.0):
        for p in (0.2, 0.3, 0.5):
            items.append(Variant(f"partial {p:.0%}@{d:g}ATR", "B", partials=((d, p),)))
    for d in (2.0, 3.0, 4.0):
        for p in (0.3, 0.5):
            items.append(Variant(f"partial {p:.0%}@{d:g}ATR+breakeven", "C", partials=((d, p),), breakeven_atr=d))
    ladder = ((2.0, 0.3), (4.0, 0.3), (6.0, 0.3), (8.0, 0.1))
    items.append(Variant("ladder 2/4/6/8ATR", "D", partials=ladder))
    items.append(Variant("ladder 2/4/6/8ATR+breakeven@2", "D", partials=ladder, breakeven_atr=2.0))
    return items


def load_m5(pair: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    def read(side: str) -> pd.DataFrame:
        frames = [pd.read_csv(path / f"m5_{side}.csv.gz", usecols=["time", "high", "low"]) for path in M5[pair]]
        frame = pd.concat(frames, ignore_index=True)
        frame["time"] = pd.to_datetime(frame.time, utc=True)
        return frame.drop_duplicates("time").set_index("time").sort_index()
    bid, ask = read("bid"), read("ask")
    common = bid.index.intersection(ask.index)
    return bid.loc[common], ask.loc[common]


def risk_price(trade: pd.Series, pair: str) -> float:
    """Initial stop distance in price, inverted from the ledger's USD risk."""
    if pair.endswith("_JPY"):
        return float(trade.initial_risk_usd) * float(trade.entry_price) / UNITS
    return float(trade.initial_risk_usd) / UNITS


def replay(pair: str, trades: pd.DataFrame, bid: pd.DataFrame, ask: pd.DataFrame, variant: Variant) -> np.ndarray:
    pip = 0.01 if pair.endswith("_JPY") else 0.0001
    times = bid.index
    out = np.empty(len(trades))
    for i, trade in enumerate(trades.itertuples(index=False)):
        final = float(trade.net_r)
        if variant.family == "production":
            out[i] = final
            continue
        buy = trade.side == "BUY"
        entry, atr = float(trade.entry_price), float(trade.entry_h4_atr)
        risk = risk_price(pd.Series(trade._asdict()), pair)
        start = times.searchsorted(pd.Timestamp(trade.entry_time), side="right")
        stop = times.searchsorted(pd.Timestamp(trade.exit_time), side="left")
        path = bid.iloc[start:stop] if buy else ask.iloc[start:stop]
        favourable = (path.high.to_numpy() - entry) if buy else (entry - path.low.to_numpy())
        adverse = (path.low.to_numpy() - entry) if buy else (entry - path.high.to_numpy())
        remaining, banked = 1.0, 0.0
        filled = [False] * len(variant.partials)
        armed = False
        closed_at_breakeven = False
        for bar in range(len(favourable)):
            if armed and adverse[bar] <= 0:
                closed_at_breakeven = True
                break
            for k, (distance, portion) in enumerate(variant.partials):
                if not filled[k] and favourable[bar] >= distance * atr:
                    filled[k] = True
                    banked += portion * distance * atr / risk
                    remaining -= portion
            if variant.breakeven_atr is not None and favourable[bar] >= variant.breakeven_atr * atr:
                armed = True
        if closed_at_breakeven:
            out[i] = banked + remaining * (-SLIP_PIPS * pip / risk)
        else:
            out[i] = banked + remaining * final
    return out


def summary(r: np.ndarray, base: np.ndarray) -> dict[str, float]:
    diff = r - base
    sd = diff.std(ddof=1) if len(diff) > 1 else 0.0
    return {
        "trades": int(len(r)),
        "net_r": float(r.sum()),
        "mean_r": float(r.mean()) if len(r) else 0.0,
        "win_rate": float((r > 0).mean()) if len(r) else 0.0,
        "max_dd_r": float((np.maximum.accumulate(np.cumsum(r)) - np.cumsum(r)).max()) if len(r) else 0.0,
        "diff_r": float(diff.sum()),
        "paired_t": float(diff.mean() / sd * math.sqrt(len(diff))) if sd > 0 else 0.0,
    }


def neighbours(variant: Variant, pool: list[Variant]) -> list[Variant]:
    def key(item: Variant) -> tuple:
        if item.family == "A":
            return (item.breakeven_atr,)
        if item.family in {"B", "C"}:
            return item.partials[0]
        return ()
    grids = {"A": [(1.0,), (1.5,), (2.0,), (2.5,), (3.0,), (4.0,)]}
    mine = key(variant)
    result = []
    for other in pool:
        if other.family != variant.family or other is variant or not mine:
            continue
        theirs = key(other)
        if variant.family == "A":
            order = [value[0] for value in grids["A"]]
            if abs(order.index(theirs[0]) - order.index(mine[0])) == 1:
                result.append(other)
        else:
            distances = sorted({item.partials[0][0] for item in pool if item.family == variant.family})
            portions = sorted({item.partials[0][1] for item in pool if item.family == variant.family})
            step_d = abs(distances.index(theirs[0]) - distances.index(mine[0]))
            step_p = abs(portions.index(theirs[1]) - portions.index(mine[1]))
            if step_d + step_p == 1:
                result.append(other)
    return result


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pool = variants()
    rows = []
    results: dict[tuple[str, str], np.ndarray] = {}
    periods: dict[str, np.ndarray] = {}
    for pair, path in LEDGERS.items():
        trades = pd.read_csv(path)
        trades["entry_time"] = pd.to_datetime(trades.entry_time, utc=True)
        trades["exit_time"] = pd.to_datetime(trades.exit_time, utc=True)
        bid, ask = load_m5(pair)
        periods[pair] = (trades.entry_time < SPLIT).to_numpy()
        for variant in pool:
            results[(pair, variant.name)] = replay(pair, trades, bid, ask, variant)
        print(f"{pair}: {len(trades)} trades replayed across {len(pool)} variants", flush=True)
    for variant in pool:
        for pair in LEDGERS:
            r, base = results[(pair, variant.name)], results[(pair, "production")]
            for period, mask in (("discovery", periods[pair]), ("validation", ~periods[pair]), ("all", np.ones_like(periods[pair]))):
                rows.append({"variant": variant.name, "family": variant.family, "pair": pair, "period": period,
                             **summary(r[mask], base[mask])})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "summary.csv", index=False)
    diff = table.pivot_table(index=["variant", "family"], columns=["period", "pair"], values="diff_r", aggfunc="first")
    by_name = {variant.name: variant for variant in pool}
    disc_total = diff[("discovery", "EUR_USD")] + diff[("discovery", "USD_JPY")]
    candidates = []
    for name in diff.index.get_level_values(0):
        variant = by_name[name]
        if variant.family == "production":
            continue
        row = diff.loc[name].iloc[0]
        both = row[("discovery", "EUR_USD")] > 0 and row[("discovery", "USD_JPY")] > 0
        near = neighbours(variant, pool)
        plateau = bool(near) and float(np.mean([disc_total.loc[item.name].iloc[0] for item in near])) > 0
        if variant.family == "D":
            plateau = True  # a single proposed plan, judged on its own
        if both and plateau:
            candidates.append((float(disc_total.loc[name].iloc[0]), name))
    verdict: dict[str, object] = {"candidates": [name for _, name in sorted(candidates, reverse=True)]}
    if candidates:
        best = sorted(candidates, reverse=True)[0][1]
        row = diff.loc[best].iloc[0]
        verdict.update(selected=best, validation_beats_both=bool(
            row[("validation", "EUR_USD")] > 0 and row[("validation", "USD_JPY")] > 0))
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")
    view = table.pivot_table(index=["family", "variant"], columns=["period", "pair"],
                             values=["diff_r", "paired_t"], aggfunc="first")
    view.columns = [f"{value}_{period}_{pair[:3]}" for value, period, pair in view.columns]
    keep = [f"diff_r_{period}_{pair}" for period in ("discovery", "validation") for pair in ("EUR", "USD")]
    view = view[keep + ["paired_t_all_EUR", "paired_t_all_USD"]].round(2)
    with pd.option_context("display.width", 250, "display.max_rows", 100):
        print(view.to_string())
    print(json.dumps(verdict, indent=1))


if __name__ == "__main__":
    main()
