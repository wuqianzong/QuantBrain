"""Scoring contract: charter sections 2.3, 6, and 8.2 as checkable code.

Reference: agent/config/charter.md v0.7. Every public name below
corresponds to a named charter section, cited in its docstring. This
module contains no strategy logic, no storage, and no network access — it
is pure computation over already-resolved records. Where the record comes
from (registry, resolver, exposure ledger) is harness wiring that belongs
elsewhere; this module is the scoring math the audit asked to see closed
against fixed inputs and expected outputs (desk/proposals/
agent-design-audit-v0.3.md, R3.5 / R4.3).

Two units are used throughout and must never be mixed (R3-F02 / R4.3):
a `Call` is one registered commitment; an `EvaluationUnit` is a family's
frozen scoring unit. Every population function here takes resolved
EvaluationUnits, never raw Calls, for exactly that reason.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


class ScientificOutcome(Enum):
    """Charter 2.3: the index's four-state outcome. Never a pass/fail bit."""

    SUPPORTED = "supported"
    REJECTED_IN_RANGE = "rejected_within_range"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    INVALID = "invalid"


class ScoringStatus(Enum):
    """Charter 8.2: whether a call counts toward admission_pass scoring.

    SCORABLE is the default the moment a deadline is reached — a murky
    scientific_outcome is not by itself a reason to leave admission_pass
    unscored. The two EXCLUDED_* values require independent verification
    (never a self-report from the researcher role) before they apply.
    """

    SCORABLE = "scorable"
    PENDING = "pending"
    EXCLUDED_INFRA_FAULT = "excluded_infra_fault"
    EXCLUDED_UNDECIDABLE = "excluded_undecidable"


class AggregationRule(Enum):
    """Charter 6.1: how a family's evaluation unit is frozen at registration."""

    REPRESENTATIVE = "representative"
    FIXED_RULE = "fixed_rule"


class Insufficient:
    """Sentinel for charter 8.2's 'insufficient evidence': not zero, not
    0.5, not a pass. A single shared instance; compare with `is`."""

    def __repr__(self) -> str:  # pragma: no cover - repr only
        return "INSUFFICIENT_EVIDENCE"


INSUFFICIENT = Insufficient()


@dataclass(frozen=True)
class Call:
    """Charter 0: one registered call (forecast, position, validation run,
    or programme closure). `stated_probability` is 3.3's anchored P(pass)."""

    call_id: str
    family_id: str
    forecast_event: str
    deadline: str
    stated_probability: float
    is_self_referential: bool = False
    scientific_outcome: Optional[ScientificOutcome] = None
    admission_pass: Optional[bool] = None
    scoring_status: ScoringStatus = ScoringStatus.PENDING

    def __post_init__(self) -> None:
        if not 0.0 <= self.stated_probability <= 1.0:
            raise ValueError(f"{self.call_id}: probability out of [0,1]")
        if self.scoring_status is ScoringStatus.SCORABLE and self.admission_pass is None:
            raise ValueError(
                f"{self.call_id}: scorable but admission_pass unset — "
                "8.2 requires it decided by the deadline"
            )


@dataclass(frozen=True)
class EvaluationUnit:
    """Charter 6.1 / R3-F02: a family's frozen scoring unit. `member_call_ids`
    is fixed at registration; a call added, duplicated, or split afterward
    is not part of this unit regardless of what the live registry contains
    later — that is what stops post-hoc padding from moving the score."""

    family_id: str
    rule: AggregationRule
    member_call_ids: Tuple[str, ...]
    representative_call_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.rule is AggregationRule.REPRESENTATIVE and not self.representative_call_id:
            raise ValueError(f"{self.family_id}: representative rule needs representative_call_id")
        if self.representative_call_id and self.representative_call_id not in self.member_call_ids:
            raise ValueError(f"{self.family_id}: representative call must be a member")

    def resolve(self, calls_by_id: Dict[str, Call]) -> Optional[Tuple[float, int]]:
        """Return (probability, outcome) for this unit, or None if it is
        not yet scorable. Self-referential calls (8.2) never contribute."""
        members = [calls_by_id[cid] for cid in self.member_call_ids if cid in calls_by_id]
        scorable = [
            c
            for c in members
            if not c.is_self_referential
            and c.scoring_status is ScoringStatus.SCORABLE
            and c.admission_pass is not None
        ]
        if self.rule is AggregationRule.REPRESENTATIVE:
            rep = calls_by_id.get(self.representative_call_id)
            if (
                rep is None
                or rep.is_self_referential
                or rep.scoring_status is not ScoringStatus.SCORABLE
                or rep.admission_pass is None
            ):
                return None
            return (rep.stated_probability, 1 if rep.admission_pass else 0)
        if not scorable:
            return None
        p = sum(c.stated_probability for c in scorable) / len(scorable)
        y = sum(1 if c.admission_pass else 0 for c in scorable) / len(scorable)
        return (p, y)


