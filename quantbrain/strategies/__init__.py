"""Broker-neutral strategy candidates and shared rule-based policies."""

from .profile5 import Profile5Candidate, Profile5Config, Profile5QuantBrainStrategy
from .profile5_h3 import Profile5H3Config, Profile5OandaH3Strategy
from .profile7 import Profile7Config, Profile7Signal, profile7_signal_at, profile7_signal_series

from quantbrain.strategies.rule_based_trend import (
    DOWNTREND_EXIT_MAGIC_PREFIX,
    UPTREND_EXIT_MAGIC_PREFIX,
    RuleBasedEntryDecision,
    RuleBasedTrendConfig,
    RuleBasedTrendContext,
    RuleBasedTrendEntries,
    magic_matches_family,
)
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    PositionProtectionDecision,
    SellProfitTrack,
    UptrendExitFamily,
)

__all__ = [
    "DOWNTREND_EXIT_MAGIC_PREFIX",
    "UPTREND_EXIT_MAGIC_PREFIX",
    "DowntrendExitFamily",
    "ExitFamilyContext",
    "ManagedPosition",
    "PositionProtectionDecision",
    "Profile5Candidate",
    "Profile5Config",
    "Profile5H3Config",
    "Profile5OandaH3Strategy",
    "Profile5QuantBrainStrategy",
    "Profile7Config",
    "Profile7Signal",
    "RuleBasedEntryDecision",
    "RuleBasedTrendConfig",
    "RuleBasedTrendContext",
    "RuleBasedTrendEntries",
    "SellProfitTrack",
    "UptrendExitFamily",
    "magic_matches_family",
    "profile7_signal_at",
    "profile7_signal_series",
]
