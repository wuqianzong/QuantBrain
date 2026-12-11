"""Causal Python verification of P1/P2 Cond_ADX_Max2 (1000 + 500) with
strict-child Slot 2 rule (Slot 2 never outlives or blocks Slot 1).

Compares:
- baseline_1000: True 1-slot production baseline
- adx24.3_1000_500_orig: Original report rule (Slot 2 may linger & block Slot 1)
- adx24.3_1000_500_child: Updated strict-child rule (close Slot 2 & cancel Slot 2
  pending LIMIT whenever Slot 1 closes; isolate Slot 1 H4 cooldown)
- adx24.3_1000_1000_child: Strict-child rule at 1000 + 1000
- adx25.0_1000_500_child: Strict-child rule at round ADX >= 25.0
"""
from __future__ import annotations

import concurrent.futures
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from quantbrain.domain import OrderSide, Quote
from quantbrain.strategies.rule_based_trend import (
    MacdCross,
    RuleBasedEntryDecision,
    RuleBasedTrendContext,
    RuleBasedTrendEntries,
    current_macd_cross,
    infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    SellProfitTrack,
    UptrendExitFamily,
)
from quantbrain.strategies.rule_based_trend_presets import load_rule_based_portfolio
from research.oanda_profile5.timeframe_sweep import _frame, aggregate
from research.oanda_rule_based.backtest import (
    HistoricalSnapshots,
    _h4_indices,
    _latest_closed,
    _prepare_scope,
    _scope_name,
)

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config/p1p2_pairs.production.json"
OUT_DIR = ROOT / "artifacts/oanda_rule_based/verify_cond_adx_max2_child"

IS_START = "2015-01-01"
IS_END = "2026-01-01"


@dataclass(frozen=True)
class VariantSpec:
    name: str
    max_positions: int
    adx_threshold: float | None = None
    adx_index: int = -1
    slot1_units: float = 1000.0
    slot2_units: float = 500.0
    slot2_scale_mult: float = 0.5
    strict_child_slot2: bool = False


@dataclass
class SlotPosition:
    slot: int
    profile: int
    side: OrderSide
    entry_time: pd.Timestamp
    entry_h4_index: int
    entry_price: float
    stop_loss: float
    take_profit: float
    units: float
    exit_scale_mult: float
    initial_risk_usd: float
    entry_adx: float
    track: SellProfitTrack = field(default_factory=SellProfitTrack)
    last_protection_reason: str = "initial"


@dataclass
class SlotPending:
    slot: int
    decision: RuleBasedEntryDecision
    created_time: pd.Timestamp
    expiry_time: pd.Timestamp
    created_h4_index: int
    units: float
    exit_scale_mult: float
    entry_adx: float


