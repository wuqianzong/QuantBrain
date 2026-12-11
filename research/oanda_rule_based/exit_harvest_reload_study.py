"""Harvest-and-reload: capture the back-and-forth around entry before a
trend forms.

Motivated by live trade 5155 (EUR_USD P2 SELL from 2026-11-18): for a week
the mark swung from about 0 to +0.8R and back three times, ran to +3.2R and
+1.6R, and each time returned to entry.

Rule, replayed on each P1/P2 EUR_USD backtest trade's own M5 bid/ask path
(entry bar exclusive, original exit bar exclusive):
  * while holding, a take-profit limit at +k R closes the position
    (BUY: bid high reaches it; SELL: ask low reaches it);
  * while flat, a limit order at the re-entry level reopens it
    (re-entry at mark r_back: BUY: ask low reaches it; SELL: bid high);
    harvest and re-entry are never filled in the same M5 bar;
  * at the original exit time, if holding, the reloaded position closes
    where the original trade closed.
With r_back = 0 the reloaded position has the original entry price, so its
result equals the original net_r. With r_back > 0 it re-enters at a worse
price and its result is net_r - r_back.
Optional window: harvests are allowed only in the first H hours.

Per trade: delta = n_harvest * k - n_reload * r_back
                   - (net_r if flat at the original exit else 0)
i.e. extra R from harvesting, minus the tail lost when the trend ran away
without returning.

Frequency: number of +k / back-to-entry round trips per trade.

Caveats: the live exit engine would treat a reloaded position as a new
trade (fresh stop, MFE state); we assume it exits where the original did.
Financing ignored. Knock-on effects on later entries ignored.

Run: python -m research.oanda_rule_based.exit_harvest_reload_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.exit_path_chop_study import ERAS, UNITS

OUT = Path("artifacts/oanda_rule_based_exit_switch/harvest_reload")
RNG = np.random.default_rng(11)
K = [0.5, 0.75, 1.0, 1.5, 2.0]
R_BACK = [0.0, 0.25]
WINDOWS = [None, 48]


def _m5(raw: Path, side: str) -> pd.DataFrame:
    frame = pd.read_csv(raw / f"m5_{side}.csv.gz", usecols=["time", "high", "low", "close"])
    frame["time"] = pd.to_datetime(frame.time, utc=True)
    return frame.set_index("time")


def load_paths() -> list[dict]:
    out = []
    for era, (trade_path, raw) in ERAS.items():
        trades = pd.read_csv(trade_path)
        trades["entry_time"] = pd.to_datetime(trades.entry_time, utc=True)
        trades["exit_time"] = pd.to_datetime(trades.exit_time, utc=True)
        if "initial_risk_usd" not in trades:
            trades["initial_risk_usd"] = (trades.net_usd / trades.net_r).abs()
        bid, ask = _m5(raw, "bid"), _m5(raw, "ask")
        for tid, t in trades.iterrows():
            if not np.isfinite(t.initial_risk_usd) or t.initial_risk_usd <= 0:
                continue
            d = 1.0 if t.side == "BUY" else -1.0
            sl = slice(t.entry_time + pd.Timedelta(minutes=5), t.exit_time - pd.Timedelta(minutes=5))
            b, a = bid.loc[sl], ask.loc[sl]
            if len(b) < 2:
                continue
            scale = UNITS / t.initial_risk_usd
            if d > 0:  # BUY: close on bid, open on ask
                fav = (b.high.values - t.entry_price) * scale
                back = (a.low.values - t.entry_price) * scale
            else:  # SELL: close on ask, open on bid
                fav = (t.entry_price - a.low.values) * scale
                back = (t.entry_price - b.high.values) * scale
            age = (b.index - t.entry_time).total_seconds().values / 3600
            out.append(dict(era=era, trade=f"{era}:{tid}", final=t.net_r, fav=fav, back=back, age=age))
    return out


def replay(p: dict, k: float, r_back: float, window: float | None) -> tuple[float, int]:
    holding, n_h, n_r, last = True, 0, 0, -1
    for i in range(len(p["fav"])):
        if holding:
            if (window is None or p["age"][i] <= window) and p["fav"][i] >= k:
                holding, n_h, last = False, n_h + 1, i
        elif i > last and p["back"][i] <= r_back:
            holding, n_r = True, n_r + 1
    delta = n_h * k - n_r * r_back - (0.0 if holding else p["final"])
    return delta, n_h


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    paths = load_paths()
    finals = np.array([p["final"] for p in paths])
    eras = np.array([p["era"] for p in paths])
    print(f"trades={len(paths)} baseline net_r={finals.sum():.1f} mean={finals.mean():.3f}")

    # frequency of round trips (+k then back to entry) with no window
    freq = []
    for k in K:
        n = np.array([replay(p, k, 0.0, None)[1] for p in paths])
        freq.append(dict(k=k, touched_pct=float((n >= 1).mean() * 100), two_plus_pct=float((n >= 2).mean() * 100),
                         three_plus_pct=float((n >= 3).mean() * 100), mean_touches=float(n.mean())))
    freq = pd.DataFrame(freq)
    freq.to_csv(OUT / "frequency.csv", index=False)
    print("\nhow often a trade reaches +k R, and reaches it again after returning to entry")
    print(freq.round(1).to_string(index=False))

    rows, per_trade = [], {}
    for k in K:
        for rb in R_BACK:
            for w in WINDOWS:
                res = [replay(p, k, rb, w) for p in paths]
                delta = np.array([r[0] for r in res])
                n_h = np.array([r[1] for r in res])
                boot = [delta[RNG.integers(0, len(delta), len(delta))].sum() for _ in range(2000)]
                name = f"k={k} back={rb} win={w or 'all'}"
                per_trade[name] = delta
                rows.append(dict(
                    rule=name, harvests=int(n_h.sum()), delta_total=delta.sum(),
                    ci_lo=np.percentile(boot, 2.5), ci_hi=np.percentile(boot, 97.5),
                    new_net_r=finals.sum() + delta.sum(),
                    **{f"delta_{e.split('_', 1)[1]}": delta[eras == e].sum() for e in ERAS},
                    trades_hurt=int((delta < -0.5).sum()), lost_r_on_hurt=delta[delta < -0.5].sum(),
                ))
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "rules.csv", index=False)
    pd.DataFrame(per_trade).assign(final=finals, era=eras).to_csv(OUT / "per_trade.csv.gz", index=False)
    with pd.option_context("display.width", 250):
        print("\nharvest-and-reload vs production exit (R, 1 R = initial risk)")
        print(res.round(2).to_string(index=False))
    tail = np.sort(finals)[::-1]
    print(json.dumps({"top20_share_of_net": round(tail[:20].sum() / finals.sum(), 2)}))


if __name__ == "__main__":
    main()
