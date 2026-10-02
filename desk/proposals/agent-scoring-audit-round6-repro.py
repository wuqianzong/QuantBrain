"""Read-only witnesses for the Round 6 scoring audit; not production tests.

Run from any directory with Python 3.10+: python path/to/this_file.py
Outputs JSON to stdout. No market data, storage mutations, or network calls.
Observed defects are evidence for the audited source hashes, not desired behavior.
"""

from dataclasses import replace
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent.scoring.contract import (  # noqa: E402
    AggregationRule, Call, EvaluationUnit, INSUFFICIENT, ScoringStatus,
    ScientificOutcome, auc, brier, calibration_error, population_for_ladder,
)
from agent.scoring.ladder import LadderInputs, ladder_decision  # noqa: E402


def call(cid, family, p, y):
    return Call(cid, family, f"event-{cid}", "2026-09-01", p,
                scientific_outcome=ScientificOutcome.SUPPORTED if y else ScientificOutcome.REJECTED_IN_RANGE,
                admission_pass=y, scoring_status=ScoringStatus.SCORABLE)


def rep(family, cid):
    return EvaluationUnit(family, AggregationRule.REPRESENTATIVE, (cid,), cid)


def metric(value):
    return "INSUFFICIENT" if value is INSUFFICIENT else value


def caught(fn):
    try:
        return fn()
    except Exception as exc:
        return {"error": type(exc).__name__, "message": str(exc)}


def ladder(**changes):
    values = dict(discrimination=.8, discrimination_floor=.55,
                  calibration=.1, calibration_ceiling=.2,
                  repeat_rate_events=0, repeat_rate_threshold=2,
                  declared_lesson_violated=False, not_working_triggered=False,
                  promotion_gates_otherwise_clear=True)
    values.update(changes)
    return ladder_decision(LadderInputs(**values)).value


def main():
    a, b = call("a", "family", .9, True), call("b", "family", .1, False)
    fixed = EvaluationUnit("family", AggregationRule.FIXED_RULE, ("a", "b"))
    mixed = population_for_ladder([a, b], [fixed])
    pending = replace(b, admission_pass=None, scoring_status=ScoringStatus.PENDING)
    pos, neg = call("p", "positive", .8, True), call("n", "negative", .2, False)
    units = [rep("positive", "p"), rep("negative", "n")]
    original = population_for_ladder([pos, neg], units)
    duplicated = population_for_ladder([pos, neg], units * 5)
    contradictory = replace(a, admission_pass=False)
    rounded = [(.0049, 0)] * 10
    results = {
        "source_hashes": {
            path: sha256((ROOT / path).read_bytes()).hexdigest()
            for path in ["agent/config/charter.md", "agent/scoring/contract.py",
                         "agent/scoring/ladder.py", "agent/scoring/README.md",
                         "tests/test_agent_scoring_contract.py"]
        },
        "fixed_rule": {
            "mixed_population": mixed,
            "brier": brier(mixed),
            "auc": metric(auc(mixed, 1, 1)),
            "with_one_member_pending": population_for_ladder([a, pending], [fixed]),
        },
        "duplicate_units": {
            "before_n": len(original), "after_n": len(duplicated),
            "before_auc_min_5_each": metric(auc(original, 5, 5)),
            "after_auc_min_5_each": metric(auc(duplicated, 5, 5)),
        },
        "identity_validation": {
            "conflicting_call_original_last": population_for_ladder([contradictory, a], [rep("family", "a")]),
            "conflicting_call_changed_last": population_for_ladder([a, contradictory], [rep("family", "a")]),
            "foreign_family_accepted": population_for_ladder([a], [rep("unrelated-family", "a")]),
        },
        "calibration_rounding": {
            "reported": brier(rounded),
            "actual_constant_bin_reliability": .0049 ** 2,
            "reported_calibration": calibration_error(rounded, 5),
        },
        "invalid_inputs": {
            "auc_empty_zero_minima": caught(lambda: auc([], 0, 0)),
            "empty_calibration_zero_minimum": calibration_error([], 0),
            "negative_calibration_action": ladder(calibration=-1),
            "nan_floor_and_bad_auc_action": ladder(discrimination=.1, discrimination_floor=float("nan")),
            "string_false_admission_population": population_for_ladder(
                [replace(a, admission_pass="false")], [rep("family", "a")]),
        },
    }
    # Fixed truth-table categories, independently enumerated: 3 x 3 x 2.
    ds = {"insufficient": INSUFFICIENT, "pass": .8, "fail": .2}
    cs = {"insufficient": INSUFFICIENT, "pass": .1, "fail": .9}
    table = []
    for d, c, process in product(ds, cs, [False, True]):
        expected = ("demote" if process or "fail" in (d, c)
                    else "no_move" if "insufficient" in (d, c) else "promote")
        actual = ladder(discrimination=ds[d], calibration=cs[c],
                        declared_lesson_violated=process)
        table.append({"auc_state": d, "calibration_state": c,
                      "process_trigger": process, "expected": expected,
                      "actual": actual, "matched": actual == expected})
    results["ladder_18_cases"] = {"matched": sum(row["matched"] for row in table),
                                  "total": len(table), "cases": table}
    print(json.dumps(results, indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
