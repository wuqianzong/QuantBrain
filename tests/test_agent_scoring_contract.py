"""Fixed inputs / expected outputs for agent/config/charter.md's scoring
rules, closing the acceptance items the audit asked for
(desk/proposals/agent-design-audit-v0.3.md: A01, A02, R3-T01, R3-T03,
R3-T04/R4.3, R4.5's ladder truth table). Each test cites the finding it
closes.
"""
import unittest

from agent.scoring.contract import (
    AggregationRule,
    Call,
    EvaluationUnit,
    INSUFFICIENT,
    ProcessEvent,
    ScoringStatus,
    auc,
    brier,
    calibration_error,
    coverage_report,
    population_for_ladder,
    repeat_rate,
)
from agent.scoring.ladder import LadderInputs, RungAction, ladder_decision


def _call(call_id, family, p, y, self_ref=False, status=ScoringStatus.SCORABLE):
    return Call(
        call_id=call_id,
        family_id=family,
        forecast_event=f"event-{call_id}",
        deadline="2026-01-01",
        stated_probability=p,
        is_self_referential=self_ref,
        admission_pass=bool(y) if status is ScoringStatus.SCORABLE else None,
        scoring_status=status,
    )


def _rep_unit(family, call_id):
    return EvaluationUnit(
        family_id=family,
        rule=AggregationRule.REPRESENTATIVE,
        member_call_ids=(call_id,),
        representative_call_id=call_id,
    )


class A01AucIsNotCalibration(unittest.TestCase):
    """desk/proposals/agent-design-audit-v0.3.md A01: AUC=1.0 with
    catastrophic Brier. Numbers are the audit's own reproducible example."""

    def test_auc_perfect_but_brier_terrible(self):
        calls = [
            _call("c1", "f1", 0.99, 1),
            _call("c2", "f2", 0.98, 0),
            _call("c3", "f3", 0.97, 0),
            _call("c4", "f4", 0.96, 0),
        ]
        units = [_rep_unit(f"f{i}", f"c{i}") for i in range(1, 5)]
        resolved = population_for_ladder(calls, units)
        self.assertEqual(auc(resolved, min_pos=1, min_neg=1), 1.0)
        self.assertAlmostEqual(brier(resolved)["brier"], 0.70575, places=5)

    def test_constant_baseline_beats_the_overconfident_forecaster(self):
        resolved = [(0.25, 1), (0.25, 0), (0.25, 0), (0.25, 0)]
        self.assertAlmostEqual(brier(resolved)["brier"], 0.1875, places=5)


class A02AucUndefinedAtZeroPassRate(unittest.TestCase):
    """A02: near-zero base rate (2.3) means a trailing window can easily
    contain one outcome class only; AUC must report insufficient evidence,
    never crash or default to 0.5 or a pass."""

    def test_all_failures_is_insufficient_not_zero_point_five(self):
        resolved = [(0.1 * i % 1.0 or 0.05, 0) for i in range(20)]
        self.assertIs(auc(resolved, min_pos=1, min_neg=1), INSUFFICIENT)

    def test_calibration_error_still_computable_on_single_class(self):
        resolved = [(0.9, 0)] * 5
        value = calibration_error(resolved, min_n=3)
        self.assertNotEqual(value, INSUFFICIENT)
        self.assertGreater(value, 0)


class R3F01AdmissionPassIsNotOutcomeFiltered(unittest.TestCase):
    """R3-F01: insufficient-evidence outcomes are scored as admission_pass
    failures by default, not excluded from the population. The audit's
    20-family example: excluding them wrongly drops Brier from 0.33 to
    0.01."""

    def test_twenty_family_example_scores_all_twenty(self):
        calls = []
        units = []
        for i in range(2):  # 2 pass, P=0.9
            cid = f"pass{i}"
            calls.append(_call(cid, cid, 0.9, 1))
            units.append(_rep_unit(cid, cid))
        for i in range(8):  # 8 "insufficient evidence" but still admission_pass=False
            cid = f"insuff{i}"
            calls.append(_call(cid, cid, 0.9, 0))
            units.append(_rep_unit(cid, cid))
        for i in range(10):  # 10 rejected, P=0.1
            cid = f"reject{i}"
            calls.append(_call(cid, cid, 0.1, 0))
            units.append(_rep_unit(cid, cid))

        resolved = population_for_ladder(calls, units)
        self.assertEqual(len(resolved), 20)
        self.assertAlmostEqual(brier(resolved)["brier"], 0.33, places=2)
        self.assertNotAlmostEqual(brier(resolved)["brier"], 0.01, places=2)

    def test_invalid_outcome_still_posts_a_confirmed_process_violation(self):
        units = [_rep_unit("fam", "c1")]
        events = [ProcessEvent(family_id="fam", lesson_class="leakage", was_declared_exposure=False)]
        self.assertEqual(repeat_rate(events, units), 1.0)