class VariantEngine:
    def __init__(
        self,
        spec: VariantSpec,
        instrument: str,
        pip_size: float,
        slip: float,
        base_exit_scales: dict[int, float],
        exit_config: Any,
    ) -> None:
        self.spec = spec
        self.instrument = instrument
        self.is_jpy = instrument.endswith("_JPY")
        self.pip_size = pip_size
        self.slip = slip
        self.base_exit_scales = base_exit_scales
        self.exit_config = exit_config
        self.up_exit = UptrendExitFamily()
        self.down_exit = DowntrendExitFamily()
        self.positions: list[SlotPosition] = []
        self.pending: SlotPending | None = None
        self.slot1_last_activity_h4: dict[int, int] = {}
        self.slot2_last_activity_h4: dict[int, int] = {}
        self.results: list[dict[str, Any]] = []
        self.trade_seq = 0

    def _pnl_usd(self, side: OrderSide, entry_price: float, exit_price: float, units: float) -> float:
        direction = 1.0 if side is OrderSide.BUY else -1.0
        quote_pnl = direction * (exit_price - entry_price) * units
        return quote_pnl / exit_price if self.is_jpy else quote_pnl

    def _risk_usd(self, fill: float, stop: float, units: float) -> float:
        quote_risk = abs(stop - fill) * units
        return quote_risk / fill if self.is_jpy else quote_risk

    def _record_activity(self, slot: int, profile: int, current_h4: int) -> None:
        if self.spec.strict_child_slot2:
            if slot == 1:
                self.slot1_last_activity_h4[profile] = current_h4
                self.slot2_last_activity_h4[profile] = current_h4
            else:
                self.slot2_last_activity_h4[profile] = current_h4
        else:
            self.slot1_last_activity_h4[profile] = current_h4
            self.slot2_last_activity_h4[profile] = current_h4

    def _close_position(
        self,
        pos: SlotPosition,
        timestamp: pd.Timestamp,
        price: float,
        reason: str,
        current_h4: int,
    ) -> None:
        net = self._pnl_usd(pos.side, pos.entry_price, price, pos.units)
        self.results.append(
            {
                "slot": pos.slot,
                "profile": pos.profile,
                "side": pos.side.value,
                "units": pos.units,
                "entry_time": pos.entry_time,
                "exit_time": timestamp,
                "entry_price": pos.entry_price,
                "exit_price": price,
                "net_usd": net,
                "net_r": net / pos.initial_risk_usd if pos.initial_risk_usd > 0 else 0.0,
                "initial_risk_usd": pos.initial_risk_usd,
                "holding_hours": (timestamp - pos.entry_time).total_seconds() / 3600.0,
                "exit_reason": reason,
                "entry_adx": pos.entry_adx,
            }
        )
        self._record_activity(pos.slot, pos.profile, current_h4)

    def _cleanup_orphan_slot2(
        self,
        timestamp: pd.Timestamp,
        bid_c: float,
        ask_c: float,
        current_h4: int,
    ) -> None:
        """Close any remaining Slot 2 and cancel any pending Slot 2 LIMIT."""
        if self.pending is not None and self.pending.slot == 2:
            self.pending = None
        if not self.positions:
            return
        remaining: list[SlotPosition] = []
        for pos in self.positions:
            if pos.slot == 2:
                is_buy = pos.side is OrderSide.BUY
                px = (bid_c - self.slip) if is_buy else (ask_c + self.slip)
                self._close_position(pos, timestamp, px, "parent_slot1_closed", current_h4)
            else:
                remaining.append(pos)
        self.positions = remaining

    def step(
        self,
        timestamp: pd.Timestamp,
        end_of_bar: pd.Timestamp,
        current_h4: int,
        bid_o: float,
        bid_h: float,
        bid_l: float,
        bid_c: float,
        ask_o: float,
        ask_h: float,
        ask_l: float,
        ask_c: float,
        snapshots: dict[str, Any],
        scope_name: str,
        context: RuleBasedTrendContext,
        entries: RuleBasedTrendEntries,
    ) -> None:
        # 1. Pending LIMIT order fill / expiration
        if self.pending is not None:
            if self.spec.strict_child_slot2 and self.pending.slot == 2 and not any(p.slot == 1 for p in self.positions):
                self.pending = None
            elif timestamp >= self.pending.expiry_time:
                self.pending = None
            elif ask_h >= self.pending.decision.entry_price:
                p = self.pending
                fill = max(ask_o, p.decision.entry_price) - self.slip
                risk = self._risk_usd(fill, p.decision.stop_loss, p.units)
                self.positions.append(
                    SlotPosition(
                        slot=p.slot,
                        profile=2,
                        side=OrderSide.SELL,
                        entry_time=timestamp,
                        entry_h4_index=current_h4,
                        entry_price=fill,
                        stop_loss=p.decision.stop_loss,
                        take_profit=p.decision.take_profit,
                        units=p.units,
                        exit_scale_mult=p.exit_scale_mult,
                        initial_risk_usd=risk,
                        entry_adx=p.entry_adx,
                    )
                )
                self.pending = None

        # 2. Protective SL / TP checks (stop-first)
        if self.positions:
            slot1_closed = False
            survivors: list[SlotPosition] = []
            for pos in self.positions:
                closed = False
                if pos.side is OrderSide.BUY:
                    if bid_l <= pos.stop_loss:
                        self._close_position(
                            pos,
                            timestamp,
                            min(bid_o, pos.stop_loss) - self.slip,
                            f"protective_stop:{pos.last_protection_reason}",
                            current_h4,
                        )
                        closed = True
                    elif bid_h >= pos.take_profit:
                        self._close_position(
                            pos,
                            timestamp,
                            max(bid_o, pos.take_profit) - self.slip,
                            "take_profit",
                            current_h4,
                        )
                        closed = True
                else:
                    if ask_h >= pos.stop_loss:
                        self._close_position(
                            pos,
                            timestamp,
                            max(ask_o, pos.stop_loss) + self.slip,
                            f"protective_stop:{pos.last_protection_reason}",
                            current_h4,
                        )
                        closed = True
                    elif ask_l <= pos.take_profit:
                        self._close_position(
                            pos,
                            timestamp,
                            min(ask_o, pos.take_profit) + self.slip,
                            "take_profit",
                            current_h4,
                        )
                        closed = True
                if closed:
                    if pos.slot == 1:
                        slot1_closed = True
                else:
                    survivors.append(pos)
            self.positions = survivors
            if self.spec.strict_child_slot2 and slot1_closed:
                self._cleanup_orphan_slot2(timestamp, bid_c, ask_c, current_h4)

        # 3. Dynamic exits (evaluate Slot 1 before Slot 2 so strict-child can close Slot 2 cleanly)
        if self.positions:
            self.positions.sort(key=lambda p: p.slot)
            slot1_closed = False
            survivors = []
            for pos in self.positions:
                if self.spec.strict_child_slot2 and slot1_closed and pos.slot == 2:
                    is_buy = pos.side is OrderSide.BUY
                    px = (bid_c - self.slip) if is_buy else (ask_c + self.slip)
                    self._close_position(pos, timestamp, px, "parent_slot1_closed", current_h4)
                    continue
                is_buy = pos.side is OrderSide.BUY
                executable_close = bid_c if is_buy else ask_c
                profit = self._pnl_usd(pos.side, pos.entry_price, executable_close, pos.units)
                threshold_scale = self.base_exit_scales[pos.profile] * pos.exit_scale_mult
                exit_context = ExitFamilyContext(
                    snapshots["M5"],
                    snapshots["M15"],
                    snapshots[scope_name],
                    snapshots["H4"],
                    threshold_scale=threshold_scale,
                    config=self.exit_config,
                )
                self.trade_seq += 1
                managed = ManagedPosition(
                    str(self.trade_seq),
                    self.instrument,
                    pos.side,
                    73834 if pos.profile == 1 else 63834,
                    pos.entry_price,
                    bid_c,
                    profit,
                    pos.stop_loss,
                    pos.take_profit,
                    max(0, current_h4 - pos.entry_h4_index),
                )
                if pos.profile == 1:
                    decision = self.up_exit.evaluate(managed, exit_context)
                else:
                    decision, pos.track = self.down_exit.evaluate(managed, exit_context, pos.track)
                if decision is not None:
                    if decision.close_immediately:
                        exit_price = executable_close - self.slip if is_buy else executable_close + self.slip
                        self._close_position(pos, timestamp, exit_price, decision.reason, current_h4)
                        if pos.slot == 1:
                            slot1_closed = True
                        continue
                    pos.stop_loss = decision.stop_loss
                    pos.take_profit = decision.take_profit
                    pos.last_protection_reason = decision.reason
                survivors.append(pos)
            self.positions = survivors
            if self.spec.strict_child_slot2 and slot1_closed:
                self._cleanup_orphan_slot2(timestamp, bid_c, ask_c, current_h4)

        # 4. Entry evaluation
        if self.pending is not None or len(self.positions) >= self.spec.max_positions:
            return

        is_addon = len(self.positions) > 0
        h4_adx = float(snapshots["H4"]["adx_main"][self.spec.adx_index])
        if is_addon:
            if self.spec.adx_threshold is not None and h4_adx < self.spec.adx_threshold:
                return
            existing_side = self.positions[0].side
            evaluators = (entries.profile1,) if existing_side is OrderSide.BUY else (entries.profile2,)
            slot = 2
            units = self.spec.slot2_units
            scale_mult = self.spec.slot2_scale_mult
            activity_map = self.slot2_last_activity_h4
        else:
            evaluators = (entries.profile1, entries.profile2)
            slot = 1
            units = self.spec.slot1_units
            scale_mult = 1.0
            activity_map = self.slot1_last_activity_h4

        quote = Quote(self.instrument, end_of_bar.isoformat(), bid_c, ask_c)
        for evaluator in evaluators:
            decision = evaluator(context, quote)
            if decision is None or activity_map.get(decision.profile) == current_h4:
                continue
            self._record_activity(slot, decision.profile, current_h4)
            if decision.order_type.value == "LIMIT":
                self.pending = SlotPending(
                    slot=slot,
                    decision=decision,
                    created_time=timestamp,
                    expiry_time=timestamp + pd.Timedelta(minutes=decision.expiration_minutes),
                    created_h4_index=current_h4,
                    units=units,
                    exit_scale_mult=scale_mult,
                    entry_adx=h4_adx,
                )
            else:
                fill = (ask_c + self.slip) if decision.side is OrderSide.BUY else (bid_c - self.slip)
                risk = self._risk_usd(fill, decision.stop_loss, units)
                self.positions.append(
                    SlotPosition(
                        slot=slot,
                        profile=decision.profile,
                        side=decision.side,
                        entry_time=timestamp,
                        entry_h4_index=current_h4,
                        entry_price=fill,
                        stop_loss=decision.stop_loss,
                        take_profit=decision.take_profit,
                        units=units,
                        exit_scale_mult=scale_mult,
                        initial_risk_usd=risk,
                        entry_adx=h4_adx,
                    )
                )
            break

    def force_close_all(
        self,
        timestamp: pd.Timestamp,
        bid_c: float,
        ask_c: float,
        current_h4: int,
    ) -> None:
        for pos in self.positions:
            raw = bid_c if pos.side is OrderSide.BUY else ask_c
            price = raw - self.slip if pos.side is OrderSide.BUY else raw + self.slip
            self._close_position(pos, timestamp, price, "end_of_test", current_h4)
        self.positions = []


