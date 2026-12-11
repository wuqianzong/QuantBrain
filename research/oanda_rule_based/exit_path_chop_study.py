"""In-trade path study: does a trade that has swung between profit and loss
several times, while the move that triggered it flattens, tend to end worse
than its current mark? If so, that state is an exit input.

Motivated by live trade 5155 (EUR_USD P2 SELL, 2026-11-18): +0.92R MFE,
-0.68R MAE, back near zero, H1 chart turning sideways.

Unit of decision: a checkpoint at each H1 close while a P1/P2 EUR_USD
backtest trade is still open (from 4h after entry). At each checkpoint,
using only the trade's path so far:

  r_now        mark-to-market R if closed now (bid for BUY, ask for SELL)
  mfe, mae     best / worst M5 close mark so far (R)
  flips        sign changes of the mark with +/-0.25R hysteresis
               ("went from profit to loss and back")
  slope_now    directional OLS slope of the last 12 H1 mid closes, in
               H1-ATR per bar (+ = moving in the trade's favour)
  slope_entry  same, over the 12 H1 bars before entry
  flatten      slope_entry - slope_now (+ = the entry move lost steam)

Outcome: hold = final net_r - r_now. Positive means holding beat closing
at this checkpoint, so a useful exit signal needs mean hold < 0 when it
fires.

Checks against fooling ourselves:
  * statistics resample whole trades (checkpoints of one trade are not
    independent);
  * each rule is reported per era (2015-2019, 2019-2026);
  * each rule is compared with a placebo that closes the same number of
    trades at random checkpoints of matching age.

Run: python -m research.oanda_rule_based.exit_path_chop_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("artifacts/oanda_rule_based_exit_switch/path_chop")
UNITS = 1_000.0
HYST = 0.25
WIN = 12
FIRST_CHECK_H = 4
RNG = np.random.default_rng(7)

ERAS = {
    "eurusd_2015_2019": (
        Path("artifacts/oanda_rule_based_oos/reports/exit_overlay_study/baseline_eurusd_2015_2019.csv.gz"),
        Path("artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw"),
    ),
    "eurusd_2019_2026": (
        Path("artifacts/oanda_rule_based/trades/backtest_2020_2025.csv.gz"),
        Path("artifacts/oanda_rule_based/raw"),
    ),
}


def _m5(raw: Path, side: str) -> pd.DataFrame:
    frame = pd.read_csv(raw / f"m5_{side}.csv.gz", usecols=["time", "high", "low", "close"])
    frame["time"] = pd.to_datetime(frame.time, utc=True)
    return frame.set_index("time")


def _h1(bid: pd.DataFrame, ask: pd.DataFrame) -> pd.DataFrame:
    mid = (bid + ask) / 2
    h1 = mid.resample("1h", label="left", closed="left").agg({"high": "max", "low": "min", "close": "last"}).dropna()
    prev = h1.close.shift()
    tr = pd.concat([h1.high - h1.low, (h1.high - prev).abs(), (h1.low - prev).abs()], axis=1).max(axis=1)
    h1["atr"] = tr.rolling(14).mean()
    x = np.arange(WIN) - (WIN - 1) / 2
    h1["slope"] = h1.close.rolling(WIN).apply(lambda y: float(np.dot(x, y) / np.dot(x, x)), raw=True) / h1.atr
    return h1


def _flips(marks: np.ndarray) -> np.ndarray:
    """Running count of profit<->loss swings with hysteresis."""
    state, count, out = 0, 0, np.empty(len(marks), dtype=int)
    for i, m in enumerate(marks):
        new = 1 if m >= HYST else (-1 if m <= -HYST else state)
        if state != 0 and new != state:
            count += 1
        state = new
        out[i] = count
    return out


def build() -> pd.DataFrame:
    rows = []
    for era, (trade_path, raw) in ERAS.items():
        trades = pd.read_csv(trade_path)
        trades["entry_time"] = pd.to_datetime(trades.entry_time, utc=True)
        trades["exit_time"] = pd.to_datetime(trades.exit_time, utc=True)
        if "initial_risk_usd" not in trades:
            trades["initial_risk_usd"] = (trades.net_usd / trades.net_r).abs()
        bid, ask = _m5(raw, "bid"), _m5(raw, "ask")
        h1 = _h1(bid, ask)
        for tid, t in trades.iterrows():
            d = 1.0 if t.side == "BUY" else -1.0
            close_px = (bid if d > 0 else ask).close
            path = close_px.loc[t.entry_time : t.exit_time - pd.Timedelta(minutes=5)]
            if len(path) < 2 or not np.isfinite(t.initial_risk_usd) or t.initial_risk_usd <= 0:
                continue
            marks = (path.values - t.entry_price) * d * UNITS / t.initial_risk_usd
            flips = _flips(marks)
            pre = h1.loc[: t.entry_time - pd.Timedelta(hours=1)]
            slope_entry = float(pre.slope.iloc[-1]) * d if len(pre) else np.nan
            checks = pd.date_range(t.entry_time.ceil("1h") + pd.Timedelta(hours=FIRST_CHECK_H - 1), t.exit_time, freq="1h", inclusive="left")
            for c in checks:
                k = path.index.searchsorted(c, side="right") - 1
                if k < 0:
                    continue
                hb = h1.loc[: c - pd.Timedelta(hours=1)]
                if not len(hb):
                    continue
                slope_now = float(hb.slope.iloc[-1]) * d
                rows.append(
                    dict(
                        era=era, trade=f"{era}:{tid}", profile=t.profile, side=t.side,
                        age_h=(c - t.entry_time).total_seconds() / 3600,
                        r_now=marks[k], mfe=marks[: k + 1].max(), mae=marks[: k + 1].min(),
                        flips=int(flips[k]), slope_now=slope_now, slope_entry=slope_entry,
                        flatten=slope_entry - slope_now, final_r=t.net_r,
                        hold=t.net_r - marks[k],
                    )
                )
    return pd.DataFrame(rows)


def _trade_weighted_mean(df: pd.DataFrame) -> float:
    return float(df.groupby("trade").hold.mean().mean()) if len(df) else np.nan


def bucket_table(cp: pd.DataFrame) -> pd.DataFrame:
    cp = cp.assign(
        flips_b=cp.flips.clip(upper=3).map({0: "0", 1: "1", 2: "2", 3: "3+"}),
        slope_b=pd.cut(cp.slope_now, [-np.inf, -0.05, 0.05, np.inf], labels=["against", "flat", "favour"]),
    )
    out = []
    for keys, g in cp.groupby(["flips_b", "slope_b"], observed=True):
        tr = g.groupby("trade").hold.mean()
        boot = [tr.sample(len(tr), replace=True, random_state=RNG.integers(1e9)).mean() for _ in range(500)]
        out.append(dict(flips=keys[0], slope=keys[1], trades=len(tr), checkpoints=len(g),
                        mean_hold_r=tr.mean(), ci_lo=np.percentile(boot, 2.5), ci_hi=np.percentile(boot, 97.5)))
    return pd.DataFrame(out)


RULES = {
    "flips>=2": lambda g: g.flips >= 2,
    "flips>=3": lambda g: g.flips >= 3,
    "flips>=2 & flat": lambda g: (g.flips >= 2) & (g.slope_now.abs() < 0.05),
    "flips>=2 & not favour": lambda g: (g.flips >= 2) & (g.slope_now < 0.05),
    "flips>=1 & mfe>=0.75 & r_now<=0": lambda g: (g.flips >= 1) & (g.mfe >= 0.75) & (g.r_now <= 0),
    "flatten>=0.15 & r_now<0.5": lambda g: (g.flatten >= 0.15) & (g.r_now < 0.5),
    "trade-5155-like": lambda g: (g.flips >= 2) & (g.mfe >= 0.75) & (g.mae <= -0.5) & (g.slope_now.abs() < 0.05),
}


def simulate(cp: pd.DataFrame) -> pd.DataFrame:
    finals = cp.groupby("trade").final_r.first()
    ages_by_trade = {t: g for t, g in cp.groupby("trade")}
    out = []
    for name, rule in RULES.items():
        fired = cp[rule(cp)].groupby("trade").head(1)
        delta = -fired.hold  # exit now instead of holding
        boot = [delta.sample(len(delta), replace=True, random_state=RNG.integers(1e9)).sum() for _ in range(1000)] if len(delta) else [0]
        # placebo: same count of trades, random trade, checkpoint at the same age bucket
        ages, holds = cp.age_h.values, cp.hold.values
        pools = [np.flatnonzero((ages >= a * 0.75) & (ages <= a * 1.25)) for a in fired.age_h]
        placebo = [
            -sum(holds[p[RNG.integers(len(p))]] for p in pools if len(p)) for _ in range(500)
        ]
        per_era = fired.assign(delta=delta).groupby("era").delta.agg(["count", "sum"]).to_dict("index")
        out.append(dict(
            rule=name, fired_trades=len(fired), of_trades=len(finals),
            delta_r_total=delta.sum(), delta_r_mean=delta.mean() if len(delta) else np.nan,
            ci_lo=np.percentile(boot, 2.5), ci_hi=np.percentile(boot, 97.5),
            placebo_mean=np.mean(placebo), placebo_pct=float((np.array(placebo) >= delta.sum()).mean()),
            fired_final_r_mean=fired.final_r.mean() if len(fired) else np.nan,
            per_era=json.dumps({k: {"n": int(v["count"]), "sum": round(v["sum"], 2)} for k, v in per_era.items()}),
        ))
    return pd.DataFrame(out)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    cp = build()
    cp.to_csv(OUT / "checkpoints.csv.gz", index=False)
    n_trades = cp.trade.nunique()
    print(f"checkpoints={len(cp)} trades={n_trades}")
    corr = {f: float(cp[[f, "hold"]].rank().corr().iloc[0, 1]) for f in ["flips", "mfe", "mae", "r_now", "slope_now", "flatten", "age_h"]}
    print("spearman(feature, hold) pooled:", json.dumps({k: round(v, 3) for k, v in corr.items()}))
    bt = bucket_table(cp)
    bt.to_csv(OUT / "buckets.csv", index=False)
    print(bt.round(3).to_string(index=False))
    sim = simulate(cp)
    sim.to_csv(OUT / "rules.csv", index=False)
    with pd.option_context("display.width", 250, "display.max_colwidth", 80):
        print(sim.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
