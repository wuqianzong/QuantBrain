"""Broker-aware risk sizing without strategy or order-submission behavior."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from quantbrain.domain import OrderSide


@dataclass(frozen=True)
class OandaRiskSizingInput:
    side: OrderSide
    nav_home: float
    margin_available_home: float
    risk_fraction: float
    entry_price: float
    stop_loss: float
    quote_account_loss_factor: float
    quote_position_value_factor: float
    margin_rate: float
    trade_units_precision: int
    minimum_trade_size: float
    maximum_order_units: float
    stop_slippage_price: float = 0.0

    def __post_init__(self) -> None:
        positive = {
            "nav_home": self.nav_home,
            "margin_available_home": self.margin_available_home,
            "entry_price": self.entry_price,
            "stop_loss": self.stop_loss,
            "quote_account_loss_factor": self.quote_account_loss_factor,
            "quote_position_value_factor": self.quote_position_value_factor,
            "margin_rate": self.margin_rate,
            "minimum_trade_size": self.minimum_trade_size,
            "maximum_order_units": self.maximum_order_units,
        }
        if not all(math.isfinite(value) and value > 0 for value in positive.values()):
            raise ValueError("all account, price, conversion, margin, and unit limits must be positive")
        if not math.isfinite(self.risk_fraction) or not 0 < self.risk_fraction < 1:
            raise ValueError("risk_fraction must be between zero and one")
        if self.trade_units_precision < 0 or self.trade_units_precision > 8:
            raise ValueError("trade_units_precision must be between 0 and 8")
        if not math.isfinite(self.stop_slippage_price) or self.stop_slippage_price < 0:
            raise ValueError("stop_slippage_price cannot be negative")
        if self.side is OrderSide.BUY and self.stop_loss >= self.entry_price:
            raise ValueError("buy stop must be below entry")
        if self.side is OrderSide.SELL and self.stop_loss <= self.entry_price:
            raise ValueError("sell stop must be above entry")


@dataclass(frozen=True)
class OandaRiskSizingResult:
    units: float
    requested_stop_risk_home: float
    estimated_stop_risk_home: float
    estimated_margin_home: float
    stop_distance_price: float
    buffered_stop_distance_price: float
    units_from_risk: float
    units_from_margin: float
    units_from_broker_limit: float
    limiting_constraint: str


def oanda_risk_input_from_context(
    *,
    instrument: str,
    side: OrderSide,
    entry_price: float,
    stop_loss: float,
    risk_fraction: float,
    account: Mapping[str, Any],
    instrument_metadata: Mapping[str, Any],
    home_conversions: Sequence[Mapping[str, Any]],
    stop_slippage_price: float = 0.0,
) -> OandaRiskSizingInput:
    """Strictly map OANDA account/pricing payloads into a sizing request."""

    parts = instrument.split("_")
    if len(parts) != 2 or not all(parts):
        raise ValueError("OANDA FX instrument must be BASE_QUOTE")
    if str(instrument_metadata.get("name")) != instrument:
        raise ValueError("instrument metadata does not match requested instrument")
    quote_currency = parts[1]
    conversion = next(
        (
            item
            for item in home_conversions
            if str(item.get("currency")) == quote_currency
        ),
        None,
    )
    if conversion is None:
        raise ValueError(f"missing {quote_currency}-to-home conversion factors")
    required_account = ("NAV", "marginAvailable")
    required_instrument = (
        "marginRate",
        "tradeUnitsPrecision",
        "minimumTradeSize",
        "maximumOrderUnits",
    )
    required_conversion = ("accountLoss", "positionValue")
    if any(key not in account for key in required_account):
        raise ValueError("OANDA account payload lacks NAV or available margin")
    if any(key not in instrument_metadata for key in required_instrument):
        raise ValueError("OANDA instrument payload lacks sizing limits")
    if any(key not in conversion for key in required_conversion):
        raise ValueError("OANDA home conversion lacks loss or position-value factor")
    return OandaRiskSizingInput(
        side=side,
        nav_home=float(account["NAV"]),
        margin_available_home=float(account["marginAvailable"]),
        risk_fraction=risk_fraction,
        entry_price=entry_price,
        stop_loss=stop_loss,
        quote_account_loss_factor=float(conversion["accountLoss"]),
        quote_position_value_factor=float(conversion["positionValue"]),
        margin_rate=float(instrument_metadata["marginRate"]),
        trade_units_precision=int(instrument_metadata["tradeUnitsPrecision"]),
        minimum_trade_size=float(instrument_metadata["minimumTradeSize"]),
        maximum_order_units=float(instrument_metadata["maximumOrderUnits"]),
        stop_slippage_price=stop_slippage_price,
    )


def size_oanda_units(values: OandaRiskSizingInput) -> OandaRiskSizingResult:
    """Size base units using loss-side quote-to-home conversion and margin."""

    stop_distance = abs(values.entry_price - values.stop_loss)
    buffered_distance = stop_distance + values.stop_slippage_price
    requested_risk = values.nav_home * values.risk_fraction
    home_loss_per_unit = buffered_distance * values.quote_account_loss_factor
    units_from_risk = requested_risk / home_loss_per_unit
    home_margin_per_unit = (
        values.entry_price
        * values.quote_position_value_factor
        * values.margin_rate
    )
    units_from_margin = values.margin_available_home / home_margin_per_unit
    candidates = {
        "RISK": units_from_risk,
        "MARGIN": units_from_margin,
        "BROKER_MAXIMUM": values.maximum_order_units,
    }
    limiting_constraint, raw_units = min(candidates.items(), key=lambda item: item[1])
    scale = 10**values.trade_units_precision
    units = math.floor(raw_units * scale + 1e-12) / scale
    if units < values.minimum_trade_size:
        raise ValueError("risk-sized units are below OANDA minimum trade size")
    estimated_risk = units * home_loss_per_unit
    estimated_margin = units * home_margin_per_unit
    if estimated_risk > requested_risk + 1e-9:
        raise AssertionError("rounded units exceed requested stop risk")
    if estimated_margin > values.margin_available_home + 1e-9:
        raise AssertionError("rounded units exceed available margin")
    return OandaRiskSizingResult(
        units=units,
        requested_stop_risk_home=requested_risk,
        estimated_stop_risk_home=estimated_risk,
        estimated_margin_home=estimated_margin,
        stop_distance_price=stop_distance,
        buffered_stop_distance_price=buffered_distance,
        units_from_risk=units_from_risk,
        units_from_margin=units_from_margin,
        units_from_broker_limit=values.maximum_order_units,
        limiting_constraint=limiting_constraint,
    )