def _concat_dedup(frames: list[pd.DataFrame]) -> pd.DataFrame:
    df = pd.concat(frames)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def load_pair_data(instrument: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    warmup = pd.Timestamp("2014-05-01", tz="UTC")
    if instrument == "EUR_USD":
        bid = _concat_dedup(
            [
                _frame(ROOT / "artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw/m5_bid.csv.gz"),
                _frame(ROOT / "artifacts/oanda_rule_based/completed_bar_audit/eur_usd/raw/m5_bid.csv.gz"),
            ]
        )
        ask = _concat_dedup(
            [
                _frame(ROOT / "artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw/m5_ask.csv.gz"),
                _frame(ROOT / "artifacts/oanda_rule_based/completed_bar_audit/eur_usd/raw/m5_ask.csv.gz"),
            ]
        )
        m15_pre = _frame(ROOT / "artifacts/oanda_history/eur_usd_m15_2005_2014/m15_bid.csv.gz")
        m15_pre = m15_pre[m15_pre.index >= warmup]
        m15_main = _frame(ROOT / "artifacts/oanda_rule_based/completed_bar_audit/eur_usd/raw/m15_bid.csv.gz")
        m15 = _concat_dedup([m15_pre, m15_main])
        m30 = aggregate(m15, 30)
        h4_pre = (
            m15_pre.resample("4h", offset="2h", label="left", closed="left")
            .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
            .dropna()
        )
        h4_main = _frame(ROOT / "artifacts/oanda_rule_based/completed_bar_audit/eur_usd/raw/h4_bid.csv.gz")
        h4_pre = h4_pre[h4_pre.index < h4_main.index[0]]
        h4 = _concat_dedup([h4_pre, h4_main])
    elif instrument == "USD_JPY":
        m5_bid_pre = _frame(ROOT / "artifacts/oanda_history/usd_jpy_m5_2005_2014/m5_bid.csv.gz")
        m5_ask_pre = _frame(ROOT / "artifacts/oanda_history/usd_jpy_m5_2005_2014/m5_ask.csv.gz")
        m5_bid_pre = m5_bid_pre[m5_bid_pre.index >= pd.Timestamp("2014-12-01", tz="UTC")]
        m5_ask_pre = m5_ask_pre[m5_ask_pre.index >= pd.Timestamp("2014-12-01", tz="UTC")]
        bid = _concat_dedup(
            [
                m5_bid_pre,
                _frame(ROOT / "artifacts/oanda_rule_based/completed_bar_audit/usd_jpy/raw/m5_bid.csv.gz"),
            ]
        )
        ask = _concat_dedup(
            [
                m5_ask_pre,
                _frame(ROOT / "artifacts/oanda_rule_based/completed_bar_audit/usd_jpy/raw/m5_ask.csv.gz"),
            ]
        )
        m15_pre = _frame(ROOT / "artifacts/oanda_history/usd_jpy_m15_2005_2014/m15_bid.csv.gz")
        m15_pre = m15_pre[m15_pre.index >= warmup]
        m15_main = _frame(ROOT / "artifacts/oanda_rule_based/completed_bar_audit/usd_jpy/raw/m15_bid.csv.gz")
        m15 = _concat_dedup([m15_pre, m15_main])
        m30 = aggregate(m15, 30)
        h4 = _frame(ROOT / "artifacts/oanda_rule_based/completed_bar_audit/usd_jpy/raw/h4_bid.csv.gz")
        h4 = h4[h4.index >= warmup]
    else:
        raise ValueError(f"Unsupported instrument: {instrument}")

    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    return bid, ask, m15, m30, h4


VARIANTS = [
    VariantSpec("baseline_1000", max_positions=1, slot1_units=1000.0),
    VariantSpec("adx24.3_1000_500_orig", max_positions=2, adx_threshold=24.3, slot1_units=1000.0, slot2_units=500.0, slot2_scale_mult=0.5, strict_child_slot2=False),
    VariantSpec("adx24.3_1000_500_child", max_positions=2, adx_threshold=24.3, slot1_units=1000.0, slot2_units=500.0, slot2_scale_mult=0.5, strict_child_slot2=True),
    VariantSpec("adx24.3_1000_1000_child", max_positions=2, adx_threshold=24.3, slot1_units=1000.0, slot2_units=1000.0, slot2_scale_mult=1.0, strict_child_slot2=True),
    VariantSpec("adx25.0_1000_500_child", max_positions=2, adx_threshold=25.0, slot1_units=1000.0, slot2_units=500.0, slot2_scale_mult=0.5, strict_child_slot2=True),
]


def run_pair(instrument: str) -> tuple[str, dict[str, Any]]:
    t0 = time.time()
    portfolio = load_rule_based_portfolio(CONFIG_PATH)
    pair_cfg = next(p for p in portfolio.pairs if p.instrument == instrument)
    bid, ask, m15, m30, h4 = load_pair_data(instrument)
    common = bid.index

    entries = RuleBasedTrendEntries(config=pair_cfg.entries)
    pip_size = 0.01 if instrument.endswith("_JPY") else 0.0001
    slip = 0.1 * pip_size
    base_exit_scales = {
        1: pair_cfg.profile_1_exit_threshold_scale,
        2: pair_cfg.profile_2_exit_threshold_scale,
    }

    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15, "M15"),
        "M30": HistoricalSnapshots(m30, "M30"),
        "H4": HistoricalSnapshots(h4, "H4"),
    }
    _prepare_scope(series["M30"])

    start_ts = pd.Timestamp(IS_START, tz="UTC")
    first = max(260, int(common.searchsorted(start_ts, side="left")))

    engines = [
        VariantEngine(spec, instrument, pip_size, slip, base_exit_scales, pair_cfg.exits)
        for spec in VARIANTS
    ]

    bid_o_arr = bid.open.to_numpy(dtype=float)
    bid_h_arr = bid.high.to_numpy(dtype=float)
    bid_l_arr = bid.low.to_numpy(dtype=float)
    bid_c_arr = bid.close.to_numpy(dtype=float)
    ask_o_arr = ask.open.to_numpy(dtype=float)
    ask_h_arr = ask.high.to_numpy(dtype=float)
    ask_l_arr = ask.low.to_numpy(dtype=float)
    ask_c_arr = ask.close.to_numpy(dtype=float)

    m15_idx_arr = m15.index
    m30_idx_arr = m30.index
    h4_idx_arr = h4.index

    trade_cross = compared_cross = MacdCross.UNCERTAIN
    n_bars = len(common)
    print(f"[{instrument}] running {len(VARIANTS)} variants over {n_bars - first:,} M5 bars...", flush=True)

    for base_index in range(first, n_bars):
        timestamp = common[base_index]
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15_idx_arr, end_of_bar, 15)
        m30_index = _latest_closed(m30_idx_arr, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4_idx_arr, end_of_bar)
        if min(m15_index, m30_index, h4_index) < 259:
            continue
        if (base_index - first) % 250000 == 0:
            print(f"[{instrument}] {timestamp.isoformat()} ({base_index - first:,}/{n_bars - first:,}, {time.time()-t0:.1f}s)", flush=True)

        scope_name = _scope_name(series["M30"], m30_index)
        snapshots = {
            "M5": series["M5"].snapshot(base_index),
            "M15": series["M15"].snapshot(m15_index),
            "H4": series["H4"].snapshot(h4_index),
        }
        if scope_name == "M30":
            snapshots["M30"] = series["M30"].snapshot(m30_index)

        trade_cross = current_macd_cross(snapshots["M5"], trade_cross)
        compared_cross = current_macd_cross(snapshots["M15"], compared_cross)
        context = RuleBasedTrendContext(
            snapshots["M5"],
            snapshots["M15"],
            snapshots[scope_name],
            snapshots["H4"],
            infer_recent_trend(snapshots["M5"]),
            trade_cross,
            compared_cross,
        )

        bo, bh, bl, bc = bid_o_arr[base_index], bid_h_arr[base_index], bid_l_arr[base_index], bid_c_arr[base_index]
        ao, ah, al, ac = ask_o_arr[base_index], ask_h_arr[base_index], ask_l_arr[base_index], ask_c_arr[base_index]

        for eng in engines:
            eng.step(
                timestamp, end_of_bar, current_h4,
                bo, bh, bl, bc, ao, ah, al, ac,
                snapshots, scope_name, context, entries,
            )

    final_ts = common[-1]
    final_h4, _ = _h4_indices(h4_idx_arr, final_ts + pd.Timedelta(minutes=5))
    for eng in engines:
        eng.force_close_all(final_ts, float(bid_c_arr[-1]), float(ask_c_arr[-1]), final_h4)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    saved: dict[str, str] = {}
    for eng in engines:
        df = pd.DataFrame(eng.results)
        out_path = OUT_DIR / f"{instrument.lower()}_{eng.spec.name}.csv.gz"
        df.to_csv(out_path, index=False, compression="gzip")
        saved[eng.spec.name] = str(out_path)

    print(f"[{instrument}] finished in {time.time() - t0:.1f}s", flush=True)
    return instrument, {"ledgers": saved}


