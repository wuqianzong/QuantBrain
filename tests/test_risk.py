from __future__ import annotations

import unittest

from quantbrain.domain import OrderSide
from quantbrain.risk import (
    OandaRiskSizingInput,
    oanda_risk_input_from_context,
    size_oanda_units,
)


class OandaRiskSizingTests(unittest.TestCase):
    def test_context_adapter_selects_quote_currency_loss_conversion(self) -> None:
        values = oanda_risk_input_from_context(
            instrument="USD_JPY",
            side=OrderSide.SELL,
            entry_price=150.0,
            stop_loss=151.5,
            risk_fraction=0.00125,
            account={"NAV": "100000", "marginAvailable": "90000"},
            instrument_metadata={
                "name": "USD_JPY",
                "marginRate": "0.05",
                "tradeUnitsPrecision": 0,
                "minimumTradeSize": "1",
                "maximumOrderUnits": "100000000",
            },
            home_conversions=[
                {"currency": "USD", "accountLoss": "1.35", "positionValue": "1.34"},
                {"currency": "JPY", "accountLoss": "0.009", "positionValue": "0.0089"},
            ],
        )
        self.assertEqual(values.quote_account_loss_factor, 0.009)
        self.assertEqual(values.quote_position_value_factor, 0.0089)

    def test_context_adapter_rejects_missing_quote_conversion(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing JPY"):
            oanda_risk_input_from_context(
                instrument="USD_JPY",
                side=OrderSide.BUY,
                entry_price=150.0,
                stop_loss=149.0,
                risk_fraction=0.00125,
                account={"NAV": "100000", "marginAvailable": "90000"},
                instrument_metadata={"name": "USD_JPY"},
                home_conversions=[],
            )

    def test_loss_conversion_sizes_units_in_home_currency(self) -> None:
        result = size_oanda_units(
            OandaRiskSizingInput(
                side=OrderSide.BUY,
                nav_home=100_000.0,
                margin_available_home=100_000.0,
                risk_fraction=0.00125,
                entry_price=1.10,
                stop_loss=1.095,
                quote_account_loss_factor=1.35,
                quote_position_value_factor=1.34,
                margin_rate=0.05,
                trade_units_precision=0,
                minimum_trade_size=1.0,
                maximum_order_units=1_000_000.0,
            )
        )
        self.assertEqual(result.units, 18_518.0)
        self.assertLessEqual(result.estimated_stop_risk_home, 125.0)
        self.assertEqual(result.limiting_constraint, "RISK")

    def test_margin_limit_can_reduce_units_below_risk_target(self) -> None:
        result = size_oanda_units(
            OandaRiskSizingInput(
                side=OrderSide.SELL,
                nav_home=100_000.0,
                margin_available_home=100.0,
                risk_fraction=0.01,
                entry_price=150.0,
                stop_loss=151.0,
                quote_account_loss_factor=0.009,
                quote_position_value_factor=0.009,
                margin_rate=0.05,
                trade_units_precision=0,
                minimum_trade_size=1.0,
                maximum_order_units=1_000_000.0,
            )
        )
        self.assertEqual(result.limiting_constraint, "MARGIN")
        self.assertLessEqual(result.estimated_margin_home, 100.0)

    def test_stop_slippage_buffer_reduces_units(self) -> None:
        base = dict(
            side=OrderSide.BUY,
            nav_home=10_000.0,
            margin_available_home=10_000.0,
            risk_fraction=0.00125,
            entry_price=1.10,
            stop_loss=1.095,
            quote_account_loss_factor=1.0,
            quote_position_value_factor=1.0,
            margin_rate=0.01,
            trade_units_precision=0,
            minimum_trade_size=1.0,
            maximum_order_units=1_000_000.0,
        )
        without_buffer = size_oanda_units(OandaRiskSizingInput(**base))
        with_buffer = size_oanda_units(
            OandaRiskSizingInput(**base, stop_slippage_price=0.0001)
        )
        self.assertLess(with_buffer.units, without_buffer.units)


if __name__ == "__main__":
    unittest.main()
