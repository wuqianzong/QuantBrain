"""Step 3: does a correlated pair's P1/P2 signal substitute for EUR/USD's DI gate?

The user hypothesis: when EUR/USD's H4 DI[-2] gate blocks an otherwise valid
P1/P2 entry, a correlated pair that passed its own gates and fired P1/P2 in the
matching direction should be allowed to admit the EUR/USD trade.

Gate modes
----------
baseline    : production EUR/USD gate (H4 DI[-2] sign must match the profile).
no_di       : identical entry except the DI sign test is removed.
xp_only     : identical entry except the DI test is replaced by cross-pair confirmation.
di_or_xp    : admit if the DI test passes *or* the cross-pair confirms (base trades kept).
blocked_all : the cohort the DI gate currently rejects (all other entry rules pass).
blocked_xp  : the subset of that rejected cohort that a correlated pair confirms.

Cross-pair confirmation at bar t means the mapped pair-B signal fired on bar t
or within the previous `lag` M5 bars.  The direction map is frozen from the
discovery-window correlation sign: a negatively correlated pair's P1 confirms a
EUR/USD P2 and vice versa.

Protocol
--------
Discovery 2015-04-01 .. 2021-01-01, validation 2021-01-01 .. 2024-01-01,
untouched 2024-01-01 .. 2026-09-04.  Pair and lag selection is a discovery
decision; validation and untouched windows are reported but not used to choose.

Run:
    python3 -m research.oanda_rule_based.cross_pair_gate_study scan
    python3 -m research.oanda_rule_based.cross_pair_gate_study confirm
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from quantbrain.domain import OrderSide, Quote  # noqa: E402
from quantbrain.strategies.rule_based_trend import MacdCross  # noqa: E402
from quantbrain.strategies.rule_based_trend_exits import (  # noqa: E402
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    UptrendExitFamily,
)
from research.oanda_rule_based.backtest import (  # noqa: E402
    HistoricalSnapshots,
    Pending,
    Position,
    _h4_indices,
    _latest_closed,
    _pnl,
    _prepare_scope,
    _scope_name,
)
from research.oanda_rule_based.cross_pair_common import (  # noqa: E402
    load_h4,
    load_m15,
    load_m5_ask,
    load_m5_bid,
)
from research.oanda_rule_based.cross_pair_signals import (  # noqa: E402
    _aggregate,
    build_window,
)
from research.oanda_rule_based.review_threshold_variant import metrics  # noqa: E402

OUT = ROOT / "artifacts/oanda_rule_based/cross_pair_gate"
START, END = "2015-04-01", "2026-09-04"
WINDOWS = {
    "discovery": ("2015-04-01", "2021-01-01"),
    "validation": ("2021-01-01", "2024-01-01"),
    "untouched": ("2024-01-01", "2026-09-04"),
}
# Frozen discovery-window correlation sign.  Positive: pair-B price moves with
# EUR/USD.  Negative: pair-B price moves against EUR/USD.
PAIR_SIGN = {
    "USD_CHF": -1,
    "GBP_USD": 1,
    "AUD_USD": 1,
    "USD_CAD": -1,
    "USD_JPY": -1,
    "EUR_JPY": 1,
    "GBP_JPY": 1,
    "AUD_JPY": 1,
}


@dataclass
class Frame:
    bid: pd.DataFrame
    ask: pd.DataFrame
    h4: pd.DataFrame
    common: pd.DatetimeIndex
    series: dict[str, HistoricalSnapshots]
    first: int
    n: int
    bar_m15: np.ndarray
    bar_m30: np.ndarray
    bar_h4: np.ndarray
    bar_cur_h4: np.ndarray
    bar_scope: np.ndarray
    di_sign: np.ndarray
    nd1_code: np.ndarray
    nd2_code: np.ndarray
    nd1_entry: np.ndarray
    nd1_stop: np.ndarray
    nd1_tp: np.ndarray
    nd2_entry: np.ndarray
    nd2_stop: np.ndarray
    nd2_tp: np.ndarray
    nd2_exp: np.ndarray


def prepare(start: str = START, end: str = END) -> Frame:
    arrays = build_window("EUR_USD", start, end)
    bid = load_m5_bid("EUR_USD")[["open", "high", "low", "close", "volume"]]
    ask = load_m5_ask("EUR_USD")[["open", "high", "low", "close", "volume"]]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    start_ts, end_ts = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    warm = start_ts - pd.Timedelta(days=420)
    bid = bid[(bid.index >= warm) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warm) & (ask.index < end_ts)]
    assert len(bid) == len(arrays["ts"]), (len(bid), len(arrays["ts"]))
    assert np.array_equal(bid.index.to_numpy(dtype="datetime64[ns]"), arrays["ts"])

    m15 = load_m15("EUR_USD")
    m30 = _aggregate(m15, 30)
    h4 = load_h4("EUR_USD", m15)
    m15w = m15[(m15.index >= warm) & (m15.index < end_ts)]
    m30w = m30[(m30.index >= warm) & (m30.index < end_ts)]
    h4w = h4[(h4.index >= warm) & (h4.index < end_ts)]
    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15w, "M15"),
        "M30": HistoricalSnapshots(m30w, "M30"),
        "H4": HistoricalSnapshots(h4w, "H4"),
    }
    _prepare_scope(series["M30"])
    first = max(260, int(bid.index.searchsorted(start_ts, side="left")))
    n = len(bid)
    bar_m15 = np.full(n, -1, dtype=np.int32)
    bar_m30 = np.full(n, -1, dtype=np.int32)
    bar_h4 = np.full(n, -1, dtype=np.int32)
    bar_cur_h4 = np.full(n, -1, dtype=np.int32)
    bar_scope = np.empty(n, dtype=object)
    valid = arrays["valid"] > 0
    h4_index = h4w.index
    for bi in range(first, n):
        if not valid[bi]:
            bar_scope[bi] = "H4"
            continue
        eob = bid.index[bi] + pd.Timedelta(minutes=5)
        bar_m15[bi] = _latest_closed(m15w.index, eob, 15)
        bar_m30[bi] = _latest_closed(m30w.index, eob, 30)
        bar_cur_h4[bi], bar_h4[bi] = _h4_indices(h4_index, eob)
        bar_scope[bi] = _scope_name(series["M30"], int(bar_m30[bi]))

    return Frame(
        bid=bid, ask=ask, h4=h4w, common=bid.index, series=series, first=first, n=n,
        bar_m15=bar_m15, bar_m30=bar_m30, bar_h4=bar_h4, bar_cur_h4=bar_cur_h4, bar_scope=bar_scope,
        di_sign=arrays["di_sign"],
        nd1_code=arrays["nd1_code"], nd2_code=arrays["nd2_code"],
        nd1_entry=arrays["nd1_entry"], nd1_stop=arrays["nd1_stop"], nd1_tp=arrays["nd1_tp"],
        nd2_entry=arrays["nd2_entry"], nd2_stop=arrays["nd2_stop"], nd2_tp=arrays["nd2_tp"], nd2_exp=arrays["nd2_exp"],
    )


def _decision(frame: Frame, profile: int, bar: int):
    """Rebuild the stored no-DI RuleBasedEntryDecision for one bar."""
    from quantbrain.strategies.rule_based_trend import EntryOrderType, RuleBasedEntryDecision

    if profile == 1:
        if frame.nd1_code[bar] == 0:
            return None
        return RuleBasedEntryDecision(
            profile=1, strategy_id="rule_profile_1_uptrend", side=OrderSide.BUY,
            order_type=EntryOrderType.MARKET, entry_price=float(frame.nd1_entry[bar]),
            stop_loss=float(frame.nd1_stop[bar]), take_profit=float(frame.nd1_tp[bar]),
            legacy_magic=73834, exit_magic_prefix=73834,
            expiration_minutes=960, reason="P1 no-DI",
        )
    if frame.nd2_code[bar] == 0:
        return None
    order_type = EntryOrderType.LIMIT if frame.nd2_code[bar] == 2 else EntryOrderType.MARKET
    return RuleBasedEntryDecision(
        profile=2, strategy_id="rule_profile_2_downtrend", side=OrderSide.SELL,
        order_type=order_type, entry_price=float(frame.nd2_entry[bar]),
        stop_loss=float(frame.nd2_stop[bar]), take_profit=float(frame.nd2_tp[bar]),
        legacy_magic=63834, exit_magic_prefix=63834,
        expiration_minutes=int(frame.nd2_exp[bar]), reason="P2 no-DI",
    )


def confirmation_arrays(frame: Frame, symbol: str, *, market_only: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Last EUR/USD bar index at which pair-B confirmed a BUY / SELL respectively."""
    b = build_window(symbol, START, END)
    n = frame.n
    sign = PAIR_SIGN.get(symbol, 1)
    # B signal bars by direction after applying the frozen sign map.
    p1 = b["p1_code"] > 0
    p2 = b["p2_code"] > 0
    if market_only:
        p1 = b["p1_code"] == 1
        p2 = b["p2_code"] == 1
    buy_bars = b["ts"][p1 if sign > 0 else p2]
    sell_bars = b["ts"][p2 if sign > 0 else p1]

    ts = frame.common.to_numpy(dtype="datetime64[ns]")
    last_buy = np.full(n, -10**9, dtype=np.int64)
    last_sell = np.full(n, -10**9, dtype=np.int64)
    for arr, target in ((buy_bars, last_buy), (sell_bars, last_sell)):
        idx = np.searchsorted(ts, arr, side="left")
        idx = idx[idx < n]
        # A signal known at its own bar's close is first actionable on the next
        # EUR/USD bar at or after that timestamp (searchsorted left handles it).
        target[idx] = idx
    np.maximum.accumulate(last_buy, out=last_buy)
    np.maximum.accumulate(last_sell, out=last_sell)
    return last_buy, last_sell


