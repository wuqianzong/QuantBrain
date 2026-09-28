"""Portfolio runner for independently parameterized P1/P2 currency pairs."""

from __future__ import annotations

import logging
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Mapping

from quantbrain.observability import log_event
from quantbrain.services.oanda_rule_based_trend import (
    OandaRuleBasedTrendTrader,
    RuleBasedBroker,
    RuleBasedOandaSettings,
)
from quantbrain.strategies.rule_based_trend_presets import RuleBasedPortfolioParameters


LOGGER = logging.getLogger("quantbrain.oanda_multi_currency_trend")


class OandaMultiCurrencyTrendTrader:
    """Run one isolated P1/P2 engine per configured instrument.

    The console's units and exit-threshold values act as portfolio-wide controls.
    A value equal to the base runtime setting leaves each pair's configured
    units and exit threshold scale unchanged.
    """

    def __init__(
        self,
        broker: RuleBasedBroker,
        settings: RuleBasedOandaSettings,
        portfolio: RuleBasedPortfolioParameters,
    ) -> None:
        self.broker = broker
        self.settings = settings
        self.portfolio = portfolio
        self._base_units = {
            1: settings.units_for_profile(1),
            2: settings.units_for_profile(2),
        }
        self._base_exit_scale = {
            1: settings.exit_scale_for_profile(1),
            2: settings.exit_scale_for_profile(2),
        }
        self.pair_profile_controls: dict[str, dict[int, dict[str, Any]]] = {
            pair.instrument: {
                profile: {
                    "enabled": profile in pair.enabled_profiles,
                    "units": pair.units_for_profile(profile),
                    "exit_threshold_scale": pair.exit_scale_for_profile(profile),
                    "entries": asdict(pair.entries),
                    "exits": asdict(pair.exits),
                }
                for profile in (1, 2)
            }
            for pair in portfolio.pairs
        }
        self.traders: dict[str, OandaRuleBasedTrendTrader] = {}
        for pair in portfolio.pairs:
            pair_settings = replace(
                settings,
                instrument=pair.instrument,
                candle_count=pair.candle_count,
                candle_price=pair.candle_price,
                state_path=_state_path_for_pair(settings.state_path, pair.instrument),
                enabled_profiles=tuple(
                    profile
                    for profile in settings.enabled_profiles
                    if profile in pair.enabled_profiles
                ),
                profile_1_units=pair.profile_1_units,
                profile_2_units=pair.profile_2_units,
                profile_1_exit_threshold_scale=pair.profile_1_exit_threshold_scale,
                profile_2_exit_threshold_scale=pair.profile_2_exit_threshold_scale,
                namespace_instrument_client_ids=True,
            )
            self.traders[pair.instrument] = OandaRuleBasedTrendTrader(
                broker, pair_settings, pair
            )

    def apply_profile_controls(
        self,
        enabled_profiles: tuple[int, ...],
        profile_1_units: float,
        profile_2_units: float,
        profile_1_exit_threshold_scale: float,
        profile_2_exit_threshold_scale: float,
    ) -> None:
        controls = {
            1: (profile_1_units, profile_1_exit_threshold_scale),
            2: (profile_2_units, profile_2_exit_threshold_scale),
        }
        for instrument, trader in self.traders.items():
            pair_controls = self.pair_profile_controls[instrument]
            trader.apply_profile_controls(
                tuple(
                    profile
                    for profile in enabled_profiles
                    if pair_controls[profile]["enabled"]
                ),
                pair_controls[1]["units"] * controls[1][0] / self._base_units[1],
                pair_controls[2]["units"] * controls[2][0] / self._base_units[2],
                pair_controls[1]["exit_threshold_scale"]
                * controls[1][1]
                / self._base_exit_scale[1],
                pair_controls[2]["exit_threshold_scale"]
                * controls[2][1]
                / self._base_exit_scale[2],
            )

    def apply_pair_profile_controls(
        self, pair_profiles: Mapping[str, Mapping[str, Any]]
    ) -> None:
        for instrument, profiles in pair_profiles.items():
            if instrument not in self.traders:
                continue
            for profile in (1, 2):
                profile_id = f"profile_{profile}"
                if profile_id not in profiles:
                    continue
                value = profiles[profile_id]
                parameters = value["parameters"]
                self.pair_profile_controls[instrument][profile] = {
                    "enabled": bool(value["enabled"]),
                    "units": float(parameters["units"]),
                    "exit_threshold_scale": float(parameters["exit_threshold_scale"]),
                    "entries": dict(parameters["entries"]),
                    "exits": dict(parameters["exits"]),
                }
                self.traders[instrument].configure_profile_parameters(
                    profile,
                    entry_parameters=parameters["entries"],
                    exit_parameters=parameters["exits"],
                )

    def run_once(self) -> Mapping[str, Any]:
        results: dict[str, Mapping[str, Any]] = {}
        errors: dict[str, dict[str, str]] = {}
        for instrument, trader in self.traders.items():
            try:
                results[instrument] = trader.run_once()
            except Exception as exc:
                errors[instrument] = {
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
                log_event(
                    LOGGER,
                    logging.ERROR,
                    "rule_based.instrument_cycle.failed",
                    exc_info=True,
                    instrument=instrument,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
        if errors and not results:
            failed = ", ".join(sorted(errors))
            raise RuntimeError(f"all configured P1/P2 instruments failed: {failed}")

        actions = [
            dict(action)
            for result in results.values()
            for action in result.get("actions", [])
        ]
        risk_keys = (
            "open_positions_checked",
            "pending_entries_observed",
            "exit_actions_created",
            "pending_cancellations",
        )
        risk = {
            key: sum(int(result.get("risk_management", {}).get(key, 0)) for result in results.values())
            for key in risk_keys
        }
        return {
            "multi_currency": True,
            "instrument": "MULTI",
            "instruments": results,
            "instrument_errors": errors,
            "entry_results": {},
            "risk_management": risk,
            "actions": actions,
        }


def _state_path_for_pair(base: Path, instrument: str) -> Path:
    # EUR/USD owns the historical state file, which keeps a running live
    # console's MACD and exit state intact when multi-currency mode is enabled.
    if instrument == "EUR_USD":
        return base
    suffix = base.suffix or ".json"
    stem = base.name[: -len(base.suffix)] if base.suffix else base.name
    return base.with_name(f"{stem}.{instrument.lower()}{suffix}")
