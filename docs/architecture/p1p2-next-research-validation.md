# Independent validation of `p1p2-next-research-results.md` (conservative candidate)

Date: 2026-09-17. Validator: a second model session, using its own replay harness
(`research/oanda_rule_based/review_threshold_variant.py`, variants `gpt6_*`), which
reproduces the stored P1/P2 ledgers exactly (152 trades / $67.83 and 290 / $350.06). The
candidate under test: remove the M5 MACD-state clause from `_identify_entry` ("relax") and
evaluate the exit families only on M5 bars ending at a completed M15 boundary ("clock15"),
with protective orders still active intrabar. GPT-6's numbers use an execution-adjusted
model (441 baseline trades, $398.76); this validation uses the original replay model
(442 trades, $417.89), so the check is whether the effect and its structure replicate, not
whether the dollar figures match.

## 1. What checks out

- The three reproduction figures in the document match the stored ledgers exactly.
- The 23 cited unit tests exist and pass (`python -m unittest discover -s tests -p
  "test_rule_based_trend.py"` gives 13, `-p "test_p1p2_research_execution.py"` gives 10).
- The exit clock is causal: it gates on the M5 bar's end minute, and the H4 variant keys on
  the completed H4 candle's own timestamp.
- The document's own framing is accurate: the incremental gain's bootstrap interval includes
  zero, and it does not claim validated alpha.

## 2. Replication in the independent harness (1,000 units, original execution model)

| Variant | 2015-2019 trades / USD / R / max DD R | 2019-2026 trades / USD / R / max DD R | Pooled USD |
|---|---|---|---:|
| Baseline (exits every M5) | 152 / 67.83 / 24.50 / 12.9 | 290 / 350.06 / 75.31 / 13.1 | 417.89 |
| Relax only | 153 / 67.93 / 23.56 / 11.9 | 294 / 363.67 / 78.05 / 14.0 | 431.60 |
| Clock15 only (phase 0) | 151 / 79.35 / 27.11 / 10.6 | 290 / 346.54 / 74.70 / 13.1 | 425.89 |
| Relax + clock15 (the candidate) | 152 / 80.26 / 26.33 / 10.5 | 294 / 361.30 / 77.60 / 14.0 | 441.56 |
| Relax + clock15, phase 5 min | 152 / 40.64 / 16.82 / 11.9 | 293 / 344.77 / 72.28 / 13.9 | 385.40 |
| Relax + clock15, phase 10 min | 153 / 44.37 / 18.14 / 10.9 | 294 / 344.45 / 72.84 / 14.0 | 388.82 |

The candidate's per-era gains (+$12.4 and +$11.2) replicate GPT-6's (+$12.2 and +$12.4)
almost exactly, so the result is real in the sense of being reproducible. Its structure is
the problem.

## 3. Decomposition (paired by entry time)

- **Relax** never changes a matched trade; it swaps entries. 2015-2019: 17 removed
  (+$14.2) for 18 added (+$14.3), net +$0.1. 2019-2026: 32 removed (+$1.0) for 36 added
  (+$14.6), net +$13.6. The whole relaxation gain is the difference between two samples of
  about 35 trades each, roughly 1.4 standard errors.
- **Clock15** changes the exits of 17-20 matched trades per era: +$9.2 (paired t 0.90) in
  2015-2019 and -$3.5 (t -0.70) in 2019-2026.
- The two mechanisms therefore each help in one era and are neutral or negative in the
  other. Six of twelve calendar years improve; yearly deltas range from -$14 to +$21.

## 4. The exit clock is a phase artefact

Holding the relaxed entry fixed and moving the exit-evaluation phase by 5 or 10 minutes
turns the pooled +$23.7 into -$32.5 and -$29.1. The spread across the three phases (about
$56) exceeds the claimed improvement, and the phase average ($405) is below the baseline
($418). GPT-6 reported the same fragility for its aggressive arm ($496 to $427-$430) and
correctly called it evidence of fragility; the conservative arm has it too. An exit rule
whose value depends on which 5-minute bar within the quarter-hour it runs on is not a
mechanism, it is a particular path through the same data.

## 5. Verdict

The document's conclusion stands and should be read at its most cautious: this is a
reproducible +5.7% on reused development data, made of one noise-level entry swap and one
phase-dependent exit timing change, with no era in which both components help. It does not
justify changing the live rule. If any part were to be carried forward, it is the entry
relaxation alone (drop the M5 MACD clause), because it is phase-independent and simplifies
the rule; its expected value is indistinguishable from zero and its only defensible test is
the untouched 2005-2014 EUR/USD panel proposed earlier, not further replays of 2015-2026.

Process note: the validator's first "conservative" run was in fact clock15-only because a
switch was inert in the harness; the corrected runs above supersede it, and the identical
clock15-only figures were what exposed the error.
