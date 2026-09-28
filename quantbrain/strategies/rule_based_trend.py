"""Broker-neutral port of the legacy MQL5 Profile 1 and Profile 2 entries.

The module intentionally preserves the strategy's historical names, unusual
moving-average field semantics, fixed price targets, and MACD(10, 21, 7)
contract.  It produces decisions only; broker adapters remain responsible for
frequency control, price precision, sizing, and order submission.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from quantbrain.domain import Candle, OrderSide, Quote
from quantbrain.market.indicators import ema


LEGACY_MACD_FAST_PERIOD = 10
LEGACY_MACD_SLOW_PERIOD = 21
LEGACY_MACD_SIGNAL_PERIOD = 7
UPTREND_EXIT_MAGIC_PREFIX = "73834"
DOWNTREND_EXIT_MAGIC_PREFIX = "63834"
PROFILE1_MAGIC = 73834
PROFILE2_MAGIC = 63834


class TrendDirection(str, Enum):
    UPWARD = "UPWARD"
    DOWNWARD = "DOWNWARD"
    UNCERTAIN = "UNCERTAIN"


class MacdCross(str, Enum):
    UNCERTAIN = "uncertain"
    UP = "upCross"
    DOWN = "downCross"
    POTENTIAL_TOP = "potentialTop"
    POTENTIAL_BOTTOM = "potentialBtm"


class EntryOrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


@dataclass(frozen=True)
class RuleBasedTrendContext:
    """The four timeframes and state used by the original EA entry gate."""

    trade: Mapping[str, Any]  # M5
    compared: Mapping[str, Any]  # M15
    scope: Mapping[str, Any]  # dynamically M30 or H4
    trend: Mapping[str, Any]  # H4
    recent_trend: str | None = None
    trade_macd_cross: MacdCross | None = None
    compared_macd_cross: MacdCross | None = None


@dataclass(frozen=True)
class RuleBasedEntryDecision:
    profile: int
    strategy_id: str
    side: OrderSide
    order_type: EntryOrderType
    entry_price: float
    stop_loss: float
    take_profit: float
    legacy_magic: int
    exit_magic_prefix: str
    expiration_minutes: int
    reason: str


@dataclass(frozen=True)
class RuleBasedTrendConfig:
    """Pair/profile entry parameters; defaults are the frozen EUR/USD preset."""

    profile1_target_price_distance: float = 0.05
    profile2_target_price_distance: float = 0.02
    stop_atr_multiple: float = 1.5
    profile1_minimum_stop_distance: float = 0.003
    profile1_rsi_min: float = 30.0
    profile1_rsi_max: float = 68.0
    profile1_above_regime_minus_di_min: float = 10.0
    profile1_below_regime_rsi_max: float = 50.0
    profile1_below_regime_distance_atr_max: float = 1.5
    profile2_compared_rsi_min: float = 30.0
    profile2_scope_rsi_min: float = 30.0
    profile2_trend_rsi_min: float = 32.0
    profile2_trend_rsi_max: float = 75.0
    profile2_momentum_rsi_min: float = 40.0
    profile2_up_regime_plus_di_min: float = 10.0
    profile2_down_regime_di_spread_max: float = 13.0
    profile2_signal_atr_ratio: float = 0.1
    profile2_pullback_rsi_min: float = 40.0
    profile2_weak_pullback_rsi_min: float = 50.0
    profile2_ema_zone_atr: float = 1.0
    profile2_far_limit_atr: float = 1.5
    profile2_near_limit_atr: float = 0.5
    profile2_limit_adx_max: float = 22.0
    profile2_require_below_ema200: bool = False
    market_expiration_minutes: int = 960
    limit_expiration_minutes: int = 4800
    scope_shift: int = 2
    scope_ma_periods: tuple[int, int, int, int] = (25, 50, 200, 240)

    def __post_init__(self) -> None:
        if min(
            self.profile1_target_price_distance,
            self.profile2_target_price_distance,
            self.stop_atr_multiple,
            self.profile1_minimum_stop_distance,
            self.profile1_below_regime_distance_atr_max,
            self.profile2_ema_zone_atr,
            self.profile2_far_limit_atr,
            self.profile2_near_limit_atr,
            self.market_expiration_minutes,
            self.limit_expiration_minutes,
            self.scope_shift,
            *self.scope_ma_periods,
        ) <= 0:
            raise ValueError("legacy trend distances and multipliers must be positive")
        ranges = (
            (self.profile1_rsi_min, self.profile1_rsi_max),
            (self.profile2_trend_rsi_min, self.profile2_trend_rsi_max),
        )
        if any(not 0 <= low <= high <= 100 for low, high in ranges):
            raise ValueError("RSI ranges must be ordered inside 0..100")
        if len(self.scope_ma_periods) != 4:
            raise ValueError("scope_ma_periods must contain four periods")


class RuleBasedTrendEntries:
    """Evaluate Profile 1 and Profile 2 without any broker side effects."""

    def __init__(self, config: RuleBasedTrendConfig | None = None) -> None:
        self.config = config or RuleBasedTrendConfig()

    def profile1(self, context: RuleBasedTrendContext, quote: Quote) -> RuleBasedEntryDecision | None:
        if not quote.tradeable or not _scope_allowed(context.scope):
            return None
        if not _profile1_coarse(context.trend, quote.ask, self.config):
            return None
        if _identify_entry(context) is not OrderSide.BUY:
            return None
        if not self.config.profile1_rsi_min <= _value(context.trend, "rsi", -1) <= self.config.profile1_rsi_max:
            return None

        atr_value = _value(context.trend, "atr", -1)
        stop_distance = max(atr_value * self.config.stop_atr_multiple, self.config.profile1_minimum_stop_distance)
        return RuleBasedEntryDecision(
            profile=1,
            strategy_id="rule_profile_1_uptrend",
            side=OrderSide.BUY,
            order_type=EntryOrderType.MARKET,
            entry_price=quote.ask,
            stop_loss=quote.ask - stop_distance,
            take_profit=quote.ask + self.config.profile1_target_price_distance,
            legacy_magic=PROFILE1_MAGIC,
            exit_magic_prefix=UPTREND_EXIT_MAGIC_PREFIX,
            expiration_minutes=self.config.market_expiration_minutes,
            reason="Profile 1 coarse H4 trend and M5/M15 uptrend entry matched",
        )

    def profile2(self, context: RuleBasedTrendContext, quote: Quote) -> RuleBasedEntryDecision | None:
        if not quote.tradeable or not _scope_allowed(context.scope):
            return None
        if not _profile2_coarse(context.trend, quote.bid, self.config):
            return None
        if _identify_market_trend(context.trend) == "Potential uptrend":
            return None
        if _identify_entry(context) is not OrderSide.SELL:
            return None
        if not (
            self.config.profile2_compared_rsi_min <= _value(context.compared, "rsi", -1) <= 100
            and self.config.profile2_scope_rsi_min <= _value(context.scope, "rsi", -1) <= 100
            and self.config.profile2_trend_rsi_min <= _value(context.trend, "rsi", -1) <= self.config.profile2_trend_rsi_max
        ):
            return None

        trend = context.trend
        atr_value = _value(trend, "atr", -1)
        if (
            _value(trend, "ema_200", -1) - atr_value * self.config.profile2_ema_zone_atr <= quote.bid
            <= _value(trend, "ema_200", -1) + atr_value * self.config.profile2_ema_zone_atr
            and _value(trend, "ema_100", -1) > _value(trend, "lwa_240", -1)
        ):
            order_type = EntryOrderType.LIMIT
            entry = quote.bid + atr_value * self.config.profile2_far_limit_atr
            expiration = self.config.limit_expiration_minutes
        elif (
            _trend(trend, "ibb_middle_trend", 1) is TrendDirection.UPWARD
            and _value(trend, "ema_50", -1) > _value(trend, "lwa_240", -1)
            and _value(trend, "adx_main", -2) < self.config.profile2_limit_adx_max
        ):
            order_type = EntryOrderType.LIMIT
            entry = quote.bid + atr_value * self.config.profile2_near_limit_atr
            expiration = self.config.limit_expiration_minutes
        else:
            order_type = EntryOrderType.MARKET
            entry = quote.bid
            expiration = self.config.market_expiration_minutes

        return RuleBasedEntryDecision(
            profile=2,
            strategy_id="rule_profile_2_downtrend",
            side=OrderSide.SELL,
            order_type=order_type,
            entry_price=entry,
            stop_loss=entry + atr_value * self.config.stop_atr_multiple,
            take_profit=entry - self.config.profile2_target_price_distance,
            legacy_magic=PROFILE2_MAGIC,
            exit_magic_prefix=DOWNTREND_EXIT_MAGIC_PREFIX,
            expiration_minutes=expiration,
            reason="Profile 2 coarse H4 trend and M5/M15 downtrend entry matched",
        )


def magic_matches_family(magic: int | str, prefix: int | str) -> bool:
    """Preserve the intentional MQL5 first-five-digit exit family routing."""

    return str(magic).startswith(str(prefix))


def infer_recent_trend(snapshot: Mapping[str, Any]) -> str:
    """Mirror the MQL5 processed-candle recent-extreme comparison."""

    processed = snapshot.get("processed_candles", [])
    if len(processed) < 3:
        return "unknown"
    top_index = -1
    bottom_index = -1
    for index in range(2, len(processed)):
        left = processed[index - 2]
        middle = processed[index - 1]
        right = processed[index]
        if top_index == -1 and _is_top(left, middle, right):
            top_index = index - 2
        if bottom_index == -1 and _is_bottom(left, middle, right):
            bottom_index = index - 2
        if top_index != -1 and bottom_index != -1:
            break
    if top_index < bottom_index:
        return "downtrend"
    if bottom_index < top_index:
        return "uptrend"
    return "unknown"


def current_macd_cross(
    snapshot: Mapping[str, Any],
    previous: MacdCross = MacdCross.UNCERTAIN,
    *,
    processed_candle_lookback: int = 3,
    shift: int = 1,
) -> MacdCross:
    """Mirror the ``recentCross`` output of ``IdentifyMACDCrossoverPlus``.

    The legacy EA sizes the crossover window from the third processed candle,
    excludes the forming bar, and retains the previous state when no clause
    assigns a new value.  The final potential-top/bottom clauses intentionally
    override ordinary crossovers, just as they do in MQL5.
    """

    if processed_candle_lookback <= 0 or shift < 0:
        raise ValueError("MACD lookback must be positive and shift non-negative")
    main = _series(snapshot, "macd")
    signal = _series(snapshot, "macd_signal")
    if len(main) != len(signal):
        raise ValueError("MACD and signal series must have the same length")
    last_index = len(main) - 1 - shift
    if last_index < 1:
        return previous

    processed = snapshot.get("processed_candles", [])
    if processed:
        selected = processed[min(processed_candle_lookback - 1, len(processed) - 1)]
        window = int(selected.get("endIndex", 0)) + 1
    else:
        window = processed_candle_lookback
    window = max(1, min(window, last_index - shift))
    first_index = max(1, last_index - window + 1)
    up = down = 0
    for index in range(last_index, first_index - 1, -1):
        if main[index - 1] <= signal[index - 1] and main[index] > signal[index]:
            up += 1
        elif main[index - 1] >= signal[index - 1] and main[index] < signal[index]:
            down += 1

    result = previous
    if up > 0:
        result = MacdCross.UP
    if down > 0:  # MQL5 evaluates this after the bullish clause.
        result = MacdCross.DOWN

    window_values = main[first_index : last_index + 1]
    signal_values = signal[first_index : last_index + 1]
    main_average = sum(window_values) / len(window_values)
    signal_average = sum(signal_values) / len(signal_values)
    slope = (main[last_index] - main[first_index]) / window
    if main_average < signal_average and slope < 0:
        result = MacdCross.DOWN

    direction = _trend(snapshot, "macd_trend", 0)
    if direction is TrendDirection.DOWNWARD:
        result = MacdCross.POTENTIAL_TOP
    if direction is TrendDirection.UPWARD:
        result = MacdCross.POTENTIAL_BOTTOM
    return result


def select_legacy_scope(
    m30_candles: list[Candle],
    h4_candles: list[Candle],
    *,
    shift: int = 2,
    periods: tuple[int, int, int, int] = (25, 50, 200, 240),
) -> str:
    """Return the M30/H4 scope selected by ``identifyTrendScope``.

    That MQL5 routine uses independent EMA(25/50/200/240) calculations rather
    than the historically misnamed moving-average fields in a snapshot.  H4 is
    the default and M30 wins when both timeframes satisfy the transition test.
    """

    if shift <= 0 or len(periods) != 4 or min(periods) <= 0:
        raise ValueError("scope shift must be positive")
    selected = "H4"
    for granularity, candles in (("H4", h4_candles), ("M30", m30_candles)):
        if len(candles) <= max(*periods, shift):
            raise ValueError(f"insufficient {granularity} candles for legacy scope")
        close = [item.close for item in candles]
        values = [ema(close, period)[-shift] for period in periods]
        if any(value is None for value in values):
            raise ValueError(f"incomplete {granularity} EMA scope values")
        ma25, ma50, ma200, ma240 = (float(value) for value in values)
        if (ma25 > ma50 and ma200 < ma240) or (ma25 < ma50 and ma200 > ma240):
            selected = granularity
    return selected


def _identify_entry(context: RuleBasedTrendContext) -> OrderSide | None:
    trade_cross = context.trade_macd_cross or current_macd_cross(context.trade)
    compared_cross = context.compared_macd_cross or current_macd_cross(context.compared)
    recent = context.recent_trend or infer_recent_trend(context.trade)
    compared = context.compared

    if (
        compared_cross in {MacdCross.DOWN, MacdCross.POTENTIAL_TOP}
        and trade_cross in {MacdCross.DOWN, MacdCross.POTENTIAL_TOP}
        and recent == "downtrend"
        and _trend(compared, "sma_25_trend", 0) is TrendDirection.DOWNWARD
        and _trend(compared, "histogram_trend", 0) is TrendDirection.DOWNWARD
        and _value(compared, "macd", -1) < _value(compared, "macd_signal", -1)
        and _value(compared, "ma_5", -1) < _value(compared, "sma_25", -1)
    ):
        return OrderSide.SELL

    if (
        compared_cross in {MacdCross.UP, MacdCross.POTENTIAL_BOTTOM}
        and trade_cross in {MacdCross.UP, MacdCross.POTENTIAL_BOTTOM}
        and recent == "uptrend"
        and _trend(compared, "sma_25_trend", 0) is TrendDirection.UPWARD
        and _trend(compared, "histogram_trend", 0) is TrendDirection.UPWARD
        and _value(compared, "macd", -1) > _value(compared, "macd_signal", -1)
        and _value(compared, "ma_5", -1) > _value(compared, "sma_25", -1)
    ):
        return OrderSide.BUY
    return None


def _profile1_coarse(
    trend: Mapping[str, Any], ask: float, config: RuleBasedTrendConfig | None = None
) -> bool:
    config = config or RuleBasedTrendConfig()
    plus = _value(trend, "adx_plus_di", -2)
    minus = _value(trend, "adx_minus_di", -2)
    momentum = _trend(trend, "histogram_trend", 0) is TrendDirection.UPWARD or all(
        _value(trend, "macd", offset) > _value(trend, "macd_signal", offset)
        for offset in (-1, -2, -3)
    )
    ema50 = _value(trend, "ema_50", -1)
    lwa240 = _value(trend, "lwa_240", -1)
    above_regime = (
        ema50 >= lwa240
        and minus > config.profile1_above_regime_minus_di_min
        and (
            (
                _value(trend, "macd", -1) > 0
                and _trend(trend, "ema_50_trend", 0) is TrendDirection.UPWARD
                and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD
            )
            or (
                _trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD
                and _trend(trend, "adx_plus_di_trend", 0) is TrendDirection.UPWARD
                and _value(trend, "macd_histogram", -2) > 0
                and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD
            )
        )
    )
    candle_3_low = _candle(trend, 3)["l"]
    below_regime = (
        ema50 < lwa240
        and _value(trend, "rsi", -2) < config.profile1_below_regime_rsi_max
        and (ask - candle_3_low) / _value(trend, "atr", -2) <= config.profile1_below_regime_distance_atr_max
        and (
            _trend(trend, "ema_100_trend", 0) is TrendDirection.UPWARD
            or (
                _trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD
                and _value(trend, "ema_100", -2) < _value(trend, "lwa_240", -2)
                and _value(trend, "macd_histogram", -2) > 0
                and _trend(trend, "macd_trend", 0) is TrendDirection.UPWARD
                and _value(trend, "rsi", -2) < config.profile1_below_regime_rsi_max
            )
        )
    )
    # The MQL5 price-vs-SMA25 and EMA50-vs-LWA240 OR pairs are tautological
    # except on exact equality. Preserve their exact-equality exclusion.
    non_equal_guards = ask != _value(trend, "sma_25", -1) and ema50 != lwa240
    return plus > minus and momentum and (above_regime or below_regime) and non_equal_guards


def _profile2_coarse(
    trend: Mapping[str, Any], bid: float, config: RuleBasedTrendConfig | None = None
) -> bool:
    config = config or RuleBasedTrendConfig()
    plus_previous = _value(trend, "adx_plus_di", -2)
    minus_previous = _value(trend, "adx_minus_di", -2)
    momentum = _trend(trend, "histogram_trend", 0) is TrendDirection.DOWNWARD or (
        _value(trend, "macd", -1) < _value(trend, "macd_signal", -1)
        and _value(trend, "macd", -2) < _value(trend, "macd_signal", -2)
        and _value(trend, "rsi", -1) > config.profile2_momentum_rsi_min
        and _trend(trend, "macd_trend", 0) is TrendDirection.DOWNWARD
        and bid < _value(trend, "lwa_240", -1)
    )
    ema50 = _value(trend, "ema_50", -1)
    lwa240 = _value(trend, "lwa_240", -1)
    if config.profile2_require_below_ema200 and bid >= _value(trend, "ema_200", -1):
        return False
    filter_match = (
        (
            ema50 > lwa240
            and _value(trend, "adx_plus_di", -1) > config.profile2_up_regime_plus_di_min
            and _trend(trend, "ibb_lower_trend", 1) is not TrendDirection.DOWNWARD
        )
        or (ema50 < lwa240 and minus_previous - plus_previous <= config.profile2_down_regime_di_spread_max)
    )
    during_downtrend = ema50 < lwa240 and (
        _trend(trend, "sma_25_trend", 0) is TrendDirection.DOWNWARD
        or _value(trend, "macd_signal", -2) < _value(trend, "atr", -2) * config.profile2_signal_atr_ratio
        or bid > lwa240
    )
    during_uptrend_pullback = ema50 > lwa240 and (
        (
            _trend(trend, "ema_100_trend", 0) is TrendDirection.UPWARD
            and _value(trend, "ema_100", -2) > _value(trend, "lwa_240", -2)
            and _trend(trend, "macd_trend", 0) is TrendDirection.DOWNWARD
            and _value(trend, "macd_histogram", -2) < 0
            and _value(trend, "rsi", -2) > config.profile2_pullback_rsi_min
        )
        or (
            _trend(trend, "ema_100_trend", 0) is not TrendDirection.UPWARD
            and _value(trend, "rsi", -2) > config.profile2_weak_pullback_rsi_min
        )
    )
    return (
        plus_previous < minus_previous
        and momentum
        and filter_match
        and (during_downtrend or during_uptrend_pullback)
    )


def _identify_market_trend(snapshot: Mapping[str, Any]) -> str:
    sma25 = _value(snapshot, "sma_25", -2)
    ema50 = _value(snapshot, "ema_50", -2)
    lwa240 = _value(snapshot, "lwa_240", -2)
    if sma25 < lwa240 and sma25 > ema50:
        return "Potential uptrend"
    if sma25 > lwa240 and sma25 < ema50:
        return "Potential downtrend"
    if sma25 > lwa240:
        return "uptrend"
    if sma25 < lwa240:
        return "downtrend"
    return "unknown"


def _scope_allowed(snapshot: Mapping[str, Any]) -> bool:
    timeframe = int(snapshot.get("timeframe", 0))
    return timeframe in {30, 16388}


def _series(snapshot: Mapping[str, Any], name: str) -> list[float]:
    aliases = {"adx_plus_di": "di_plus", "adx_minus_di": "di_minus"}
    raw = snapshot.get(name, snapshot.get(aliases.get(name, ""), []))
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"snapshot is missing {name}")
    return [float(item) for item in raw]


def _value(snapshot: Mapping[str, Any], name: str, offset: int) -> float:
    return _series(snapshot, name)[offset]


def _trend(snapshot: Mapping[str, Any], name: str, index: int) -> TrendDirection:
    values = snapshot.get(name, [])
    if not isinstance(values, list) or len(values) <= index:
        raise ValueError(f"snapshot is missing {name}[{index}]")
    value = values[index]
    raw = value.get("trend_type") if isinstance(value, Mapping) else value
    if isinstance(raw, int):
        return (TrendDirection.UPWARD, TrendDirection.DOWNWARD, TrendDirection.UNCERTAIN)[raw]
    normalized = str(raw).replace("TREND_", "").upper()
    return TrendDirection(normalized)


def _candle(snapshot: Mapping[str, Any], shift: int) -> Mapping[str, float]:
    candles = snapshot.get("candles", [])
    if not isinstance(candles, list) or len(candles) <= shift:
        raise ValueError(f"snapshot is missing candle shift {shift}")
    # MQL5 candle[0] is current; normalized Python snapshots are chronological.
    return candles[-1 - shift]


def _is_top(right: Mapping[str, Any], middle: Mapping[str, Any], left: Mapping[str, Any]) -> bool:
    return (
        float(middle["maxHigh"]) > float(left["maxHigh"])
        and float(middle["maxHigh"]) > float(right["maxHigh"])
        and float(middle["minLow"]) > float(right["minLow"])
    )


def _is_bottom(right: Mapping[str, Any], middle: Mapping[str, Any], left: Mapping[str, Any]) -> bool:
    return (
        float(middle["minLow"]) <= float(left["minLow"])
        and float(middle["minLow"]) < float(right["minLow"])
    )
