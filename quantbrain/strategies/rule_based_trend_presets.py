"""Versioned, strict parameter presets for multi-currency P1/P2 operation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import json
from pathlib import Path
import re
from typing import Any, Mapping, TypeVar

from quantbrain.market.snapshots import SnapshotParameters
from quantbrain.strategies.rule_based_trend import RuleBasedTrendConfig
from quantbrain.strategies.rule_based_trend_exits import RuleBasedExitConfig


PAIR_CONFIG_SCHEMA_VERSION = 2
_INSTRUMENT = re.compile(r"^[A-Z0-9]+_[A-Z0-9]+$")
T = TypeVar("T")


def _strict_dataclass(cls: type[T], value: Mapping[str, Any], name: str) -> T:
    allowed = {item.name for item in fields(cls)}
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"unknown {name} parameters: {', '.join(sorted(unknown))}")
    payload = dict(value)
    for key in ("scope_ma_periods", "trend_windows"):
        if key in payload:
            payload[key] = tuple(
                tuple(item) if isinstance(item, list) else item for item in payload[key]
            )
    return cls(**payload)


@dataclass(frozen=True)
class RuleBasedAddonConfig:
    """Strict-child Slot 2 conditional add-on configuration (disabled by default)."""

    enabled: bool = False
    min_h4_adx: float = 25.0
    size_ratio: float = 0.5
    exit_scale_ratio: float = 0.5
    strict_child_close_with_parent: bool = True
    cancel_pending_on_parent_close: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError("addon.enabled must be true or false")
        if not isinstance(self.strict_child_close_with_parent, bool):
            raise ValueError("addon.strict_child_close_with_parent must be true or false")
        if not isinstance(self.cancel_pending_on_parent_close, bool):
            raise ValueError("addon.cancel_pending_on_parent_close must be true or false")
        if self.min_h4_adx <= 0:
            raise ValueError("addon.min_h4_adx must be positive")
        if self.size_ratio <= 0 or self.size_ratio > 1.0:
            raise ValueError("addon.size_ratio must be in (0, 1]")
        if self.exit_scale_ratio <= 0 or self.exit_scale_ratio > 1.0:
            raise ValueError("addon.exit_scale_ratio must be in (0, 1]")


@dataclass(frozen=True)
class RuleBasedPairParameters:
    """Complete independently reproducible configuration for one instrument."""

    instrument: str = "EUR_USD"
    enabled_profiles: tuple[int, ...] = (1, 2)
    profile_1_units: float = 1000.0
    profile_2_units: float = 1000.0
    profile_1_exit_threshold_scale: float = 1.0
    profile_2_exit_threshold_scale: float = 1.0
    candle_count: int = 1500
    candle_price: str = "B"
    trade_macd_lookback: int = 3
    compared_macd_lookback: int = 3
    macd_shift: int = 1
    entries: RuleBasedTrendConfig = RuleBasedTrendConfig()
    exits: RuleBasedExitConfig = RuleBasedExitConfig()
    snapshots: SnapshotParameters = SnapshotParameters()
    profile_1_addon: RuleBasedAddonConfig = RuleBasedAddonConfig()
    profile_2_addon: RuleBasedAddonConfig = RuleBasedAddonConfig()

    def __post_init__(self) -> None:
        if not _INSTRUMENT.fullmatch(self.instrument):
            raise ValueError("instrument must use OANDA BASE_QUOTE notation")
        if set(self.enabled_profiles) - {1, 2} or len(set(self.enabled_profiles)) != len(self.enabled_profiles):
            raise ValueError("enabled_profiles may contain each of 1 and 2 once")
        if min(
            self.profile_1_units, self.profile_2_units,
            self.profile_1_exit_threshold_scale, self.profile_2_exit_threshold_scale,
            self.candle_count, self.trade_macd_lookback,
            self.compared_macd_lookback,
        ) <= 0 or self.macd_shift < 0:
            raise ValueError("pair sizes, history, and MACD lookbacks must be valid")
        if self.candle_count < 260 or self.candle_count > 5000:
            raise ValueError("candle_count must be between 260 and 5000")
        minimum = self.snapshots.minimum_candle_count
        if self.candle_count < minimum:
            raise ValueError(
                f"candle_count must be at least {minimum} for the configured indicators"
            )
        if self.candle_price not in {"M", "B", "A"}:
            raise ValueError("candle_price must be M, B, or A")

    def units_for_profile(self, profile: int) -> float:
        return self.profile_1_units if profile == 1 else self.profile_2_units

    def exit_scale_for_profile(self, profile: int) -> float:
        return (
            self.profile_1_exit_threshold_scale
            if profile == 1
            else self.profile_2_exit_threshold_scale
        )

    def addon_for_profile(self, profile: int) -> RuleBasedAddonConfig:
        return self.profile_1_addon if profile == 1 else self.profile_2_addon

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RuleBasedPairParameters":
        value = _migrate_v1_pair(value)
        allowed = {item.name for item in fields(cls)}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"unknown pair fields: {', '.join(sorted(unknown))}")
        payload = dict(value)
        if "enabled_profiles" in payload:
            payload["enabled_profiles"] = tuple(payload["enabled_profiles"])
        payload["entries"] = _strict_dataclass(
            RuleBasedTrendConfig, payload.get("entries", {}), "entry"
        )
        payload["exits"] = _strict_dataclass(
            RuleBasedExitConfig, payload.get("exits", {}), "exit"
        )
        payload["snapshots"] = _strict_dataclass(
            SnapshotParameters, payload.get("snapshots", {}), "snapshot"
        )
        payload["profile_1_addon"] = _strict_dataclass(
            RuleBasedAddonConfig, payload.get("profile_1_addon", {}), "profile_1_addon"
        )
        payload["profile_2_addon"] = _strict_dataclass(
            RuleBasedAddonConfig, payload.get("profile_2_addon", {}), "profile_2_addon"
        )
        return cls(**payload)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RuleBasedPortfolioParameters:
    pairs: tuple[RuleBasedPairParameters, ...]
    schema_version: int = PAIR_CONFIG_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != PAIR_CONFIG_SCHEMA_VERSION:
            raise ValueError("unsupported P1/P2 pair-config schema version")
        if not self.pairs:
            raise ValueError("at least one pair is required")
        names = [pair.instrument for pair in self.pairs]
        if len(names) != len(set(names)):
            raise ValueError("pair instruments must be unique")

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RuleBasedPortfolioParameters":
        unknown = set(value) - {"schema_version", "pairs"}
        if unknown:
            raise ValueError(f"unknown portfolio fields: {', '.join(sorted(unknown))}")
        raw_pairs = value.get("pairs")
        if not isinstance(raw_pairs, list):
            raise ValueError("pairs must be a list")
        if any(not isinstance(item, Mapping) for item in raw_pairs):
            raise ValueError("each pair must be an object")
        schema_version = int(value.get("schema_version", 1))
        if schema_version not in {1, PAIR_CONFIG_SCHEMA_VERSION}:
            raise ValueError("unsupported P1/P2 pair-config schema version")
        return cls(
            pairs=tuple(RuleBasedPairParameters.from_mapping(item) for item in raw_pairs),
            schema_version=PAIR_CONFIG_SCHEMA_VERSION,
        )


def _migrate_v1_pair(value: Mapping[str, Any]) -> dict[str, Any]:
    """Split the legacy size/exit multiplier while preserving behavior."""

    payload = dict(value)
    for profile in (1, 2):
        old_name = f"profile_{profile}_risk_multiplier"
        new_name = f"profile_{profile}_exit_threshold_scale"
        if old_name not in payload:
            continue
        if new_name in payload:
            raise ValueError(f"pair cannot contain both {old_name} and {new_name}")
        multiplier = float(payload.pop(old_name))
        units_name = f"profile_{profile}_units"
        payload[units_name] = float(payload.get(units_name, 1000.0)) * multiplier
        payload[new_name] = multiplier
    return payload


def load_rule_based_portfolio(path: str | Path) -> RuleBasedPortfolioParameters:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError("P1/P2 pair-config root must be an object")
    return RuleBasedPortfolioParameters.from_mapping(payload)


def legacy_eurusd_parameters() -> RuleBasedPairParameters:
    """Return the explicit preset that reproduces the pre-refactor defaults."""

    return RuleBasedPairParameters()