def simulate(
    frame: Frame,
    mode: str,
    *,
    last_buy: np.ndarray | None = None,
    last_sell: np.ndarray | None = None,
    lag: int = 0,
    units: float = 1000.0,
    xp_di: np.ndarray | None = None,
    di_on: np.ndarray | None = None,
    di_sign_override: np.ndarray | None = None,
    di_override_mask: np.ndarray | None = None,
    gate_long: np.ndarray | None = None,
    gate_short: np.ndarray | None = None,
    units_blocked: float | None = None,
    size_by_di: bool = False,
    ignore_take_profit: bool = False,
    trail_atr: float | None = None,
    trail_from_r: float = 3.0,
    slippage_pips: float = 0.1,
) -> pd.DataFrame:
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    position: Position | None = None
    pending: Pending | None = None
    last_activity_h4: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    slip = slippage_pips * 0.0001

    bo = frame.bid.open.to_numpy(float); bh = frame.bid.high.to_numpy(float)
    bl = frame.bid.low.to_numpy(float); bc = frame.bid.close.to_numpy(float)
    ao = frame.ask.open.to_numpy(float); ah = frame.ask.high.to_numpy(float)
    al = frame.ask.low.to_numpy(float); ac = frame.ask.close.to_numpy(float)

    def cross_ok(profile: int, bar: int) -> bool:
        if last_buy is None:
            return False
        ref = last_buy[bar] if profile == 1 else last_sell[bar]
        return bar - ref <= lag

    def xp_di_ok(profile: int, bar: int) -> bool:
        if xp_di is None:
            return False
        return xp_di[bar] > 0 if profile == 1 else xp_di[bar] < 0

    def gate(profile: int, bar: int) -> bool:
        if mode == "baseline" and gate_long is not None and gate_short is not None:
            return bool(gate_long[bar] if profile == 1 else gate_short[bar])
        sign = frame.di_sign[bar]
        if di_sign_override is not None and di_override_mask is not None and di_override_mask[bar]:
            sign = di_sign_override[bar]
        di_ok = sign > 0 if profile == 1 else sign < 0
        if di_on is not None and not di_on[bar]:
            di_ok = True  # the DI test is not enforced in this bar's session
        if mode == "baseline":
            return bool(di_ok)
        if mode == "no_di":
            return True
        if mode == "di_or_xp":
            return bool(di_ok) or cross_ok(profile, bar)
        if mode == "xp_only":
            return cross_ok(profile, bar)
        if mode == "blocked_all":
            return not bool(di_ok)
        if mode == "blocked_xp":
            return (not bool(di_ok)) and cross_ok(profile, bar)
        if mode in ("xp_di", "di_or_xpdi", "di_and_xpdi"):
            xp = xp_di_ok(profile, bar)
            if mode == "xp_di":
                return xp
            if mode == "di_or_xpdi":
                return bool(di_ok) or xp
            return bool(di_ok) and xp
        raise ValueError(mode)

    def close_pos(ts, price, reason, cur_h4):
        nonlocal position
        assert position is not None
        net = _pnl(position, price, position.units)
        results.append({
            "profile": position.profile, "side": position.side.value,
            "entry_time": position.entry_time, "exit_time": ts,
            "entry_price": position.entry_price, "exit_price": price,
            "net_usd": net, "net_r": net / position.initial_risk_usd,
            "holding_hours": (ts - position.entry_time).total_seconds() / 3600.0,
            "exit_reason": reason,
        })
        last_activity_h4[position.profile] = cur_h4
        position = None

    for bi in range(frame.first, frame.n):
        m15_i = frame.bar_m15[bi]
        if m15_i < 0:
            continue
        ts = frame.common[bi]
        cur_h4 = int(frame.bar_cur_h4[bi])

        if pending is not None:
            if ts >= pending.expiry_time:
                pending = None
            elif ah[bi] >= pending.decision.entry_price:
                fill = max(ao[bi], pending.decision.entry_price) - slip
                risk = abs(pending.decision.stop_loss - fill) * pending.units
                position = Position(2, OrderSide.SELL, ts, cur_h4, fill, pending.decision.stop_loss,
                                    pending.decision.take_profit, risk, units=pending.units)
                pending = None

        if position is not None:
            if position.side is OrderSide.BUY:
                if bl[bi] <= position.stop_loss:
                    close_pos(ts, min(bo[bi], position.stop_loss) - slip, f"protective_stop:{position.last_protection_reason}", cur_h4)
                elif bh[bi] >= position.take_profit and not ignore_take_profit:
                    close_pos(ts, max(bo[bi], position.take_profit) - slip, "take_profit", cur_h4)
            else:
                if ah[bi] >= position.stop_loss:
                    close_pos(ts, max(ao[bi], position.stop_loss) + slip, f"protective_stop:{position.last_protection_reason}", cur_h4)
                elif al[bi] <= position.take_profit and not ignore_take_profit:
                    close_pos(ts, min(ao[bi], position.take_profit) + slip, "take_profit", cur_h4)

        if position is not None:
            sm5 = frame.series["M5"].snapshot(bi)
            sm15 = frame.series["M15"].snapshot(int(m15_i))
            sh4 = frame.series["H4"].snapshot(int(frame.bar_h4[bi]))
            sc = frame.series["M30"].snapshot(int(frame.bar_m30[bi])) if frame.bar_scope[bi] == "M30" else sh4
            ec = ExitFamilyContext(sm5, sm15, sc, sh4)
            is_buy = position.side is OrderSide.BUY
            exe_close = bc[bi] if is_buy else ac[bi]
            profit = _pnl(position, exe_close, position.units)
            managed = ManagedPosition("1", "EUR_USD", position.side, 73834 if position.profile == 1 else 63834,
                                      position.entry_price, bc[bi], profit, position.stop_loss, position.take_profit,
                                      max(0, cur_h4 - position.entry_h4_index))
            if position.profile == 1:
                dec = up_exit.evaluate(managed, ec)
            else:
                dec, position.track = down_exit.evaluate(managed, ec, position.track)
            if dec is not None:
                if dec.close_immediately:
                    close_pos(ts, exe_close - slip if is_buy else exe_close + slip, dec.reason, cur_h4)
                else:
                    position.stop_loss, position.take_profit, position.last_protection_reason = dec.stop_loss, dec.take_profit, dec.reason

            if trail_atr is not None and position is not None:
                risk0 = position.initial_risk_usd / position.units if position.units else 0.0
                if risk0 > 0 and profit >= trail_from_r * risk0:
                    atr_val = float(np.asarray(frame.series["H4"].values["atr"], float)[int(frame.bar_h4[bi])])
                    if position.side is OrderSide.BUY:
                        position.stop_loss = max(position.stop_loss, bc[bi] - trail_atr * atr_val)
                    else:
                        position.stop_loss = min(position.stop_loss, bc[bi] + trail_atr * atr_val)

        if position is None and pending is None:
            for profile in (1, 2):
                if last_activity_h4.get(profile) == cur_h4:
                    continue
                if not gate(profile, bi):
                    continue
                dec = _decision(frame, profile, bi)
                if dec is None:
                    continue
                last_activity_h4[profile] = cur_h4
                di_ok_here = frame.di_sign[bi] > 0 if profile == 1 else frame.di_sign[bi] < 0
                entry_units = units_blocked if (size_by_di and units_blocked is not None and not di_ok_here) else units
                if dec.order_type.value == "LIMIT":
                    pending = Pending(dec, ts, ts + pd.Timedelta(minutes=dec.expiration_minutes), cur_h4, units=entry_units)
                else:
                    fill = (ac[bi] + slip) if dec.side is OrderSide.BUY else (bc[bi] - slip)
                    risk = abs(dec.stop_loss - fill) * entry_units
                    position = Position(dec.profile, dec.side, ts, cur_h4, fill, dec.stop_loss, dec.take_profit, risk, units=entry_units)
                break

    if position is not None:
        fi = frame.n - 1
        raw = float(bc[fi] if position.side is OrderSide.BUY else ac[fi])
        close_pos(frame.common[fi], raw - slip if position.side is OrderSide.BUY else raw + slip, "end_of_test", int(frame.bar_cur_h4[fi]))
    return pd.DataFrame(results)


