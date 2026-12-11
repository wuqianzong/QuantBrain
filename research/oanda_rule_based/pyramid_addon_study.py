"""Pyramiding: add one unit to a P1/P2 trade once it is already winning.

Why: all of P1/P2's net R comes from its ~20 biggest trends. If reaching
+a R makes a big trend more likely, adding size there puts more capital
where the edge is. (Earlier repo tests stacked a second position on a fresh
SIGNAL regardless of the open trade's profit; this conditions on profit.)

Pre-registered 2026-11-28, before any run:

Base trades: the production ledgers, exits unchanged.
Add-on: the first M5 bar whose favourable extreme reaches +a R (BUY bid
high / SELL ask low), buy/sell one more unit of the same size at that level
plus the bar's close spread. From the next bar the add-on exits at the
earlier of
  stop  S="entry": the original entry price  (add-on risk = a R + spread)
        S="1R":    add fill -/+ the original initial stop distance
  or the original trade's own exit (its ledger exit price).
Grid: a in {1, 1.5, 2, 3} x S in {entry, 1R}.
P&L in R of the original trade's risk. Financing ignored.

Part A (information): for trades reaching +a R, share ending at >= 5R
and mean (final mark - a) vs all trades.
Part B (rule): choose the variant with the best net R / max drawdown on
2019-2026; read 2015-2019 once. Preferred only if on 2015-2019 it has
add-on net R > 0 AND net R / max drawdown >= production's (since simply
doubling production size is always available, the add-on must improve
return per unit of drawdown, not just return).
Drawdown: on cumulative R per trade in exit-time order, both legs booked
at the base trade's exit (intra-trade drawdown not modelled).

Run: python -m research.oanda_rule_based.pyramid_addon_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.exit_path_chop_study import ERAS, UNITS

OUT = Path("artifacts/oanda_rule_based_exit_switch/pyramid")
A = [1.0, 1.5, 2.0, 3.0]
S = ["entry", "1R"]
DISCOVERY, VALIDATION = "eurusd_2019_2026", "eurusd_2015_2019"


def load() -> list[dict]:
    out = []
    for era, (trade_path, raw) in ERAS.items():
        trades = pd.read_csv(trade_path)
        for c in ("entry_time", "exit_time"):
            trades[c] = pd.to_datetime(trades[c], utc=True)
        if "initial_risk_usd" not in trades:
            trades["initial_risk_usd"] = (trades.net_usd / trades.net_r).abs()
        cols = ["time", "high", "low", "close"]
        bid = pd.read_csv(raw / "m5_bid.csv.gz", usecols=cols, parse_dates=["time"]).set_index("time")
        ask = pd.read_csv(raw / "m5_ask.csv.gz", usecols=cols, parse_dates=["time"]).set_index("time").reindex(bid.index).ffill()
        for _, t in trades.iterrows():
            if not np.isfinite(t.initial_risk_usd) or t.initial_risk_usd <= 0:
                continue
            d = 1.0 if t.side == "BUY" else -1.0
            sl = slice(t.entry_time + pd.Timedelta(minutes=5), t.exit_time - pd.Timedelta(minutes=5))
            b, a = bid.loc[sl], ask.loc[sl]
            dist = t.initial_risk_usd / UNITS
            close_side, open_side = (b, a) if d > 0 else (a, b)
            fav = ((close_side.high if d > 0 else close_side.low).values - t.entry_price) * d / dist
            adv = ((close_side.low if d > 0 else close_side.high).values - t.entry_price) * d / dist
            spread = (a.close - b.close).values / dist
            out.append(dict(era=era, entry=t.entry_time, exit=t.exit_time, final=float(t.net_r),
                            exit_mark=float((t.exit_price - t.entry_price) * d / dist),
                            fav=fav, adv=adv, spread=spread))
    return out


def addon(p: dict, a: float, s: str) -> float:
    hit = np.flatnonzero(p["fav"] >= a)
    if not len(hit):
        return 0.0
    i = hit[0]
    fill = a + p["spread"][i]  # add-on entry, in R from the original entry (worse by spread)
    stop = 0.0 if s == "entry" else fill - 1.0
    later = np.flatnonzero(p["adv"][i + 1 :] <= stop)
    exit_at = stop if len(later) else p["exit_mark"]
    return exit_at - fill


def max_dd(r: np.ndarray) -> float:
    c = np.cumsum(r)
    return float((np.maximum.accumulate(np.r_[0, c])[1:] - c).max())


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    paths = load()
    df = pd.DataFrame([{k: p[k] for k in ("era", "entry", "exit", "final")} for p in paths])
    mfe = np.array([p["fav"].max() if len(p["fav"]) else 0.0 for p in paths])

    print("A. does reaching +a R make a big trend more likely?")
    rows = []
    for era in [None, VALIDATION, DISCOVERY]:
        m = np.ones(len(df), bool) if era is None else (df.era == era).values
        f = df.final.values[m]
        rows.append(dict(era=era or "all", a="all trades", n=m.sum(), p_ge5R=(f >= 5).mean(), mean_final=f.mean()))
        for a in A:
            r = m & (mfe >= a)
            em = np.array([paths[i]["exit_mark"] for i in np.flatnonzero(r)])
            rows.append(dict(era=era or "all", a=a, n=r.sum(), p_ge5R=(df.final.values[r] >= 5).mean(),
                             mean_final=df.final.values[r].mean(), mean_exit_minus_a=(em - a).mean()))
    print(pd.DataFrame(rows).round(3).to_string(index=False))

    res = []
    order = df.sort_values("exit").index.values
    for era in (DISCOVERY, VALIDATION):
        idx = [i for i in order if df.era[i] == era]
        base = df.final.values[idx]
        res.append(dict(era=era, rule="production", adds=0, addon_r=0.0, net_r=base.sum(), max_dd=max_dd(base),
                        ret_dd=base.sum() / max_dd(base)))
        for a in A:
            for s in S:
                add = np.array([addon(paths[i], a, s) for i in idx])
                tot = base + add
                res.append(dict(era=era, rule=f"a={a} stop={s}", adds=int((mfe[idx] >= a).sum()), addon_r=add.sum(),
                                net_r=tot.sum(), max_dd=max_dd(tot), ret_dd=tot.sum() / max_dd(tot)))
    res = pd.DataFrame(res)
    res.to_csv(OUT / "rules.csv", index=False)
    with pd.option_context("display.width", 200):
        print("\nB. add one unit at +a R (R of original risk; ret_dd = net R / max drawdown)")
        print(res.round(2).to_string(index=False))

    disc = res[(res.era == DISCOVERY) & (res.rule != "production")]
    pick = disc.sort_values("ret_dd", ascending=False).rule.iloc[0]
    v = res[res.era == VALIDATION].set_index("rule")
    verdict = dict(candidate=pick, validation=v.loc[pick].drop("era").to_dict(),
                   production_validation=v.loc["production"].drop("era").to_dict(),
                   preferred=bool(v.loc[pick, "addon_r"] > 0 and v.loc[pick, "ret_dd"] >= v.loc["production", "ret_dd"]))
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1, default=float))
    print(json.dumps(verdict, indent=1, default=float))


if __name__ == "__main__":
    main()
