"""Scale-out (partial exit) and position-sizing study for production P1/P2.

Question (2026-11-24): P1/P2 open and close the full 1,000 units at once. Does
closing part of the position at a profit level, after a holding time, or on a
giveback from peak earn more than the baseline?

Method
------
* Baseline = production-faithful replay ledgers (MACD 10/21/7, production pair
  settings): ``artifacts/p1p2_macd_study/{eur_usd,usd_jpy}_macd_10_21_7.csv.gz``.
  EUR/USD 2015-04..2026-08 (442 trades), USD/JPY 2015-04..2026-08 (311 trades).
* In ``simulate_candidate`` a partial close does not feed back into the exit
  engine (it keeps evaluating full-size-equivalent profit). Checked on the
  2026-09-30 conditional-partial ledgers: entry times, exit times and exit
  reasons are identical to the baseline for all 442 EUR/USD trades. So every
  scale-out rule here is evaluated exactly as an overlay on the baseline trade
  paths: each leg closed early earns its fill, the remainder earns the baseline
  exit. Trade sequence is unchanged.
* Path = M5 bid/ask bars strictly after the entry bar and strictly before the
  exit bar (the bars on which the baseline neither stopped nor targeted).
  Excluding the exit bar is conservative: a level touched on the bar that also
  stopped the trade is not credited.
* Fills: profit-level legs are resting limit orders filled at the level (no gap
  improvement) minus 0.1 pip slippage. Time and giveback legs are market orders
  at the M5 executable close (bid for longs, ask for shorts) with 0.1 pip
  slippage, the same model as the replay. Financing is excluded, as in the
  baseline.
* R = initial stop distance in price. Time is counted in M5 bars (48 per H4).

Rule families (all fixed before any run)
----------------------------------------
* ``tp``: close fraction f when open profit reaches a R.
* ``tp2``: two tranches, f at a1 R and f at a2 R.
* ``time``: after N H4 bars close fraction f, conditional on open profit
  (any / >= +1 R / <= 0 R).
* ``giveback``: once peak close profit >= a R, close f when profit <= k x peak.
* ``sizing``: equal initial risk per trade (fixed-fractional / ATR sizing) at
  the baseline's mean risk per trade, versus fixed 1,000 units.

Selection rule (pre-registered)
-------------------------------
Discovery = entries before 2019-01-01; validation = 2019-01-01 onward.
A scale-out variant is a candidate only if its net USD beats the baseline on
BOTH pairs in discovery and the mean combined discovery gain of its grid
neighbours (same family, one step in one parameter) is also positive. The best
candidate by combined discovery gain is read on validation and is worth
adopting only if it also beats the baseline on BOTH pairs there. Risk-adjusted
results (net / max drawdown) are reported as a secondary view.

Run: python -m research.oanda_rule_based.scale_out_study
"""
from __future__ import annotations

import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.oanda_profile5.timeframe_sweep import _frame  # noqa: E402

OUT = ROOT / "artifacts/p1p2_scale_out"
SPLIT = pd.Timestamp("2019-01-01", tz="UTC")
UNITS = 1000.0
SLIP_PIPS = 0.1
BARS_PER_H4 = 48
PAIRS = {
    "EUR_USD": {
        "ledger": ROOT / "artifacts/p1p2_macd_study/eur_usd_macd_10_21_7.csv.gz",
        "m5": [ROOT / "artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw", ROOT / "artifacts/oanda_rule_based/raw"],
        "jpy": False,
    },
    "USD_JPY": {
        "ledger": ROOT / "artifacts/p1p2_macd_study/usd_jpy_macd_10_21_7.csv.gz",
        "m5": [ROOT / "artifacts/oanda_rule_based_oos/usdjpy/raw"],
        "jpy": True,
    },
}