def window_metrics(ledger: pd.DataFrame) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    entry = pd.to_datetime(ledger["entry_time"], utc=True) if not ledger.empty else None
    for name, (start, end) in WINDOWS.items():
        if ledger.empty:
            out[name] = {"trades": 0, "net_r": 0.0, "net_usd": 0.0, "pf": 0.0, "max_dd_r": 0.0}
            continue
        mask = (entry >= pd.Timestamp(start, tz="UTC")) & (entry < pd.Timestamp(end, tz="UTC"))
        m = metrics(ledger[mask])
        out[name] = {
            "trades": int(m.get("trades", 0)),
            "win_rate": round(float(m.get("win_rate", 0.0)), 3),
            "pf": round(float(m.get("pf", 0.0)), 3),
            "net_usd": round(float(m.get("net_usd", 0.0)), 2),
            "net_r": round(float(m.get("net_r", 0.0)), 2),
            "max_dd_r": round(float(m.get("max_dd_r", 0.0)), 2),
            "avg_hours": round(float(m.get("avg_hours", 0.0)), 1),
            "t_stat": round(float(m.get("t_stat", 0.0)), 2),
        }
    return out


def xp_di_series(frame: Frame, symbol: str) -> np.ndarray:
    """Pair-B H4 DI[-2] sign mapped onto EUR/USD bars (+1 = supports EUR/USD BUY)."""
    b = build_window(symbol, START, END)
    ts = frame.common.to_numpy(dtype="datetime64[ns]")
    idx = np.searchsorted(b["ts"], ts, side="right") - 1
    mapped = np.zeros(frame.n, dtype=np.int8)
    ok = idx >= 0
    mapped[ok] = b["di_sign"][idx[ok]]
    return mapped * PAIR_SIGN[symbol]


