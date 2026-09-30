"""Causal double-bottom (W) / double-top (M) study on OANDA bid/ask bars.

Protocol
--------
Design: 2015-01-01 through 2020-12-31 (parameter selection only)
Validation: 2021-01-01 through 2023-12-31
Final test: 2024-01-01 through 2026-09-04

Pivots carry both their historical extreme bar and the later bar on which an
ATR reversal confirms them. A pattern cannot signal before the second pivot's
confirmation. Signals execute at the next bar's ask/bid open with 0.1 pip
slippage per side. Stops are tested before targets on ambiguous bars.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from research.fx_lab.data import MAJORS, PIP, bars
from research.fx_lab.engine import atr


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "fx_lab" / "wm_shape_study_20260930"
WINDOWS = {
    "design": ("2015-01-01", "2021-01-01"),
    "validation": ("2021-01-01", "2024-01-01"),
    "test": ("2024-01-01", "2026-09-05"),
}
TF_SPEC = {
    "M15": {"min_sep": 16, "max_sep": 160, "confirm_wait": 160, "hold": 192},
    "H1": {"min_sep": 6, "max_sep": 60, "confirm_wait": 60, "hold": 72},
    "H4": {"min_sep": 3, "max_sep": 30, "confirm_wait": 30, "hold": 30},
    "D1": {"min_sep": 3, "max_sep": 20, "confirm_wait": 20, "hold": 20},
}
THRESHOLDS = (1.0, 1.5, 2.0)
TOLERANCES = (0.25, 0.50, 0.75)
STOP_PADS = (0.25, 0.50)
TARGET_MULTIPLIERS = (0.75, 1.0)
SLIPPAGE_PIPS = 0.1
ADVERSE_FINANCING_RATE = 0.03
TRADE_COLUMNS = (
    "pair", "side", "pattern", "signal_time", "entry_time", "exit_time",
    "entry_i", "exit_i", "risk", "target_r", "gross_mid_r",
    "execution_cost_r", "net_r", "financing_r",
    "reason", "causal_delay_bars",
)


@dataclass(frozen=True)
class Pivot:
    kind: str
    pivot_i: int
    price: float
    confirmed_i: int


@dataclass(frozen=True)
class Signal:
    side: int
    signal_i: int
    first_pivot_i: int
    second_pivot_i: int
    second_confirmed_i: int
    neckline: float
    extreme: float
    atr: float


def confirmed_pivots(df: pd.DataFrame, threshold: float) -> list[Pivot]:
    """Return alternating pivots and the later close when each became knowable."""
    high = df.mid_h.to_numpy(float)
    low = df.mid_l.to_numpy(float)
    close = df.mid_c.to_numpy(float)
    av = atr(df, 14).bfill().to_numpy(float)
    if len(df) == 0:
        return []
    pivots: list[Pivot] = []
    mode = 0
    hi_i = lo_i = 0
    hi = high[0]
    lo = low[0]
    for i in range(1, len(df)):
        if high[i] >= hi:
            hi, hi_i = high[i], i
        if low[i] <= lo:
            lo, lo_i = low[i], i
        # Confirm from the completed bar's close. This avoids assuming whether
        # the high or low happened first inside an OHLC candle.
        if mode >= 0 and hi - close[i] >= threshold * av[i]:
            pivots.append(Pivot("high", hi_i, hi, i))
            mode = -1
            lo, lo_i = low[i], i
            hi, hi_i = high[i], i
        elif mode <= 0 and close[i] - lo >= threshold * av[i]:
            pivots.append(Pivot("low", lo_i, lo, i))
            mode = 1
            hi, hi_i = high[i], i
            lo, lo_i = low[i], i
    # Remove same-kind artifacts caused by the undecided initial state.
    clean: list[Pivot] = []
    for pivot in pivots:
        if clean and clean[-1].kind == pivot.kind:
            better = pivot.price > clean[-1].price if pivot.kind == "high" else pivot.price < clean[-1].price
            if better:
                clean[-1] = pivot
        else:
            clean.append(pivot)
    return clean


def pattern_signals(
    df: pd.DataFrame,
    pivots: Iterable[Pivot],
    *,
    tolerance: float,
    min_sep: int,
    max_sep: int,
    confirm_wait: int,
) -> list[Signal]:
    high = df.mid_h.to_numpy(float)
    low = df.mid_l.to_numpy(float)
    close = df.mid_c.to_numpy(float)
    av = atr(df, 14).bfill().to_numpy(float)
    by_kind = {"low": [], "high": []}
    signals: list[Signal] = []
    for pivot in pivots:
        previous = by_kind[pivot.kind][-1] if by_kind[pivot.kind] else None
        by_kind[pivot.kind].append(pivot)
        if previous is None:
            continue
        separation = pivot.pivot_i - previous.pivot_i
        if not min_sep <= separation <= max_sep:
            continue
        if abs(pivot.price - previous.price) > tolerance * av[pivot.confirmed_i]:
            continue
        start = pivot.confirmed_i
        end = min(len(df) - 2, start + confirm_wait)
        if pivot.kind == "low":
            neckline = float(high[previous.pivot_i : pivot.pivot_i + 1].max())
            extreme = min(previous.price, pivot.price)
            for i in range(start, end + 1):
                if low[i] < extreme:
                    break
                if close[i] > neckline:
                    signals.append(Signal(1, i, previous.pivot_i, pivot.pivot_i, pivot.confirmed_i, neckline, extreme, av[i]))
                    break
        else:
            neckline = float(low[previous.pivot_i : pivot.pivot_i + 1].min())
            extreme = max(previous.price, pivot.price)
            for i in range(start, end + 1):
                if high[i] > extreme:
                    break
                if close[i] < neckline:
                    signals.append(Signal(-1, i, previous.pivot_i, pivot.pivot_i, pivot.confirmed_i, neckline, extreme, av[i]))
                    break
    # One signal per bar and direction; every signal must be causally late enough.
    unique = {(s.signal_i, s.side): s for s in signals}
    out = sorted(unique.values(), key=lambda value: (value.signal_i, value.side))
    assert all(s.signal_i >= s.second_confirmed_i >= s.second_pivot_i for s in out)
    return out


def backtest(
    df: pd.DataFrame,
    pair: str,
    signals: Iterable[Signal],
    *,
    stop_pad: float,
    target_mult: float,
    hold: int,
) -> pd.DataFrame:
    bo, bh, bl, bc = (df[c].to_numpy(float) for c in ("bo", "bh", "bl", "bc"))
    ao, ah, al, ac = (df[c].to_numpy(float) for c in ("ao", "ah", "al", "ac"))
    slip = SLIPPAGE_PIPS * PIP[pair]
    intraday = len(df.index) < 2 or (df.index[1] - df.index[0]) < pd.Timedelta(hours=12)
    rows: list[dict] = []
    last_exit = -1
    for signal in signals:
        entry_i = signal.signal_i + 1
        if entry_i >= len(df) or entry_i <= last_exit:
            continue
        # Avoid the retail rollover spread interval.
        if intraday and df.index[entry_i].hour in {21, 22}:
            continue
        if signal.side > 0:
            entry = ao[entry_i] + slip
            stop = signal.extreme - stop_pad * signal.atr
            target = signal.neckline + target_mult * (signal.neckline - signal.extreme)
            if not stop < entry < target:
                continue
        else:
            entry = bo[entry_i] - slip
            stop = signal.extreme + stop_pad * signal.atr
            target = signal.neckline - target_mult * (signal.extreme - signal.neckline)
            if not target < entry < stop:
                continue
        risk = abs(entry - stop)
        exit_i = min(len(df) - 1, entry_i + hold)
        reason = "time"
        exit_price = bc[exit_i] - slip if signal.side > 0 else ac[exit_i] + slip
        for i in range(entry_i, exit_i + 1):
            if signal.side > 0:
                if bl[i] <= stop:
                    exit_i, exit_price, reason = i, min(bo[i], stop) - slip, "stop"
                    break
                if bh[i] >= target:
                    exit_i, exit_price, reason = i, target - slip, "target"
                    break
            else:
                if ah[i] >= stop:
                    exit_i, exit_price, reason = i, max(ao[i], stop) + slip, "stop"
                    break
                if al[i] <= target:
                    exit_i, exit_price, reason = i, target + slip, "target"
                    break
        gross = signal.side * (exit_price - entry) / risk
        mid_entry = (ao[entry_i] + bo[entry_i]) / 2.0
        if reason == "time":
            mid_exit = (ac[exit_i] + bc[exit_i]) / 2.0
        elif reason == "stop":
            mid_exit = stop
        else:
            mid_exit = target
        gross_mid_r = signal.side * (mid_exit - mid_entry) / risk
        holding_days = max((df.index[exit_i] - df.index[entry_i]).total_seconds() / 86400.0, 0.0)
        financing_r = ADVERSE_FINANCING_RATE * holding_days / 365.0 * entry / risk
        net = gross - financing_r
        rows.append({
            "pair": pair,
            "side": signal.side,
            "pattern": "W" if signal.side > 0 else "M",
            "signal_time": df.index[signal.signal_i],
            "entry_time": df.index[entry_i],
            "exit_time": df.index[exit_i],
            "entry_i": entry_i,
            "exit_i": exit_i,
            "risk": risk,
            "target_r": abs(target - entry) / risk,
            "gross_mid_r": gross_mid_r,
            "execution_cost_r": gross_mid_r - gross,
            "net_r": net,
            "financing_r": financing_r,
            "reason": reason,
            "causal_delay_bars": signal.signal_i - signal.second_pivot_i,
        })
        last_exit = exit_i
    return pd.DataFrame(rows, columns=TRADE_COLUMNS)


def metrics(trades: pd.DataFrame) -> dict:
    if trades.empty:
        return {"trades": 0, "mean_r": 0.0, "pf": 0.0, "win_rate": 0.0, "sharpe": 0.0, "total_r": 0.0, "max_dd_r": 0.0}
    pnl = trades.net_r.astype(float)
    daily = trades.assign(day=pd.to_datetime(trades.exit_time, utc=True).dt.floor("D")).groupby("day").net_r.sum()
    full = daily.reindex(pd.date_range(daily.index.min(), daily.index.max(), freq="D", tz="UTC"), fill_value=0.0)
    sd = full.std(ddof=1)
    equity = pnl.cumsum()
    dd = equity.cummax() - equity
    gains = pnl[pnl > 0].sum()
    losses = -pnl[pnl < 0].sum()
    return {
        "trades": int(len(pnl)),
        "mean_r": float(pnl.mean()),
        "pf": float(gains / losses) if losses > 0 else None,
        "win_rate": float((pnl > 0).mean()),
        "sharpe": float(full.mean() / sd * np.sqrt(252)) if sd > 0 else 0.0,
        "total_r": float(pnl.sum()),
        "max_dd_r": float(dd.max()),
        "gross_mean_r": float(trades.gross_mid_r.mean()) if "gross_mid_r" in trades else None,
        "execution_cost_mean_r": float(trades.execution_cost_r.mean()) if "execution_cost_r" in trades else None,
        "financing_mean_r": float(trades.financing_r.mean()) if "financing_r" in trades else None,
        "positive_years": int((trades.assign(year=pd.to_datetime(trades.exit_time, utc=True).dt.year).groupby("year").net_r.sum() > 0).sum()),
        "years": int(pd.to_datetime(trades.exit_time, utc=True).dt.year.nunique()),
    }


def subset(trades: pd.DataFrame, window: tuple[str, str]) -> pd.DataFrame:
    if trades.empty:
        return trades
    t = pd.to_datetime(trades.entry_time, utc=True)
    return trades[(t >= pd.Timestamp(window[0], tz="UTC")) & (t < pd.Timestamp(window[1], tz="UTC"))]


def choose_configuration(rows: list[dict], timeframe: str) -> dict:
    candidates = [row for row in rows if row["timeframe"] == timeframe and row["window"] == "design"]
    # Require enough observations; reward breadth so one lucky pair cannot win.
    eligible = [row for row in candidates if row["portfolio"]["trades"] >= 100]
    pool = eligible or candidates
    return max(pool, key=lambda row: (row["portfolio"]["sharpe"] + 0.08 * row["positive_pairs"], row["portfolio"]["mean_r"]))


def random_entry_null(df: pd.DataFrame, pair: str, trades: pd.DataFrame, hold: int, seed: int, draws: int = 300) -> dict:
    """Matched same-side entries with each real trade's stop/target ATR geometry."""
    if trades.empty:
        return {"draws": draws, "actual_mean_r": None, "null_mean_r": None, "p_value": None}
    rng = np.random.default_rng(seed)
    av = atr(df, 14).bfill().to_numpy(float)
    slip = SLIPPAGE_PIPS * PIP[pair]
    test_start = df.index.searchsorted(pd.Timestamp(WINDOWS["test"][0], tz="UTC"))
    test_end = df.index.searchsorted(pd.Timestamp(WINDOWS["test"][1], tz="UTC")) - hold - 2
    candidates = np.arange(test_start, max(test_start + 1, test_end))
    intraday = len(df.index) < 2 or (df.index[1] - df.index[0]) < pd.Timedelta(hours=12)
    if intraday:
        candidates = candidates[~np.isin(df.index[candidates].hour, [21, 22])]
    null_means = []
    for _ in range(draws):
        values = []
        for row in trades.itertuples():
            i = int(rng.choice(candidates))
            side = int(row.side)
            risk_atr = float(row.risk) / max(av[int(row.entry_i)], 1e-12)
            target_r = float(row.target_r)
            entry = (df.ao.iat[i] + slip) if side > 0 else (df.bo.iat[i] - slip)
            risk = risk_atr * av[i]
            stop = entry - side * risk
            target = entry + side * target_r * risk
            end = min(len(df) - 1, i + hold)
            px = df.bc.iat[end] - slip if side > 0 else df.ac.iat[end] + slip
            for j in range(i, end + 1):
                if side > 0:
                    if df.bl.iat[j] <= stop:
                        px = min(df.bo.iat[j], stop) - slip; end = j; break
                    if df.bh.iat[j] >= target:
                        px = target - slip; end = j; break
                else:
                    if df.ah.iat[j] >= stop:
                        px = max(df.ao.iat[j], stop) + slip; end = j; break
                    if df.al.iat[j] <= target:
                        px = target + slip; end = j; break
            days = max((df.index[end] - df.index[i]).total_seconds() / 86400.0, 0.0)
            values.append(side * (px - entry) / risk - ADVERSE_FINANCING_RATE * days / 365.0 * entry / risk)
        null_means.append(float(np.mean(values)))
    actual = float(trades.net_r.mean())
    return {
        "draws": draws,
        "actual_mean_r": actual,
        "null_mean_r": float(np.mean(null_means)),
        "null_sd": float(np.std(null_means, ddof=1)),
        "p_value": float((1 + np.sum(np.asarray(null_means) >= actual)) / (draws + 1)),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = {(pair, tf): bars(pair, tf) for tf in TF_SPEC for pair in MAJORS}
    pivots = {
        (pair, tf, threshold): confirmed_pivots(data[(pair, tf)], threshold)
        for tf in TF_SPEC for pair in MAJORS for threshold in THRESHOLDS
    }
    grid_rows: list[dict] = []
    trade_cache: dict[tuple, pd.DataFrame] = {}
    for tf, spec in TF_SPEC.items():
        for threshold in THRESHOLDS:
            for tolerance in TOLERANCES:
                signal_cache = {
                    pair: pattern_signals(
                        data[(pair, tf)], pivots[(pair, tf, threshold)],
                        tolerance=tolerance,
                        min_sep=spec["min_sep"], max_sep=spec["max_sep"],
                        confirm_wait=spec["confirm_wait"],
                    ) for pair in MAJORS
                }
                for stop_pad in STOP_PADS:
                    for target_mult in TARGET_MULTIPLIERS:
                        key = (tf, threshold, tolerance, stop_pad, target_mult)
                        all_trades = []
                        for pair in MAJORS:
                            trade = backtest(data[(pair, tf)], pair, signal_cache[pair], stop_pad=stop_pad, target_mult=target_mult, hold=spec["hold"])
                            all_trades.append(trade)
                        combined = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()
                        trade_cache[key] = combined
                        for window_name, window_value in WINDOWS.items():
                            part = subset(combined, window_value)
                            per_pair = {pair: metrics(part[part.pair == pair]) for pair in MAJORS}
                            grid_rows.append({
                                "timeframe": tf, "threshold_atr": threshold, "tolerance_atr": tolerance,
                                "stop_pad_atr": stop_pad, "target_height": target_mult,
                                "window": window_name, "portfolio": metrics(part),
                                "positive_pairs": sum(value["mean_r"] > 0 for value in per_pair.values()),
                                "per_pair": per_pair,
                            })
    selected = {tf: choose_configuration(grid_rows, tf) for tf in TF_SPEC}
    final: dict[str, dict] = {}
    final_trade_frames = []
    for tf, choice in selected.items():
        params = {name: choice[name] for name in ("threshold_atr", "tolerance_atr", "stop_pad_atr", "target_height")}
        key = (tf, params["threshold_atr"], params["tolerance_atr"], params["stop_pad_atr"], params["target_height"])
        trades = trade_cache[key].copy()
        trades["timeframe"] = tf
        final_trade_frames.append(trades)
        windows = {}
        for window_name, window_value in WINDOWS.items():
            part = subset(trades, window_value)
            windows[window_name] = {
                "portfolio": metrics(part),
                "per_pair": {pair: metrics(part[part.pair == pair]) for pair in MAJORS},
                "W": metrics(part[part.pattern == "W"]),
                "M": metrics(part[part.pattern == "M"]),
            }
        test_null = {}
        for pair_index, pair in enumerate(MAJORS):
            pair_test = subset(trades[trades.pair == pair], WINDOWS["test"])
            test_null[pair] = random_entry_null(data[(pair, tf)], pair, pair_test, TF_SPEC[tf]["hold"], seed=9300 + pair_index + 100 * list(TF_SPEC).index(tf))
        final[tf] = {"selected_on_design": params, "windows": windows, "test_random_entry_null": test_null}

    all_final = pd.concat(final_trade_frames, ignore_index=True)
    all_final.to_csv(OUT / "trades.csv.gz", index=False, compression="gzip")
    pd.DataFrame([
        {
            "timeframe": row["timeframe"], "window": row["window"],
            "threshold_atr": row["threshold_atr"], "tolerance_atr": row["tolerance_atr"],
            "stop_pad_atr": row["stop_pad_atr"], "target_height": row["target_height"],
            "positive_pairs": row["positive_pairs"], **row["portfolio"],
        } for row in grid_rows
    ]).to_csv(OUT / "grid.csv.gz", index=False, compression="gzip")
    result = {
        "protocol": {"windows": WINDOWS, "timeframe_specs": TF_SPEC, "slippage_pips_per_side": SLIPPAGE_PIPS, "adverse_financing_rate": ADVERSE_FINANCING_RATE, "pairs": MAJORS},
        "selected": final,
    }
    (OUT / "results.json").write_text(json.dumps(result, indent=2, sort_keys=True))
    audit = {
        "causal": True,
        "signals": int(len(all_final)),
        "minimum_causal_delay_bars": int(all_final.causal_delay_bars.min()) if len(all_final) else None,
        "entries_after_signals": bool((pd.to_datetime(all_final.entry_time, utc=True) > pd.to_datetime(all_final.signal_time, utc=True)).all()) if len(all_final) else True,
        "data_last_bar": {f"{pair}_{tf}": str(frame.index[-1]) for (pair, tf), frame in data.items()},
    }
    (OUT / "audit.json").write_text(json.dumps(audit, indent=2, sort_keys=True))
    print(json.dumps({"output": str(OUT), "audit": audit, "selected": {tf: {"params": value["selected_on_design"], "test": value["windows"]["test"]["portfolio"]} for tf, value in final.items()}}, indent=2))


if __name__ == "__main__":
    main()