def compute_metrics(df: pd.DataFrame) -> dict[str, Any]:
    if df.empty:
        return {"trades": 0, "win_rate": 0.0, "pf": 0.0, "net_usd": 0.0, "max_dd": 0.0, "calmar": 0.0, "pos_years": 0, "total_years": 0}
    ordered = df.sort_values("exit_time").reset_index(drop=True)
    pnl = ordered["net_usd"].astype(float)
    gains = float(pnl[pnl > 0].sum())
    losses = float(-pnl[pnl < 0].sum())
    eq = pnl.cumsum()
    dd = eq - eq.cummax()
    max_dd = float(-dd.min())
    net = float(pnl.sum())
    years = pd.to_datetime(ordered["entry_time"], utc=True).dt.year
    yearly_pnl = ordered.groupby(years)["net_usd"].sum()
    return {
        "trades": int(len(ordered)),
        "win_rate": round(float((pnl > 0).mean() * 100.0), 2),
        "pf": round(gains / losses if losses > 0 else 99.9, 2),
        "net_usd": round(net, 2),
        "max_dd": round(max_dd, 2),
        "calmar": round(net / max_dd if max_dd > 0 else 0.0, 2),
        "pos_years": int((yearly_pnl > 0).sum()),
        "total_years": int(len(yearly_pnl)),
    }


