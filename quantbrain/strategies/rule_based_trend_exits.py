"""Broker-neutral dynamic exits for the legacy 73834/63834 families.

These are pure decision engines.  They preserve the intentional magic-prefix
routing so Profile 1/2 and later rule-based entries can share the same exit
family without sharing entry rules.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping

from quantbrain.domain import OrderSide
from quantbrain.strategies.rule_based_trend import (
    DOWNTREND_EXIT_MAGIC_PREFIX,
    UPTREND_EXIT_MAGIC_PREFIX,
    TrendDirection,
    _candle,
    _trend,
    _value,
    magic_matches_family,
)


@dataclass(frozen=True)
class ManagedPosition:
    position_id: str
    instrument: str
    side: OrderSide
    legacy_magic: int
    entry_price: float
    current_price: float
    profit_account_currency: float
    stop_loss: float
    take_profit: float
    h4_bars_open: int


@dataclass(frozen=True)
class RuleBasedExitConfig:
    """Pair/profile exit parameters; defaults reproduce EUR/USD legacy logic."""

    activation_profit_multiple: float = 3.0
    divergence_profit_multiple: float = 2.0
    standard_profit_multiple: float = 4.0
    intermediate_profit_multiple: float = 5.0
    high_profit_multiple: float = 10.0
    runner_profit_multiple: float = 15.0
    maximum_profit_multiple: float = 20.0
    retained_profit_fraction: float = 0.8
    early_h4_bars: int = 3
    standard_h4_bars: int = 8
    extended_h4_bars: int = 18
    age_tenths_divisor: int = 10
    age_hundredths_divisor: int = 100
    stop_atr_multiple: float = 1.5
    secondary_stop_atr_multiple: float = 1.0
    momentum_target_atr_multiple: float = 6.0
    runner_target_atr_multiple: float = 3.0
    macd_atr_strength: float = 0.5
    ibb_extension_atr: float = 1.0
    runner_di_coefficient_floor: float = 0.5
    profile1_initial_target_price_distance: float = 0.05
    profile2_initial_target_price_distance: float = 0.02
    profile2_macd_price_floor: float = 0.0001
    rsi_oversold: float = 30.0
    rsi_deep_oversold: float = 25.0
    rsi_weak: float = 35.0
    rsi_high: float = 65.0
    rsi_overbought: float = 70.0
    rsi_extreme: float = 75.0
    adx_up_momentum_min: float = 10.0
    adx_down_momentum_min: float = 20.0
    adx_strong: float = 50.0
    adx_max: float = 60.0
    di_very_low: float = 3.0
    di_low: float = 5.0
    up_minus_di_exit: float = 5.5
    up_minus_di_below_ema: float = 6.0
    up_minus_di_dynamic_base: float = 9.0
    di_standard: float = 10.0
    ibb_extreme_score: float = 3.5
    tbw_average_split: float = 5.0
    processed_extrema_groups: int = 2

    def __post_init__(self) -> None:
        positive = (
            self.activation_profit_multiple, self.divergence_profit_multiple,
            self.standard_profit_multiple, self.intermediate_profit_multiple,
            self.high_profit_multiple, self.runner_profit_multiple,
            self.maximum_profit_multiple, self.retained_profit_fraction,
            self.early_h4_bars, self.standard_h4_bars, self.extended_h4_bars,
            self.age_tenths_divisor, self.age_hundredths_divisor,
            self.stop_atr_multiple, self.secondary_stop_atr_multiple,
            self.momentum_target_atr_multiple,
            self.runner_target_atr_multiple, self.macd_atr_strength,
            self.ibb_extension_atr, self.runner_di_coefficient_floor,
            self.profile1_initial_target_price_distance,
            self.profile2_initial_target_price_distance,
            self.profile2_macd_price_floor,
            self.processed_extrema_groups,
        )
        if min(positive) <= 0 or self.retained_profit_fraction > 1:
            raise ValueError("exit distances, ages, and multipliers must be positive")


@dataclass(frozen=True)
class ExitFamilyContext:
    trade: Mapping[str, Any]
    compared: Mapping[str, Any]
    scope: Mapping[str, Any]
    trend: Mapping[str, Any]
    threshold_scale: float = 1.0
    ibb_multiplier: float = 1.0
    # False is the approved Python/OANDA behavior after the frozen parity study.
    # Research replays may set True to reproduce MQL5's stepwise int division.
    mql_integer_bar_division: bool = False
    config: RuleBasedExitConfig = field(default_factory=RuleBasedExitConfig)

    def __post_init__(self) -> None:
        if self.threshold_scale <= 0 or self.ibb_multiplier <= 0:
            raise ValueError("exit multipliers must be positive")


@dataclass(frozen=True)
class PositionProtectionDecision:
    position_id: str
    magic_family: str
    stop_loss: float
    take_profit: float
    reason: str
    close_immediately: bool = False


@dataclass(frozen=True)
class SellProfitTrack:
    maximum_profit_units: float = 0.0
    maximum_loss_units: float = 0.0

    def observe(self, profit: float, threshold_scale: float) -> "SellProfitTrack":
        units = _mql_round(profit / threshold_scale, 2)
        return SellProfitTrack(
            maximum_profit_units=max(self.maximum_profit_units, units),
            maximum_loss_units=min(self.maximum_loss_units, units),
        )

    def discount(self, profit: float, threshold_scale: float) -> float:
        if self.maximum_profit_units <= 0:
            return 0.0
        # This intentionally mirrors the current MQL5 expression, including
        # its use of raw account-currency profit against normalized max profit.
        return _mql_round(
            min(
                1.0,
                (self.maximum_profit_units - profit) / self.maximum_profit_units,
            ),
            2,
        )


class UptrendExitFamily:
    magic_prefix = UPTREND_EXIT_MAGIC_PREFIX

    def evaluate(
        self, position: ManagedPosition, context: ExitFamilyContext
    ) -> PositionProtectionDecision | None:
        if not magic_matches_family(position.legacy_magic, self.magic_prefix):
            return None
        trend = context.trend
        profit = position.profit_account_currency
        risk = context.threshold_scale
        cfg = context.config
        current = position.current_price
        reason = _uptrend_trigger(position, context)
        if reason is None and not (profit >= cfg.activation_profit_multiple * risk or profit <= 0):
            return None

        atr_now = _value(trend, "atr", -1)
        atr_previous = _value(trend, "atr", -2)
        plus_now = _value(trend, "adx_plus_di", -1)
        minus_now = _value(trend, "adx_minus_di", -1)
        denominator = minus_now + plus_now
        atr_coefficient = (plus_now - minus_now) / denominator if denominator else 0.0
        momentum = (
            cfg.adx_up_momentum_min < _value(trend, "adx_main", -2) < cfg.adx_max
            and not (_value(trend, "rsi", -3) > cfg.rsi_overbought > _value(trend, "rsi", -2))
            and not (
                _value(trend, "rsi", -4) > cfg.rsi_overbought
                and _value(trend, "rsi", -3) < cfg.rsi_overbought
                and _value(trend, "rsi", -2) < _value(trend, "rsi", -3)
            )
            and profit < cfg.runner_profit_multiple * risk
            and (
                (
                    current < _value(trend, "ema_100", -1)
                    and _value(trend, "adx_minus_di", -2) > cfg.up_minus_di_below_ema
                    and (
                        _trend(trend, "histogram_trend", 1) is TrendDirection.UPWARD
                        or _value(trend, "macd_signal", -1) > 0
                    )
                )
                or (
                    current >= _value(trend, "ema_100", -1)
                    and _value(trend, "macd_signal", -1) > 0
                    and (
                        _value(trend, "adx_minus_di", -2) >= cfg.di_standard
                        or (
                            _value(trend, "adx_main", -2) > cfg.adx_strong
                            and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD
                        )
                        or (
                            _value(trend, "adx_minus_di", -2) < cfg.di_standard
                            and _value(trend, "adx_minus_di", -2)
                            > cfg.up_minus_di_dynamic_base - _value(trend, "adx_main", -2) / cfg.di_standard
                            and _value(trend, "rsi", -2) <= cfg.rsi_extreme
                            and (
                                _trend(trend, "macd_trend", 1)
                                is not TrendDirection.DOWNWARD
                                or _value(trend, "macd", -2) > atr_previous * cfg.macd_atr_strength
                            )
                        )
                    )
                    and (
                        _value(trend, "adx_plus_di", -2)
                        - _value(trend, "adx_minus_di", -2)
                        > 0
                        or _value(trend, "macd", -2)
                        > _value(trend, "macd_signal", -2)
                        or current > _value(trend, "sma_25", -1)
                    )
                )
            )
        )
        if momentum:
            if (
                profit < cfg.standard_profit_multiple * risk and _value(trend, "adx_minus_di", -2) > cfg.di_low
            ) or position.h4_bars_open <= cfg.early_h4_bars:
                stop = position.entry_price - atr_now * cfg.stop_atr_multiple
                label = "Momentum ATR S1"
            else:
                stop = _value(trend, "sma_25", -2)
                label = "Momentum ATR S2"
            target = _value(trend, "ibb_middle", -2 if label.endswith("S1") else -1) + atr_previous * cfg.momentum_target_atr_multiple
            return _decision(position, self.magic_prefix, stop, target, label)

        if (
            position.h4_bars_open <= cfg.standard_h4_bars
            and profit < cfg.intermediate_profit_multiple * risk
            and _value(trend, "adx_minus_di", -2) > cfg.up_minus_di_dynamic_base
            and _trend(trend, "macd_trend", 1) is TrendDirection.UPWARD
        ) or (
            position.h4_bars_open <= cfg.extended_h4_bars
            and current <= _value(trend, "lwa_240", -1)
            and profit < cfg.intermediate_profit_multiple * risk
            and _value(trend, "adx_minus_di", -2) > cfg.di_very_low
            and _trend(trend, "macd_trend", 1) is TrendDirection.UPWARD
        ):
            return _decision(
                position,
                self.magic_prefix,
                position.entry_price - atr_now * cfg.stop_atr_multiple,
                _value(trend, "sma_25", -1) + cfg.profile1_initial_target_price_distance,
                "Initialize ATR S1",
            )
        target = _value(trend, "ibb_upper", -1) + atr_now * cfg.momentum_target_atr_multiple * max(atr_coefficient, cfg.runner_di_coefficient_floor)
        if _value(trend, "adx_minus_di", -2) < cfg.up_minus_di_exit or _value(trend, "rsi", -2) > cfg.rsi_extreme:
            stop = max(
                min(float(_candle(trend, 1)["l"]), float(_candle(trend, 0)["l"])),
                position.stop_loss,
            )
            return _decision(position, self.magic_prefix, stop, target, "Else ATR S1")
        processed = trend.get("processed_candles", [])
        lows = [
            float(item["minLow"])
            for item in processed[: cfg.processed_extrema_groups]
        ]
        if not lows:
            lows = [min(float(_candle(trend, 1)["l"]), float(_candle(trend, 0)["l"]))]
        return _decision(
            position,
            self.magic_prefix,
            max(min(lows), position.stop_loss),
            target,
            reason or "Else ATR S2",
        )


class DowntrendExitFamily:
    magic_prefix = DOWNTREND_EXIT_MAGIC_PREFIX

    def evaluate(
        self,
        position: ManagedPosition,
        context: ExitFamilyContext,
        track: SellProfitTrack | None = None,
    ) -> tuple[PositionProtectionDecision | None, SellProfitTrack]:
        track = (track or SellProfitTrack()).observe(
            position.profit_account_currency, context.threshold_scale
        )
        if not magic_matches_family(position.legacy_magic, self.magic_prefix):
            return None, track
        # Preserve the EA's fallback close when a broker-side sell stop was
        # crossed but the position somehow remained open.
        if position.stop_loss > 0 and position.current_price > position.stop_loss:
            return (
                PositionProtectionDecision(
                    position_id=position.position_id,
                    magic_family=self.magic_prefix,
                    stop_loss=position.stop_loss,
                    take_profit=position.take_profit,
                    reason="Price crossed existing sell stop",
                    close_immediately=True,
                ),
                track,
            )

        trend = context.trend
        profit = position.profit_account_currency
        risk = context.threshold_scale
        cfg = context.config
        current = position.current_price
        reason = _downtrend_trigger(position, context)
        if reason is None and not (profit >= cfg.activation_profit_multiple * risk or profit <= 0):
            return None, track

        atr_now = _value(trend, "atr", -1)
        atr_previous = _value(trend, "atr", -2)
        plus_now = _value(trend, "adx_plus_di", -1)
        minus_now = _value(trend, "adx_minus_di", -1)
        denominator = minus_now + plus_now
        atr_coefficient = (minus_now - plus_now) / denominator if denominator else 0.0
        discount = track.discount(profit, risk)
        max_profit = track.maximum_profit_units
        max_loss = track.maximum_loss_units
        bars = position.h4_bars_open
        bar_tenths = _bar_age_division(bars, cfg.age_tenths_divisor, context.mql_integer_bar_division)
        bar_hundredths = _bar_age_division(bars, cfg.age_hundredths_divisor, context.mql_integer_bar_division)
        momentum = (
            (
                _value(trend, "adx_main", -2) >= cfg.adx_down_momentum_min
                or _trend(trend, "adx_main_trend", 0) is TrendDirection.UPWARD
            )
            and _value(trend, "adx_main", -2) < cfg.adx_max
            and not (_value(trend, "rsi", -3) < cfg.rsi_oversold < _value(trend, "rsi", -2))
            and not (
                _value(trend, "rsi", -4) < cfg.rsi_oversold
                and _value(trend, "rsi", -3) > cfg.rsi_oversold
                and _value(trend, "rsi", -2) > cfg.rsi_oversold
            )
            and not (max_profit >= cfg.runner_profit_multiple and profit < max_profit * risk * cfg.retained_profit_fraction and bars > cfg.standard_h4_bars)
            and max_profit < cfg.maximum_profit_multiple * (1 + bar_hundredths)
            and (
                (
                    current >= _value(trend, "ema_200", -1)
                    and not (max_profit + max_loss > 0 and discount >= 1)
                    and (
                        current < _value(trend, "sma_25", -1)
                        or _value(trend, "macd_signal", -2) < 0
                        or position.entry_price - current > atr_previous * cfg.stop_atr_multiple
                    )
                )
                or (
                    current < _value(trend, "ema_200", -1)
                    and (
                        _value(trend, "adx_plus_di", -2) >= cfg.di_standard
                        or (
                            _value(trend, "adx_plus_di", -2) < cfg.di_standard
                            and not (
                                float(_candle(trend, 1)["c"])
                                < _value(trend, "ibb_lower", -2)
                                and profit >= cfg.intermediate_profit_multiple * risk
                                and current > _value(trend, "ibb_lower", -3)
                            )
                            and _value(trend, "rsi", -2) > cfg.rsi_deep_oversold
                            and _value(trend, "adx_plus_di", -2)
                            > cfg.di_standard - _mql_round(_value(trend, "adx_main", -2)) / cfg.di_standard + bar_tenths
                            and _value(trend, "sma_25", -2) - current < atr_previous * cfg.momentum_target_atr_multiple
                            and (
                                _trend(trend, "macd_trend", 1)
                                is not TrendDirection.UPWARD
                                or -_value(trend, "macd", -2) > atr_previous * cfg.macd_atr_strength
                                or _trend(trend, "adx_plus_di_trend", 1)
                                is TrendDirection.DOWNWARD
                            )
                        )
                    )
                    and (
                        _value(trend, "adx_minus_di", -2)
                        - _value(trend, "adx_plus_di", -2)
                        > 0
                        or current < _value(trend, "sma_25", -1)
                    )
                )
            )
        )
        if momentum:
            if (
                profit < cfg.standard_profit_multiple * risk and _value(trend, "adx_plus_di", -2) > cfg.di_low
            ) or bars <= cfg.standard_h4_bars:
                stop = position.entry_price + atr_now * cfg.stop_atr_multiple
                target = _value(trend, "sma_25", -2) - atr_previous * cfg.momentum_target_atr_multiple
                label = "Mmt1"
            else:
                stop = (
                    max(_value(trend, "sma_25", -2), _value(trend, "ema_50", -2))
                    + atr_now * cfg.secondary_stop_atr_multiple
                )
                target = _value(trend, "ibb_middle", -1) - atr_previous * cfg.momentum_target_atr_multiple
                label = "Mmt2"
            return _decision(position, self.magic_prefix, stop, target, label), track

        if profit < cfg.high_profit_multiple * risk and (
            (bars <= cfg.standard_h4_bars and _value(trend, "rsi", -1) > cfg.rsi_weak)
            or (
                max_profit + max_loss > 0
                and (
                    (
                        current > _value(trend, "ema_100", -1)
                        and _value(trend, "macd", -1) >= cfg.profile2_macd_price_floor
                    )
                    or (
                        current <= _value(trend, "ema_100", -1)
                        and _value(trend, "adx_plus_di", -2) > cfg.di_standard
                    )
                )
            )
        ):
            decision = _decision(
                position,
                self.magic_prefix,
                position.entry_price + atr_now * cfg.stop_atr_multiple,
                _value(trend, "sma_25", -1) - cfg.profile2_initial_target_price_distance,
                "Init",
            )
            return decision, track

        exit_mode = (
            (
                _value(trend, "rsi", -2) < cfg.rsi_deep_oversold
                and _value(trend, "macd_histogram", -1)
                > _value(trend, "macd_histogram", -2)
            )
            or (
                _value(trend, "adx_plus_di", -2) < cfg.di_very_low
                and _value(trend, "macd_histogram", -1)
                > _value(trend, "macd_histogram", -2)
            )
            or _value(trend, "adx_main", -2) > cfg.adx_max
            or (
                profit >= cfg.runner_profit_multiple * risk * (1 + bar_hundredths)
                and _trend(trend, "signal_trend", 1) is TrendDirection.UPWARD
            )
            or (max_profit >= cfg.runner_profit_multiple and profit < max_profit * risk * cfg.retained_profit_fraction and bars > cfg.standard_h4_bars)
        )
        if exit_mode:
            stop = min(
                max(float(_candle(trend, 1)["c"]), float(_candle(trend, 0)["o"])),
                position.stop_loss,
            )
            target = _value(trend, "ibb_lower", -1) - atr_now * cfg.runner_target_atr_multiple * atr_coefficient
            return _decision(position, self.magic_prefix, stop, target, "Exit"), track
        processed = trend.get("processed_candles", [])
        highs = [
            float(item["maxHigh"])
            for item in processed[: cfg.processed_extrema_groups]
        ]
        if not highs:
            highs = [max(float(_candle(trend, 1)["h"]), float(_candle(trend, 0)["h"]))]
        stop = min(max(highs), position.stop_loss)
        target = _value(trend, "ibb_lower", -1) - atr_now * cfg.runner_target_atr_multiple
        return _decision(position, self.magic_prefix, stop, target, reason or "Unct"), track


def _uptrend_trigger(position: ManagedPosition, context: ExitFamilyContext) -> str | None:
    t = context.trend
    c = context.compared
    p = position.profit_account_currency
    r = context.threshold_scale
    cfg = context.config
    price = position.current_price
    side = position.side
    threshold = max(abs(_value(t, "tbw_ratioAdj", -1)) / cfg.activation_profit_multiple * r, cfg.standard_profit_multiple * r)
    reason = None
    if side is OrderSide.SELL and p > cfg.standard_profit_multiple * r and _trend(t, "sma_25_trend", 1) is not TrendDirection.DOWNWARD and price > float(_candle(t, 1)["h"]):
        reason = "Trend MA25 not downtrend"
    if side is OrderSide.SELL and p > cfg.standard_profit_multiple * r and price > float(_candle(t, 1)["h"]) and _value(t, "rsi", -2) > _value(t, "rsi", -3) and _value(t, "rsi", -3) < cfg.rsi_oversold:
        reason = "Trend RSI oversell"
    if side is OrderSide.SELL and p >= cfg.high_profit_multiple * r and price < _value(t, "lwa_240", -1) and _value(t, "rsi", -2) < cfg.rsi_weak and price > float(_candle(t, 1)["h"]) and _trend(t, "tbw_ratioAdj_trend", 1) is not TrendDirection.DOWNWARD:
        reason = "Trend TBW oversell"
    if side is OrderSide.SELL and p >= cfg.high_profit_multiple * r and _trend(t, "ma_5_trend", 0) is TrendDirection.DOWNWARD and _trend(t, "macd_trend", 0) is TrendDirection.UPWARD and _trend(t, "signal_trend", 0) is TrendDirection.UPWARD and _value(t, "macd", -1) > _value(t, "macd_signal", -1) and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.DOWNWARD:
        reason = "Trend MACD divergence oversell"
    if side is OrderSide.BUY and p > threshold and price < float(_candle(t, 1)["l"]) and _value(c, "rsi", -1) > cfg.rsi_overbought:
        reason = "CTF overbuy"
    if side is OrderSide.BUY and p > threshold and price < float(_candle(t, 1)["l"]) and _trend(c, "sma_25_trend", 1) is not TrendDirection.UPWARD and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD:
        reason = "CTF MA25 not uptrend"
    if side is OrderSide.BUY and p > cfg.standard_profit_multiple * r and (_trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD or _value(t, "rsi", -1) > cfg.rsi_overbought) and _trend(t, "ma_5_trend", 1) is not TrendDirection.UPWARD and price < float(_candle(t, 1)["l"]):
        reason = "Trend MA5 not uptrend"
    if side is OrderSide.BUY and p > cfg.standard_profit_multiple * r and _trend(t, "sma_25_trend", 1) is not TrendDirection.UPWARD and price < float(_candle(t, 1)["l"]):
        reason = "Trend MA25 not uptrend"
    if side is OrderSide.BUY and position.entry_price > _value(t, "ema_100", -1) and p > cfg.standard_profit_multiple * r and (float(_candle(t, 1)["h"]) - _value(t, "ibb_upper", -2)) / _value(t, "atr", -2) > cfg.ibb_extension_atr and price < float(_candle(t, 1)["l"]):
        reason = "Trend IBB overbuy"
    if side is OrderSide.BUY and p > threshold and price < float(_candle(t, 1)["l"]) and _value(t, "rsi", -2) < _value(t, "rsi", -3) and _value(t, "rsi", -3) > cfg.rsi_extreme:
        reason = "Trend RSI overbuy"
    if side is OrderSide.BUY and p >= cfg.high_profit_multiple * r and price > _value(t, "lwa_240", -1) and _value(t, "rsi", -2) > cfg.rsi_high and price < float(_candle(t, 1)["l"]) and _trend(t, "tbw_ratioAdj_trend", 1) is not TrendDirection.UPWARD:
        reason = "Trend TBW overbuy"
    if side is OrderSide.BUY and p >= cfg.divergence_profit_multiple * r and _trend(t, "ma_5_trend", 0) is TrendDirection.UPWARD and _trend(t, "macd_trend", 0) is TrendDirection.DOWNWARD and _trend(t, "signal_trend", 0) is TrendDirection.DOWNWARD and _value(t, "macd", -1) < _value(t, "macd_signal", -1) and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD:
        reason = "Trend MACD divergence overbuy"
    return reason


def _downtrend_trigger(position: ManagedPosition, context: ExitFamilyContext) -> str | None:
    t = context.trend
    c = context.compared
    p = position.profit_account_currency
    r = context.threshold_scale
    cfg = context.config
    price = position.current_price
    side = position.side
    threshold = max(abs(_value(t, "tbw_ratioAdj", -1)) / cfg.activation_profit_multiple * r, cfg.standard_profit_multiple * r)
    reason = None
    if side is OrderSide.SELL and _value(t, "sma_25", -1) > _value(t, "ema_200", -1) and p > cfg.standard_profit_multiple * r and price > float(_candle(t, 1)["h"]) and _value(c, "rsi", -1) < cfg.rsi_oversold:
        reason = "CTF oversell"
    if side is OrderSide.SELL and _value(t, "sma_25", -1) > _value(t, "ema_200", -1) and p > threshold and price > float(_candle(t, 1)["h"]) and _trend(c, "sma_25_trend", 0) is not TrendDirection.DOWNWARD and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.DOWNWARD:
        reason = "CTF MA25 not downtrend"
    if side is OrderSide.SELL and p > cfg.standard_profit_multiple * r and _trend(t, "sma_25_trend", 0) is not TrendDirection.DOWNWARD and (price > float(_candle(c, 1)["h"]) or _value(t, "macd", -2) > _value(t, "macd_signal", -2)):
        reason = "Trend MA25 not downtrend"
    if side is OrderSide.SELL and p > cfg.standard_profit_multiple * r and price > float(_candle(t, 1)["h"]) and _value(t, "rsi", -2) > _value(t, "rsi", -3) and _value(t, "rsi", -3) < cfg.rsi_oversold and (_trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.DOWNWARD or _value(t, "macd", -1) > _value(t, "macd_signal", -1)):
        reason = "Trend RSI oversell"
    if side is OrderSide.BUY and _value(t, "sma_25", -1) < _value(t, "ema_200", -1) and p > cfg.standard_profit_multiple * r and price < float(_candle(t, 1)["l"]) and _value(c, "rsi", -1) > cfg.rsi_overbought:
        reason = "CTF overbuy"
    if side is OrderSide.BUY and _value(t, "sma_25", -1) < _value(t, "ema_200", -1) and p > cfg.standard_profit_multiple * r and price < float(_candle(t, 1)["l"]) and _trend(c, "sma_25_trend", 0) is not TrendDirection.UPWARD:
        reason = "CTF MA25 not uptrend"
    if side is OrderSide.BUY and p > cfg.standard_profit_multiple * r and (_trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD or _value(t, "rsi", -1) > cfg.rsi_overbought) and _trend(t, "ma_5_trend", 1) is not TrendDirection.UPWARD and price < float(_candle(t, 1)["l"]):
        reason = "Trend MA5 not uptrend"
    if side is OrderSide.BUY and p > cfg.standard_profit_multiple * r and _trend(t, "sma_25_trend", 1) is not TrendDirection.UPWARD and price < float(_candle(t, 1)["l"]):
        reason = "Trend MA25 not uptrend"
    if side is OrderSide.BUY and position.entry_price > _value(t, "ema_100", -1) and p > cfg.standard_profit_multiple * r and (float(_candle(t, 1)["h"]) - _value(t, "ibb_upper", -2)) / _value(t, "atr", -2) > cfg.ibb_extension_atr and price < float(_candle(t, 1)["l"]):
        reason = "Trend IBB overbuy"
    tbw_avg = _value(context.trade, "tbw_ratioAvg", -1)
    if side is OrderSide.BUY and (tbw_avg > cfg.tbw_average_split or (tbw_avg <= cfg.tbw_average_split and _trend(context.trade, "tbw_ratioAvg_trend", 0) is TrendDirection.DOWNWARD)) and position.entry_price > _value(t, "ema_100", -1) and p < cfg.high_profit_multiple * r and p / r * (price - _value(t, "ibb_upper", -1)) / _value(t, "atr", -1) > cfg.ibb_extreme_score:
        reason = "Trend IBB extreme overbuy"
    if side is OrderSide.BUY and p > threshold and price < float(_candle(t, 1)["l"]) and _value(t, "rsi", -2) < _value(t, "rsi", -3) and _value(t, "rsi", -3) > cfg.rsi_extreme:
        reason = "Trend RSI overbuy"
    if side is OrderSide.BUY and p >= cfg.high_profit_multiple * r and price > _value(t, "lwa_240", -1) and _value(t, "rsi", -2) > cfg.rsi_high and price < float(_candle(t, 1)["l"]) and _trend(t, "tbw_ratioAdj_trend", 1) is not TrendDirection.UPWARD:
        reason = "Trend TBW overbuy"
    if side is OrderSide.BUY and p >= cfg.standard_profit_multiple * r and _trend(t, "ma_5_trend", 0) is TrendDirection.UPWARD and _trend(t, "macd_trend", 0) is TrendDirection.DOWNWARD and _trend(t, "signal_trend", 0) is TrendDirection.DOWNWARD and _value(t, "macd", -1) < _value(t, "macd_signal", -1) and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD:
        reason = "Trend MACD divergence overbuy"
    return reason


def _decision(
    position: ManagedPosition,
    family: str,
    stop_loss: float,
    take_profit: float,
    reason: str,
) -> PositionProtectionDecision:
    return PositionProtectionDecision(
        position_id=position.position_id,
        magic_family=family,
        stop_loss=float(stop_loss),
        take_profit=float(take_profit),
        reason=reason,
    )


def _mql_round(value: float, digits: int = 0) -> float:
    """MetaTrader MathRound behavior (half away from zero)."""

    scale = 10**digits
    scaled = value * scale
    rounded = math.floor(scaled + 0.5) if scaled >= 0 else math.ceil(scaled - 0.5)
    return rounded / scale


def _bar_age_division(bars: int, divisor: int, use_mql_integer_division: bool) -> float:
    """Select literal MQL integer division or Python's fractional alternative."""

    return float(bars // divisor if use_mql_integer_division else bars / divisor)