def run(mode: str, *, symbol: str | None = None, lag: int = 0, frame: Frame | None = None,
        market_only: bool = False) -> pd.DataFrame:
    frame = frame or prepare()
    if symbol is None:
        return simulate(frame, mode)
    if mode in ("xp_di", "di_or_xpdi", "di_and_xpdi"):
        return simulate(frame, mode, xp_di=xp_di_series(frame, symbol))
    last_buy, last_sell = confirmation_arrays(frame, symbol, market_only=market_only)
    return simulate(frame, mode, last_buy=last_buy, last_sell=last_sell, lag=lag)


def _fmt(rows: list[dict]) -> str:
    return pd.DataFrame(rows).to_string(index=False)


_FRAME: Frame | None = None


def _init_worker(frame: Frame) -> None:
    global _FRAME
    _FRAME = frame


def _worker(task: tuple[str, str | None, int]) -> tuple[tuple[str, str | None, int], dict, pd.DataFrame]:
    mode, symbol, lag = task
    ledger = run(mode, symbol=symbol, lag=lag, frame=_FRAME)
    return task, window_metrics(ledger), ledger


def _run_tasks(tasks: list[tuple[str, str | None, int]], frame: Frame, jobs: int):
    """Evaluate (mode, symbol, lag) tasks, forking the prepared frame when possible."""
    if jobs <= 1:
        for task in tasks:
            mode, symbol, lag = task
            ledger = run(mode, symbol=symbol, lag=lag, frame=frame)
            yield task, window_metrics(ledger), ledger
        return
    import multiprocessing as mp

    ctx = mp.get_context("fork")
    with ctx.Pool(jobs, initializer=_init_worker, initargs=(frame,)) as pool:
        yield from pool.imap(_worker, tasks, chunksize=1)


