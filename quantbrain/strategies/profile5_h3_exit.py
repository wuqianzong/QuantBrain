"""Production-safe exit policy for the uncapped OANDA Profile 5 H3 runner."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from statistics import mean
from typing import Sequence

from quantbrain.domain import OrderSide


H3_RUNNER_STOP_ATR = 1.5
H3_RUNNER_CHECKPOINT_ATR = 0.5
H3_RUNNER_RSI_PERIOD = 14
H3_RUNNER_RSI_WINDOW = 30
H3_RUNNER_RSI_NULL_MEAN = 60.0
H3_RUNNER_HAC_LAGS = 3
# One-sided 5% lower-tail critical value for Student-t with 29 degrees of freedom.
H3_RUNNER_T_CRITICAL = 1.6991270265334972


class H3ExitAction(str, Enum):
    HOLD = "HOLD"
    EXIT_RSI = "EXIT_RSI"


@dataclass(frozen=True)
class H3RunnerState:
    side: OrderSide
    entry_price: float
    entry_atr: float
    highest_checkpoint: int = 0

    def __post_init__(self) -> None:
        if self.entry_price <= 0:
            raise ValueError("entry_price must be positive")
        if self.entry_atr <= 0:
            raise ValueError("entry_atr must be positive")
        if self.highest_checkpoint < 0:
            raise ValueError("highest_checkpoint cannot be negative")


@dataclass(frozen=True)
class H3ExitDecision:
    action: H3ExitAction
    state: H3RunnerState
    progress_atr: float
    checkpoint_atr: float | None = None
    directional_rsi_mean: float | None = None
    rsi_upper_bound: float | None = None


def _hac_mean_standard_error(values: Sequence[float]) -> float:
    sample_mean = mean(values)
    centered = [value - sample_mean for value in values]
    count = len(centered)
    long_run_variance = sum(value * value for value in centered) / count
    for lag in range(1, min(H3_RUNNER_HAC_LAGS, count - 1) + 1):
        weight = 1.0 - lag / (H3_RUNNER_HAC_LAGS + 1.0)
        covariance = sum(
            centered[index] * centered[index - lag]
            for index in range(lag, count)
        ) / count
        long_run_variance += 2.0 * weight * covariance
    return math.sqrt(max(long_run_variance, 1e-12) / count)


def _reject_directional_rsi_strength(values: Sequence[float]) -> tuple[bool, float, float]:
    if len(values) != H3_RUNNER_RSI_WINDOW:
        raise ValueError(f"exactly {H3_RUNNER_RSI_WINDOW} RSI values are required")
    clean = [float(value) for value in values]
    if not all(math.isfinite(value) and 0.0 <= value <= 100.0 for value in clean):
        raise ValueError("RSI values must be finite and between 0 and 100")
    sample_mean = mean(clean)
    standard_error = _hac_mean_standard_error(clean)
    upper_bound = sample_mean + H3_RUNNER_T_CRITICAL * standard_error
    return upper_bound < H3_RUNNER_RSI_NULL_MEAN, sample_mean, upper_bound


def evaluate_completed_m15(
    state: H3RunnerState,
    executable_close: float,
    rsi_window: Sequence[float],
) -> H3ExitDecision:
    """Evaluate one newly completed M15 bar without any holding-time deadline.

    The caller supplies bid close for a long and ask close for a short.  The
    checkpoint is evaluated only once when a new highest 0.5-ATR rung is first
    reached.  Protective stop handling remains broker-side.
    """

    if executable_close <= 0:
        raise ValueError("executable_close must be positive")
    direction = 1.0 if state.side is OrderSide.BUY else -1.0
    progress = direction * (executable_close - state.entry_price) / state.entry_atr
    reached = max(0, math.floor((progress + 1e-12) / H3_RUNNER_CHECKPOINT_ATR))
    if reached <= state.highest_checkpoint:
        return H3ExitDecision(H3ExitAction.HOLD, state, progress)

    updated = H3RunnerState(
        side=state.side,
        entry_price=state.entry_price,
        entry_atr=state.entry_atr,
        highest_checkpoint=reached,
    )
    directional = (
        [float(value) for value in rsi_window]
        if state.side is OrderSide.BUY
        else [100.0 - float(value) for value in rsi_window]
    )
    rejected, sample_mean, upper_bound = _reject_directional_rsi_strength(directional)
    return H3ExitDecision(
        H3ExitAction.EXIT_RSI if rejected else H3ExitAction.HOLD,
        updated,
        progress,
        reached * H3_RUNNER_CHECKPOINT_ATR,
        sample_mean,
        upper_bound,
    )