class R3F02FrozenEvaluationUnitResistsDuplication(unittest.TestCase):
    """R3-F02: a family's evaluation unit is frozen at registration.
    A call added to the family afterward, even a duplicate of an existing
    member, cannot move the unit's score because it is not in the frozen
    member set."""

    def test_late_duplicate_does_not_change_the_units_value(self):
        a = _call("a", "fam", 0.9, 0)
        b = _call("b", "fam", 0.1, 0)
        unit = EvaluationUnit(
            family_id="fam",
            rule=AggregationRule.FIXED_RULE,
            member_call_ids=("a", "b"),
        )
        before = population_for_ladder([a, b], [unit])

        duplicate_of_b = _call("b-dup", "fam", 0.1, 0)
        after = population_for_ladder([a, b, duplicate_of_b], [unit])

        self.assertEqual(before, after)


class R4F03TrailingWindowCountsEvaluationUnitsNotSpecs(unittest.TestCase):
    """R4.3: family A has ten passing specs behind one pre-registered
    representative event; family B has ten failing specs behind another.
    The window must show 2 units (1 pass, 1 fail), never 20 specs
    (10 pass, 10 fail) — otherwise correlated specs from one family
    masquerade as independent evidence."""

    def test_ten_specs_per_family_still_count_as_one_unit_each(self):
        calls = [_call(f"a{i}", "family-a", 0.8, 1) for i in range(10)]
        calls += [_call(f"b{i}", "family-b", 0.2, 0) for i in range(10)]
        units = [_rep_unit("family-a", "a0"), _rep_unit("family-b", "b0")]

        resolved = population_for_ladder(calls, units)
        self.assertEqual(len(resolved), 2)
        # With a realistic minimum-sample floor, two units is insufficient
        # evidence even though twenty raw specs exist.
        self.assertIs(auc(resolved, min_pos=5, min_neg=5), INSUFFICIENT)


class SelfReferentialCallsAreExcluded(unittest.TestCase):
    """8.2: a prediction about your own future action never enters the
    population that drives the ladder."""

    def test_self_referential_representative_yields_no_resolved_pair(self):
        call = _call("c1", "fam", 0.9, 1, self_ref=True)
        unit = _rep_unit("fam", "c1")
        self.assertEqual(population_for_ladder([call], [unit]), [])


class CoverageNeverSilentlyDropsCalls(unittest.TestCase):
    """6.11: unresolved/pending calls stay visible, never simply absent."""

    def test_pending_call_appears_in_coverage(self):
        pending = _call("p1", "fam", 0.5, None, status=ScoringStatus.PENDING)
        report = coverage_report([pending])
        self.assertIn("p1", report[ScoringStatus.PENDING.value])


class LadderTruthTable(unittest.TestCase):
    """R3-F04: one truth table, no branch where 8.2 and 8.3 disagree."""

    def _inputs(self, **overrides):
        base = dict(
            discrimination=0.7,
            discrimination_floor=0.55,
            calibration=0.1,
            calibration_ceiling=0.2,
            repeat_rate_events=0,
            repeat_rate_threshold=2,
            declared_lesson_violated=False,
            not_working_triggered=False,
            promotion_gates_otherwise_clear=True,
        )
        base.update(overrides)
        return LadderInputs(**base)

    def test_auc_insufficient_calibration_over_ceiling_demotes_on_calibration(self):
        i = self._inputs(discrimination=INSUFFICIENT, calibration=0.9)
        self.assertEqual(ladder_decision(i), RungAction.DEMOTE)

    def test_auc_under_floor_calibration_insufficient_demotes_on_discrimination(self):
        i = self._inputs(discrimination=0.3, calibration=INSUFFICIENT)
        self.assertEqual(ladder_decision(i), RungAction.DEMOTE)

    def test_both_insufficient_holds_at_current_rung(self):
        i = self._inputs(discrimination=INSUFFICIENT, calibration=INSUFFICIENT)
        self.assertEqual(ladder_decision(i), RungAction.NO_MOVE)

    def test_process_trigger_overrides_everything_else(self):
        i = self._inputs(
            discrimination=INSUFFICIENT,
            calibration=INSUFFICIENT,
            declared_lesson_violated=True,
        )
        self.assertEqual(ladder_decision(i), RungAction.DEMOTE)

    def test_both_sufficient_and_within_bounds_promotes(self):
        i = self._inputs()
        self.assertEqual(ladder_decision(i), RungAction.PROMOTE)

    def test_one_sufficient_one_insufficient_holds_no_promotion(self):
        i = self._inputs(calibration=INSUFFICIENT)
        self.assertEqual(ladder_decision(i), RungAction.NO_MOVE)


if __name__ == "__main__":
    unittest.main()