def _summarise(w: dict[str, dict[str, Any]], prefix: str = "") -> dict[str, Any]:
    disc = w["discovery"]
    return {
        f"{prefix}trades": disc["trades"],
        f"{prefix}net_r": disc["net_r"],
        f"{prefix}net_usd": disc["net_usd"],
        f"{prefix}pf": disc["pf"],
        f"{prefix}dd_r": disc["max_dd_r"],
        f"{prefix}win": disc["win_rate"],
        f"{prefix}t": disc["t_stat"],
        f"{prefix}r_per_dd": round(disc["net_r"] / disc["max_dd_r"], 2) if disc["max_dd_r"] else 0.0,
    }


def scan(jobs: int = 1) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    print(f"prepared EUR/USD {frame.n:,} bars", flush=True)

    anchors = [("baseline", None, 0), ("no_di", None, 0), ("blocked_all", None, 0)]
    tasks = anchors + [("blocked_xp", symbol, lag) for symbol in PAIR_SIGN for lag in (0, 1, 3)]
    results = {}
    for task, w, _ in _run_tasks(tasks, frame, jobs):
        results[task] = w
        print(f"done {task}", flush=True)

    rows = []
    for label in ("baseline", "no_di", "blocked_all"):
        rows.append({"variant": label, **_summarise(results[(label, None, 0)])})
    print("\n=== anchors ===")
    print(_fmt(rows), flush=True)

    grid = []
    for symbol in PAIR_SIGN:
        for lag in (0, 1, 3):
            w = results[("blocked_xp", symbol, lag)]
            row = {"pair": symbol, "lag": lag, **_summarise(w)}
            row["val_net_r"] = w["validation"]["net_r"]
            row["unt_net_r"] = w["untouched"]["net_r"]
            grid.append(row)
    out = pd.DataFrame(grid).sort_values("net_r", ascending=False)
    out.to_csv(OUT / "scan.csv", index=False)
    print("\n=== discovery scan of the DI-blocked cohort (exploratory) ===")
    print(out.to_string(index=False))
    (OUT / "scan.json").write_text(json.dumps({"anchors": rows, "scan": grid}, indent=2), encoding="utf-8")