TP_LEVELS = (0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0)
FRACTIONS = (0.25, 0.33, 0.5)
TP2_LEVELS = ((1.0, 2.0), (1.0, 3.0), (2.0, 4.0), (2.0, 6.0), (3.0, 6.0))
TP2_FRACTIONS = (0.25, 0.33)
TIME_BARS = (3, 6, 8, 12, 18, 24, 36)
TIME_FRACTIONS = (0.25, 0.5)
TIME_CONDITIONS = ("any", "win1r", "loss")
GB_LEVELS = (2.0, 3.0, 4.0, 6.0)
GB_KEEP = (0.5, 0.7)
GB_FRACTIONS = (0.5,)


def variants() -> list[dict]:
    out = [{"family": "tp", "a": a, "f": f} for a in TP_LEVELS for f in FRACTIONS]
    out += [{"family": "tp2", "a": a1, "b": a2, "f": f} for (a1, a2) in TP2_LEVELS for f in TP2_FRACTIONS]
    out += [{"family": "time", "n": n, "f": f, "cond": c} for c in TIME_CONDITIONS for n in TIME_BARS for f in TIME_FRACTIONS]
    out += [{"family": "giveback", "a": a, "k": k, "f": f} for a in GB_LEVELS for k in GB_KEEP for f in GB_FRACTIONS]
    for v in out:
        v["name"] = name(v)
    return out


def name(v: dict) -> str:
    if v["family"] == "tp":
        return f"tp {int(v['f']*100)}% @ {v['a']:g}R"
    if v["family"] == "tp2":
        return f"tp2 {int(v['f']*100)}% @ {v['a']:g}R + {int(v['f']*100)}% @ {v['b']:g}R"
    if v["family"] == "time":
        return f"time {int(v['f']*100)}% after {v['n']} H4 if {v['cond']}"
    return f"giveback {int(v['f']*100)}% from {v['a']:g}R keep {v['k']:g}"


def neighbours(v: dict, pool: list[dict]) -> list[dict]:
    axes = {"tp": {"a": TP_LEVELS, "f": FRACTIONS}, "tp2": {"pair": TP2_LEVELS, "f": TP2_FRACTIONS},
            "time": {"n": TIME_BARS, "f": TIME_FRACTIONS}, "giveback": {"a": GB_LEVELS, "k": GB_KEEP}}[v["family"]]

    def coord(x):
        c = {}
        for axis, values in axes.items():
            c[axis] = values.index((x["a"], x["b"]) if axis == "pair" else x[axis])
        return c

    same = [x for x in pool if x["family"] == v["family"] and x.get("cond") == v.get("cond")
            and (v["family"] != "giveback" or x["f"] == v["f"])]
    me = coord(v)
    return [x for x in same if sum(abs(coord(x)[k] - me[k]) for k in me) == 1]


def load_m5(paths: list[Path]) -> tuple[pd.DataFrame, pd.DataFrame]:
    bids, asks = [], []
    for p in paths:
        bids.append(_frame(p / "m5_bid.csv.gz"))
        asks.append(_frame(p / "m5_ask.csv.gz"))
    bid = pd.concat(bids)
    ask = pd.concat(asks)
    bid = bid[~bid.index.duplicated(keep="last")].sort_index()
    ask = ask[~ask.index.duplicated(keep="last")].sort_index()
    common = bid.index.intersection(ask.index)
    return bid.loc[common], ask.loc[common]


def trade_paths(pair: str) -> tuple[pd.DataFrame, list[dict]]:
    cfg = PAIRS[pair]
    trades = pd.read_csv(cfg["ledger"])
    for col in ("entry_time", "exit_time"):
        trades[col] = pd.to_datetime(trades[col], utc=True)
    bid, ask = load_m5(cfg["m5"])
    idx = bid.index
    pip = 0.01 if cfg["jpy"] else 0.0001
    paths = []
    for t in trades.itertuples():
        buy = t.side == "BUY"
        d = 1.0 if buy else -1.0
        lo = idx.searchsorted(t.entry_time, side="right")
        hi = idx.searchsorted(t.exit_time, side="left")
        src = bid if buy else ask
        seg = src.iloc[lo:hi]
        # initial stop distance in price (risk_usd = dist * units / fill for JPY)
        dist = t.initial_risk_usd * (t.entry_price if cfg["jpy"] else 1.0) / UNITS
        paths.append({
            "d": d, "e": t.entry_price, "dist": dist, "pip": pip, "jpy": cfg["jpy"],
            "close": seg.close.to_numpy(float), "fav": (seg.high if buy else seg.low).to_numpy(float),
            "open": seg.open.to_numpy(float), "exit_price": t.exit_price, "risk": t.initial_risk_usd,
        })
    return trades, paths