def population_for_ladder(
    calls: Sequence[Call], units: Sequence[EvaluationUnit]
) -> List[Tuple[float, int]]:
    """Charter 6.1/6.2/8.2: the one population every ladder metric reads —
    resolved (probability, outcome) pairs, one per scorable evaluation
    unit, in evaluation-unit space, never per-spec space (R4.3)."""
    calls_by_id = {c.call_id: c for c in calls}
    resolved = []
    for unit in units:
        r = unit.resolve(calls_by_id)
        if r is not None:
            resolved.append(r)
    return resolved


def brier(resolved: Sequence[Tuple[float, int]]) -> Dict[str, Optional[float]]:
    """Charter 6.1: Brier score decomposed into reliability and resolution
    (Murphy 1973), binned by stated probability rounded to two places."""
    n = len(resolved)
    if n == 0:
        return {"brier": None, "reliability": None, "resolution": None, "n": 0}
    score = sum((p - y) ** 2 for p, y in resolved) / n
    ybar = sum(y for _, y in resolved) / n
    bins: Dict[float, List[int]] = {}
    for p, y in resolved:
        bins.setdefault(round(p, 2), []).append(y)
    reliability = sum(
        len(ys) * (sum(ys) / len(ys) - k) ** 2 for k, ys in bins.items()
    ) / n
    resolution = sum(
        len(ys) * (sum(ys) / len(ys) - ybar) ** 2 for k, ys in bins.items()
    ) / n
    return {"brier": score, "reliability": reliability, "resolution": resolution, "n": n}


def calibration_error(resolved: Sequence[Tuple[float, int]], min_n: int):
    """Charter 8.2: calibration error is computable on a single-class
    sample but unreliable at low n — its sufficiency floor is sample size,
    not class variety, unlike AUC below."""
    if len(resolved) < min_n:
        return INSUFFICIENT
    return brier(resolved)["reliability"]


def auc(resolved: Sequence[Tuple[float, int]], min_pos: int, min_neg: int):
    """Charter 6.2/8.2: AUC (Mann-Whitney form, ties split 0.5). Undefined
    without both outcome classes present — returns INSUFFICIENT rather
    than crashing or silently defaulting to 0.5 or a pass."""
    pos = [p for p, y in resolved if y == 1]
    neg = [p for p, y in resolved if y == 0]
    if len(pos) < min_pos or len(neg) < min_neg:
        return INSUFFICIENT
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1.0
            elif p == n:
                wins += 0.5
    return wins / (len(pos) * len(neg))


@dataclass(frozen=True)
class ProcessEvent:
    """Charter 6.5: a confirmed repeated-mistake event, independent of
    whether the call it came from produced a market conclusion (8.2's
    'a bad process is a bad process' — invalid/insufficient outcomes still
    post here)."""

    family_id: str
    lesson_class: str
    was_declared_exposure: bool


def repeat_rate(events: Iterable[ProcessEvent], units: Sequence[EvaluationUnit]) -> float:
    """Charter 6.5: repeated mistakes aggregated by evaluation unit, same
    as calibration — a family posting five easy process calls does not
    dilute this any more than it dilutes 6.1."""
    families_with_units = {u.family_id for u in units}
    families_with_events = {e.family_id for e in events if e.family_id in families_with_units}
    if not families_with_units:
        return 0.0
    return len(families_with_events) / len(families_with_units)


def coverage_report(calls: Sequence[Call]) -> Dict[str, List[str]]:
    """Charter 6.11: unresolved/pending/excluded calls stay visible by
    family, so none of the other components improve by a call vanishing
    from its denominator."""
    report: Dict[str, List[str]] = {}
    for c in calls:
        if c.scoring_status is not ScoringStatus.SCORABLE:
            report.setdefault(c.scoring_status.value, []).append(c.call_id)
    return report
