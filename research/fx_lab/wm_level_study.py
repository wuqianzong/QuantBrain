"""Level-anchored W/M: double tests of real levels, and failed double tests.

Pre-registered before any run (2026-10-01). Motivation: Osler's order-flow
evidence that take-profit orders cluster at round numbers (reversals) and
stop-loss orders cluster just beyond them (accelerating breaks). The earlier
W/M studies treated any two similar pivots as a pattern; this one asks whether
the level being tested matters, and whether the failed test is the trade.

Data (untouched by any earlier study): OANDA M15 bid/ask 2005-2014 for the 7
USD majors, resampled to H1 and H4 with ``research.fx_lab.data.resample``.
* Discovery: 2005-01-01 to 2010-12-31. Validation: 2011-01-01 to 2014-12-31.
* Cross-check (informational, W/M shapes already studied there): the
  2015-2026 fx_lab cache.

Frozen from ``wm_shape_study`` design selection, not re-tuned: pivot
confirmation, pattern tolerance, separation limits, holding caps, the
next-bar bid/ask execution with 0.1 pip slippage, adverse financing,
stop-first ambiguous bars and one position per pair. H1: reversal 2.0 ATR,
tolerance 0.25 ATR, stop pad 0.25 ATR, target 0.75 height. H4: 1.0 / 0.25 /
0.25 / 1.0.

Levels, all known before the pattern's FIRST pivot (days completed before the
first pivot's D1 bucket, 21:00 UTC boundaries): the 50-pip round-number grid,
the previous day's low/high, the prior 5-day low/high and the prior 20-day
low/high. A W is "at level" when its lower extreme is within ``level_tol`` x
ATR of any support level (round, or a prior low); an M likewise with prior
highs.

Side A (reversal at a level): the frozen W/M neckline-break trade, split into
at-level and off-level. Grid: H1/H4 x level_tol {0.25, 0.5}.
Candidate if on discovery the at-level portfolio has mean net R > 0 with t > 2,
at least 4 of 7 pairs positive, and beats the off-level trades.

Side B (failed double test, stop-cascade breakout): after the second pivot is
confirmed and before any neckline break, a close beyond the pattern extreme
(below a W's lows, above an M's highs) within the confirmation wait signals a
trade in the break direction at the next bar. Stop = extreme -/+ stop_atr x
ATR on the far side of the broken level; target = target_r x initial risk.
Grid: H1/H4 x filter {all, at_level (tol 0.5)} x stop_atr {0.5, 1.0} x
target_r {1.5, 2.5}. Candidate if on discovery mean net R > 0 with t > 2, at
least 4 of 7 pairs positive, and the mean of its (stop, target) neighbours
within the same timeframe and filter is > 0.

The best candidate on each side (by discovery mean net R) is read on
validation and passes only if validation mean net R > 0 and at least 4 of 7
pairs are positive. No grid, window or rule changes after results are seen.

Run: python -m research.fx_lab.wm_level_study
"""
from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.data import MAJORS, PIP, bars, resample
from research.fx_lab.engine import atr
from research.fx_lab.wm_shape_study import (
    ADVERSE_FINANCING_RATE,
    SLIPPAGE_PIPS,
    TF_SPEC,
    backtest,
    confirmed_pivots,
    pattern_signals,
)

ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "artifacts" / "oanda_history"
OUT = ROOT / "artifacts" / "fx_lab" / "wm_level_study_20261001"
WINDOWS = {
    "discovery": ("2005-01-01", "2011-01-01"),
    "validation": ("2011-01-01", "2015-01-01"),
    "crosscheck": ("2015-01-01", "2026-09-05"),
}
FROZEN = {
    "H1": {"threshold": 2.0, "tolerance": 0.25, "stop_pad": 0.25, "target_mult": 0.75},
    "H4": {"threshold": 1.0, "tolerance": 0.25, "stop_pad": 0.25, "target_mult": 1.0},
}
LEVEL_TOLS = (0.25, 0.5)
B_STOPS = (0.5, 1.0)
B_TARGETS = (1.5, 2.5)
B_LEVEL_TOL = 0.5
ROUND_PIPS = 50


def load_holdout(pair: str, tf: str) -> pd.DataFrame:
    folder = HISTORY / f"{pair.lower()}_m15_2005_2014"
    b = pd.read_csv(folder / "m15_bid.csv.gz")
    a = pd.read_csv(folder / "m15_ask.csv.gz")
    for frame in (b, a):
        frame["time"] = pd.to_datetime(frame.time, utc=True)
    m = b.merge(a, on="time", suffixes=("_b", "_a")).set_index("time").sort_index()
    m15 = pd.DataFrame({"bo": m.open_b, "bh": m.high_b, "bl": m.low_b, "bc": m.close_b,
                        "ao": m.open_a, "ah": m.high_a, "al": m.low_a, "ac": m.close_a, "vol": m.volume_b})
    m15 = m15[~m15.index.duplicated()]
    df = resample(m15, tf)
    df["mid_c"] = (df.bc + df.ac) / 2
    df["mid_o"] = (df.bo + df.ao) / 2
    df["mid_h"] = (df.bh + df.ah) / 2
    df["mid_l"] = (df.bl + df.al) / 2
    df["spread"] = df.ac - df.bc
    return df