def usd(p: dict, price: float) -> float:
    q = p["d"] * (price - p["e"]) * UNITS
    return q / price if p["jpy"] else q


def legs_for(v: dict, p: dict) -> list[tuple[float, float]]:
    """Return list of (fraction, fill_price) legs closed before the baseline exit."""
    slip = SLIP_PIPS * p["pip"]
    d, e, dist = p["d"], p["e"], p["dist"]
    close, fav = p["close"], p["fav"]
    n = len(close)
    if n == 0:
        return []
    fam = v["family"]
    if fam in ("tp", "tp2"):
        levels = [v["a"]] + ([v["b"]] if fam == "tp2" else [])
        legs = []
        reach = d * (fav - e) / dist  # favourable extreme in R
        for a in levels:
            hit = np.flatnonzero(reach >= a)
            if hit.size:
                legs.append((v["f"], e + d * a * dist - d * slip))
        return legs
    prof_r = d * (close - e) / dist
    if fam == "time":
        k = v["n"] * BARS_PER_H4 - 1
        if k >= n:
            return []
        r = prof_r[k]
        ok = {"any": True, "win1r": r >= 1.0, "loss": r <= 0.0}[v["cond"]]
        return [(v["f"], close[k] - d * slip)] if ok else []
    if fam == "giveback":
        peak = np.maximum.accumulate(prof_r)
        armed = peak >= v["a"]
        trig = np.flatnonzero(armed & (prof_r <= v["k"] * peak))
        return [(v["f"], close[trig[0]] - d * slip)] if trig.size else []
    raise ValueError(fam)


def apply(v: dict, trades: pd.DataFrame, paths: list[dict]) -> np.ndarray:
    out = trades.net_usd.to_numpy(float).copy()
    for i, p in enumerate(paths):
        legs = legs_for(v, p)
        if not legs:
            continue
        base_leg = out[i]  # full-size baseline P&L
        taken = sum(f for f, _ in legs)
        out[i] = sum(f * usd(p, px) for f, px in legs) + (1.0 - taken) * base_leg
    return out


def stats(pnl: np.ndarray, risk: np.ndarray) -> dict:
    eq = np.cumsum(pnl)
    dd = float(np.max(np.maximum.accumulate(np.concatenate([[0], eq]))[1:] - eq)) if len(eq) else 0.0
    gains, losses = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    return {"trades": len(pnl), "net_usd": float(pnl.sum()), "pf": float(gains / losses) if losses else math.inf,
            "win": float((pnl > 0).mean()), "max_dd_usd": dd, "net_r": float((pnl / risk).sum()),
            "ret_dd": float(pnl.sum() / dd) if dd else math.inf}


