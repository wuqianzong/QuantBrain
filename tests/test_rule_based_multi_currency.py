from __future__ import annotations

import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

from quantbrain.services.oanda_multi_currency_trend import (
    OandaMultiCurrencyTrendTrader,
    _state_path_for_pair,
)
from quantbrain.services.oanda_rule_based_trend import (
    OandaRuleBasedTrendTrader,
    RuleBasedOandaSettings,
)
from quantbrain.strategies.rule_based_trend_presets import (
    RuleBasedPairParameters,
    RuleBasedPortfolioParameters,
    legacy_eurusd_parameters,
    load_rule_based_portfolio,
)
from quantbrain.strategies.rule_based_trend import RuleBasedTrendConfig
from quantbrain.strategies.rule_based_trend_exits import RuleBasedExitConfig


class MultiCurrencyConfigurationTests(unittest.TestCase):
    def test_legacy_preset_reproduces_runtime_defaults(self) -> None:
        pair = legacy_eurusd_parameters()
        settings = RuleBasedOandaSettings()
        self.assertEqual(pair.instrument, settings.instrument)
        self.assertEqual(pair.candle_count, settings.candle_count)
        self.assertEqual(pair.candle_price, settings.candle_price)
        self.assertEqual(pair.profile_1_units, settings.units_for_profile(1))
        self.assertEqual(
            pair.profile_2_exit_threshold_scale,
            settings.exit_scale_for_profile(2),
        )
        self.assertEqual(pair.snapshots.macd_fast_period, 10)
        self.assertEqual(pair.entries.profile1_target_price_distance, 0.05)
        self.assertEqual(pair.exits.runner_profit_multiple, 15.0)

    def test_example_config_loads_nested_pair_parameters(self) -> None:
        portfolio = load_rule_based_portfolio("config/p1p2_pairs.example.json")
        self.assertEqual([item.instrument for item in portfolio.pairs], ["EUR_USD", "USD_JPY"])
        self.assertEqual(portfolio.pairs[1].enabled_profiles, (1, 2))
        self.assertTrue(portfolio.pairs[1].entries.profile2_require_below_ema200)
        self.assertEqual(portfolio.pairs[1].entries.profile2_trend_rsi_min, 40.0)
        self.assertAlmostEqual(portfolio.pairs[1].entries.profile1_target_price_distance, 7.1345177665)

    def test_production_config_preserves_complete_usdjpy_candidate(self) -> None:
        portfolio = load_rule_based_portfolio("config/p1p2_pairs.production.json")
        self.assertEqual([item.instrument for item in portfolio.pairs], ["EUR_USD", "USD_JPY"])
        usd_jpy = portfolio.pairs[1]
        self.assertEqual(usd_jpy.enabled_profiles, (1, 2))
        self.assertAlmostEqual(usd_jpy.profile_1_units, 1000.0)
        self.assertAlmostEqual(usd_jpy.profile_1_exit_threshold_scale, 0.75)
        self.assertAlmostEqual(usd_jpy.entries.profile1_minimum_stop_distance, 0.4280710659898481)
        self.assertTrue(usd_jpy.entries.profile2_require_below_ema200)
        self.assertEqual(usd_jpy.entries.profile2_trend_rsi_min, 40.0)
        self.assertAlmostEqual(usd_jpy.exits.profile1_initial_target_price_distance, 7.134517766497469)

    def test_config_rejects_unknown_parameter_names(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown entry parameters"):
            RuleBasedPairParameters.from_mapping(
                {"instrument": "GBP_USD", "entries": {"rsi_magic": 42}}
            )

    def test_v1_pair_config_migration_preserves_submitted_size_and_exit_scale(self) -> None:
        pair = RuleBasedPairParameters.from_mapping(
            {
                "instrument": "USD_JPY",
                "profile_1_units": 1333.3333333333333,
                "profile_1_risk_multiplier": 0.75,
            }
        )
        self.assertAlmostEqual(pair.profile_1_units, 1000.0)
        self.assertAlmostEqual(pair.profile_1_exit_threshold_scale, 0.75)

    def test_state_paths_preserve_eurusd_and_isolate_other_pairs(self) -> None:
        base = Path("logs/oanda_rule_based_state.json")
        self.assertEqual(_state_path_for_pair(base, "EUR_USD"), base)
        self.assertEqual(
            _state_path_for_pair(base, "USD_JPY"),
            Path("logs/oanda_rule_based_state.usd_jpy.json"),
        )

    def test_console_switches_preserve_pair_parameters_and_intersect_profiles(self) -> None:
        broker = SimpleNamespace(config=SimpleNamespace(allow_order_submission=False))
        portfolio = RuleBasedPortfolioParameters(
            pairs=(
                RuleBasedPairParameters(
                    instrument="EUR_USD",
                    enabled_profiles=(1, 2),
                    profile_1_units=1200,
                    profile_2_units=800,
                ),
                RuleBasedPairParameters(
                    instrument="GBP_USD",
                    enabled_profiles=(2,),
                    profile_1_units=900,
                    profile_2_units=600,
                    profile_2_exit_threshold_scale=1.5,
                    entries=RuleBasedTrendConfig(profile2_limit_adx_max=25.0),
                ),
            )
        )
        with tempfile.TemporaryDirectory() as directory:
            trader = OandaMultiCurrencyTrendTrader(
                broker,  # type: ignore[arg-type]
                RuleBasedOandaSettings(
                    state_path=Path(directory) / "state.json",
                    enabled_profiles=(),
                ),
                portfolio,
            )
            trader.apply_profile_controls((1, 2))

        eur = trader.traders["EUR_USD"].settings
        gbp = trader.traders["GBP_USD"].settings
        self.assertEqual(eur.enabled_profiles, (1, 2))
        self.assertEqual(gbp.enabled_profiles, (2,))
        self.assertEqual(eur.profile_1_units, 1200)
        self.assertEqual(eur.profile_2_units, 800)
        self.assertEqual(gbp.profile_2_units, 600)
        self.assertEqual(gbp.profile_2_exit_threshold_scale, 1.5)
        self.assertTrue(eur.namespace_instrument_client_ids)
        self.assertEqual(
            trader.traders["GBP_USD"].entries.config.profile2_limit_adx_max,
            25.0,
        )

    def test_portfolio_cycle_aggregates_actions_and_contains_one_pair_failure(self) -> None:
        broker = SimpleNamespace(config=SimpleNamespace(allow_order_submission=False))
        portfolio = RuleBasedPortfolioParameters(
            pairs=(
                RuleBasedPairParameters(instrument="EUR_USD"),
                RuleBasedPairParameters(instrument="GBP_USD"),
            )
        )
        trader = OandaMultiCurrencyTrendTrader(  # type: ignore[arg-type]
            broker, RuleBasedOandaSettings(), portfolio
        )
        trader.traders["EUR_USD"].run_once = lambda: {  # type: ignore[method-assign]
            "actions": [{"kind": "ENTRY", "instrument": "EUR_USD"}],
            "risk_management": {"open_positions_checked": 2},
        }

        def fail() -> dict:
            raise ValueError("bad market data")

        trader.traders["GBP_USD"].run_once = fail  # type: ignore[method-assign]
        result = trader.run_once()
        self.assertEqual(list(result["instruments"]), ["EUR_USD"])
        self.assertEqual(result["actions"][0]["instrument"], "EUR_USD")
        self.assertEqual(result["risk_management"]["open_positions_checked"], 2)
        self.assertEqual(result["instrument_errors"]["GBP_USD"]["error_type"], "ValueError")

    def test_single_pair_runtime_ignores_foreign_instrument_exposure(self) -> None:
        broker = SimpleNamespace(config=SimpleNamespace(allow_order_submission=False))
        trader = OandaRuleBasedTrendTrader(  # type: ignore[arg-type]
            broker, RuleBasedOandaSettings(instrument="EUR_USD")
        )
        self.assertTrue(trader._is_current_instrument({"instrument": "EUR_USD"}))
        self.assertFalse(trader._is_current_instrument({"instrument": "GBP_USD"}))
        # Older broker fixtures sometimes omit the instrument; preserve their
        # single-pair compatibility.
        self.assertTrue(trader._is_current_instrument({}))

    def test_pair_profile_entry_switch_does_not_disable_exit_configuration(self) -> None:
        broker = SimpleNamespace(config=SimpleNamespace(allow_order_submission=False))
        portfolio = RuleBasedPortfolioParameters(
            pairs=(RuleBasedPairParameters(instrument="EUR_USD"),)
        )
        trader = OandaMultiCurrencyTrendTrader(  # type: ignore[arg-type]
            broker, RuleBasedOandaSettings(), portfolio
        )
        entry = asdict(RuleBasedTrendConfig())
        exits = asdict(RuleBasedExitConfig())
        exits["runner_profit_multiple"] = 19.0
        trader.apply_pair_profile_controls(
            {
                "EUR_USD": {
                    "profile_1": {
                        "enabled": False,
                        "parameters": {
                            "units": 1400,
                            "exit_threshold_scale": 1.2,
                            "entries": entry,
                            "exits": exits,
                        },
                    }
                }
            }
        )
        trader.apply_profile_controls((1, 2))
        child = trader.traders["EUR_USD"]
        self.assertNotIn(1, child.settings.enabled_profiles)
        self.assertEqual(child.exit_configs[1].runner_profit_multiple, 19.0)


if __name__ == "__main__":
    unittest.main()