def confirm(jobs: int = 1) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    tasks = [("baseline", None, 0), ("no_di", None, 0), ("blocked_all", None, 0)]
    tasks += [(mode, symbol, lag) for symbol in PAIR_SIGN for lag in (0, 1, 3)
              for mode in ("blocked_xp", "di_or_xp", "xp_only")]
    report: dict[str, Any] = {}
    for task, w, _ in _run_tasks(tasks, frame, jobs):
        mode, symbol, lag = task
        key = mode if symbol is None else f"{mode}:{symbol}:{lag}"
        report[key] = w
        print(f"done {key}", flush=True)
    (OUT / "confirm.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


def state_scan(jobs: int = 1) -> None:
    """State-level test: pair-B H4 DI[-2] sign substitutes for or gates EUR/USD's DI."""
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    anchors = [("baseline", None, 0), ("no_di", None, 0), ("blocked_all", None, 0)]
    tasks = anchors
    tasks += [(mode, symbol, 0) for symbol in PAIR_SIGN for mode in ("xp_di", "di_or_xpdi", "di_and_xpdi")]
    # Event-level confirmation at H4-scale windows, for the four most correlated pairs.
    tasks += [("blocked_xp", symbol, lag) for symbol in ("USD_CHF", "GBP_USD", "AUD_USD", "EUR_JPY")
              for lag in (12, 48, 96)]
    results = {}
    for task, w, _ in _run_tasks(tasks, frame, jobs):
        results[task] = w
        print(f"done {task}", flush=True)

    rows = []
    for label in ("baseline", "no_di", "blocked_all"):
        rows.append({"variant": label, **_summarise(results[(label, None, 0)])})
    print("\n=== anchors ===")
    print(_fmt(rows), flush=True)

    grid = []
    for symbol in PAIR_SIGN:
        for mode in ("xp_di", "di_or_xpdi", "di_and_xpdi"):
            w = results[(mode, symbol, 0)]
            grid.append({"pair": symbol, "mode": mode, **_summarise(w),
                         "val_net_r": w["validation"]["net_r"],
                         "unt_net_r": w["untouched"]["net_r"]})
    out = pd.DataFrame(grid).sort_values(["mode", "net_r"], ascending=[True, False])
    out.to_csv(OUT / "state_scan.csv", index=False)
    print("\n=== cross-pair DI state substitution (discovery) ===")
    print(out.to_string(index=False), flush=True)

    event = []
    for symbol in ("USD_CHF", "GBP_USD", "AUD_USD", "EUR_JPY"):
        for lag in (12, 48, 96):
            w = results[("blocked_xp", symbol, lag)]
            event.append({"pair": symbol, "lag": lag, **_summarise(w),
                          "val_net_r": w["validation"]["net_r"],
                          "unt_net_r": w["untouched"]["net_r"]})
    print("\n=== event confirmation at H4-scale windows (discovery) ===")
    print(pd.DataFrame(event).to_string(index=False))
    (OUT / "state_scan.json").write_text(json.dumps({"anchors": rows, "state": grid, "event": event}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "scan"
    jobs = 1
    if "--jobs" in sys.argv:
        jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
    t0 = time.time()
    if cmd == "scan":
        scan(jobs=jobs)
    elif cmd == "state":
        state_scan(jobs=jobs)
    elif cmd == "confirm":
        confirm(jobs=jobs)
    else:
        raise SystemExit(f"unknown command {cmd}")
    print(f"done in {time.time() - t0:.0f}s")