def paired_t(diff: np.ndarray) -> float:
    sd = diff.std(ddof=1)
    return float(diff.mean() / sd * math.sqrt(len(diff))) if sd > 0 else 0.0


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = {pair: trade_paths(pair) for pair in PAIRS}
    pool = variants()
    rows = []
    per_trade = {}
    for pair, (trades, paths) in data.items():
        base = trades.net_usd.to_numpy(float)
        risk = trades.initial_risk_usd.to_numpy(float)
        disc = (trades.entry_time < SPLIT).to_numpy()
        profiles = trades.profile.to_numpy()
        masks = {"discovery": disc, "validation": ~disc, "all": np.ones_like(disc)}
        candidates = [{"family": "baseline", "name": "baseline"}] + pool
        for v in candidates:
            pnl = base if v["family"] == "baseline" else apply(v, trades, paths)
            per_trade[(pair, v["name"])] = pnl
            for period, m in masks.items():
                for prof in ("both", 1, 2):
                    mm = m & ((profiles == prof) if prof != "both" else True)
                    s = stats(pnl[mm], risk[mm])
                    b = stats(base[mm], risk[mm])
                    rows.append({"pair": pair, "variant": v["name"], "family": v["family"], "period": period,
                                 "profile": prof, **s, "diff_usd": s["net_usd"] - b["net_usd"],
                                 "diff_dd": s["max_dd_usd"] - b["max_dd_usd"],
                                 "paired_t": paired_t(pnl[mm] - base[mm]),
                                 "legs_fired": int(sum(bool(legs_for(v, paths[i])) for i in np.flatnonzero(mm)))
                                 if v["family"] != "baseline" else 0})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "summary.csv", index=False)

    # ---- pre-registered selection
    def gain(vname, pair, period, prof="both"):
        r = table[(table.variant == vname) & (table.pair == pair) & (table.period == period) & (table.profile == prof)]
        return float(r.diff_usd.iloc[0])

    sel = []
    for v in pool:
        if not all(gain(v["name"], pair, "discovery") > 0 for pair in PAIRS):
            continue
        nb = neighbours(v, pool)
        nb_gain = np.mean([sum(gain(x["name"], pair, "discovery") for pair in PAIRS) for x in nb]) if nb else -1
        if nb_gain > 0:
            sel.append((sum(gain(v["name"], pair, "discovery") for pair in PAIRS), v["name"], nb_gain))
    sel.sort(reverse=True)
    verdict = {"candidates": [{"variant": n, "discovery_gain_usd": g, "neighbour_mean_usd": nbg} for g, n, nbg in sel]}
    if sel:
        best = sel[0][1]
        verdict["selected"] = best
        verdict["validation_gain_usd"] = {pair: gain(best, pair, "validation") for pair in PAIRS}
        verdict["adopt"] = all(x > 0 for x in verdict["validation_gain_usd"].values())
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")

    # ---- continuation diagnostic: mean R the baseline earns AFTER first touching a R
    diag = []
    for pair, (trades, paths) in data.items():
        disc = (trades.entry_time < SPLIT).to_numpy()
        for prof in (1, 2):
            for a in TP_LEVELS:
                cont = []
                for i, p in enumerate(paths):
                    if trades.profile.iloc[i] != prof or not len(p["fav"]):
                        continue
                    if (p["d"] * (p["fav"] - p["e"]) / p["dist"] >= a).any():
                        cont.append(trades.net_r.iloc[i] - a)
                cont = np.array(cont)
                diag.append({"pair": pair, "profile": prof, "level_r": a, "trades_reaching": len(cont),
                             "mean_continuation_r": float(cont.mean()) if len(cont) else np.nan,
                             "share_finishing_below_level": float((cont < 0).mean()) if len(cont) else np.nan})
    pd.DataFrame(diag).to_csv(OUT / "continuation.csv", index=False)

    # ---- sizing: equal initial risk per trade at the baseline's mean risk
    size_rows = []
    for pair, (trades, _) in data.items():
        disc = (trades.entry_time < SPLIT).to_numpy()
        risk = trades.initial_risk_usd.to_numpy(float)
        base = trades.net_usd.to_numpy(float)
        target = risk[disc].mean()  # set from discovery only
        eq = trades.net_r.to_numpy(float) * target
        for period, m in {"discovery": disc, "validation": ~disc, "all": np.ones_like(disc)}.items():
            for label, pnl in (("fixed_1000_units", base), ("equal_risk", eq)):
                size_rows.append({"pair": pair, "period": period, "sizing": label, "target_risk_usd": target,
                                  **stats(pnl[m], risk[m]),
                                  "sd_trade_usd": float(pnl[m].std(ddof=1))})
    pd.DataFrame(size_rows).to_csv(OUT / "sizing.csv", index=False)
    np.savez_compressed(OUT / "per_trade.npz", **{f"{p}|{n}": v for (p, n), v in per_trade.items()})
    print(json.dumps(verdict, indent=1))


if __name__ == "__main__":
    main()
