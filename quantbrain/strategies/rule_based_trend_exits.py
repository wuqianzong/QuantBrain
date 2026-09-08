"""Broker-neutral dynamic exits for the legacy 73834/63834 families.

These are pure decision engines.  They preserve the intentional magic-prefix
routing so Profile 1/2 and later rule-based entries can share the same exit
family without sharing entry rules.
"""

from __future__ import annotations

from dataclasses import dataclass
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
class ExitFamilyContext:
    trade: Mapping[str, Any]
    compared: Mapping[str, Any]
    scope: Mapping[str, Any]
    trend: Mapping[str, Any]
    risk_multiplier: float = 1.0
    ibb_multiplier: float = 1.0
    # False is the approved Python/OANDA behavior after the frozen parity study.
    # Research replays may set True to reproduce MQL5's stepwise int division.
    mql_integer_bar_division: bool = False

    def __post_init__(self) -> None:
        if self.risk_multiplier <= 0 or self.ibb_multiplier <= 0:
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

    def observe(self, profit: float, risk_multiplier: float) -> "SellProfitTrack":
        units = _mql_round(profit / risk_multiplier, 2)
        return SellProfitTrack(
            maximum_profit_units=max(self.maximum_profit_units, units),
            maximum_loss_units=min(self.maximum_loss_units, units),
        )

    def discount(self, profit: float, risk_multiplier: float) -> float:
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
        risk = context.risk_multiplier
        current = position.current_price
        reason = _uptrend_trigger(position, context)
        if reason is None and not (profit >= 3 * risk or profit <= 0):
            return None

        atr_now = _value(trend, "atr", -1)
        atr_previous = _value(trend, "atr", -2)
        plus_now = _value(trend, "adx_plus_di", -1)
        minus_now = _value(trend, "adx_minus_di", -1)
        denominator = minus_now + plus_now
        atr_coefficient = (plus_now - minus_now) / denominator if denominator else 0.0
        momentum = (
            10 < _value(trend, "adx_main", -2) < 60
            and not (_value(trend, "rsi", -3) > 70 > _value(trend, "rsi", -2))
            and not (
                _value(trend, "rsi", -4) > 70
                and _value(trend, "rsi", -3) < 70
                and _value(trend, "rsi", -2) < _value(trend, "rsi", -3)
            )
            and profit < 15 * risk
            and (
                (
                    current < _value(trend, "ema_100", -1)
                    and _value(trend, "adx_minus_di", -2) > 6
                    and (
                        _trend(trend, "histogram_trend", 1) is TrendDirection.UPWARD
                        or _value(trend, "macd_signal", -1) > 0
                    )
                )
                or (
                    current >= _value(trend, "ema_100", -1)
                    and _value(trend, "macd_signal", -1) > 0
                    and (
                        _value(trend, "adx_minus_di", -2) >= 10
                        or (
                            _value(trend, "adx_main", -2) > 50
                            and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD
                        )
                        or (
                            _value(trend, "adx_minus_di", -2) < 10
                            and _value(trend, "adx_minus_di", -2)
                            > 9 - _value(trend, "adx_main", -2) / 10
                            and _value(trend, "rsi", -2) <= 75
                            and (
                                _trend(trend, "macd_trend", 1)
                                is not TrendDirection.DOWNWARD
                                or _value(trend, "macd", -2) > atr_previous * 0.5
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
                profit < 4 * risk and _value(trend, "adx_minus_di", -2) > 5
            ) or position.h4_bars_open <= 3:
                stop = position.entry_price - atr_now * 1.5
                label = "Momentum ATR S1"
            else:
                stop = _value(trend, "sma_25", -2)
                label = "Momentum ATR S2"
            target = _value(trend, "ibb_middle", -2 if label.endswith("S1") else -1) + atr_previous * 6.0
            return _decision(position, self.magic_prefix, stop, target, label)

        if (
            position.h4_bars_open <= 8
            and profit < 5 * risk
            and _value(trend, "adx_minus_di", -2) > 9
            and _trend(trend, "macd_trend", 1) is TrendDirection.UPWARD
        ) or (
            position.h4_bars_open <= 18
            and current <= _value(trend, "lwa_240", -1)
            and profit < 5 * risk
            and _value(trend, "adx_minus_di", -2) > 3
            and _trend(trend, "macd_trend", 1) is TrendDirection.UPWARD
        ):
            return _decision(
                position,
                self.magic_prefix,
                position.entry_price - atr_now * 1.5,
                _value(trend, "sma_25", -1) + 0.05,
                "Initialize ATR S1",
            )
        target = _value(trend, "ibb_upper", -1) + atr_now * 6.0 * max(atr_coefficient, 0.5)
        if _value(trend, "adx_minus_di", -2) < 5.5 or _value(trend, "rsi", -2) > 75:
            stop = max(
                min(float(_candle(trend, 1)["l"]), float(_candle(trend, 0)["l"])),
                position.stop_loss,
            )
            return _decision(position, self.magic_prefix, stop, target, "Else ATR S1")
        processed = trend.get("processed_candles", [])
        lows = [float(item["minLow"]) for item in processed[:2]]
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
            position.profit_account_currency, context.risk_multiplier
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
        risk = context.risk_multiplier
        current = position.current_price
        reason = _downtrend_trigger(position, context)
        if reason is None and not (profit >= 3 * risk or profit <= 0):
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
        bar_tenths = _bar_age_division(bars, 10, context.mql_integer_bar_division)
        bar_hundredths = _bar_age_division(bars, 100, context.mql_integer_bar_division)
        momentum = (
            (
                _value(trend, "adx_main", -2) >= 20
                or _trend(trend, "adx_main_trend", 0) is TrendDirection.UPWARD
            )
            and _value(trend, "adx_main", -2) < 60
            and not (_value(trend, "rsi", -3) < 30 < _value(trend, "rsi", -2))
            and not (
                _value(trend, "rsi", -4) < 30
                and _value(trend, "rsi", -3) > 30
                and _value(trend, "rsi", -2) > 30
            )
            and not (max_profit >= 15 and profit < max_profit * risk * 0.8 and bars > 8)
            and max_profit < 20 * (1 + bar_hundredths)
            and (
                (
                    current >= _value(trend, "ema_200", -1)
                    and not (max_profit + max_loss > 0 and discount >= 1)
                    and (
                        current < _value(trend, "sma_25", -1)
                        or _value(trend, "macd_signal", -2) < 0
                        or position.entry_price - current > atr_previous * 1.5
                    )
                )
                or (
                    current < _value(trend, "ema_200", -1)
                    and (
                        _value(trend, "adx_plus_di", -2) >= 10
                        or (
                            _value(trend, "adx_plus_di", -2) < 10
                            and not (
                                float(_candle(trend, 1)["c"])
                                < _value(trend, "ibb_lower", -2)
                                and profit >= 5 * risk
                                and current > _value(trend, "ibb_lower", -3)
                            )
                            and _value(trend, "rsi", -2) > 25
                            and _value(trend, "adx_plus_di", -2)
                            > 10 - _mql_round(_value(trend, "adx_main", -2)) / 10 + bar_tenths
                            and _value(trend, "sma_25", -2) - current < atr_previous * 6
                            and (
                                _trend(trend, "macd_trend", 1)
                                is not TrendDirection.UPWARD
                                or -_value(trend, "macd", -2) > atr_previous * 0.5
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
                profit < 4 * risk and _value(trend, "adx_plus_di", -2) > 5
            ) or bars <= 8:
                stop = position.entry_price + atr_now * 1.5
                target = _value(trend, "sma_25", -2) - atr_previous * 6.0
                label = "Mmt1"
            else:
                stop = max(_value(trend, "sma_25", -2), _value(trend, "ema_50", -2)) + atr_now
                target = _value(trend, "ibb_middle", -1) - atr_previous * 6.0
                label = "Mmt2"
            return _decision(position, self.magic_prefix, stop, target, label), track

        if profit < 10 * risk and (
            (bars <= 8 and _value(trend, "rsi", -1) > 35)
            or (
                max_profit + max_loss > 0
                and (
                    (
                        current > _value(trend, "ema_100", -1)
                        and _value(trend, "macd", -1) >= 0.0001
                    )
                    or (
                        current <= _value(trend, "ema_100", -1)
                        and _value(trend, "adx_plus_di", -2) > 10
                    )
                )
            )
        ):
            decision = _decision(
                position,
                self.magic_prefix,
                position.entry_price + atr_now * 1.5,
                _value(trend, "sma_25", -1) - 0.02,
                "Init",
            )
            return decision, track

        exit_mode = (
            (
                _value(trend, "rsi", -2) < 25
                and _value(trend, "macd_histogram", -1)
                > _value(trend, "macd_histogram", -2)
            )
            or (
                _value(trend, "adx_plus_di", -2) < 3
                and _value(trend, "macd_histogram", -1)
                > _value(trend, "macd_histogram", -2)
            )
            or _value(trend, "adx_main", -2) > 60
            or (
                profit >= 15 * risk * (1 + bar_hundredths)
                and _trend(trend, "signal_trend", 1) is TrendDirection.UPWARD
            )
            or (max_profit >= 15 and profit < max_profit * risk * 0.8 and bars > 8)
        )
        if exit_mode:
            stop = min(
                max(float(_candle(trend, 1)["c"]), float(_candle(trend, 0)["o"])),
                position.stop_loss,
            )
            target = _value(trend, "ibb_lower", -1) - atr_now * 3.0 * atr_coefficient
            return _decision(position, self.magic_prefix, stop, target, "Exit"), track
        processed = trend.get("processed_candles", [])
        highs = [float(item["maxHigh"]) for item in processed[:2]]
        if not highs:
            highs = [max(float(_candle(trend, 1)["h"]), float(_candle(trend, 0)["h"]))]
        stop = min(max(highs), position.stop_loss)
        target = _value(trend, "ibb_lower", -1) - atr_now * 3.0
        return _decision(position, self.magic_prefix, stop, target, reason or "Unct"), track


def _uptrend_trigger(position: ManagedPosition, context: ExitFamilyContext) -> str | None:
    t = context.trend
    c = context.compared
    p = position.profit_account_currency
    r = context.risk_multiplier
    price = position.current_price
    side = position.side
    threshold = max(abs(_value(t, "tbw_ratioAdj", -1)) / 3 * r, 4 * r)
    reason = None
    if side is OrderSide.SELL and p > 4 * r and _trend(t, "sma_25_trend", 1) is not TrendDirection.DOWNWARD and price > float(_candle(t, 1)["h"]):
        reason = "Trend MA25 not downtrend"
    if side is OrderSide.SELL and p > 4 * r and price > float(_candle(t, 1)["h"]) and _value(t, "rsi", -2) > _value(t, "rsi", -3) and _value(t, "rsi", -3) < 30:
        reason = "Trend RSI oversell"
    if side is OrderSide.SELL and p >= 10 * r and price < _value(t, "lwa_240", -1) and _value(t, "rsi", -2) < 35 and price > float(_candle(t, 1)["h"]) and _trend(t, "tbw_ratioAdj_trend", 1) is not TrendDirection.DOWNWARD:
        reason = "Trend TBW oversell"
    if side is OrderSide.SELL and p >= 10 * r and _trend(t, "ma_5_trend", 0) is TrendDirection.DOWNWARD and _trend(t, "macd_trend", 0) is TrendDirection.UPWARD and _trend(t, "signal_trend", 0) is TrendDirection.UPWARD and _value(t, "macd", -1) > _value(t, "macd_signal", -1) and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.DOWNWARD:
        reason = "Trend MACD divergence oversell"
    if side is OrderSide.BUY and p > threshold and price < float(_candle(t, 1)["l"]) and _value(c, "rsi", -1) > 70:
        reason = "CTF overbuy"
    if side is OrderSide.BUY and p > threshold and price < float(_candle(t, 1)["l"]) and _trend(c, "sma_25_trend", 1) is not TrendDirection.UPWARD and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD:
        reason = "CTF MA25 not uptrend"
    if side is OrderSide.BUY and p > 4 * r and (_trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD or _value(t, "rsi", -1) > 70) and _trend(t, "ma_5_trend", 1) is not TrendDirection.UPWARD and price < float(_candle(t, 1)["l"]):
        reason = "Trend MA5 not uptrend"
    if side is OrderSide.BUY and p > 4 * r and _trend(t, "sma_25_trend", 1) is not TrendDirection.UPWARD and price < float(_candle(t, 1)["l"]):
        reason = "Trend MA25 not uptrend"
    if side is OrderSide.BUY and position.entry_price > _value(t, "ema_100", -1) and p > 4 * r and (float(_candle(t, 1)["h"]) - _value(t, "ibb_upper", -2)) / _value(t, "atr", -2) > 1 and price < float(_candle(t, 1)["l"]):
        reason = "Trend IBB overbuy"
    if side is OrderSide.BUY and p > threshold and price < float(_candle(t, 1)["l"]) and _value(t, "rsi", -2) < _value(t, "rsi", -3) and _value(t, "rsi", -3) > 75:
        reason = "Trend RSI overbuy"
    if side is OrderSide.BUY and p >= 10 * r and price > _value(t, "lwa_240", -1) and _value(t, "rsi", -2) > 65 and price < float(_candle(t, 1)["l"]) and _trend(t, "tbw_ratioAdj_trend", 1) is not TrendDirection.UPWARD:
        reason = "Trend TBW overbuy"
    if side is OrderSide.BUY and p >= 2 * r and _trend(t, "ma_5_trend", 0) is TrendDirection.UPWARD and _trend(t, "macd_trend", 0) is TrendDirection.DOWNWARD and _trend(t, "signal_trend", 0) is TrendDirection.DOWNWARD and _value(t, "macd", -1) < _value(t, "macd_signal", -1) and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD:
        reason = "Trend MACD divergence overbuy"
    return reason


def _downtrend_trigger(position: ManagedPosition, context: ExitFamilyContext) -> str | None:
    t = context.trend
    c = context.compared
    p = position.profit_account_currency
    r = context.risk_multiplier
    price = position.current_price
    side = position.side
    threshold = max(abs(_value(t, "tbw_ratioAdj", -1)) / 3 * r, 4 * r)
    reason = None
    if side is OrderSide.SELL and _value(t, "sma_25", -1) > _value(t, "ema_200", -1) and p > 4 * r and price > float(_candle(t, 1)["h"]) and _value(c, "rsi", -1) < 30:
        reason = "CTF oversell"
    if side is OrderSide.SELL and _value(t, "sma_25", -1) > _value(t, "ema_200", -1) and p > threshold and price > float(_candle(t, 1)["h"]) and _trend(c, "sma_25_trend", 0) is not TrendDirection.DOWNWARD and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.DOWNWARD:
        reason = "CTF MA25 not downtrend"
    if side is OrderSide.SELL and p > 4 * r and _trend(t, "sma_25_trend", 0) is not TrendDirection.DOWNWARD and (price > float(_candle(c, 1)["h"]) or _value(t, "macd", -2) > _value(t, "macd_signal", -2)):
        reason = "Trend MA25 not downtrend"
    if side is OrderSide.SELL and p > 4 * r and price > float(_candle(t, 1)["h"]) and _value(t, "rsi", -2) > _value(t, "rsi", -3) and _value(t, "rsi", -3) < 30 and (_trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.DOWNWARD or _value(t, "macd", -1) > _value(t, "macd_signal", -1)):
        reason = "Trend RSI oversell"
    if side is OrderSide.BUY and _value(t, "sma_25", -1) < _value(t, "ema_200", -1) and p > 4 * r and price < float(_candle(t, 1)["l"]) and _value(c, "rsi", -1) > 70:
        reason = "CTF overbuy"
    if side is OrderSide.BUY and _value(t, "sma_25", -1) < _value(t, "ema_200", -1) and p > 4 * r and price < float(_candle(t, 1)["l"]) and _trend(c, "sma_25_trend", 0) is not TrendDirection.UPWARD:
        reason = "CTF MA25 not uptrend"
    if side is OrderSide.BUY and p > 4 * r and (_trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD or _value(t, "rsi", -1) > 70) and _trend(t, "ma_5_trend", 1) is not TrendDirection.UPWARD and price < float(_candle(t, 1)["l"]):
        reason = "Trend MA5 not uptrend"
    if side is OrderSide.BUY and p > 4 * r and _trend(t, "sma_25_trend", 1) is not TrendDirection.UPWARD and price < float(_candle(t, 1)["l"]):
        reason = "Trend MA25 not uptrend"
    if side is OrderSide.BUY and position.entry_price > _value(t, "ema_100", -1) and p > 4 * r and (float(_candle(t, 1)["h"]) - _value(t, "ibb_upper", -2)) / _value(t, "atr", -2) > 1 and price < float(_candle(t, 1)["l"]):
        reason = "Trend IBB overbuy"
    tbw_avg = _value(context.trade, "tbw_ratioAvg", -1)
    if side is OrderSide.BUY and (tbw_avg > 5 or (tbw_avg <= 5 and _trend(context.trade, "tbw_ratioAvg_trend", 0) is TrendDirection.DOWNWARD)) and position.entry_price > _value(t, "ema_100", -1) and p < 10 * r and p / r * (price - _value(t, "ibb_upper", -1)) / _value(t, "atr", -1) > 3.5:
        reason = "Trend IBB extreme overbuy"
    if side is OrderSide.BUY and p > threshold and price < float(_candle(t, 1)["l"]) and _value(t, "rsi", -2) < _value(t, "rsi", -3) and _value(t, "rsi", -3) > 75:
        reason = "Trend RSI overbuy"
    if side is OrderSide.BUY and p >= 10 * r and price > _value(t, "lwa_240", -1) and _value(t, "rsi", -2) > 65 and price < float(_candle(t, 1)["l"]) and _trend(t, "tbw_ratioAdj_trend", 1) is not TrendDirection.UPWARD:
        reason = "Trend TBW overbuy"
    if side is OrderSide.BUY and p >= 4 * r and _trend(t, "ma_5_trend", 0) is TrendDirection.UPWARD and _trend(t, "macd_trend", 0) is TrendDirection.DOWNWARD and _trend(t, "signal_trend", 0) is TrendDirection.DOWNWARD and _value(t, "macd", -1) < _value(t, "macd_signal", -1) and _trend(t, "tbw_ratioAdj_trend", 0) is not TrendDirection.UPWARD:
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
