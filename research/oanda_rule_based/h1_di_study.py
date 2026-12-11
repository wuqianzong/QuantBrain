"""Test replacing or augmenting H4 DI[-2] with H1 DI[-1] in P1/P2 entries.

Motivation (operator question 2026-12-02):
    Diagnostic on 2019-2026 missed >=4R trends showed H4 DI[-2] blocked 68.4%
    of missed BUY trends and 76.5% of missed SELL trends. Does using H1 DI[-1]
    (with a tuned spread threshold T = DI_dir - DI_opp > T) improve net profit
    and risk-adjusted return across discovery (2015-2019) and validation (2019-2026)?

Variants tested (all else identical to production P1/P2):
    - baseline: H4 DI[-2] > 0
    - h4_di1_gt0: H4 DI[-1] > 0 (remove 1-bar shift on H4)
    - h1_only_T: replace H4 DI[-2] > 0 with H1 DI[-1] > T, T in {0, 2, 4, 6, 8, 10}
    - h1_or_h4_T: allow entry if (H4 DI[-2] > 0) OR (H1 DI[-1] > T), T in {2, 4, 6, 8, 10}

Run:
    python3 -m research.oanda_rule_based.h1_di_study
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
from quantbrain.strategies.rule_based_trend import (  # noqa: E402
    MacdCross,
    RuleBasedEntryDecision,
    RuleBasedTrendConfig,
    RuleBasedTrendContext,
    RuleBasedTrendEntries,
    TrendDirection,
    _candle,
    _identify_entry,
    _identify_market_trend,
    _scope_allowed,
    _trend,
    _value,
    current_macd_cross,
    infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (  # noqa: E402
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    UptrendExitFamily,
)
from research.oanda_profile5.timeframe_sweep import _frame, aggregate  # noqa: E402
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
from research.oanda_rule_based.review_threshold_variant import DATASETS, metrics  # noqa: E402

OUT = ROOT / "artifacts/oanda_rule_based/h1_di_study"
H1_PATH = ROOT / "artifacts/oanda_profile5/raw/h1_bid.csv.gz"
THRESHOLDS = (0.0, 2.0, 4.0, 6.0, 8.0, 10.0)


def _p1_decision_no_di(context: RuleBasedTrendContext, quote: Quote, cfg: RuleBasedTrendConfig) -> RuleBasedEntryDecision | None:
    if not quote.tradeable or not _scope_allowed(context.scope):
        return None
    trend = context.trend
    momentum = _trend(trend, "histogram_trend", 0) is TrendDirection.UPWARD or all(
        _value(trend, "macd", offset) > _value(trend, "macd_signal", offset) for offset in (-1, -2, -3)
    )
    ema50 = _value(trend, "ema_50", -1)
    lwa240 = _value(trend, "lwa_240", -1)
    minus = _value(trend, "adx_minus_di", -2)
    above_regime = (
        ema50 >= lwa240
        and minus > cfg.profile1_above_regime_minus_di_min
        and (
            (_value(trend, "macd", -1) > 0 and _trend(trend, "ema_50_trend", 0) is TrendDirection.UPWARD and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD)
            or (_trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD and _trend(trend, "adx_plus_di_trend", 0) is TrendDirection.UPWARD and _value(trend, "macd_histogram", -2) > 0 and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD)
        )
    )
    candle_3_low = _candle(trend, 3)["l"]
    below_regime = (
        ema50 < lwa240
        and _value(trend, "rsi", -2) < cfg.profile1_below_regime_rsi_max
        and (quote.ask - candle_3_low) / _value(trend, "atr", -2) <= cfg.profile1_below_regime_distance_atr_max
        and (
            _trend(trend, "ema_100_trend", 0) is TrendDirection.UPWARD
            or (_trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD and _value(trend, "ema_100", -2) < _value(trend, "lwa_240", -2) and _value(trend, "macd_histogram", -2) > 0 and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD and _value(trend, "rsi", -2) < cfg.profile1_below_regime_rsi_max)
        )
    )
    non_equal_guards = quote.ask != _value(trend, "sma_25", -1) and ema50 != lwa240
    if not (momentum and (above_regime or below_regime) and non_equal_guards):
        return None
    if _identify_entry(context) is not OrderSide.BUY:
        return None
    if not cfg.profile1_rsi_min <= _value(context.trend, "rsi", -1) <= cfg.profile1_rsi_max:
        return None
    atr_value = _value(context.trend, "atr", -1)
    stop_distance = max(atr_value * cfg.stop_atr_multiple, cfg.profile1_minimum_stop_distance)
    return RuleBasedEntryDecision(
        profile=1, strategy_id="rule_profile_1_uptrend", side=OrderSide.BUY,
        order_type=RuleBasedTrendEntries().profile1.__globals__["EntryOrderType"].MARKET,
        entry_price=quote.ask, stop_loss=quote.ask - stop_distance,
        take_profit=quote.ask + cfg.profile1_target_price_distance,
        legacy_magic=73834, exit_magic_prefix=73834,
        expiration_minutes=cfg.market_expiration_minutes,
        reason="P1 no-DI",
    )


def _p2_decision_no_di(context: RuleBasedTrendContext, quote: Quote, cfg: RuleBasedTrendConfig) -> RuleBasedEntryDecision | None:
    if not quote.tradeable or not _scope_allowed(context.scope):
        return None
    trend = context.trend
    plus_previous = _value(trend, "adx_plus_di", -2)
    minus_previous = _value(trend, "adx_minus_di", -2)
    momentum = _trend(trend, "histogram_trend", 0) is TrendDirection.DOWNWARD or (
        _value(trend, "macd", -1) < _value(trend, "macd_signal", -1)
        and _value(trend, "macd", -2) < _value(trend, "macd_signal", -2)
        and _value(trend, "rsi", -1) > cfg.profile2_momentum_rsi_min
        and _trend(trend, "macd_trend", 0) is TrendDirection.DOWNWARD
        and quote.bid < _value(trend, "lwa_240", -1)
    )
    ema50 = _value(trend, "ema_50", -1)
    lwa240 = _value(trend, "lwa_240", -1)
    if cfg.profile2_require_below_ema200 and quote.bid >= _value(trend, "ema_200", -1):
        return None
    filter_match = (
        (ema50 > lwa240 and _value(trend, "adx_plus_di", -1) > cfg.profile2_up_regime_plus_di_min and _trend(trend, "ibb_lower_trend", 1) is not TrendDirection.DOWNWARD)
        or (ema50 < lwa240 and minus_previous - plus_previous <= cfg.profile2_down_regime_di_spread_max)
    )
    during_downtrend = ema50 < lwa240 and (
        _trend(trend, "sma_25_trend", 0) is TrendDirection.DOWNWARD
        or _value(trend, "macd_signal", -2) < _value(trend, "atr", -2) * cfg.profile2_signal_atr_ratio
        or quote.bid > lwa240
    )
    during_uptrend_pullback = ema50 > lwa240 and (
        (_trend(trend, "ema_100_trend", 0) is TrendDirection.UPWARD and _value(trend, "ema_100", -2) > _value(trend, "lwa_240", -2) and _trend(trend, "macd_trend", 0) is TrendDirection.DOWNWARD and _value(trend, "macd_histogram", -2) < 0 and _value(trend, "rsi", -2) > cfg.profile2_pullback_rsi_min)
        or (_trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD and _value(trend, "rsi", -2) > cfg.profile2_weak_pullback_rsi_min)
    )
    if not (momentum and filter_match and (during_downtrend or during_uptrend_pullback)):
        return None
    if _identify_market_trend(context.trend) == "Potential uptrend":
        return None
    if _identify_entry(context) is not OrderSide.SELL:
        return None
    if not (
        cfg.profile2_compared_rsi_min <= _value(context.compared, "rsi", -1) <= 100
        and cfg.profile2_scope_rsi_min <= _value(context.scope, "rsi", -1) <= 100
        and cfg.profile2_trend_rsi_min <= _value(context.trend, "rsi", -1) <= cfg.profile2_trend_rsi_max
    ):
        return None
    atr_value = _value(trend, "atr", -1)
    EntryOrderType = RuleBasedTrendEntries().profile1.__globals__["EntryOrderType"]
    if (_value(trend, "ema_200", -1) - atr_value * cfg.profile2_ema_zone_atr <= quote.bid <= _value(trend, "ema_200", -1) + atr_value * cfg.profile2_ema_zone_atr and _value(trend, "ema_100", -1) > _value(trend, "lwa_240", -1)):
        order_type, entry, expiration = EntryOrderType.LIMIT, quote.bid + atr_value * cfg.profile2_far_limit_atr, cfg.limit_expiration_minutes
    elif (_trend(trend, "ibb_middle_trend", 1) is TrendDirection.UPWARD and _value(trend, "ema_50", -1) > _value(trend, "lwa_240", -1) and _value(trend, "adx_main", -2) < cfg.profile2_limit_adx_max):
        order_type, entry, expiration = EntryOrderType.LIMIT, quote.bid + atr_value * cfg.profile2_near_limit_atr, cfg.limit_expiration_minutes
    else:
        order_type, entry, expiration = EntryOrderType.MARKET, quote.bid, cfg.market_expiration_minutes
    return RuleBasedEntryDecision(
        profile=2, strategy_id="rule_profile_2_downtrend", side=OrderSide.SELL,
        order_type=order_type, entry_price=entry,
        stop_loss=entry + atr_value * cfg.stop_atr_multiple,
        take_profit=entry - cfg.profile2_target_price_distance,
        legacy_magic=63834, exit_magic_prefix=63834,
        expiration_minutes=expiration, reason="P2 no-DI",
    )


@dataclass
class PreparedH1Dataset:
    dataset: str
    bid: pd.DataFrame
    ask: pd.DataFrame
    h4: pd.DataFrame
    common: pd.DatetimeIndex
    series: dict[str, HistoricalSnapshots]
    first: int
    end_ts: pd.Timestamp
    bar_m15: list[int]
    bar_m30: list[int]
    bar_h4: list[int]
    bar_cur_h4: list[int]
    bar_scope: list[str]
    bar_p1: list[RuleBasedEntryDecision | None]
    bar_p2: list[RuleBasedEntryDecision | None]
    h4_di_diff_2: list[float]  # +DI[-2] - -DI[-2]
    h4_di_diff_1: list[float]  # +DI[-1] - -DI[-1]
    h1_di_diff_1: list[float]  # H1 +DI[-1] - H1 -DI[-1]


def prepare(dataset: str) -> PreparedH1Dataset:
    t0 = time.time()
    cfg = DATASETS[dataset]
    bid, ask = _frame(cfg["m5"] / "m5_bid.csv.gz"), _frame(cfg["m5"] / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(cfg["m15"])
    m30 = aggregate(m15, 30)
    h1 = _frame(H1_PATH)
    h4 = _frame(cfg["h4"])
    start_ts, end_ts = pd.Timestamp(cfg["start"], tz="UTC"), pd.Timestamp(cfg["end"], tz="UTC")
    warmup_start = start_ts - pd.Timedelta(days=400)
    bid = bid[(bid.index >= warmup_start) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warmup_start) & (ask.index < end_ts)]
    m15, m30, h1, h4 = (f[(f.index >= warmup_start) & (f.index < end_ts)] for f in (m15, m30, h1, h4))
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]

    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15, "M15"),
        "M30": HistoricalSnapshots(m30, "M30"),
        "H1": HistoricalSnapshots(h1, "H1"),
        "H4": HistoricalSnapshots(h4, "H4"),
    }
    _prepare_scope(series["M30"])
    first = max(260, int(common.searchsorted(start_ts, side="left")))

    rb_cfg = RuleBasedTrendConfig()
    trade_cross = compared_cross = MacdCross.UNCERTAIN

    bar_m15, bar_m30, bar_h4, bar_cur_h4, bar_scope = [], [], [], [], []
    bar_p1, bar_p2 = [], []
    h4_di_diff_2, h4_di_diff_1, h1_di_diff_1 = [], [], []

    bid_c = bid.close.to_numpy(dtype=float)
    ask_c = ask.close.to_numpy(dtype=float)
    h4_pdi, h4_mdi = series["H4"].values["adx_plus_di"], series["H4"].values["adx_minus_di"]
    h1_pdi, h1_mdi = series["H1"].values["adx_plus_di"], series["H1"].values["adx_minus_di"]

    for base_index in range(first, len(common)):
        ts = common[base_index]
        if ts >= end_ts:
            break
        eob = ts + pd.Timedelta(minutes=5)
        m15_i = _latest_closed(m15.index, eob, 15)
        m30_i = _latest_closed(m30.index, eob, 30)
        h1_i = _latest_closed(h1.index, eob, 60)
        cur_h4, h4_i = _h4_indices(h4.index, eob)
        if min(m15_i, m30_i, h1_i, h4_i) < 259:
            bar_m15.append(-1); bar_m30.append(-1); bar_h4.append(-1); bar_cur_h4.append(cur_h4); bar_scope.append("H4")
            bar_p1.append(None); bar_p2.append(None)
            h4_di_diff_2.append(0.0); h4_di_diff_1.append(0.0); h1_di_diff_1.append(0.0)
            continue

        scope_name = _scope_name(series["M30"], m30_i)
        sm5 = series["M5"].snapshot(base_index)
        sm15 = series["M15"].snapshot(m15_i)
        sh4 = series["H4"].snapshot(h4_i)
        sscope = series["M30"].snapshot(m30_i) if scope_name == "M30" else sh4
        trade_cross = current_macd_cross(sm5, trade_cross)
        compared_cross = current_macd_cross(sm15, compared_cross)
        ctx = RuleBasedTrendContext(sm5, sm15, sscope, sh4, infer_recent_trend(sm5), trade_cross, compared_cross)
        q = Quote("EUR_USD", eob.isoformat(), float(bid_c[base_index]), float(ask_c[base_index]))

        bar_m15.append(m15_i); bar_m30.append(m30_i); bar_h4.append(h4_i); bar_cur_h4.append(cur_h4); bar_scope.append(scope_name)
        bar_p1.append(_p1_decision_no_di(ctx, q, rb_cfg))
        bar_p2.append(_p2_decision_no_di(ctx, q, rb_cfg))
        h4_di_diff_2.append(float(h4_pdi[h4_i - 1]) - float(h4_mdi[h4_i - 1]))
        h4_di_diff_1.append(float(h4_pdi[h4_i]) - float(h4_mdi[h4_i]))
        h1_di_diff_1.append(float(h1_pdi[h1_i]) - float(h1_mdi[h1_i]))

    print(f"prepared {dataset} ({len(bar_m15):,} bars) in {time.time() - t0:.1f}s", flush=True)
    return PreparedH1Dataset(
        dataset=dataset, bid=bid, ask=ask, h4=h4, common=common, series=series,
        first=first, end_ts=end_ts, bar_m15=bar_m15, bar_m30=bar_m30, bar_h4=bar_h4,
        bar_cur_h4=bar_cur_h4, bar_scope=bar_scope, bar_p1=bar_p1, bar_p2=bar_p2,
        h4_di_diff_2=h4_di_diff_2, h4_di_diff_1=h4_di_diff_1, h1_di_diff_1=h1_di_diff_1,
    )


def simulate_di_rule(prep: PreparedH1Dataset, mode: str, thresh: float = 0.0) -> pd.DataFrame:
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    position: Position | None = None
    pending: Pending | None = None
    last_activity_h4: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    units, slip = 1000.0, 0.1 * 0.0001

    bo, bh, bl, bc = (prep.bid[c].to_numpy(float) for c in ("open", "high", "low", "close"))
    ao, ah, al, ac = (prep.ask[c].to_numpy(float) for c in ("open", "high", "low", "close"))

    def close_pos(ts, price, reason, cur_h4):
        nonlocal position
        assert position is not None
        net = _pnl(position, price, units)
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

    def di_ok(profile: int, offset: int) -> bool:
        sign = 1.0 if profile == 1 else -1.0
        if mode == "baseline":
            return prep.h4_di_diff_2[offset] * sign > 0.0
        if mode == "h4_di1":
            return prep.h4_di_diff_1[offset] * sign > 0.0
        if mode == "h1_only":
            return prep.h1_di_diff_1[offset] * sign > thresh
        if mode == "h1_or_h4":
            return (prep.h4_di_diff_2[offset] * sign > 0.0) or (prep.h1_di_diff_1[offset] * sign > thresh)
        raise ValueError(mode)

    for offset in range(len(prep.bar_m15)):
        m15_i = prep.bar_m15[offset]
        if m15_i < 0:
            continue
        bi = prep.first + offset
        ts = prep.common[bi]
        cur_h4 = prep.bar_cur_h4[offset]

        if pending is not None:
            if ts >= pending.expiry_time:
                pending = None
            elif ah[bi] >= pending.decision.entry_price:
                fill = max(ao[bi], pending.decision.entry_price) - slip
                risk = abs(pending.decision.stop_loss - fill) * units
                position = Position(2, OrderSide.SELL, ts, cur_h4, fill, pending.decision.stop_loss, pending.decision.take_profit, risk)
                pending = None

        if position is not None:
            if position.side is OrderSide.BUY:
                if bl[bi] <= position.stop_loss:
                    close_pos(ts, min(bo[bi], position.stop_loss) - slip, f"protective_stop:{position.last_protection_reason}", cur_h4)
                elif bh[bi] >= position.take_profit:
                    close_pos(ts, max(bo[bi], position.take_profit) - slip, "take_profit", cur_h4)
            else:
                if ah[bi] >= position.stop_loss:
                    close_pos(ts, max(ao[bi], position.stop_loss) + slip, f"protective_stop:{position.last_protection_reason}", cur_h4)
                elif al[bi] <= position.take_profit:
                    close_pos(ts, min(ao[bi], position.take_profit) + slip, "take_profit", cur_h4)

        if position is not None:
            sm5 = prep.series["M5"].snapshot(bi)
            sm15 = prep.series["M15"].snapshot(m15_i)
            sh4 = prep.series["H4"].snapshot(prep.bar_h4[offset])
            sc = prep.series["M30"].snapshot(prep.bar_m30[offset]) if prep.bar_scope[offset] == "M30" else sh4
            ec = ExitFamilyContext(sm5, sm15, sc, sh4)
            is_buy = position.side is OrderSide.BUY
            exe_close = bc[bi] if is_buy else ac[bi]
            profit = _pnl(position, exe_close, units)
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

        if position is None and pending is None:
            for dec in (prep.bar_p1[offset], prep.bar_p2[offset]):
                if dec is None or last_activity_h4.get(dec.profile) == cur_h4:
                    continue
                if not di_ok(dec.profile, offset):
                    continue
                last_activity_h4[dec.profile] = cur_h4
                if dec.order_type.value == "LIMIT":
                    pending = Pending(dec, ts, ts + pd.Timedelta(minutes=dec.expiration_minutes), cur_h4)
                else:
                    fill = (ac[bi] + slip) if dec.side is OrderSide.BUY else (bc[bi] - slip)
                    risk = abs(dec.stop_loss - fill) * units
                    position = Position(dec.profile, dec.side, ts, cur_h4, fill, dec.stop_loss, dec.take_profit, risk)
                break

    if position is not None:
        fi = min(len(prep.common) - 1, int(prep.common.searchsorted(prep.end_ts, side="left") - 1))
        ch4, _ = _h4_indices(prep.h4.index, prep.common[fi] + pd.Timedelta(minutes=5))
        raw = float((bc if position.side is OrderSide.BUY else ac)[fi])
        close_pos(prep.common[fi], raw - slip if position.side is OrderSide.BUY else raw + slip, "end_of_test", ch4)
    return pd.DataFrame(results)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    variants: list[tuple[str, str, float]] = [
        ("baseline (H4 DI[-2]>0)", "baseline", 0.0),
        ("H4 DI[-1]>0 (no shift)", "h4_di1", 0.0),
        *[("H1 DI[-1]>%.0f" % t, "h1_only", t) for t in THRESHOLDS],
        *[("H1 DI[-1]>%.0f OR H4" % t, "h1_or_h4", t) for t in (2.0, 4.0, 6.0, 8.0, 10.0)],
    ]
    all_rows = {}
    for ds in ("eurusd_2015_2019", "eurusd_2019_2026"):
        prep = prepare(ds)
        rows = []
        for label, mode, t in variants:
            df = simulate_di_rule(prep, mode, t)
            m = metrics(df)
            net_r = float(m["net_r"])
            dd_r = float(m["max_dd_r"])
            rows.append({
                "variant": label,
                "trades": int(m["trades"]),
                "win_rate": round(float(m["win_rate"]), 3),
                "pf": round(float(m["pf"]), 3),
                "net_usd": round(float(m["net_usd"]), 2),
                "net_r": round(net_r, 2),
                "max_dd_r": round(dd_r, 2),
                "r_per_dd": round(net_r / dd_r, 2) if dd_r else 0.0,
            })
        all_rows[ds] = rows
        print(f"\n=== {ds} ===", flush=True)
        print(pd.DataFrame(rows).to_string(index=False), flush=True)

    (OUT / "summary.json").write_text(json.dumps(all_rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
