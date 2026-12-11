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

## CR-036 (2026-11-19): declare the selection-policy study (D-021)

- The E1 gate (base + F3, cost-aware score) is fixed. Five policies
  are tested: training-percentile thresholds at 80/90/95/98, and a
  predicted net > 0.
- Pass: a selected mean with a 99% CI above 0, above a 20-run
  shuffled null, positive in both halves and two-thirds of pairs,
  positive control detected, and ≥ 250 trades a year.
- E1 is refit only to recover training-score thresholds, and the refit
  must reproduce the saved scores exactly.

## CR-037 (2026-11-19): record D-021

- No selection policy passes. Every 99% CI spans 0, and every policy
  loses in the second half. The best is P02, +0.077 R at 754 trades a
  year, driven by 2012–14.
- The top-tail curve is not monotone, so narrowing the selection does
  not reliably add. The dominant pattern is decay after about 2016.
- Next is D-022 (capacity), judged under P10, with results reported by
  period; a recency-weighted or rolling training window is a
  candidate lever.

## CR-038 (2026-11-19): declare regime choice with path-dependent exits (D-022)

- Replaces the capacity study. Each T0 decision has up to four options:
  trend buy/sell (2 ATR stop, 3 ATR trailing stop, 5-day limit) and
  reversion buy/sell (target at the H1 SMA20, 2 ATR stop, 24 h limit),
  simulated on M15 bid/ask with stop-first fills.
- Stage 0: a bar-flip surrogate checks that the simulator averages
  −cost. Stage 1: TF and MR gates (base + F3), taking the best option;
  policies RZ and R20, Bonferroni over 2; C1–C5 as before.

## CR-039 (2026-11-19): revise D-022 before running (practitioner review)

Nothing was run under CR-038. Changes and reasons:
- **Financing added** (adverse 2% a year per side, triple on
  Wednesday; profile-7 convention): about 0.05 R a night, roughly 0.35 R
  on a 5-day trend trade. It was missing and would have flattered
  trend. Stop slippage of half a spread was also added.
- **Portfolio evaluation:** one position per pair, daily
  mark-to-market, Sharpe with a CI, replacing a per-trade mean over
  heavily overlapping positions.
- **Rule baselines B1 (time-series momentum) and B2 (er72 regime
  rule):** the gate must beat them (C7), or the edge belongs to the
  rule, not ML.
- **One pooled gate** with family as a feature, avoiding the
  winner's-curse bias of a max over separately trained models.
- **Recency-weighted training (W3)** against expanding (W0), because of
  D-021's decay.
- **Plateau check** over 8 exit neighbours (C6), with no tuning.
- **Deflated Sharpe ≥ 0.95** (N = 50) is required before the test set.
- **Stage 0** now also reports real-minus-surrogate structure by F3
  regime.

## CR-040 (2026-11-19): record the D-022 stage 0 result; stage 1 not run

- The simulator check formally fails (TF buy +0.0106 against ±0.01),
  but a zero-spread surrogate shows the P&L mechanics are unbiased. The
  exit-spread attribution was fixed; the ±0.01 band is about 2 se, too
  tight.
- The trend exit is mis-scaled: in H1 ATR, 99% of TF trades stop out in
  about 27 h. Costs are 0.33 R (TF) and 0.23 R (MR) against 0.15 R for
  the fixed 24 h exit, which raises ρ_req to about 0.09.
- Real ≈ surrogate unconditionally; regime effects ≤ 0.09 R. The next
  step is a declared deviation rescaling the exits to D1 ATR.

## CR-041 (2026-11-19): declare D-022a, exits rescaled to D1 ATR

- One change after seeing the stage 0 option outcomes (no gate
  outcomes): every ATR-scaled exit parameter, R and financing use D1
  ATR(14) on the New York 17:00 day, from the last closed day.
- The zero-spread surrogate check becomes required; both simulator
  tolerances become max(2 se, 0.01 R).
- New go rule: stage 1 runs only if the checks pass and at least one
  family has ρ_req ≤ 0.06.