def day_levels(df: pd.DataFrame) -> tuple[np.ndarray, pd.DataFrame]:
    """Per bar: its D1 bucket position, and per bucket the levels known before it."""
    key = (df.index - pd.Timedelta(hours=21)).floor("1D")
    daily = pd.DataFrame({"high": df.mid_h.groupby(key).max(), "low": df.mid_l.groupby(key).min()})
    levels = pd.DataFrame(index=daily.index)
    levels["low_1"] = daily.low.shift(1)
    levels["high_1"] = daily.high.shift(1)
    for n in (5, 20):
        levels[f"low_{n}"] = daily.low.rolling(n).min().shift(1)
        levels[f"high_{n}"] = daily.high.rolling(n).max().shift(1)
    position = levels.index.get_indexer(key)
    return position, levels


def anchors(price: float, side: int, bar_i: int, atr_value: float, tol: float, pair: str,
            position: np.ndarray, levels: pd.DataFrame) -> list[str]:
    step = ROUND_PIPS * PIP[pair]
    hits = []
    if abs(price - round(price / step) * step) <= tol * atr_value:
        hits.append("round")
    row = levels.iloc[position[bar_i]]
    prefix = "low" if side > 0 else "high"
    for n in (1, 5, 20):
        level = row[f"{prefix}_{n}"]
        if not math.isnan(level) and abs(price - level) <= tol * atr_value:
            hits.append(f"{prefix}_{n}")
    return hits


def failed_test_signals(df: pd.DataFrame, pivots, *, tolerance: float, min_sep: int, max_sep: int, confirm_wait: int) -> list[dict]:
    """Close beyond a double-tested extreme before the neckline breaks."""
    high, low, close = (df[c].to_numpy(float) for c in ("mid_h", "mid_l", "mid_c"))
    av = atr(df, 14).bfill().to_numpy(float)
    previous_of = {"low": None, "high": None}
    out = []
    for pivot in pivots:
        previous = previous_of[pivot.kind]
        previous_of[pivot.kind] = pivot
        if previous is None:
            continue
        if not min_sep <= pivot.pivot_i - previous.pivot_i <= max_sep:
            continue
        if abs(pivot.price - previous.price) > tolerance * av[pivot.confirmed_i]:
            continue
        end = min(len(df) - 2, pivot.confirmed_i + confirm_wait)
        if pivot.kind == "low":
            neckline = float(high[previous.pivot_i : pivot.pivot_i + 1].max())
            extreme = min(previous.price, pivot.price)
            for i in range(pivot.confirmed_i, end + 1):
                if close[i] > neckline:
                    break
                if close[i] < extreme:
                    out.append({"side": -1, "signal_i": i, "first_pivot_i": previous.pivot_i,
                                "second_confirmed_i": pivot.confirmed_i, "level": extreme,
                                "pattern_side": 1, "atr": av[i]})
                    break
        else:
            neckline = float(low[previous.pivot_i : pivot.pivot_i + 1].min())
            extreme = max(previous.price, pivot.price)
            for i in range(pivot.confirmed_i, end + 1):
                if close[i] < neckline:
                    break
                if close[i] > extreme:
                    out.append({"side": 1, "signal_i": i, "first_pivot_i": previous.pivot_i,
                                "second_confirmed_i": pivot.confirmed_i, "level": extreme,
                                "pattern_side": -1, "atr": av[i]})
                    break
    assert all(s["signal_i"] >= s["second_confirmed_i"] for s in out)
    return sorted(out, key=lambda s: s["signal_i"])


