"""Autonomy-ladder decision: charter 8.2/8.3's truth table as one function.

Reference: agent/config/charter.md v0.7 section 8. This is the single
policy surface the audit asked for (desk/proposals/agent-design-audit-v0.3.md,
R3-F04 / R4.4): one input, one action, no branch where two sections of the
charter could disagree. Process-conduct triggers (repeat rate, a declared
lesson violated, the section 9 condition) always win and are checked first;
a statistical metric's own insufficiency disables only that metric's own
trigger, never a different, sufficiently-evidenced one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Union

from agent.scoring.contract import INSUFFICIENT, Insufficient


class RungAction(Enum):
    NO_MOVE = "no_move"
    PROMOTE = "promote"
    DEMOTE = "demote"
    PAUSE = "pause"


MetricValue = Union[float, Insufficient]


@dataclass(frozen=True)
class LadderInputs:
    discrimination: MetricValue          # 6.2's AUC, or INSUFFICIENT
    discrimination_floor: float
    calibration: MetricValue             # 6.1's Brier reliability, or INSUFFICIENT
    calibration_ceiling: float
    repeat_rate_events: int              # 6.5, count within the trailing window
    repeat_rate_threshold: int
    declared_lesson_violated: bool       # 3.8 / section 4
    not_working_triggered: bool          # section 9
    promotion_gates_otherwise_clear: bool  # anything 8.2 requires beyond the two metrics


def ladder_decision(i: LadderInputs) -> RungAction:
    """Charter 8.2/8.3, verbatim as a decision table.

    | Discrimination | Calibration | Process trigger | Action |
    |---|---|---|---|
    | insufficient | sufficient, over ceiling | none | demote (calibration) |
    | sufficient, under floor | insufficient | none | demote (discrimination) |
    | insufficient | insufficient | none | no move |
    | any | any | present | demote/pause, regardless |
    | sufficient, at/above floor | sufficient, at/below ceiling | none | promote if 8.2's other gates clear |
    """
    process_trigger = (
        i.repeat_rate_events >= i.repeat_rate_threshold
        or i.declared_lesson_violated
        or i.not_working_triggered
    )
    if process_trigger:
        return RungAction.DEMOTE

    disc_insufficient = i.discrimination is INSUFFICIENT
    cal_insufficient = i.calibration is INSUFFICIENT

    if disc_insufficient and cal_insufficient:
        return RungAction.NO_MOVE

    if not disc_insufficient and i.discrimination < i.discrimination_floor:
        return RungAction.DEMOTE
    if not cal_insufficient and i.calibration > i.calibration_ceiling:
        return RungAction.DEMOTE

    if disc_insufficient or cal_insufficient:
        return RungAction.NO_MOVE

    if (
        i.discrimination >= i.discrimination_floor
        and i.calibration <= i.calibration_ceiling
        and i.promotion_gates_otherwise_clear
    ):
        return RungAction.PROMOTE

    return RungAction.NO_MOVE
