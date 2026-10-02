"""Pooled P1/P2 entry lab: measure entry quality with the exit removed.

Yardstick (H4 bid triple barrier): R = 1.5 x ATR(14) of the signal bar (the
strategy's own initial stop). From the entry, the trade scores +2R if price
reaches +2R before -1R within 60 H4 bars, -1R if the stop comes first (same
bar counts as stop), otherwise its mark-to-market R at the horizon. An
approximate round-trip cost in pips is subtracted. For a driftless random
walk this game's expectancy is 0, so the per-pair, per-direction baseline --
the same game started at every H4 bar -- is close to 0 and any real entry
edge shows up as positive excess R over it.

Every candidate is pooled across seven pairs (EUR/USD, USD/JPY, USD/CAD,
AUD/JPY, USD/CHF, GBP/USD, AUD/USD), which gives roughly seven times the
sample of a single pair and discourages single-pair fitting.

Guardrails (in code, not convention):
  - only the 2015-04-01 .. 2020-12-31 discovery window is evaluated unless a
    caller explicitly passes allow_holdout=True; the CLI never does
  - events whose barrier could resolve after the window end are dropped
  - every evaluation is appended to trial_log.csv, so the true number of
    configurations tried is always on record

Run: python -m research.oanda_rule_based.entry_lab
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
from scipy import stats

from quantbrain.market.indicators import adx, atr, ema, macd, rsi, sma
from research.oanda_profile5.timeframe_sweep import _frame

ROOT = Path(__file__).resolve().parents[2]
OOS = ROOT / "artifacts/oanda_rule_based_oos"
OUT = ROOT / "artifacts/oanda_rule_based_entry_lab"
TRIAL_LOG = OUT / "trial_log.csv"

HORIZON = 60
STOP_ATR = 1.5
TARGET_R = 2.0
WINDOWS = {
    "discovery": (pd.Timestamp("2015-04-01", tz="UTC"), pd.Timestamp("2021-01-01", tz="UTC")),
    "validation": (pd.Timestamp("2021-01-01", tz="UTC"), pd.Timestamp("2024-01-01", tz="UTC")),
    "test": (pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2026-09-05", tz="UTC")),
}

# Approximate round-trip spread + slippage in pips. Conservative estimates for
# OANDA practice pricing; they matter for high-frequency candidates only.
PAIRS = {
    "EUR_USD": dict(h4=ROOT / "artifacts/oanda_profile5/raw/h4_bid.csv.gz", cost_pips=1.0,
                    ledgers=[ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2015_2019.csv.gz",
                             ROOT / "artifacts/oanda_rule_based_fable_review/baseline_eurusd_2019_2026.csv.gz"]),
    "USD_JPY": dict(h4=OOS / "usdjpy/raw/h4_bid.csv.gz", cost_pips=1.1,
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_usdjpy/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "USD_CAD": dict(h4=OOS / "usdcad/raw/h4_bid.csv.gz", cost_pips=1.8,
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_usdcad/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "AUD_JPY": dict(h4=OOS / "audjpy/raw/h4_bid.csv.gz", cost_pips=2.0,
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_audjpy/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "USD_CHF": dict(h4=OOS / "usdchf/raw/h4_bid.csv.gz", cost_pips=1.7,
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_usdchf/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "GBP_USD": dict(h4=OOS / "gbpusd/raw/h4_bid.csv.gz", cost_pips=1.4,
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_gbpusd/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
    "AUD_USD": dict(h4=OOS / "audusd/raw/h4_bid.csv.gz", cost_pips=1.2,
                    ledgers=[ROOT / f"artifacts/oanda_rule_based_audusd/discovery_scaled_p{p}.csv.gz" for p in (1, 2)]),
}


def _arr(values) -> np.ndarray:
    return np.array([np.nan if v is None else float(v) for v in values], dtype=float)


@dataclass
class Pair:
    name: str
    index: pd.DatetimeIndex
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    f: pd.DataFrame          # causal features at each bar close
    pip: float
    cost_pips: float
    outcome: dict[int, np.ndarray]   # direction -> R of a trade started at each bar close
    resolve: dict[int, np.ndarray]   # direction -> bar index where that trade resolved
    ledger: pd.DataFrame


def _barrier(high, low, close, start_i: int, entry: float, risk: float, direction: int) -> tuple[float, int]:
    end_i = min(start_i + HORIZON, len(close))
    if end_i <= start_i or not (risk > 0):
        return float("nan"), start_i
    hi, lo = high[start_i:end_i], low[start_i:end_i]
    if direction > 0:
        stop_hit = lo <= entry - risk
        tp_hit = hi >= entry + TARGET_R * risk
    else:
        stop_hit = hi >= entry + risk
        tp_hit = lo <= entry - TARGET_R * risk
    s = int(np.argmax(stop_hit)) if stop_hit.any() else HORIZON
    t = int(np.argmax(tp_hit)) if tp_hit.any() else HORIZON
    if s <= t and s < HORIZON:
        return -1.0, start_i + s
    if t < HORIZON:
        return TARGET_R, start_i + t
    last = end_i - 1
    return direction * (close[last] - entry) / risk, last


def _features(h4: pd.DataFrame) -> pd.DataFrame:
    h, l, c = (h4[k].astype(float).tolist() for k in ("high", "low", "close"))
    adx_main, pdi, mdi = adx(h, l, c, 14)
    m, s, hist = macd(c, 10, 21, 7)
    return pd.DataFrame({
        "close": c, "atr": _arr(atr(h, l, c, 14)), "ema200": _arr(ema(c, 200)),
        "sma25": _arr(sma(c, 25)), "sma50": _arr(sma(c, 50)), "sma100": _arr(sma(c, 100)),
        "rsi": _arr(rsi(c, 14)), "adx": _arr(adx_main), "pdi": _arr(pdi), "mdi": _arr(mdi),
        "macd": _arr(m), "macd_signal": _arr(s), "macd_hist": _arr(hist),
    }, index=h4.index)


def load_pairs() -> dict[str, Pair]:
    OUT.mkdir(parents=True, exist_ok=True)
    pairs: dict[str, Pair] = {}
    for name, cfg in PAIRS.items():
        h4 = _frame(cfg["h4"])
        high, low, close = (h4[k].astype(float).to_numpy() for k in ("high", "low", "close"))
        f = _features(h4)
        cache = OUT / f"outcomes_{name}_h{HORIZON}_s{STOP_ATR}_t{TARGET_R}_{len(close)}.npz"
        if cache.exists():
            z = np.load(cache)
            outcome = {1: z["o_long"], -1: z["o_short"]}
            resolve = {1: z["r_long"], -1: z["r_short"]}
        else:
            outcome, resolve = {}, {}
            atr_v = f.atr.to_numpy()
            for d in (1, -1):
                o = np.full(len(close), np.nan)
                r = np.zeros(len(close), dtype=np.int64)
                for t in range(len(close) - 1):
                    if math.isfinite(atr_v[t]):
                        o[t], r[t] = _barrier(high, low, close, t + 1, close[t], STOP_ATR * atr_v[t], d)
                outcome[d], resolve[d] = o, r
            np.savez(cache, o_long=outcome[1], o_short=outcome[-1], r_long=resolve[1], r_short=resolve[-1])
        ledger = pd.concat([pd.read_csv(p) for p in cfg["ledgers"]], ignore_index=True)
        ledger["entry_time"] = pd.to_datetime(ledger.entry_time, utc=True)
        ledger = ledger.drop_duplicates(["profile", "entry_time"])
        pip = 0.01 if name.endswith("_JPY") else 0.0001
        pairs[name] = Pair(name, h4.index, high, low, close, f, pip, cfg["cost_pips"], outcome, resolve, ledger)
    return pairs


# An event builder returns a DataFrame with columns: bar (int, signal bar whose
# close is the entry), direction (+1/-1), and optionally entry_price + start_bar
# for entries that happen inside a bar (e.g. real P1/P2 ledger entries).
EventBuilder = Callable[[Pair], pd.DataFrame]


def _score(pair: Pair, events: pd.DataFrame) -> pd.DataFrame:
    atr_v = pair.f.atr.to_numpy()
    rows = []
    for e in events.itertuples(index=False):
        d = int(e.direction)
        bar = int(e.bar)
        risk = STOP_ATR * atr_v[bar] if math.isfinite(atr_v[bar]) else float("nan")
        if hasattr(e, "entry_price") and not pd.isna(getattr(e, "entry_price")):
            r, res = _barrier(pair.high, pair.low, pair.close, int(e.start_bar), float(e.entry_price), risk, d)
        else:
            r, res = pair.outcome[d][bar], int(pair.resolve[d][bar])
        cost = pair.cost_pips * pair.pip / risk if risk > 0 else float("nan")
        rows.append((bar, d, r - cost, r >= TARGET_R, res))
    return pd.DataFrame(rows, columns=["bar", "direction", "r", "hit", "resolve"])


def _declump(scored: pd.DataFrame) -> pd.DataFrame:
    """One open trade at a time per pair and direction."""
    keep = []
    for d, g in scored.sort_values("bar").groupby("direction"):
        free_from = -1
        for row in g.itertuples():
            if row.bar > free_from:
                keep.append(row.Index)
                free_from = row.resolve
    return scored.loc[sorted(keep)]


def evaluate(name: str, builder: EventBuilder, pairs: dict[str, Pair], *, window: str = "discovery",
             declump: bool = True, note: str = "", allow_holdout: bool = False, log: bool = True) -> dict:
    if window != "discovery" and not allow_holdout:
        raise PermissionError(f"window '{window}' is a holdout; pass allow_holdout=True deliberately")
    start, end = WINDOWS[window]
    frames, per_pair = [], []
    for p in pairs.values():
        ev = builder(p)
        if ev.empty:
            continue
        times = p.index[ev.bar.to_numpy()]
        last_ok = int(p.index.searchsorted(end, side="left")) - HORIZON - 1
        ev = ev[(times >= start) & (times < end) & (ev.bar.to_numpy() <= last_ok)]
        if ev.empty:
            continue
        sc = _score(p, ev).dropna(subset=["r"])
        if declump:
            sc = _declump(sc)
        w0 = int(p.index.searchsorted(start, side="left"))
        w1 = last_ok + 1
        atr_v = p.f.atr.to_numpy()[w0:w1]
        base = {}
        for d in (1, -1):
            o = p.outcome[d][w0:w1]
            cost = p.cost_pips * p.pip / (STOP_ATR * atr_v)
            base[d] = float(np.nanmean(o - cost))
        sc["excess"] = sc.r - sc.direction.map(base)
        sc["pair"] = p.name
        sc["year"] = p.index[sc.bar.to_numpy()].year
        frames.append(sc)
        per_pair.append(dict(pair=p.name, n=len(sc), mean_r=round(sc.r.mean(), 3),
                             excess=round(sc.excess.mean(), 3), hit=round(sc.hit.mean(), 3)))
    if not frames:
        raise ValueError(f"{name}: no events")
    allv = pd.concat(frames, ignore_index=True)
    years = (end - start).days / 365.25
    t_stat, p_val = stats.ttest_1samp(allv.excess, 0.0)
    per_year = allv.groupby("year").excess.agg(["count", "mean"]).round(3)
    pp = pd.DataFrame(per_pair)
    result = dict(
        name=name, note=note, window=window, n=len(allv), per_year_trades=round(len(allv) / years, 1),
        hit_2r=round(allv.hit.mean(), 3), mean_r=round(allv.r.mean(), 4),
        mean_excess=round(allv.excess.mean(), 4), t=round(float(t_stat), 2), p=round(float(p_val), 4),
        pairs_positive=f"{int((pp.excess > 0).sum())}/{len(pp)}",
        years_positive=f"{int((per_year['mean'] > 0).sum())}/{len(per_year)}",
    )
    if log:
        row = dict(timestamp=datetime.now(timezone.utc).isoformat(), declump=declump,
                   horizon=HORIZON, stop_atr=STOP_ATR, target_r=TARGET_R, **result)
        pd.DataFrame([row]).to_csv(TRIAL_LOG, mode="a", header=not TRIAL_LOG.exists(), index=False)
    print(f"\n=== {name} [{window}] {note}")
    print({k: v for k, v in result.items() if k not in ("name", "note", "window")})
    print(pp.to_string(index=False))
    print("per-year excess R:", per_year["mean"].to_dict())
    result["_frame"] = allv  # per-trade rows for callers; never logged
    return result


# ---------------------------------------------------------------- builders

def ledger_entries(profile: int) -> EventBuilder:
    """Actual P1/P2 discovery entries: entry price inside a bar, stop from the
    last completed bar's ATR, barrier walked from the next bar."""
    direction = 1 if profile == 1 else -1

    def build(p: Pair) -> pd.DataFrame:
        led = p.ledger[p.ledger.profile == profile]
        k = p.index.searchsorted(led.entry_time.to_numpy(), side="right") - 1
        ok = k >= 1
        return pd.DataFrame({"bar": k[ok] - 1, "direction": direction,
                             "entry_price": led.entry_price.to_numpy()[ok], "start_bar": k[ok] + 1})
    return build


def every_bar(direction: int) -> EventBuilder:
    def build(p: Pair) -> pd.DataFrame:
        bars = np.nonzero(np.isfinite(p.f.atr.to_numpy()))[0]
        return pd.DataFrame({"bar": bars, "direction": direction})
    return build


def main() -> None:
    pairs = load_pairs()
    # Sanity: the baseline against itself must give ~0 excess.
    evaluate("sanity_every_bar_long", every_bar(1), pairs, declump=False, note="must be ~0 excess", log=False)
    evaluate("sanity_every_bar_short", every_bar(-1), pairs, declump=False, note="must be ~0 excess", log=False)
    # Reference: the current P1/P2 entries.
    evaluate("reference_p1_entries", ledger_entries(1), pairs, declump=False, note="current P1 entries")
    evaluate("reference_p2_entries", ledger_entries(2), pairs, declump=False, note="current P2 entries")


if __name__ == "__main__":
    main()