def execute(df: pd.DataFrame, pair: str, signals: list[dict], *, stop_atr: float, target_r: float, hold: int) -> pd.DataFrame:
    """Same execution conventions as wm_shape_study.backtest, with explicit stop/target."""
    bo, bh, bl, bc = (df[c].to_numpy(float) for c in ("bo", "bh", "bl", "bc"))
    ao, ah, al, ac = (df[c].to_numpy(float) for c in ("ao", "ah", "al", "ac"))
    slip = SLIPPAGE_PIPS * PIP[pair]
    rows, last_exit = [], -1
    for s in signals:
        entry_i = s["signal_i"] + 1
        if entry_i >= len(df) or entry_i <= last_exit or df.index[entry_i].hour in {21, 22}:
            continue
        side = s["side"]
        entry = ao[entry_i] + slip if side > 0 else bo[entry_i] - slip
        stop = s["level"] - side * stop_atr * s["atr"]
        risk = side * (entry - stop)
        if risk <= 0:
            continue
        target = entry + side * target_r * risk
        exit_i = min(len(df) - 1, entry_i + hold)
        reason = "time"
        exit_price = bc[exit_i] - slip if side > 0 else ac[exit_i] + slip
        for i in range(entry_i, exit_i + 1):
            if side > 0:
                if bl[i] <= stop:
                    exit_i, exit_price, reason = i, min(bo[i], stop) - slip, "stop"; break
                if bh[i] >= target:
                    exit_i, exit_price, reason = i, target - slip, "target"; break
            else:
                if ah[i] >= stop:
                    exit_i, exit_price, reason = i, max(ao[i], stop) + slip, "stop"; break
                if al[i] <= target:
                    exit_i, exit_price, reason = i, target + slip, "target"; break
        mid_entry = (ao[entry_i] + bo[entry_i]) / 2
        mid_exit = {"stop": stop, "target": target}.get(reason, (ac[exit_i] + bc[exit_i]) / 2)
        days = max((df.index[exit_i] - df.index[entry_i]).total_seconds() / 86400, 0.0)
        financing = ADVERSE_FINANCING_RATE * days / 365 * entry / risk
        rows.append({"pair": pair, "side": side, "entry_time": df.index[entry_i], "exit_time": df.index[exit_i],
                     "gross_mid_r": side * (mid_exit - mid_entry) / risk,
                     "net_r": side * (exit_price - entry) / risk - financing, "reason": reason,
                     "anchors": s.get("anchors", "")})
        last_exit = exit_i
    return pd.DataFrame(rows)


def window_of(times: pd.Series) -> np.ndarray:
    t = pd.to_datetime(times, utc=True)
    out = np.full(len(t), "", dtype=object)
    for name, (start, end) in WINDOWS.items():
        out[(t >= pd.Timestamp(start, tz="UTC")) & (t < pd.Timestamp(end, tz="UTC"))] = name
    return out


def stats(frame: pd.DataFrame) -> dict:
    if frame.empty:
        return {"trades": 0, "mean_r": 0.0, "t": 0.0, "gross_r": 0.0, "positive_pairs": 0, "win_rate": 0.0}
    r = frame.net_r
    sd = r.std(ddof=1) if len(r) > 1 else 0.0
    return {"trades": len(r), "mean_r": round(float(r.mean()), 4),
            "t": round(float(r.mean() / sd * math.sqrt(len(r))), 2) if sd > 0 else 0.0,
            "gross_r": round(float(frame.gross_mid_r.mean()), 4),
            "win_rate": round(float((r > 0).mean()), 3),
            "positive_pairs": int((frame.groupby("pair").net_r.mean() > 0).sum())}


