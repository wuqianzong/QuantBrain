"""OANDA-native H3 variant of the canonical Profile 5 breakout rule."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from quantbrain.domain import Quote
from quantbrain.market.snapshots import TIMEFRAME_IDS
from quantbrain.strategies.profile5 import (
    PROFILE5_HORIZON_H1_BARS,
    Profile5Candidate,
    Profile5Config,
    Profile5QuantBrainStrategy,
)


PROFILE5_H3_SCHEMA = "oanda-profile5-h3-v1"
PROFILE5_H3_STRATEGY_ID = "oanda_profile5_h3_001"
PROFILE5_H3_PRIMARY_GRANULARITY = "H3"
PROFILE5_H3_CONTEXT_GRANULARITY = "H12"
PROFILE5_H3_HORIZON_BARS = PROFILE5_HORIZON_H1_BARS


@dataclass(frozen=True)
class Profile5H3Config(Profile5Config):
    strategy_id: str = PROFILE5_H3_STRATEGY_ID
    buy_magic: int = 97383403
    sell_magic: int = 96383403
    primary_granularity: str = PROFILE5_H3_PRIMARY_GRANULARITY
    context_granularity: str = PROFILE5_H3_CONTEXT_GRANULARITY
    horizon_bars: int = PROFILE5_H3_HORIZON_BARS

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.primary_granularity != PROFILE5_H3_PRIMARY_GRANULARITY:
            raise ValueError("Profile 5 H3 primary_granularity must be H3")
        if self.context_granularity != PROFILE5_H3_CONTEXT_GRANULARITY:
            raise ValueError("Profile 5 H3 context_granularity must be H12")


class Profile5OandaH3Strategy(Profile5QuantBrainStrategy):
    """Generate H3 candidates without reusing H1 observations or models."""

    def __init__(self, config: Profile5H3Config | None = None) -> None:
        super().__init__(config or Profile5H3Config())

    def find_candidate(
        self,
        h3_snapshot: Mapping[str, Any],
        h12_snapshot: Mapping[str, Any],
        quote: Quote,
    ) -> Profile5Candidate | None:
        self._require_timeframe(h3_snapshot, PROFILE5_H3_PRIMARY_GRANULARITY)
        self._require_timeframe(h12_snapshot, PROFILE5_H3_CONTEXT_GRANULARITY)
        return super().find_candidate(h3_snapshot, h12_snapshot, quote)

    def build_inference_request(
        self,
        candidate: Profile5Candidate,
        h3_snapshot: Mapping[str, Any],
        h12_snapshot: Mapping[str, Any],
    ) -> dict[str, Any]:
        request = super().build_inference_request(candidate, h3_snapshot, h12_snapshot)
        request["header"]["strategy_schema"] = PROFILE5_H3_SCHEMA
        return request

    @staticmethod
    def _client_id(candidate: Profile5Candidate) -> str:
        timestamp = re.sub(r"[^0-9]", "", candidate.signal_time)[:14]
        side = "b" if candidate.signal_direction == 0 else "s"
        return f"qb-p5h3-{timestamp}-{side}"

    @staticmethod
    def _require_timeframe(snapshot: Mapping[str, Any], granularity: str) -> None:
        expected = TIMEFRAME_IDS[granularity]
        if snapshot.get("timeframe") != expected:
            raise ValueError(f"Profile 5 H3 requires a {granularity} snapshot")
