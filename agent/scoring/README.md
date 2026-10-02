# Scoring contract

Implements `agent/config/charter.md` sections 2.3, 6, and 8.2/8.3 as code,
closing the design audit's outstanding request for a scoring contract with
fixed inputs and expected outputs (`desk/proposals/agent-design-audit-v0.3.md`,
R3.5 / R4.3). This is pure computation: no storage, no network, no
knowledge of any strategy. It answers one question — given already-resolved
calls, what does the scorecard say — and nothing about how those calls got
resolved, which is harness wiring that lives elsewhere.

## Two units, never mixed

A `Call` is one registered commitment (charter §0). An `EvaluationUnit` is
a research family's frozen scoring unit (charter 6.1). Every population
function here consumes resolved `EvaluationUnit`s, never raw `Call`s — this
is what R3-F02/R4.3 required: a family that produced ten specs behind one
pre-registered representative event is one unit, not ten, everywhere a
window or a minimum-sample count is checked.

An evaluation unit's `member_call_ids` are frozen at registration. A call
added to the family afterward — including a duplicate of an existing
member — is not part of the unit and cannot move its score.

## Four fields per call (charter 8.2)

- `forecast_event` / `deadline` — frozen at registration, what is
  predicted and when it is decidable.
- `scientific_outcome` — 2.3's four states, for the index.
- `admission_pass` — did the call clear the production bar by the
  deadline. Scored by default the moment the deadline is reached,
  including when `scientific_outcome` is `insufficient_evidence`; a murky
  scientific conclusion is not a reason to leave a stated probability
  unscored (this is what R3-F01 closed — excluding it wrongly moved the
  audit's 20-family example from Brier 0.33 to 0.01).
- `scoring_status` — whether the call counts at all.  `SCORABLE` is the
  default; the two excluded states require independent verification, never
  a self-report.

## What each function computes

- `population_for_ladder(calls, units)` — the one resolved (probability,
  outcome) population every ladder metric reads.
- `brier(resolved)` — score, reliability, resolution.
- `calibration_error(resolved, min_n)` — reliability, or `INSUFFICIENT`
  below a sample-size floor. Computable on a single-class sample, unlike
  AUC.
- `auc(resolved, min_pos, min_neg)` — Mann-Whitney AUC, or `INSUFFICIENT`
  when either outcome class is missing (mathematically undefined, not 0.5).
- `repeat_rate(events, units)` — fraction of evaluation units with a
  confirmed process violation. A confirmed violation inside an `invalid`
  or `insufficient_evidence` outcome still posts here.
- `coverage_report(calls)` — every non-`SCORABLE` call stays visible by
  status, so none of the above can improve by a call quietly disappearing.

`agent/scoring/ladder.py`'s `ladder_decision` is charter 8.2/8.3's truth
table as one function: a process-conduct trigger (repeat rate, a declared
lesson violated, the section 9 condition) always wins; a statistical
metric's own insufficiency disables only that metric's own trigger, never
a different, sufficiently-evidenced one.

## Tests

`tests/test_agent_scoring_contract.py` reproduces the audit's own worked
examples as fixed inputs and expected outputs — the AUC=1.0/Brier=0.706
counterexample (A01), the single-class undefined-AUC case (A02), the
20-family admission_pass example (R3-F01), the frozen-unit duplication
test (R3-F02), and the 10-specs-per-family window-counting example (R4.3)
— plus the full ladder truth table (R3-F04).

## Not yet built

Storage (the actual `desk/registry/`, `desk/index/`, exposure ledger),
the resolver, the role-permission enforcement in charter §5's table, and
`agent/config/limits.toml`. This module is the scoring math those pieces
will call; it does not stand in for any of them.
