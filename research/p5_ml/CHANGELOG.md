# Profile 5 ML rebuild: change log

Each frozen decision in `spec/decisions.md` changes only through an entry here.

## CR-001 (2026-11-16): open the rebuild

- Recorded D-001 (the trigger was verified against MetaTrader), D-002 (the
  OANDA data source and its hashes) and D-003 (the held-out test starts at
  2024-05-02T13:00:00Z).
- Added `split.py`, which enforces D-003.

## CR-002 (2026-11-16): declare the entry-trigger screen

- Added D-004 (triggers T1–T6, criteria C3–C8, pass rule) before running the
  screen.
- Corrected D-003: an outcome window may end exactly at the cutoff, since a
  bar that closes at 13:00 is development data.

## CR-003 (2026-11-16): record the D-004 result and declare the replication

- Recorded the D-004 result: no trigger passed.
- Added D-005 (cross-pair replication of T1, T3 and T6, plus the new
  hypothesis T7) before running.

## CR-004 (2026-11-16): record the D-005 result

- Recorded that only T3 (fade of 2σ) replicated across pairs. No trigger
  has been adopted yet.

## CR-005 (2026-11-16): adopt the fade and declare the fade timing study

- D-006: the rebuilt P5 fades the 2σ close-through.
- D-007: fade timings F0–F5 and the selection rule, declared before running.

## CR-006 (2026-11-16): record the D-007 result

- The gate timing is F3: fade repeat 2σ breakouts at the bar close and
  enter at the next open. F3 was chosen by the declared rule.

## CR-007 (2026-11-16): declare the final fade timing round

- D-008: the timeframe step (B), the timing variant step (A, C and D) with
  Bonferroni-corrected paired tests, and the headroom report (E). Declared
  before running.

## CR-008 (2026-11-16): freeze the gate timing

- D-008 result: the gate timing is frozen at F0 on H1 (fade the 2σ
  close-through, entering at the next open). This supersedes the F3 choice
  in CR-006.

## CR-009 (2026-11-16): declare the post-trigger path study

- D-009: path taxonomy, simple-exit map, k-means check, crowding test and
  per-pair shares, after the frozen F0 trigger. Descriptive only, declared
  before running.

## CR-010 (2026-11-16): record the D-009 result

- Post-trigger paths look the same as after a random entry (about 1 point
  more reversion-first). No simple bracket exit is profitable. k-means
  finds no discrete path shapes. The crowding test finds no significant
  decay. The edge is a slow 12-bar drift.

## CR-011 (2026-11-16): declare the s03 stop test

- D-010: a walk-forward gate feasibility test on F0 events, with fixed
  models, a training-derived selection threshold, a shuffled-label null and
  pass criteria P1–P4. Declared before running.

## CR-012 (2026-11-16): record the D-010 result

- s03 stop test verdict: no learnable signal. P1–P4 all fail, and the
  selected trades did no better than the shuffled-label null. The gate for
  the F0 fade is stopped.

## CR-013 (2026-11-16): withdraw the D-010 stop rule, resume at s02

- D-010 skipped the pipeline's s02 data inventory, s03 EDA and s04
  feature design. Its "no learnable signal" verdict now covers only the
  13 ad-hoc features. The rule that stopped gating is withdrawn.
- Next: s02 data inventory and leakage audit, then s03 EDA (distributions,
  shape, multicollinearity) on development data, then s04 feature design.

## CR-014 (2026-11-16): calendar data and the EUR/USD new-data screen

- Downloaded the Forex Factory calendar archive (Hugging Face
  `Ehsanrs2/Forex_Factory_Calendar`, MIT, SHA-256 `f4e92bca…af5e`).
- `s02_calendar_prep.py` repairs it:
  - blank times are imputed from each event's usual home-zone time;
  - official schedules fill the rest;
  - the post-2022 Iran daylight-saving labels are fixed.
- Anchor events match their official times 98.5–100%. 98% of high-impact
  USD/EUR development events are now timed.
- D-011 declared: an EUR/USD screen of the calendar and books families.

