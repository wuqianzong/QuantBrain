"""Broker-neutral Profile 5 entry logic for direct-broker execution."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from quantbrain.domain import OrderIntent, OrderSide, Quote
from quantbrain.market.indicators import METATRADER_INDICATOR_CONTRACT


PROFILE5_BOLLINGER_PERIOD = 20
PROFILE5_BOLLINGER_DEVIATIONS = 2.0
PROFILE5_STOP_ATR_MULTIPLE = 1.5
PROFILE5_TARGET_ATR_MULTIPLE = 2.0
PROFILE5_HORIZON_H1_BARS = 48
PROFILE5_MODEL_THRESHOLD = 0.50
PROFILE5_FEATURE_NAMES = (
    "H1_IBB_Breach",
    "H1_Vol_Change",
    "H4_DI_Cap",
    "H4_ADX_Main",
    "MTF_Spatial_Deviation",
    "H4_Trend_Persistence",
    "H1_Spatiotemporal_Efficiency",
    "H1_Momentum_Acceleration",
)


@dataclass(frozen=True)
class Profile5Config:
    strategy_id: str = "prod_brain_trend_002"
    units: float = 1000.0
    stop_atr_multiple: float = PROFILE5_STOP_ATR_MULTIPLE
    target_atr_multiple: float = PROFILE5_TARGET_ATR_MULTIPLE
    buy_magic: int = 97383401
    sell_magic: int = 96383401
    primary_granularity: str = "H1"
    context_granularity: str = "H4"
    horizon_bars: int = PROFILE5_HORIZON_H1_BARS

    def __post_init__(self) -> None:
        if not self.strategy_id:
            raise ValueError("strategy_id is required")
        if self.units <= 0:
            raise ValueError("units must be positive")
        if self.stop_atr_multiple <= 0 or self.target_atr_multiple <= 0:
            raise ValueError("ATR risk multiples must be positive")
        if not self.primary_granularity or not self.context_granularity:
            raise ValueError("strategy granularities are required")
        if self.horizon_bars <= 0:
            raise ValueError("horizon_bars must be positive")


def profile5_breakout_side(
    signal_open: float,
    signal_close: float,
    upper_band: float,
    lower_band: float,
) -> OrderSide | None:
    """Return the canonical fresh Bollinger breakout direction, if any."""
    if signal_open < upper_band and signal_close > upper_band:
        return OrderSide.BUY
    if signal_open > lower_band and signal_close < lower_band:
        return OrderSide.SELL
    return None


@dataclass(frozen=True)
class Profile5Candidate:
    strategy_id: str
    side: OrderSide
    signal_time: str
    signal_price: float
    stop_loss: float
    take_profit: float
    legacy_magic: int

    @property
    def signal_direction(self) -> int:
        return 0 if self.side is OrderSide.BUY else 1


class Profile5QuantBrainStrategy:
    """Generate the same fresh Bollinger breakout candidate used by MQL5.

    This class generates a candidate only. QuantBrain inference still decides
    whether the candidate is approved, and a broker adapter performs execution.
    """

    def __init__(self, config: Profile5Config | None = None) -> None:
        self.config = config or Profile5Config()

    def find_candidate(
        self,
        h1_snapshot: Mapping[str, Any],
        h4_snapshot: Mapping[str, Any],
        quote: Quote,
    ) -> Profile5Candidate | None:
        candles = h1_snapshot.get("candles", [])
        upper = h1_snapshot.get("ibb_upper", [])
        lower = h1_snapshot.get("ibb_lower", [])
        h1_atr = h1_snapshot.get("atr", [])
        if len(candles) < 2 or len(upper) < 2 or len(lower) < 2 or len(h1_atr) < 2:
            return None

        signal = candles[-2]
        side = profile5_breakout_side(signal["o"], signal["c"], upper[-2], lower[-2])
        # Risk is anchored to the same closed primary signal bar as the trigger.
        # The final snapshot element may be an incomplete live candle.
        atr_value = float(h1_atr[-2])
        if atr_value <= 0 or not quote.tradeable:
            return None

        if side is OrderSide.BUY:
            entry = quote.ask
            return Profile5Candidate(
                strategy_id=self.config.strategy_id,
                side=OrderSide.BUY,
                signal_time=str(signal["time"]),
                signal_price=entry,
                stop_loss=entry - atr_value * self.config.stop_atr_multiple,
                take_profit=entry + atr_value * self.config.target_atr_multiple,
                legacy_magic=self.config.buy_magic,
            )
        if side is OrderSide.SELL:
            entry = quote.bid
            return Profile5Candidate(
                strategy_id=self.config.strategy_id,
                side=OrderSide.SELL,
                signal_time=str(signal["time"]),
                signal_price=entry,
                stop_loss=entry + atr_value * self.config.stop_atr_multiple,
                take_profit=entry - atr_value * self.config.target_atr_multiple,
                legacy_magic=self.config.sell_magic,
            )
        return None

    def build_inference_request(
        self,
        candidate: Profile5Candidate,
        h1_snapshot: Mapping[str, Any],
        h4_snapshot: Mapping[str, Any],
    ) -> dict[str, Any]:
        request_id = self._client_id(candidate)
        return {
            "header": {
                "request_type": "PREDICT",
                "strategy_id": candidate.strategy_id,
                "magic_number": candidate.legacy_magic,
                "timestamp": candidate.signal_time,
                "request_id": request_id,
                "protocol_version": 1,
                "broker": "oanda",
            },
            "payload": {
                "signal_price": candidate.signal_price,
                "signal_direction": candidate.signal_direction,
                "contexts": [dict(h1_snapshot), dict(h4_snapshot)],
                "strategy_contract": {
                    "indicator_contract": METATRADER_INDICATOR_CONTRACT,
                    "primary_granularity": self.config.primary_granularity,
                    "context_granularity": self.config.context_granularity,
                    "horizon_bars": self.config.horizon_bars,
                    "stop_atr_multiple": self.config.stop_atr_multiple,
                    "target_atr_multiple": self.config.target_atr_multiple,
                },
            },
        }

    def build_order_intent(
        self,
        candidate: Profile5Candidate,
        instrument: str,
    ) -> OrderIntent:
        return OrderIntent(
            strategy_id=candidate.strategy_id,
            instrument=instrument,
            side=candidate.side,
            units=self.config.units,
            stop_loss=candidate.stop_loss,
            take_profit=candidate.take_profit,
            client_order_id=self._client_id(candidate),
            metadata={
                "signal_time": candidate.signal_time,
                "legacy_magic": candidate.legacy_magic,
                "primary_granularity": self.config.primary_granularity,
                "horizon_bars": self.config.horizon_bars,
            },
        )

    @staticmethod
    def _client_id(candidate: Profile5Candidate) -> str:
        timestamp = re.sub(r"[^0-9]", "", candidate.signal_time)[:14]
        side = "b" if candidate.side is OrderSide.BUY else "s"
        return f"qb-p5-{timestamp}-{side}"
