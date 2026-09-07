"""Shared market and execution contracts.

These types deliberately contain no MetaTrader or OANDA implementation details.
Broker adapters translate their native payloads into and out of these objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


@dataclass(frozen=True)
class Candle:
    time: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    complete: bool = True

    def __post_init__(self) -> None:
        if self.high < self.low:
            raise ValueError("candle high must be greater than or equal to low")
        if not self.time:
            raise ValueError("candle time is required")

    def as_quantbrain_dict(self) -> dict[str, Any]:
        return {
            "time": self.time,
            "o": self.open,
            "h": self.high,
            "l": self.low,
            "c": self.close,
            "v": self.volume,
        }


@dataclass(frozen=True)
class Quote:
    instrument: str
    time: str
    bid: float
    ask: float
    tradeable: bool = True

    def __post_init__(self) -> None:
        if self.bid <= 0 or self.ask <= 0:
            raise ValueError("quote prices must be positive")
        if self.ask < self.bid:
            raise ValueError("ask must be greater than or equal to bid")


@dataclass(frozen=True)
class OrderIntent:
    strategy_id: str
    instrument: str
    side: OrderSide
    units: float
    stop_loss: float
    take_profit: float | None
    client_order_id: str
    order_type: OrderType = OrderType.MARKET
    price: float | None = None
    gtd_time: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.strategy_id or not self.instrument or not self.client_order_id:
            raise ValueError("strategy_id, instrument and client_order_id are required")
        if self.units <= 0:
            raise ValueError("order units must be positive; side carries direction")
        if self.stop_loss <= 0:
            raise ValueError("stop loss must be positive")
        if self.take_profit is not None and self.take_profit <= 0:
            raise ValueError("take profit must be positive when provided")
        if self.order_type is OrderType.LIMIT and self.price is None:
            raise ValueError("limit orders require a price")
        if self.price is not None and self.price <= 0:
            raise ValueError("order price must be positive when provided")
        if self.order_type is OrderType.LIMIT and not self.gtd_time:
            raise ValueError("limit orders require a GTD expiration time")


@dataclass(frozen=True)
class ExecutionResult:
    accepted: bool
    broker: str
    broker_order_id: str | None = None
    message: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