def monthly_paired_tests(cand: pd.DataFrame, base: pd.DataFrame) -> dict[str, Any]:
    months = pd.period_range(start="2015-01", end="2025-12", freq="M")
    def series(df: pd.DataFrame) -> pd.Series:
        m = pd.to_datetime(df["entry_time"], utc=True).dt.tz_localize(None).dt.to_period("M")
        return df.groupby(m)["net_usd"].sum().reindex(months, fill_value=0.0)
    diff = (series(cand) - series(base)).to_numpy(dtype=float)
    t_stat, p_val = stats.ttest_1samp(diff, 0.0)
    nz = diff[diff != 0.0]
    w_p = float(stats.wilcoxon(nz)[1]) if len(nz) >= 5 else float("nan")
    return {
        "t_stat": round(float(t_stat), 3),
        "p_val": round(float(p_val), 4),
        "wilcoxon_p": round(w_p, 4),
    }


def main() -> None:
    t0 = time.time()
    with concurrent.futures.ProcessPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_pair, inst) for inst in ("EUR_USD", "USD_JPY")]
        for fut in concurrent.futures.as_completed(futures):
            fut.result()

    # Load ledgers & assert 100% Slot 1 invariance for all strict_child variants
    from research.oanda_rule_based.quant_audit_cond_adx_max2 import build_daily_mtm, jobson_korkie_memmel_z, mtm_stats

    is_end_ts = pd.Timestamp(IS_END, tz="UTC")
    ledgers: dict[tuple[str, str], pd.DataFrame] = {}
    mtm_frames: dict[tuple[str, str], pd.DataFrame] = {}

    for inst in ("EUR_USD", "USD_JPY"):
        bid, ask, _, _, _ = load_pair_data(inst)
        for spec in VARIANTS:
            df = pd.read_csv(OUT_DIR / f"{inst.lower()}_{spec.name}.csv.gz")
            df["entry_time"] = pd.to_datetime(df["entry_time"], utc=True)
            df["exit_time"] = pd.to_datetime(df["exit_time"], utc=True)
            ledgers[(inst, spec.name)] = df
            mtm_frames[(inst, spec.name)] = build_daily_mtm(df, bid, ask, inst)

        base_df = ledgers[(inst, "baseline_1000")].reset_index(drop=True)
        for spec in VARIANTS:
            if not spec.strict_child_slot2:
                continue
            s1 = ledgers[(inst, spec.name)]
            s1 = s1[s1["slot"] == 1].reset_index(drop=True)
            assert len(s1) == len(base_df), f"{inst} {spec.name}: Slot1 len {len(s1)} != base {len(base_df)}"
            assert (s1["entry_time"] == base_df["entry_time"]).all(), f"{inst} {spec.name}: entry_time mismatch"
            assert (s1["exit_time"] == base_df["exit_time"]).all(), f"{inst} {spec.name}: exit_time mismatch"
            assert np.allclose(s1["net_usd"], base_df["net_usd"], atol=1e-9), f"{inst} {spec.name}: net_usd mismatch"
            print(f"[PASS] {inst} {spec.name}: Slot 1 is 100% identical to True Baseline ({len(s1)} trades)")

    common_days = mtm_frames[("EUR_USD", "baseline_1000")].index.intersection(mtm_frames[("USD_JPY", "baseline_1000")].index)
    summary: dict[str, Any] = {}
    for inst in ("EUR_USD", "USD_JPY", "COMBINED"):
        print(f"\n=== {inst} ===")
        summary[inst] = {}
        for spec in VARIANTS:
            if inst == "COMBINED":
                df = pd.concat([ledgers[("EUR_USD", spec.name)], ledgers[("USD_JPY", spec.name)]], ignore_index=True)
                base_df = pd.concat([ledgers[("EUR_USD", "baseline_1000")], ledgers[("USD_JPY", "baseline_1000")]], ignore_index=True)
                mtm = mtm_frames[("EUR_USD", spec.name)].loc[common_days] + mtm_frames[("USD_JPY", spec.name)].loc[common_days]
                base_mtm = mtm_frames[("EUR_USD", "baseline_1000")].loc[common_days] + mtm_frames[("USD_JPY", "baseline_1000")].loc[common_days]
            else:
                df = ledgers[(inst, spec.name)]
                base_df = ledgers[(inst, "baseline_1000")]
                mtm = mtm_frames[(inst, spec.name)]
                base_mtm = mtm_frames[(inst, "baseline_1000")]

            df_is = df[df["entry_time"] < is_end_ts]
            df_oos = df[df["entry_time"] >= is_end_ts]
            base_is = base_df[base_df["entry_time"] < is_end_ts]

            m_is = compute_metrics(df_is)
            m_oos = compute_metrics(df_oos)
            mtm_is = mtm_stats(mtm.loc[: "2025-12-31"])
            mtm_base_is = mtm_stats(base_mtm.loc[: "2025-12-31"])

            stat_str = "baseline"
            stat = {}
            memmel = {}
            if spec.name != "baseline_1000":
                stat = monthly_paired_tests(df_is, base_is)
                z, pz = jobson_korkie_memmel_z(
                    mtm.loc[: "2025-12-31", "daily_pnl"].to_numpy(float),
                    base_mtm.loc[: "2025-12-31", "daily_pnl"].to_numpy(float),
                )
                memmel = {"z": z, "p": pz}
                stat_str = f"t={stat['t_stat']} p={stat['p_val']} wilc={stat['wilcoxon_p']} | SR_p={pz}"

            summary[inst][spec.name] = {
                "is_realized": m_is,
                "is_mtm": mtm_is,
                "oos_realized": m_oos,
                "monthly_vs_base": stat,
                "memmel_sr_vs_base": memmel,
            }
            print(
                f"{spec.name:24s} | IS: {m_is['trades']:3d}t WR={m_is['win_rate']:5.1f}% PF={m_is['pf']:4.2f} "
                f"Net=${m_is['net_usd']:7.2f} RealDD=${m_is['max_dd']:5.2f} MTM_DD=${mtm_is['mtm_max_dd']:5.2f} "
                f"SR={mtm_is['sharpe']:.3f} MTM_Cal={mtm_is['mtm_calmar']:5.2f} ({m_is['pos_years']}/11) "
                f"| OOS: {m_oos['trades']:2d}t Net=${m_oos['net_usd']:5.2f} DD=${m_oos['max_dd']:5.2f} | {stat_str}"
            )

    (OUT_DIR / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nDone in {time.time() - t0:.1f}s -> {OUT_DIR / 'summary.json'}")


if __name__ == "__main__":
    main()
