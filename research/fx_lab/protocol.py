"""FX lab research protocol (frozen 2026-09-17).

Windows:  DESIGN     2015-01-01 .. 2020-12-31  (all iteration happens here)
          VALIDATION 2021-01-01 .. 2026-09-04  (looked at only for a frozen spec, once)
Universe: 7 USD majors. Costs: bid/ask fills + 0.1 pip slippage per side.
Portfolio: equal risk per pair; trade-mode P&L in R (initial-risk units).
Pass bar for a family to leave the design window (all must hold):
  * portfolio Sharpe (daily R) >= 0.6 net of costs on DESIGN
  * mean R > 0 on >= 5 of 7 pairs
  * >= 4 of 6 design years positive at portfolio level
  * metrics do not collapse at neighbouring parameters (no single-point optimum)
  * beats a matched-frequency random-entry placebo with the same exits (p<0.05)
"""
from __future__ import annotations
import json
from pathlib import Path
import numpy as np
import pandas as pd
from research.fx_lab.data import MAJORS, bars
from research.fx_lab.engine import summarize, daily_from_trades

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "fx_lab"
DESIGN = ("2015-01-01", "2021-01-01")
VALID = ("2021-01-01", "2026-09-05")


def window(df: pd.DataFrame, w: tuple[str, str], warmup_bars: int = 0) -> pd.DataFrame:
    a, b = pd.Timestamp(w[0], tz="UTC"), pd.Timestamp(w[1], tz="UTC")
    i0 = max(0, df.index.searchsorted(a) - warmup_bars)
    return df.iloc[i0: df.index.searchsorted(b)]


def clip_trades(trades: pd.DataFrame, w: tuple[str, str]) -> pd.DataFrame:
    a, b = pd.Timestamp(w[0], tz="UTC"), pd.Timestamp(w[1], tz="UTC")
    return trades[(trades.entry_time >= a) & (trades.entry_time < b)]


def run_family(strategy, rule: str, w: tuple[str, str], pairs=MAJORS, warmup_bars: int = 1500, **params) -> dict:
    """strategy(df, pair, **params) -> trades DataFrame (engine.trade_backtest output)."""
    per_pair, dailies, all_trades = {}, [], []
    for pair in pairs:
        df = window(bars(pair, rule), w, warmup_bars)
        tr = clip_trades(strategy(df, pair, **params), w)
        d = daily_from_trades(tr)
        per_pair[pair] = summarize(d, tr)
        dailies.append(d.rename(pair)); all_trades.append(tr)
    D = pd.concat(dailies, axis=1).fillna(0.0)
    port = D.sum(axis=1) / len(pairs)
    trades = pd.concat(all_trades, ignore_index=True)
    return {"portfolio": summarize(port, trades), "per_pair": per_pair, "daily": port, "trades": trades}


def table(res: dict, label: str = "") -> str:
    rows = []
    for pair, s in res["per_pair"].items():
        rows.append({"pair": pair, "trades": s.get("trades", 0), "meanR": round(s.get("mean_r", 0), 3), "win": round(s.get("win", 0), 2),
                     "pf": round(s.get("pf", 0), 2), "sharpe": round(s["sharpe"], 2), "totalR": round(s["total"], 1), "maxDD": round(s["max_dd"], 1)})
    p = res["portfolio"]
    rows.append({"pair": "PORTFOLIO", "trades": p.get("trades", 0), "meanR": round(p.get("mean_r", 0), 3), "win": round(p.get("win", 0), 2),
                 "pf": round(p.get("pf", 0), 2), "sharpe": round(p["sharpe"], 2), "totalR": round(p["total"] * len(res["per_pair"]), 1), "maxDD": round(p["max_dd"] * len(res["per_pair"]), 1)})
    s = f"\n== {label}\n" + pd.DataFrame(rows).to_string(index=False)
    s += f"\n   portfolio years: {p['yearly']}  pos {p['years_pos']}/{p['years']}  t={p['t']:.2f}"
    return s


def placebo(strategy, rule: str, w: tuple[str, str], n_draws: int = 50, seed: int = 0, pairs=MAJORS, **params) -> dict:
    """Random entries with the same per-pair long/short counts, same exits. Returns null distribution of portfolio Sharpe."""
    real = run_family(strategy, rule, w, pairs=pairs, **params)
    rng = np.random.default_rng(seed)
    nulls = []
    for _ in range(n_draws):
        dailies = []
        for pair in pairs:
            df = window(bars(pair, rule), w, 1500)
            tr = clip_trades(strategy(df, pair, placebo_rng=rng, **params), w)
            dailies.append(daily_from_trades(tr).rename(pair))
        D = pd.concat(dailies, axis=1).fillna(0.0)
        nulls.append(summarize(D.sum(axis=1) / len(pairs))["sharpe"])
    nulls = np.array(nulls)
    real_s = real["portfolio"]["sharpe"]
    return {"real_sharpe": real_s, "null_mean": float(nulls.mean()), "null_sd": float(nulls.std()), "p": float((nulls >= real_s).mean()), "nulls": nulls.tolist()}