## CR-042 (2026-11-19): record the D-022a stage 0 result; stage 1 not run

- D1 ATR fixed the scale: TF holds about 6.5 days, spread + slippage is
  0.033 R, and ρ_req is 0.038–0.041 (meets the ≤ 0.06 go threshold).
- Both checks fail for TF from surrogate path drift (TF buy and sell
  equal and opposite; correlation 1.00 with path drift; buy/sell
  average +0.001 ± 0.005). The mechanics are unbiased; the checks
  need a drift-neutral statistic and a path-level se.
- No structure: drift-neutral real − surrogate is TF −0.006, MR −0.011.

## CR-043 (2026-11-20): declare D-022b

- Stage 0 checks become drift-neutral: a buy/sell average per family,
  with a path-level se and a max(2 se, 0.01 R) tolerance. Stage 0 is
  rerun with these checks; option outcomes are unchanged.
- Pins the stage 1 details before any gate fit: rows and join, W3
  weights, the portfolio's daily mark-to-market, B1/B2 definitions,
  the CI levels for C1–C7, and the order (null, control and neighbours
  only for an arm passing C1, C3, C5 and C7).

## CR-044 (2026-11-20): record the D-022b stage 0 rerun and the D-022 stage 1 result

- Drift-neutral checks pass (TF −0.0004 ± 0.0025, MR −0.002 ± 0.005);
  the go rule is met.
- Stage 1: both gate arms and both rule baselines lose. W0 Sharpe
  −0.80 (CI −1.46, −0.14), W3 −1.14, B1 −1.07, B2 −1.00. Gate ρ on TF
  is −0.003. C1, C3 and C7 fail, so the null, control and neighbours
  are not run. D-022 ends; regime choice with these exits is rejected
  on these features.
- Added `s04i_stage1.py`; `s04i_regime_exit.py` gains the D1 ATR and
  drift-neutral checks.

## CR-045 (2026-11-20): declare D-023, daily-checked hold on the E1 gate

- Entry: the D-020 E1 gate at the D-021 P10 rule, with the scores reused
  unchanged. Exit X1: a daily re-check that holds while the gross
  forecast covers the next day's financing and the opposite side
  doesn't qualify. Reference X0: a 24 h close.
- A target-free pre-check stops the study if the mean hold is under
  36 h.
- Tests C1–C6 on X1 (C2 is the paired gain over X0); neighbours are a
  4-hourly check and a stricter hold. The study is in `s05a`.

## CR-046 (2026-11-20): record the D-023 pre-check

- X1 mean hold 55 h (≥ 36 h): it continues. 31% fewer round trips than
  X0, 2.29 against 1.30 days held per round trip. The 4 h check (N1)
  churns more than X0.
- Added `s05a_signal_hold.py` (rows, precheck).
- Open item: N2's "training median" needs a declared choice before C6.

## CR-047 (2026-11-20): record the D-023 P&L result

- X1 Sharpe −0.10 (CI −0.63, +0.47) against X0 −0.12; X1 − X0 +0.027
  (paired CI −0.22, +0.27). C1, C2 and C3 fail, so C4 and C6 are not
  run; D-023 ends.
- Before financing, X1 gains +0.026 R per trade over X0. The stressed
  financing on the longer hold (+0.030 R) cancels it.
- The 2010–14 edge decays in 2015–19 and 2020–24 under both exits.
- Added the P&L stage to `s05a_signal_hold.py`.

## CR-048 (2026-11-20): declare D-024 stage A (exit research, edge anatomy)

- New windows: design 2010–2019; exit validation 2020 to TEST_START,
  opened once in stage D.
- A1 IC decay by horizon and period, with a stop rule if 2016–19 has no
  IC; A2 P10 edge curve (gross vs side-year drift, net); A3 the
  incremental information of trade state over the current score; A4
  the spread profile by hour.
- Go rules: stage B if a horizon beats 24 h by ≥ 0.03 R net; stage C if
  the trade-state ρ gain has its CI above 0. DSR N becomes 100.

## CR-049 (2026-11-20): record the D-024 stage A result