## CR-015 (2026-11-16): record the D-011 result

- The EUR/USD screen promotes the calendar (A1, A3, A4) and the books
  (B2, B4) for confirmation on the other six pairs.
- Breakouts in a high-impact news bar continue (−0.10 mid). Breakouts
  without news revert (+0.13 mid, net −0.006).
- Baseline collinearity noted: sma_dist and rsi_signed.

## CR-016 (2026-11-17): calendar schedule additions and the D-012 declaration

- `s02_calendar_prep.py` gains official times for scheduled CAD, AUD,
  NZD, CHF and GBP releases. EUR and USD are unchanged.
- D-012 declared: confirmation of A1, A3 and A4 on six pairs, with a
  Bonferroni-corrected 98.3% CI, the same sign in at least 4 of 6 pairs,
  and stability across both halves.

## CR-017 (2026-11-17): record the D-012 result

- The calendar family is not confirmed on six pairs. The news-in-bar
  effect was EUR/USD-only. The signed surprise has a consistent sign but
  is tiny and not significant.

## CR-018 (2026-11-17): central-bank semantic-news feasibility count

- A test limited to rate decisions is underpowered: it can only detect
  differences of 0.6–0.85 ATR. A test including all communications
  within 4 hours (5,764 events) can detect about 0.24 ATR.

## CR-019 (2026-11-17): declare two new entry studies

- D-013: an intrabar stop entry at the H1 band, from M15 data, with a
  "too late" decomposition.
- D-014: daily trend following on 32 G10 pairs, with a monthly
  rebalance, primary L = 63, and a 2005–2014 replication. Financing is
  excluded and flagged.

## CR-020 (2026-11-17): record the D-013 and D-014 results

- D-013 fails. The intrabar band touch is a coin flip (49% continue
  +0.60, 51% fail −0.52). Entering earlier does not help.
- D-014 fails. Monthly trend is significantly negative for 2015–2024
  (L63 net −0.13 R) and flat for 2005–2014.

## CR-021 (2026-11-17): declare the final fair test of the P5 trigger

- D-015: the verdict rule, the cleaned recipe for the 23 original P5
  features, and a target-free s04a EDA. The s04b walk-forward with a
  positive control is to be declared next.
- Parity finding: the MT5 `ema_50` and `ema_100` are SMAs.

## CR-022 (2026-11-17): s04a cleaned P5 features

- 22 of the 23 cleaned features are kept (`h4_macd_atr` dropped as a near
  duplicate of `h4_trend_sma50`). There is no time drift. Two
  collinearity clusters are reported: H4 trend and breakout stretch.

## CR-023 (2026-11-17): declare the s04b verdict test

- A walk-forward on the 22 cleaned P5 features, with the primary fade net
  R12 label and the secondary original TP 2 / SL 1.5 label. It includes a
  shuffled-label null and a planted-signal positive control (ρ ≈ 0.035).
- The verdict is alive, retired, or inconclusive.

## CR-024 (2026-11-17): record the s04b verdict, retire the P5 trigger

- 22 cleaned P5 features: OOF ρ 0.009. The selected trades lose −0.131,
  worse than the shuffled null. The original label has AUC 0.505. The
  positive control was detected, so the test had power.
- The H1 Bollinger close-through trigger is retired. The framework moves
  to the trigger comparison.

## CR-025 (2026-11-18): declare the trigger comparison (D-016)

- Six triggers (T0 every-bar baseline, T1 F0, T2 intrabar touch, T3 H4
  close-through, T4 previous-day high/low, T5 post-release), each with
  both-side candidates, a common 12 h net R label and a fixed set of 36
  features.
- Each trigger is ranked by headroom = ρ / ρ_req, with a shuffled null
  and a positive control planted at ρ_req.

## CR-026 (2026-11-18): record the trigger comparison (D-016)

- No trigger advances. The best headroom is 0.49 (T1, T4), and T0's ρ
  is +0.010 with a CI that includes 0, so the bottleneck is the data,
  not the trigger.
