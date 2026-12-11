"""Exit simplification ablation for P1/P2 EUR_USD.

Question: does the production exit stack (about 80 parameters) earn more
than a 1-parameter exit on the same entries? If not, the simpler exit is
less exposed to overfitting and should be preferred.

Pre-registered 2026-11-28, before any run:

Entries: the production trade ledgers (same entry time, side, fill price
and initial risk R). Each entry is replayed alone on its M5 bid/ask path;
knock-on effects on later entries are ignored.

Every simple exit keeps the production initial stop (entry -/+ initial risk
distance) and adds ONE rule:
  trail_m   chandelier: stop = best close-side price since entry
            -/+ m x ATR14(H4, last completed bar); never loosens.
            m in {2, 3, 4, 6}
  chan_N    on an H4 close beyond the N-bar low (BUY) / high (SELL) of the
            prior N H4 bars, exit at the next M5 open. N in {10, 20, 40}
Stops fill at the stop price, or the bar open if it gapped through, on the
exit side (BUY bid, SELL ask), minus 0.1 pip slippage. No take-profit.
Trades still open at the end of the ledger period close there.

Selection: the best variant by net R on 2019-2026 (production's tuning
period) is the candidate. 2015-2019 is then read once.
Decision: the candidate is preferred if on 2015-2019 its net R is at least
80% of production's AND the paired-bootstrap 95% CI of (candidate -
production) per-trade R includes 0 or lies above it. Otherwise the
production exit has earned its complexity.

Run: python -m research.oanda_rule_based.exit_simplification_ablation
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.exit_path_chop_study import ERAS, UNITS

OUT = Path("artifacts/oanda_rule_based_exit_switch/simplification")
SLIP = 0.00001
VARIANTS = [("trail", m) for m in (2, 3, 4, 6)] + [("chan", n) for n in (10, 20, 40)]
DISCOVERY, VALIDATION = "eurusd_2019_2026", "eurusd_2015_2019"
RNG = np.random.default_rng(5)


def load_era(raw: Path):
    cols = ["time", "open", "high", "low", "close"]
    bid = pd.read_csv(raw / "m5_bid.csv.gz", usecols=cols)
    ask = pd.read_csv(raw / "m5_ask.csv.gz", usecols=cols)
    bid["time"] = pd.to_datetime(bid.time, utc=True)
    ask["time"] = pd.to_datetime(ask.time, utc=True)
    bid, ask = bid.set_index("time"), ask.set_index("time").reindex(bid.time).ffill()
    mid = (bid + ask) / 2
    h4 = mid.resample("4h", label="left", closed="left").agg({"high": "max", "low": "min", "close": "last"}).dropna()
    prev = h4.close.shift()
    tr = pd.concat([h4.high - h4.low, (h4.high - prev).abs(), (h4.low - prev).abs()], axis=1).max(axis=1)
    h4["atr"] = tr.rolling(14).mean()
    for n in (10, 20, 40):
        h4[f"lo{n}"] = h4.low.shift(1).rolling(n).min()
        h4[f"hi{n}"] = h4.high.shift(1).rolling(n).max()
    h4_end = (h4.index + pd.Timedelta(hours=4)).values
    m5_t = bid.index.values
    # index of the last H4 bar completed at or before each M5 bar's open
    j = np.searchsorted(h4_end, m5_t, side="right") - 1
    return dict(t=m5_t, bid=bid, ask=ask, h4=h4, j=j)


def replay(e: dict, trade, kind: str, p: int, end_ns) -> float:
    d = 1.0 if trade.side == "BUY" else -1.0
    dist = trade.initial_risk_usd / UNITS
    stop = trade.entry_price - d * dist
    xs = e["bid"] if d > 0 else e["ask"]
    o, h, l, c = (xs[k].values for k in ("open", "high", "low", "close"))
    h4, j = e["h4"], e["j"]
    atr = h4.atr.values
    if kind == "chan":
        h4c, lvl = h4.close.values, (h4[f"lo{p}"] if d > 0 else h4[f"hi{p}"]).values
    i0 = np.searchsorted(e["t"], np.datetime64(trade.entry_time.tz_convert(None)), side="right")
    i_end = np.searchsorted(e["t"], end_ns, side="left")
    best = trade.entry_price
    last_j = j[i0 - 1] if i0 > 0 else -1
    exit_px = None
    for i in range(i0, i_end):
        if kind == "chan" and j[i] != last_j and j[i] >= 0:
            jj = j[i]
            if np.isfinite(lvl[jj]) and (h4c[jj] - lvl[jj]) * d < 0:
                exit_px = o[i] - d * SLIP
                break
        last_j = j[i]
        # stop check on this bar
        adverse = l[i] if d > 0 else h[i]
        if (adverse - stop) * d <= 0:
            fill = stop if (o[i] - stop) * d > 0 else o[i]
            exit_px = fill - d * SLIP
            break
        # update trailing stop with this bar's close for the next bar
        if kind == "trail" and j[i] >= 0 and np.isfinite(atr[j[i]]):
            best = max(best, c[i]) if d > 0 else min(best, c[i])
            cand = best - d * p * atr[j[i]]
            if (cand - stop) * d > 0:
                stop = cand
    if exit_px is None:
        exit_px = c[i_end - 1]
    return (exit_px - trade.entry_price) * d * UNITS / trade.initial_risk_usd


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    per_trade = []
    for era, (trade_path, raw) in ERAS.items():
        trades = pd.read_csv(trade_path)
        trades["entry_time"] = pd.to_datetime(trades.entry_time, utc=True)
        trades["exit_time"] = pd.to_datetime(trades.exit_time, utc=True)
        if "initial_risk_usd" not in trades:
            trades["initial_risk_usd"] = (trades.net_usd / trades.net_r).abs()
        trades = trades[np.isfinite(trades.initial_risk_usd) & (trades.initial_risk_usd > 0)]
        e = load_era(raw)
        end_ns = np.datetime64(trades.exit_time.max().tz_convert(None)) + np.timedelta64(5, "m")
        for _, t in trades.iterrows():
            row = dict(era=era, profile=t.profile, side=t.side, entry_time=t.entry_time, production=t.net_r)
            for kind, p in VARIANTS:
                row[f"{kind}_{p}"] = replay(e, t, kind, p, end_ns)
            per_trade.append(row)
    df = pd.DataFrame(per_trade)
    df.to_csv(OUT / "per_trade.csv.gz", index=False)
    names = ["production"] + [f"{k}_{p}" for k, p in VARIANTS]

    def stats(g: pd.DataFrame, col: str) -> dict:
        r = g[col].values
        s = np.sort(r)[::-1]
        dd = (np.cumsum(r) - np.maximum.accumulate(np.cumsum(r))).min()
        return dict(trades=len(r), net_r=r.sum(), mean_r=r.mean(), win=(r > 0).mean(), top20=s[:20].sum(),
                    ex_top20=s[20:].sum(), max_dd_r=dd)

    table = pd.DataFrame([dict(era=era, exit=n, **stats(g, n)) for era, g in df.groupby("era") for n in names])
    table.to_csv(OUT / "summary.csv", index=False)
    with pd.option_context("display.width", 200):
        print(table.round(2).to_string(index=False))

    disc = table[(table.era == DISCOVERY) & (table.exit != "production")]
    pick = disc.sort_values("net_r", ascending=False).exit.iloc[0]
    val = df[df.era == VALIDATION]
    diff = (val[pick] - val.production).values
    boot = [diff[RNG.integers(0, len(diff), len(diff))].sum() for _ in range(5000)]
    prod_v, pick_v = val.production.sum(), val[pick].sum()
    ci = (float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5)))
    verdict = dict(
        candidate=pick, discovery_net_r=float(disc.set_index("exit").net_r[pick]),
        discovery_production=float(df[df.era == DISCOVERY].production.sum()),
        validation_candidate=float(pick_v), validation_production=float(prod_v),
        validation_ratio=float(pick_v / prod_v), diff_ci=ci,
        preferred=bool(pick_v >= 0.8 * prod_v and ci[1] >= 0),
    )
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1))
    print(json.dumps(verdict, indent=1))


if __name__ == "__main__":
    main()