def build(tf: str) -> dict[str, list[pd.DataFrame]]:
    spec, frozen = TF_SPEC[tf], FROZEN[tf]
    shape = dict(tolerance=frozen["tolerance"], min_sep=spec["min_sep"], max_sep=spec["max_sep"], confirm_wait=spec["confirm_wait"])
    results: dict[str, list[pd.DataFrame]] = {}
    for pair in MAJORS:
        holdout = load_holdout(pair, tf)
        recent = bars(pair, tf)
        recent = recent[recent.index >= pd.Timestamp(WINDOWS["crosscheck"][0], tz="UTC")]
        for df in (holdout, recent):
            position, levels = day_levels(df)
            av = atr(df, 14).bfill().to_numpy(float)
            pivots = confirmed_pivots(df, frozen["threshold"])
            # Side A: frozen reversal trade, tagged by level.
            signals = pattern_signals(df, pivots, **shape)
            for tol in LEVEL_TOLS:
                hits = {s.signal_i: anchors(s.extreme, s.side, s.first_pivot_i, av[s.first_pivot_i], tol, pair, position, levels)
                        for s in signals}
                for label, keep in (("at", lambda s: bool(hits[s.signal_i])), ("off", lambda s: not hits[s.signal_i])):
                    trades = backtest(df, pair, [s for s in signals if keep(s)], stop_pad=frozen["stop_pad"],
                                      target_mult=frozen["target_mult"], hold=spec["hold"])
                    trades["anchors"] = [",".join(hits[i]) for i in trades.entry_i - 1] if len(trades) else []
                    results.setdefault(f"A|{tf}|{tol}|{label}", []).append(trades)
            # Side B: failed double test.
            failed = failed_test_signals(df, pivots, **shape)
            for s in failed:
                s["anchors"] = ",".join(anchors(s["level"], s["pattern_side"], s["first_pivot_i"], av[s["first_pivot_i"]],
                                                B_LEVEL_TOL, pair, position, levels))
            for filter_name in ("all", "at_level"):
                chosen = failed if filter_name == "all" else [s for s in failed if s["anchors"]]
                for stop_atr, target_r in itertools.product(B_STOPS, B_TARGETS):
                    trades = execute(df, pair, chosen, stop_atr=stop_atr, target_r=target_r, hold=spec["hold"])
                    results.setdefault(f"B|{tf}|{filter_name}|{stop_atr}|{target_r}", []).append(trades)
        print(json.dumps({"tf": tf, "pair": pair, "holdout_bars": len(holdout), "first": str(holdout.index[0])}), flush=True)
    return results


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frames = []
    for tf in FROZEN:
        for key, parts in build(tf).items():
            parts = [p for p in parts if len(p)]
            if parts:
                frame = pd.concat(parts, ignore_index=True)
                frame["variant"] = key
                frames.append(frame)
    ledger = pd.concat(frames, ignore_index=True)
    ledger["window"] = window_of(ledger.entry_time)
    ledger.to_csv(OUT / "trades.csv.gz", index=False, compression="gzip")

    rows = []
    for (variant, window), part in ledger.groupby(["variant", "window"]):
        rows.append({"variant": variant, "window": window, **stats(part)})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "summary.csv", index=False)
    get = {(r.variant, r.window): r for r in table.itertuples()}

    def ok(variant: str, window: str) -> bool:
        row = get.get((variant, window))
        return row is not None and row.mean_r > 0 and row.t > 2 and row.positive_pairs >= 4

    verdict: dict = {}
    a_candidates = []
    for tf, tol in itertools.product(FROZEN, LEVEL_TOLS):
        at, off = f"A|{tf}|{tol}|at", f"A|{tf}|{tol}|off"
        if ok(at, "discovery") and get[(at, "discovery")].mean_r > get.get((off, "discovery"), get[(at, "discovery")]).mean_r:
            a_candidates.append((get[(at, "discovery")].mean_r, at))
    b_candidates = []
    for tf, filter_name, stop_atr, target_r in itertools.product(FROZEN, ("all", "at_level"), B_STOPS, B_TARGETS):
        variant = f"B|{tf}|{filter_name}|{stop_atr}|{target_r}"
        near = [f"B|{tf}|{filter_name}|{s}|{t}" for s, t in itertools.product(B_STOPS, B_TARGETS)
                if abs(B_STOPS.index(s) - B_STOPS.index(stop_atr)) + abs(B_TARGETS.index(t) - B_TARGETS.index(target_r)) == 1]
        plateau = np.mean([get[(n, "discovery")].mean_r for n in near if (n, "discovery") in get]) > 0
        if ok(variant, "discovery") and plateau:
            b_candidates.append((get[(variant, "discovery")].mean_r, variant))
    for side, candidates in (("A", a_candidates), ("B", b_candidates)):
        entry: dict = {"candidates": [v for _, v in sorted(candidates, reverse=True)]}
        if candidates:
            best = sorted(candidates, reverse=True)[0][1]
            val = get.get((best, "validation"))
            entry.update(selected=best, validation=val._asdict() if val is not None else None,
                         validation_pass=bool(val is not None and val.mean_r > 0 and val.positive_pairs >= 4))
        verdict[side] = entry
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1, default=str), encoding="utf-8")

    anchor_rows = []
    at_trades = ledger[ledger.variant.str.endswith("|at") & (ledger.window == "discovery")]
    for anchor in ("round", "low_1", "low_5", "low_20", "high_1", "high_5", "high_20"):
        part = at_trades[at_trades.anchors.fillna("").str.contains(anchor)]
        for variant, sub in part.groupby("variant"):
            anchor_rows.append({"variant": variant, "anchor": anchor, **stats(sub)})
    pd.DataFrame(anchor_rows).to_csv(OUT / "anchors_discovery.csv", index=False)

    view = table.pivot_table(index="variant", columns="window", values=["trades", "mean_r", "t", "positive_pairs"], aggfunc="first")
    view.columns = [f"{v}_{w[:4]}" for v, w in view.columns]
    order = [f"{v}_{w}" for w in ("disc", "vali", "cros") for v in ("trades", "mean_r", "t", "positive_pairs")]
    with pd.option_context("display.width", 250, "display.max_rows", 100):
        print(view[[c for c in order if c in view.columns]].to_string())
        print(pd.DataFrame(anchor_rows).to_string(index=False))
    print(json.dumps(verdict, indent=1, default=str))


if __name__ == "__main__":
    main()