- A1: score IC peaks at 8–12 h (2010–15 +0.035, 2016–19 +0.020) and
  fades by 24–48 h. The stop rule does not fire.
- A2: the best horizon besides 24 h is 12 h, +0.016 R (< 0.03), so go B
  fails. Holding past 24 h only adds cost.
- A3: trade state adds no information (gain CIs include 0), so go C
  fails.
- A4: the spread is cheapest at 13–19 UTC and peaks at 21–22 UTC.
- Exit stages B and C are not run. The exit-validation window remains
  unopened. Added `s05b_exit_anatomy.py`.

## CR-050 (2026-11-20): declare D-025, cost-aware gate at 8 h / 12 h

- Two arms (H8, H12). Training target: gross move; score: net of known
  entry spread, forecast exit spread and financing; P10 rule plus
  score > 0. Portfolio as D-023.
- Development 2010–2019 with C1–C5 (adding C3's 2016–19 per-trade
  condition). Validation 2020 to TEST_START, opened once for the
  frozen arm. Counts 2 trials toward the DSR (N = 100). The study is
  in `s05c`.

## CR-051 (2026-11-20): record the D-025 development result

- H8 ρ 0.064 (headroom 1.08), H12 ρ 0.061 (1.10): the first gates
  with ρ > ρ_req. ρ is 0.05–0.06 in 2016–19.
- Sharpe +0.44 / +0.50, positive in both halves and in 2016–19, but
  the 97.5% CIs include 0 (C1 fails). Pairs positive 9/14 and 7/15 (C3
  fails). Nothing frozen; validation unopened.
- Post hoc: profit concentrated at 0 UTC entries and on sells.
- Added `s05c_short_horizon.py`.

## CR-052 (2026-11-20): declare D-026, hourly decisions with staggered positions

- The D-025 design at every H1 close, with features rebuilt for all hours
  (they must match the D-019 cache exactly at 4-hourly times) and the
  gate retrained on the hourly rows.
- Tested portfolio: staggered 1/H-R slices per hour, no netting (pair
  exposure ≤ 1 R). Reported: one-per-pair hourly.
- Criteria as D-025 (C1–C5), on R-equivalent counts. Counts 2 trials.
  The study is in `s05d`.

## CR-053 (2026-11-20): record the D-026 development result

- The hourly rebuild matches the cache and labels exactly at 4-hourly
  times. ρ is 0.071 (H8) and 0.063 (H12).
- Staggered Sharpe is +0.28 / +0.34, below D-025's +0.44 / +0.50; C1 and
  C3 fail. Breadth is rejected.
- Post hoc: entries from 23 to 07 UTC are positive at every hour, and
  from 09 to 12 UTC strongly negative, for both arms. This is the
  leading hypothesis; the 2020+ window is unused for it.
- Added `s05d_hourly_breadth.py`.

## CR-054 (2026-11-20): declare D-027, the Asian-session hypothesis

- Sessions fixed: Asian entries 23–07 UTC, London morning 09–12 UTC.
- Freeze, on development data only, one of 4 candidates ({H8, H12} ×
  {4-hourly one-per-pair, hourly staggered}) by the highest Sharpe CI
  lower bound.
- One validation run on 2020 to TEST_START: V1 Sharpe and per-trade
  > 0, V2 Asian − London per-trade > 0 with its CI above 0, V3 years
  and pairs. A pass goes to the DSR check, then a separately declared
  test-set run. Counts 4 trials. The study is in `s05e`.

## CR-055 (2026-11-20): record the D-027 result

- Frozen G4_H12 (development Sharpe +1.06, in-sample) fails validation:
  Sharpe −0.06, per trade −0.007, Asian − London +0.124 with a CI
  that includes 0, 2 of 5 years positive. V1, V2 and V3 fail; not
  promoted.
- Non-frozen candidates, reported only: Sharpe −0.02 to +0.36; the
  contrast has a positive sign in all, but no CI excludes 0.
- The 2020+ window is now used for this family. Next: new data.
- Added `s05e_session.py`.