- T3 and T5 are underpowered. D-017 is not run. The next lever is new
  information (semantic text, books), which needs its own declaration.

## CR-027 (2026-11-18): scope D-016's wording; declare trigger mining (D-017)

- D-016's conclusion is now scoped to "these features with a fixed 12 h
  exit", not "the data has no information".
- D-017: about 175 triggers × 4 horizons × 2 sides. Tier 1 discovers on
  2015–2019 (Romano–Wolf raw edge, plus a one-fold gate headroom proxy).
  The top configurations are confirmed on the unseen 2020–2024-05
  walk-forward.

## CR-028 (2026-11-18): record the trigger mining (D-017)

- Tier 1: no raw edge (the Romano–Wolf critical t of 3.81 is not
  reached). The gate proxy favours 48 h.
- Tier 2 on the unseen 2020–2024: 8 of 12 have ρ ≤ 0, and all 12 are
  underpowered (no positive control detected).
- At 24–48 h the bar halves, but the power falls faster. More data of
  the same kind (pairs, history) is needed before any 24–48 h gate claim.

## CR-029 (2026-11-18): declare the power-up re-test (D-018)

- Adds 2007–2014 for the 7 majors and 8 liquid crosses (M15 bid/ask,
  same type of data).
- Re-tests the frozen D-017 shortlist. Scored rows exclude the majors'
  2015–2019 selection period, with a Bonferroni correction over 12.

## CR-030 (2026-11-18): record the power-up re-test (D-018)

- The first run is void: OANDA 2011 weekend filler candles and the
  EUR_CHF peg. Both are fixed target-free and documented.
- Clean run: all 12 configurations have ρ > 0, and the positive control
  is detected in 9 of 12. None advances (headroom 0.15–0.78).
- The every-bar reference at 24 h has ρ +0.023, CI above 0, positive in
  14 of 15 pairs, with headroom 0.79. The features carry real
  information at about 80% of the cost hurdle. At 48 h the signal fades.

## CR-031 (2026-11-18): declare feature engineering for the 24 h label (D-019)

- Six families (D1 context, currency strength, vol regime, momentum
  ladder, session time, cost/liquidity), about 30 features.
- Stage 1: a target-free EDA with mechanical keep rules. Stage 2: the
  incremental Δρ over the baseline, then the D-018 advance criteria.

## CR-032 (2026-11-18): record the D-019 stage 1 EDA

- 30 candidates → 22 kept. Eight dropped: five near-duplicates of
  baseline features, two new near-duplicates, and one exact identity.
  Two drifting features were rolling-ranked. Causality was checked by
  truncation. Stage 2 is pending review.

## CR-033 (2026-11-18): record D-019 stage 2

- No family's Δρ CI excludes 0 at Bonferroni over 7, so nothing
  advances.
- F3 (vol regime) is the lead: ρ 0.0225 → 0.0275, headroom 0.79 →
  0.96, top quintile −0.066 → −0.034 R.
- "All 22" (0.0237) is diluted under the fixed model capacity. Next is
  lever (b), cost reduction, carrying F3.

## CR-034 (2026-11-18): declare cost reduction by execution (D-020)

- Base + F3 fixed; three execution levers: E1 cost-aware score (fit
  gross R, subtract the known entry spread and a forecast exit
  spread), E2 passive limit entry at the near touch with a strict
  trade-through fill rule, E3 both.
- Advance needs headroom ≥ 1 on each lever's own label, D-018's C1–C5
  (Bonferroni over 3) and a positive selected mean net R. Base-only
  and a 25% fill stress test are reported.

## CR-035 (2026-11-18): record D-020

- No lever advances. E1, the cost-aware score, is best: headroom 0.97,
  selected −0.025 R, CI spanning 0.
- Passive entry is dominated by adverse selection: filled decisions
  −0.283 R against unfilled +0.317 R on the market label, so the
  spread saving disappears.
- The by-hour pattern (0/4 UTC positive) is post hoc and decays after
  2015, so it is not a lead. The next step must change the horizon or
  carrier, not features or execution alone.
