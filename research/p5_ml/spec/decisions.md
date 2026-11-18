# Profile 5 ML rebuild: decisions

This rebuild follows the 10-step pipeline (s01 Problem to s10 Release), one
step at a time. Each decision below is frozen once written. A later change
needs a numbered entry in `../CHANGELOG.md` that says what changed and why.

## D-001 Candidate generator (verified 2026-11-16)

The model gates the Profile 5 trigger. That trigger is a fresh H1 Bollinger
breakout, tested on the last closed H1 bar:

- Bollinger Bands use 20 periods and 2 population standard deviations of the
  bid closes.
- Long: the bar opens below the upper band and closes above it.
- Short: the bar opens above the lower band and closes below it.

The Python trigger (`quantbrain/strategies/profile5.py`,
`profile5_breakout_side`) is the reference implementation. It was replayed
against the 6,861 trades that the MetaTrader generator recorded in
`research/P5/AI_Training_Data_P5.jsonl`. Those trades cover 99% of the H1
bars from 2015 to 2025.

- Recalculated bands gave the same trigger decision on every one of the
  6,861 trades.
- The largest band difference was 5e-6.
- Python found one trigger that MetaTrader did not record. A long trade on
  the same side was still open at that time, so it was not a conversion
  error.

The trigger is not the source of the remaining differences, which concern
exits and position limits:

- Live MQL5 sets the stop and target from H4 ATR. Python uses the closed H1
  ATR.
- Neither live version has a time exit.
- The live MQL5 entry function allows one open position per side.
- The MetaTrader dataset was recorded without that limit.
- Python has no position limit.

These differences are decided in s01, not here.

## D-002 Data source

OANDA EUR/USD practice candles (`artifacts/oanda_profile5/raw/`, manifest
`artifacts/oanda_profile5/manifest.json`):

| Series | Rows | First | Last | SHA-256 |
|---|---:|---|---|---|
| H1 bid | 72,632 | 2015-01-01T22:00Z | 2026-09-04T20:00Z | `7c9d44da661c39d23bac45a54e6c98f19df5b8a9198737cc8d3f3b20300572f1` |
| H1 ask | 72,632 | 2015-01-01T22:00Z | 2026-09-04T20:00Z | `432cce7744ae6a820a23a754514218e1a5e4dab1a2551223c200d44a6c878378` |
| H4 bid | 18,166 | 2015-01-01T22:00Z | 2026-09-04T17:00Z | `7286aed1b68fc98a1a60ff0350f9412b77f0b88763b109f50e7f94eda9919499` |

OANDA is the broker that the Python port trades on. Its bid and ask candles
let the labels include the spread.

## D-003 Held-out test period (locked 2026-11-16)

- **Test set:** every candidate whose signal bar opens at or after
  **2024-05-02T13:00:00Z**, up to the end of the D-002 data. Only labels
  whose outcome window ends inside the data are scored.
- **How the cutoff was set:** the newest 20% of candidates. The D-001
  trigger on the complete H1 bid bars of D-002 gave 7,312 candidates, and
  the cutoff is the start of the signal bar of candidate number 5,850.
  Setting it used signal times only. No labels, prices after entry, or
  outcomes were read.
- **Development set:** candidates before the cutoff whose outcome window
  ends no later than the cutoff. The outcome window lasts from entry to the close
  of the last future H1 bar that the label may use. Candidates near the
  cutoff are therefore removed (purged) instead of being cut part-way.
- **Rule:** s03 EDA, s04 features, s05 folds, s06 training and s07 tuning
  read development rows only. The test set is scored once, in s08, after
  the recipe is frozen. `research/p5_ml/split.py` enforces this.
- **Refreshing data does not move the cutoff.** Bars added after 2026-09-04
  belong to the forward period, not the test set.
- **Contamination note:** earlier repository studies, such as
  `research/oanda_profile5/` and the walk-forward runs of `research/P5/`,
  already reported results for 2024–2026. The test set is therefore new for
  this experiment but was not unseen by its author. The only fully unseen
  evidence will be OANDA practice forward trading after 2026-11-16.

## D-004 Entry-trigger screen, declared before running (2026-11-16)

This is an s01 study on development data only. The test set stays locked.
Every trigger is reported, whether it passes or fails. Parameters are fixed
here and are not tuned after the results are seen.

**Common measurement**

- Entry is at the next H1 open, paying the spread: longs buy the ask and
  sell the bid, and shorts do the reverse.
- The outcome is the signed move in units of the signal bar's H1 ATR(14),
  measured 1, 3, 6, 12, 24 and 48 bars after entry, together with MFE and
  MAE over 48 bars.
- The null is an entry at every bar in both directions (N0). "Excess" means
  the trigger's mean minus the N0 mean at the same holding time.

**Triggers, each with its mechanism**

| ID | Trigger | Mechanism | Proven wrong if |
|---|---|---|---|
| T1 | P5 breakout with no same-side breakout in the previous 24 bars | The first move out of a range continues | Excess ≤ 0 at 12–48 bars |
| T2 | P5 breakout whose previous-bar band width (upper − lower) / middle is in the lowest 20% of the previous 500 bars | Volatility clusters, so a breakout after a squeeze expands | Excess ≤ 0 at 12–48 bars |
| T3 | Every P5 breakout traded in the opposite direction | Overshoot to 2σ reverts: we are paid for providing liquidity | Excess ≤ 0 at 6–24 bars |
| T4 | First H1 bar from 07:00 to 16:59 UTC that closes above (below) the 00:00–06:59 UTC range; at most one per side per day; times are UTC with no daylight-saving adjustment | New information arrives at the European and US opens | Excess ≤ 0 at 6–24 bars |
| T5 | Symmetric CUSUM of H1 close-to-close changes fires at 2 × ATR(14), traded in the direction of the move, then resets | Sampling once per information arrival; momentum after a move | Excess ≤ 0 at 12–48 bars |
| T6 | Every P5 breakout (current rule) | Reference | n/a |

**Criteria (all measured on development data)**

- C3, edge vs random: excess at 6/12/24/48 bars, with a 95% interval from
  resampling whole months.
- C4, entry quality: mean MFE48 / mean MAE48 against N0, and mean MAE after
  6 bars.
- C5, recall of large moves:
  - An opportunity is the first bar of a run of bars from which price
    reaches +4 ATR in one direction within 48 bars before moving 1 ATR
    against.
  - Recall is the share of opportunities with a same-direction trigger on
    that bar or the 3 bars before it.
  - Lift is recall divided by what random firing at the same rate would
    give.
- C6, independence and size: the number of events and the share within 48
  bars of an earlier same-direction event.
- C7, something to filter: the mean outcome at 24 bars by session (00–07,
  07–12, 12–17, 17–24 UTC), by ATR regime (ATR(14) tercile against the
  previous 500 bars) and by trend agreement (close vs SMA(100) in the trade
  direction).
  - The split is useful if its best and worst buckets keep their order in
    both halves of the development period.
- C8, stability: the number of development years with excess > 0 at 24
  bars, and the excess for longs and shorts separately.

**Pass rule:** a trigger goes forward only if all of these hold:

1. C3 excess is greater than 0 at its mechanism's horizons, and the 12-bar
   or 24-bar interval excludes 0.
2. C6 has at least 1,000 development events.
3. C8 has excess > 0 in at least 6 of the 9 full development years.

C4, C5 and C7 rank the triggers that pass. If none passes, the result is
recorded and the trigger question is reopened. Nothing is tuned to make a
trigger pass.

### D-004 result (run 2026-11-16, `python -m research.p5_ml.s01_trigger_screen`)

**No trigger passed.** The evidence is in
`artifacts/p5_ml/s01_trigger_screen/summary.json`. The development data has
58,056 H1 bars, and the null mean move at 24 bars is −0.126 ATR, which is
the cost of the spread.

| ID | Events | Excess at 12 bars (95% CI) | Excess at 24 bars (95% CI) | Years positive at 24 bars | C3 | C6 | C8 |
|---|---:|---|---|---:|---|---|---|
| T1 fresh breakout | 1,539 | +0.031 (−0.16, +0.21) | +0.103 (−0.07, +0.28) | 6/9 | ✗ | ✓ | ✓ |
| T2 squeeze breakout | 2,204 | −0.094 | −0.063 | 5/9 | ✗ | ✓ | ✗ |
| T3 fade of 2σ | 5,838 | +0.100 (−0.03, +0.23) | +0.052 (−0.13, +0.22) | 4/9 | ✗ | ✓ | ✗ |
| T4 session-open break | 2,861 | −0.010 | +0.065 | 5/9 | ✗ | ✓ | ✗ |
| T5 CUSUM 2 ATR | 6,586 | −0.054 | +0.008 | 7/9 | ✗ | ✓ | ✓ |
| T6 all breakouts | 5,838 | −0.101 (−0.23, +0.03) | −0.029 | 5/9 | ✗ | ✓ | ✗ |

Two observations, not decisions:

- **Trend agreement.** In five of the six triggers, the trade in the
  direction of close vs SMA(100) did better than the trade against it. The
  order held in both halves of the development period. For T1 the 24-bar
  mean was +0.10 with the trend and −0.21 against it.
- **Spread.** Even an excess of +0.10 leaves the mean move after spread
  near 0, because the spread costs about 0.13 ATR on EURUSD H1.

Following the pass rule, the trigger question is reopened.

## D-005 Cross-pair replication, declared before running (2026-11-16)

This replication checks whether the EURUSD hints in D-004 hold on pairs
that played no part in forming them.

**Data**

- Pairs: GBP/USD, USD/JPY, AUD/USD, NZD/USD, USD/CAD and USD/CHF. The
  source is OANDA practice M15 bid and ask candles in
  `artifacts/oanda_profile5_<pair>/raw/`. The script records their file
  hashes.
- H1 bars are built from M15 bars that share a UTC hour: the first open,
  the highest high, the lowest low and the last close. An hour with at
  least one complete M15 bar is kept.
- Before any pair is used, the build is checked against native EUR/USD H1.
  At least 99% of bars must match on open, high, low and close to within
  1e-5.
- The D-003 cutoff (2024-05-02T13:00Z) applies to every pair. Data from
  the cutoff onward is not read.

**Triggers**

| ID | Definition | Status |
|---|---|---|
| T1 | Fresh breakout, as in D-004 | From D-004 |
| T3 | Fade of 2σ, as in D-004 | From D-004 |
| T6 | All breakouts, as in D-004 | Reference |
| T7 | T1 where sign(close − SMA(100)) equals the trade direction | New hypothesis, formed after seeing EURUSD |

Measurement is the same as in D-004: excess over the every-bar null,
spread included, in ATR(14) units.

**Replication pass**, judged per trigger. EURUSD is shown but does not
count toward the pass. The key holding time is 12 bars for T3 and 24 bars
for T1 and T7.

1. Pooled excess over the six pairs at the key holding time is above 0, and
   its 95% interval excludes 0. The interval comes from resampling calendar
   months jointly across all pairs.
2. The excess at the key holding time is above 0 in at least 4 of the 6
   pairs.
3. The pooled excess is above 0 at every holding time in that trigger's
   mechanism (D-004).

The parameters are not changed after this run.

### D-005 result (run 2026-11-16, `python -m research.p5_ml.s01_replication`)

**Build check:** H1 built from M15 matched native EUR/USD H1 on 100% of the
58,056 development bars, for both bid and ask.

**Only T3 replicated.** The evidence is in
`artifacts/p5_ml/s01_replication/summary.json`.

| ID | Pooled excess at the key holding time (95% CI) | Pairs positive | Replicates |
|---|---|---:|---|
| T1 fresh breakout (24 bars) | −0.022 (−0.114, +0.074) | 3/6 | no |
| T3 fade of 2σ (12 bars) | **+0.070 (+0.002, +0.136)** | **5/6** (USD/JPY −0.118) | **yes** |
| T6 all breakouts (24 bars) | −0.034 (−0.121, +0.050) | 1/6 | no |
| T7 fresh breakout with the trend (24 bars) | +0.008 (−0.105, +0.124) | 3/6 | no |

Caveats:

- T3's lower bound is only just above 0.
- T3 was one of six screened triggers.
- The null cost at 24 bars ranges from −0.13 to −0.20 ATR, depending on the
  pair, so T3's mean move after spread is still negative. A gate must find
  a subset that beats the spread.

## D-006 Strategy direction: fade the 2σ close-through (adopted 2026-11-16)

The owner adopted the fade idea, based on the D-004 and D-005 evidence. The
rebuilt P5 bets that an H1 close outside the Bollinger Band (20, 2σ)
reverts. The ML gate's job is to separate overshoots that revert from
moves that keep going.

The exact moment at which the gate is asked is chosen in D-007.

## D-007 Fade timing study, declared before running (2026-11-16)

**Data:** development data only (D-003 cutoff) for seven pairs: EUR/USD
plus the six D-005 pairs. H1 bars are built as in D-005.

**Common setup**

- An up-breakout bar is a P5 long trigger. The fade sells it. A
  down-breakout is handled the same way, with directions reversed.
- The "decision bar" is the bar at whose close the gate would be asked.
- The outcome unit is ATR(14) on the decision bar.
- The spread is paid. A limit order fills at its level when that side's
  price reaches it.
- Outcome horizons run from the entry bar, and the null is the same as in
  D-004.

**Timings**

| ID | Gate is asked at… | Entry |
|---|---|---|
| F0 | the breakout bar's close (this is T3) | next open |
| F1 | the first of the next 6 bars that closes back inside the band | next open |
| F2 | the first of the next 6 bars that closes against the breakout (close < open after an up-breakout) | next open |
| F3 | the breakout bar's close, only when it repeats a same-side breakout within the previous 24 bars | next open |
| F4 | the breakout bar's close, only when the close is beyond the band by more than 0.5 ATR | next open |
| F5 | the breakout bar's close | limit order 0.5 ATR beyond the breakout close, valid for 6 bars |

**Selection rule.** A timing is eligible if all of these hold:

1. The pooled excess at 12 bars over the seven pairs is above 0, and its
   95% interval excludes 0. The interval comes from resampling calendar
   months jointly across pairs.
2. The excess at 12 bars is above 0 in at least 5 of 7 pairs.
3. The pooled excess at 12 bars is above 0 in both halves of the
   development period.
4. There are at least 2,000 pooled events.

Among the eligible timings, the one with the highest pooled excess at 12
bars is chosen. A tie within 0.01 goes to the timing with more events. MAE
after 6 bars and the MFE/MAE ratio are also reported. If nothing is
eligible, F0 stays and the result is recorded.

Choosing the timing uses all seven pairs, so no development pair is left
for replication. The locked EUR/USD test set (D-003) remains the
confirmation.

### D-007 result (run 2026-11-16, `python -m research.p5_ml.s01_fade_timing`)

**Chosen timing: F3.** Fade a repeat breakout: an H1 close outside the
2σ band when a same-side breakout happened within the previous 24 bars. The
gate is asked at that bar's close, and the trade is entered at the next
open. The evidence is in `artifacts/p5_ml/s01_fade_timing/summary.json`.

| ID | Events | Excess at 12 bars (95% CI) | Pairs positive | Halves | Net R at 12 bars | MAE6 | Eligible |
|---|---:|---|---:|---|---:|---:|---|
| F3 repeat breakouts | 28,685 | **+0.100** (+0.023, +0.178) | 6/7 | +0.143 / +0.058 | −0.055 | 1.69 | ✓ chosen |
| F1 close back inside | 39,386 | +0.084 (+0.029, +0.140) | 6/7 | +0.104 / +0.064 | −0.071 | 1.49 | ✓ |
| F0 at breakout close | 39,820 | +0.074 (+0.004, +0.142) | 6/7 | +0.101 / +0.049 | −0.080 | 1.73 | ✓ |
| F2 counter candle | 39,348 | +0.071 (+0.013, +0.131) | 6/7 | +0.087 / +0.054 | −0.084 | 1.52 | ✓ |
| F5 limit 0.5 ATR | 28,380 | +0.058 (−0.028, +0.139) | 6/7 | +0.088 / +0.029 | −0.096 | 1.80 | ✗ CI |
| F4 > 0.5 ATR beyond band | 13,899 | +0.056 (−0.036, +0.146) | 5/7 | +0.087 / +0.024 | −0.098 | 1.86 | ✗ CI |

Points to carry forward:

- USD/JPY is negative for every timing.
- The edge is smaller in the second half for every timing.
- No timing is positive after spread on average, so the gate must find
  trades that clear the spread.
- F1 has the smallest early adverse move and the narrowest interval. It was
  not chosen because the rule ranks by excess.
- Combining F1 with F3 was not declared, so it was not tested.

## D-008 Final fade timing round, declared before running (2026-11-16)

After this round the gate timing is frozen. Any further context such as
session, volatility or trend becomes gate features, not trigger rules.

**Data**

- Development data only (D-003 cutoff), for the seven pairs of D-007.
- Every timeframe is built from M15 bid and ask by grouping UTC-aligned
  buckets of 30, 60, 120 or 240 minutes: the first open, the highest high,
  the lowest low and the last close. A bucket with at least one complete
  M15 bar is kept.
- EUR/USD is built the same way, since D-005 showed that M15-built H1
  equals native H1.

**Measurement**, in bars of each timeframe:

- The outcome unit is that timeframe's ATR(14) on the decision bar, so R is
  per unit of a stop sized in that timeframe's ATR.
- The key holding time is 12 bars, and 24 bars is also reported.
- MFE and MAE windows are 48 bars.
- "Repeat" means a same-side breakout within 24 bars.
- The spread is paid, and the null is every bar in both directions,
  entering at the next open.

**Step B, timeframe (uses F0, the simplest timing)**

- Candidates: M30, H1, H2 and H4.
- For each, report the pooled net R after spread at 12 bars, the excess
  over the null with its 95% interval, the number of pairs positive and
  the number of events.
- The chosen timeframe has the highest pooled net R at 12 bars among those
  that meet all of these:
  1. The excess interval excludes 0.
  2. The excess is above 0 in at least 5 of 7 pairs.
  3. There are at least 2,000 events.
- If none qualifies, H1 stays.

**Step A, C and D: timing variants on the chosen timeframe**

| ID | Variant |
|---|---|
| F1 | Close back inside the band within 6 bars |
| F2 | First counter candle within 6 bars |
| F3 | Repeat breakouts |
| F6 | F3, then a close back inside the band within 6 bars (combination D) |
| F7 | F3 with 2.5σ bands (extremity C) |
| F8 | F3 with 3σ bands (extremity C) |

The baseline is F0 on the same timeframe. Each variant is compared with F0
in a paired test: the difference in pooled excess at 12 bars, with calendar
months resampled jointly. The interval is 99.2% two-sided, which is a
Bonferroni correction for six comparisons.

**Decision rule**

- F0 stays unless a variant meets all of these:
  1. Its difference from F0 has an interval entirely above 0.
  2. Its excess is above 0 in at least 5 of 7 pairs.
  3. It has at least 2,000 events.
- If several variants qualify, the one with the highest excess at 12 bars
  is chosen.

**Step E, gate headroom.** This step is informational and does not affect
the choice. For F0 and for any chosen variant, it reports the mean
outcome at 12 bars by:

- session (00–07, 07–12, 12–17 and 17–24 UTC);
- ATR regime (tercile against the previous 500 bars);
- trend agreement (close vs SMA(100) in the fade direction);
- overshoot size (tercile of how far the close is beyond the band, in ATR).

For each split it records whether the best and worst buckets keep their
order in both halves (cut at 2019-09).

### D-008 result: timing frozen (run 2026-11-16, `python -m research.p5_ml.s01_fade_final_round`)

**Frozen gate timing: F0 on H1.**

- When an H1 bar opens inside the Bollinger Band (20, 2σ) and closes
  outside it, the gate is asked at that bar's close.
- If approved, the trade fades the breakout at the next H1 open.

This supersedes the F3 choice in D-007: in the paired test, no variant was
significantly better than F0. The evidence is in
`artifacts/p5_ml/s01_fade_final_round/summary.json`.

**Step B, timeframe (F0, 12 bars, R in each timeframe's ATR)**

| TF | Events | Net R after spread (95% CI) | Excess (95% CI) | Pairs positive | Qualifies |
|---|---:|---|---|---:|---|
| M30 | 80,556 | −0.142 (−0.189, −0.092) | +0.080 (+0.033, +0.130) | 6/7 | ✓ |
| **H1** | 39,778 | **−0.080** (−0.150, −0.012) | +0.075 (+0.005, +0.143) | 6/7 | ✓ chosen |
| H2 | 18,061 | −0.054 (−0.134, +0.027) | +0.057 (−0.023, +0.138) | 5/7 | ✗ CI |
| H4 | 9,518 | −0.046 (−0.160, +0.071) | +0.024 (−0.090, +0.141) | 5/7 | ✗ CI |

**Steps A, C and D (H1, paired with F0, 99.2% intervals)**

| ID | Excess | Difference vs F0 (99.2% CI) | Pairs positive |
|---|---:|---|---:|
| F1 | +0.085 | +0.010 (−0.032, +0.049) | 6/7 |
| F2 | +0.071 | −0.004 (−0.043, +0.034) | 6/7 |
| F3 | +0.100 | +0.025 (−0.008, +0.059) | 6/7 |
| F6 | +0.107 | +0.032 (−0.020, +0.085) | 6/7 |
| F7 | +0.055 | −0.020 (−0.093, +0.050) | 4/7 |
| F8 | −0.136 | −0.210 (−0.420, +0.007) | 2/7 |

None of the variants qualified, so F0 stays.

**Step E, gate headroom for F0** (excess at 12 bars by bucket):

| Split | Buckets | Order stable in both halves |
|---|---|---|
| Session (UTC) | 00–07 +0.01, 07–12 +0.04, 12–17 +0.10, 17–24 +0.14 | no |
| ATR regime | low +0.07, mid +0.05, high +0.10 | yes |
| Trend agreement | against +0.08, with +0.04 | no |
| Overshoot size | small +0.07, mid +0.10, large +0.05 | no |

Simple splits differ by only about 0.05–0.12 ATR, and only the ATR regime
holds in both halves. The gate's headroom from single splits is small. s03
must test whether combinations of features separate outcomes by more than
the spread.

From here on, changing the gate timing needs a change request.

## D-009 Post-trigger path study, declared before running (2026-11-16)

**Question:** after the frozen F0 trigger, what does price actually do?
Does it revert, keep trending, or chop? Is the edge decay consistent with
crowding? This study is descriptive only. It chooses no exit, label or
filter. Those come later, each with its own declaration.

**Data:** development data only (D-003 cutoff), seven pairs, H1 built from
M15 as in D-008. Trigger is F0. Entry is at the next H1 open at the
executable price: a fade long buys the ask, a fade short sells the bid.
The unit is ATR(14) at the decision bar. A trade is followed for 48 bars.

**1. Path taxonomy (primary).** Excursions use executable exit prices, so
they include the spread: a long exits on the bid and a short on the ask.
Barriers are +1.0 ATR in favour and −1.5 ATR against, with first passage
inside 48 bars. If both barriers are hit in the same bar, it counts as
against-first (conservative).

| Type | Definition |
|---|---|
| R, clean reversion | +1.0 hit first; the worst adverse excursion before that stays < 0.75 ATR |
| W, whipsaw reversion | +1.0 hit first, but only after the adverse excursion reached ≥ 0.75 ATR |
| C, continuation | −1.5 hit first |
| O, oscillation | neither barrier is hit within 48 bars |

For each type it reports: share, median bars to resolve, mean 48-bar MFE
and MAE, and mean R at the close of bar 48. For C, it also reports the
share that later recovers to entry, and the share that recovers to +1.0
ATR, within the 48 bars.

**2. Simple-exit map (descriptive).** Take-profit {0.5, 1.0, 1.5, 2.0} ×
stop {1.0, 1.5, 2.0, 3.0} ATR, with a time exit at bar 12, 24 or 48 at the
bar close. Each cell reports mean net R and hit rate. This is a map, not a
choice. Picking the best of the 48 cells is selection bias, so no exit is
chosen from it.

**3. Unsupervised check.** k-means on the 48-bar mid-price close path
(fade direction, ATR units, clipped to ±4). k is chosen from 3–6 by
silhouette score on a seeded 10,000-event sample (n_init 10, seed 42). The
clusters are compared with the taxonomy by crosstab and adjusted Rand
index (ARI). Agreement is described, not tested.

**4. Crowding test.** It uses mid prices, so changes in spreads over the
years do not confound it. Each year's every-bar mid null is subtracted.
The halves are cut at 2019-09, as in D-007 and D-008. Differences (late
minus early) get a 95% month-block bootstrap CI.

Crowding predicts that the reversion arrives sooner and smaller:

- (a) the 12-bar excess falls (difference CI below 0);
- (b) the 1-bar and 3-bar excess falls less than the 12-bar excess, so
  the per-event gap (h12 − h3) shrinks (difference CI below 0);
- (c) the median bars to the +1.0 ATR barrier among R and W events does
  not lengthen;
- (d) the mean 12-bar mid MFE falls.

**Crowding is "supported"** if (a) and (b) both hold.

**"Uniform decay"** applies if (a) holds and (b) does not. That means
every horizon fell alike, which fits a regime change or a weaker effect
better than faster competition.

**"No decay"** applies if (a) fails.

As context, it also reports per year: type shares, median ATR in price
units, and the share of events in each ATR-regime tercile.

**5. Per pair.** Type shares and the 12-bar mid excess for each pair,
including USD/JPY.

**Output:** `artifacts/p5_ml/s01_fade_paths/summary.json`. Run with
`python -m research.p5_ml.s01_fade_paths`.

### D-009 result (run 2026-11-16, `python -m research.p5_ml.s01_fade_paths`)

39,778 F0 events, the same set as D-008. Evidence:
`artifacts/p5_ml/s01_fade_paths/summary.json`.

**1. Taxonomy.** The random-entry row is an undeclared sanity check: the
same rules applied to every third valid bar, in both directions, 270,286
entries.

| Type | F0 share | Random share | Median bars | R at bar 48 |
|---|---:|---:|---:|---:|
| R clean reversion | 0.339 | 0.323 | 2 | +1.13 |
| W whipsaw reversion | 0.200 | 0.205 | 4 | +1.05 |
| C continuation | 0.461 | 0.471 | 3 | −1.49 |
| O oscillation | 0.000 | 0.000 | – | – |

- The path mix after the trigger is almost the same as after a random
  entry: the reversion-first share is only about 1 point higher.
- O is empty because ±1–1.5 ATR barriers are almost always hit within 48
  H1 bars. That design choice made the category degenerate.
- Trades resolve faster than random ones (2–3 bars against 4), so
  volatility right after a breakout runs above the ATR.
- 74% of C trades later recover to entry and 59% later reach +1 ATR, so
  a 1.5 ATR stop cuts many trades that would have recovered.

**2. Exit map.** All 48 cells are negative, from −0.130 to −0.180 R. Wider
stops lose less. No simple bracket exit makes F0 profitable.

**3. k-means.** Silhouette scores were k=3 0.337, k=4 0.281, k=5 0.257 and
k=6 0.244, so k=3 was chosen. The clusters are just down, flat and up,
with ARI 0.067 against the taxonomy. The paths form a continuum with no
discrete shapes.

**4. Crowding: "no decay"** (rule (a) fails).

| Test | Early | Late | Difference (95% CI) |
|---|---:|---:|---|
| (a) 12-bar mid excess | +0.10 | +0.05 | −0.055 (−0.197, +0.088) |
| (b) gap h12 − h3 | +0.08 | +0.03 | −0.046 (−0.146, +0.062) |
| (c) median bars to +1 ATR | 3 | 2 | −1 (−1, 0) |
| (d) 12-bar mid MFE | 2.13 | 2.09 | −0.04 (−0.13, +0.04) |

The yearly 12-bar excess moves without a trend: +0.12, +0.25, +0.12,
0.00, +0.01, −0.08, +0.04, +0.12 and +0.02 for 2015–2023, then +0.31 for
part of 2024. The earlier halving is within noise.

**Edge shape.** On mid prices the excess is +0.00 at 1 bar, +0.02 at 3
bars and +0.075 at 12 bars. The edge is a slow drift of about 0.006 ATR
per bar, under noise of about 1 ATR per bar. It is not a quick snap-back.

**5. Per pair.** Type shares are 0.32–0.35 R, 0.19–0.22 W and 0.45–0.47 C
for every pair, USD/JPY included. USD/JPY fails on the size of the move
(mid excess −0.12), not on how often it reverts.

**Implications for later steps.**

- A label built on barriers 1 ATR wide is close to a coin flip around the
  random rate.
- Any gate has to find conditions where the drift is many times larger
  than the average. s03 must show this before modelling.
- The exit study needs wider or time-based exits, because tight brackets
  mostly harvest noise.

## D-010 s03 stop test: can a gate select profitable fades? Declared before running (2026-11-16)

**Question:** do the features known at the F0 decision bar pick out a
subset of fades that is profitable after the spread? This is a
feasibility test, not the final model. The model's settings are fixed in
advance and nothing is tuned. Feature engineering, labels and tuning get
their own pipeline steps later, and only if this test passes.

**Contamination note:** s01 has already looked at development-data splits
by session, ATR regime, trend and overshoot. The walk-forward design keeps
every prediction out of sample in time, but the feature *list* was chosen
by someone who had seen those splits. The held-out test period (D-003) is
still untouched. It is not used here.

**Events and target:** the 39,778 F0 events on H1, seven pairs, from
D-008/D-009.

- Primary target: the executable net R at the close of bar 12 (entry at
  the next open, exit at the close of bar 12, spread included, in ATR at
  the decision bar).
- Secondary target: the same at bar 24.
- The training target is clipped to ±5 R. Evaluation uses the unclipped
  values.

**Features (13, all known at the decision bar's close):**

1. hour (UTC) at the decision bar;
2. day of week;
3. ATR percentile among the previous 500 bars;
4. overshoot = distance of the close beyond the band, in ATR;
5. bandwidth = (upper − lower) / ATR;
6. bar range / ATR;
7. body / range of the breakout bar;
8. (close − SMA100) / ATR, signed in the fade direction;
9. SMA100 slope over 24 bars / ATR, signed in the fade direction;
10. breakout-direction return over the previous 24 bars / ATR;
11. bars since the previous same-side breakout, capped at 48;
12. spread at the decision bar's close / ATR;
13. RSI(14), signed in the fade direction as 50 − RSI for a fade short
    and RSI − 50 for a fade long.

Pair identity is not a feature.

**Walk-forward:** test folds are the calendar years 2017–2023 plus
2024-01-01 to 2024-05-02. Each fold trains on all events whose 24-bar
label window ends at least 72 hours before the fold starts, so labels are
purged with a 3-day embargo.

**Models (fixed):**

- G: `HistGradientBoostingRegressor(max_depth=3, learning_rate=0.05,
  max_iter=200, min_samples_leaf=200, l2_regularization=1.0,
  random_state=42)`.
- L: a ridge baseline on standardised features (alpha 1.0), with hour and
  day as one-hot.

**Selection:** in each fold, the threshold is the 80th percentile of the
model's predictions on its own training data. A test event is taken if
its prediction is at or above that threshold. The threshold therefore
comes from training data only.

**Null:** 20 runs of G where the training targets are shuffled within each
training fold, everything else unchanged. This gives the selection result
that can be expected with no learnable signal.

**Pass criteria (model G, 12-bar target, out-of-fold):**

- P1: the selected trades' mean net R is above 0, and its 95%
  month-block bootstrap CI excludes 0.
- P2: the selected mean net R is above the 95th percentile of the
  shuffled-label null.
- P3: the selected mean net R is positive in at least 5 of 7 pairs, and
  positive in both halves of the out-of-fold period (cut at 2019-09).
- P4: the Spearman correlation of out-of-fold predictions with outcomes
  is above 0, with a month-block CI that excludes 0.

**Verdict:**

- All four pass: **gate viable**. Proceed with the full pipeline.
- P2 and P4 pass, but P1 or P3 fails: **signal, but below cost**. The
  features rank trades, but the selected trades still don't clear the
  spread. Next comes cost reduction (session or spread filter, timeframe)
  rather than more modelling.
- P2 or P4 fails: **no learnable signal**. Stop gating this trigger.

**Also reported:** the number of selected trades and their share; the
realised net R by prediction quintile; the same metrics for L and for the
24-bar target; per-pair and per-year results; and the permutation
importance of G on the out-of-fold data (pooled across folds). The
importance is descriptive only.

**Output:** `artifacts/p5_ml/s03_stop_test/summary.json`. Run with
`python -m research.p5_ml.s03_stop_test`.

### D-010 result (run 2026-11-16, `python -m research.p5_ml.s03_stop_test`)

**Verdict: no learnable signal.** P1–P4 all fail. Evidence:
`artifacts/p5_ml/s03_stop_test/summary.json`.

There are 31,432 out-of-fold events (2017-01 to 2024-05), and the
unselected mean is −0.112 R at 12 bars.

| Model | Selected | Selected mean R (95% CI) | Spearman (95% CI) |
|---|---:|---|---|
| G h12 (primary) | 6,050 (19%) | −0.103 (−0.247, +0.045) | +0.017 (−0.005, +0.039) |
| L h12 | 6,031 | −0.147 (−0.266, −0.034) | −0.004 |
| G h24 | 6,010 | −0.193 (−0.365, −0.021) | +0.004 |
| L h24 | 6,207 | −0.137 (−0.320, +0.049) | −0.009 |

Checks against the criteria:

- P1 fails: the selected mean is negative.
- P2 fails: in the shuffled-label null, the selected mean's 95th
  percentile was −0.057 and G's −0.103 sits inside that distribution.
- P3 fails: the selection is positive only for USD/CHF, and the halves
  are +0.08 and −0.19.
- P4 fails: G's correlation is above the null's 95th percentile (+0.004),
  but its CI includes 0.

**Prediction quintiles (G h12):** −0.21, −0.11, −0.04, −0.11, −0.09. The
model can only spot the worst fifth. The top three features by permutation
importance are spread/ATR, range/ATR and ATR percentile. These describe
the cost relative to volatility, not the direction of the move. None of
the quintiles is close to positive.

**Conclusion (revised in CR-013):** an ad-hoc set of 13 H1 features, run
through two fixed models, found no detectable signal at the F0 timing.
That is the whole claim. It does **not** show that a gate cannot work:

- the features were chosen by judgment, without the s02 data inventory,
  s03 EDA or s04 feature design the pipeline requires;
- they left out most of the original P5 design (H4 MACD, ADX/DI and
  trend, and volume);
- the test's power was never checked.

The "stop gating" rule in D-010 is withdrawn. This run is a premature
modelling check, not the pipeline's s03, and it does not count as
evidence for or against the gate. The rebuild resumes at s02.

## D-011 EUR/USD new-data screen (s02 → s03 EDA), declared before running (2026-11-16)

**Purpose:** decide cheaply whether new data deserves a download for all
pairs. EUR/USD first. This is a screen, deliberately lenient: it can rule
a family *in* for confirmation on the other six pairs, but on one pair it
cannot rule a family out with confidence (power is about |ρ| ≥ 0.035).

**Events:** F0 on EUR/USD H1 (built from M15 as in D-008), development
data only, about 5,800 events. The books family only has data from
2017-06.

**Outcomes:**

- Primary, for screening information content: the **mid-price** move in
  the fade direction at 12 bars, in ATR. It is cost-free, so it measures
  signal rather than execution.
- Also reported: 3 and 24 bars, and the executable net R at 12 bars.
- Execution parity (filling one poll interval late, from M1) is left to
  s04 labels.

**Baseline features (for redundancy only):** the 13 features from D-010.

**Families and features.** t is the decision bar's close and b the
breakout direction. A feature that is "signed by b" is positive when it
supports the breakout continuing.

*A. Calendar* (`calendar_clean.csv.gz`, USD and EUR, timed rows only):

- A1: a high-impact release inside the breakout bar [t−1h, t). Binary.
- A2: log(1 + hours since the last high-impact release), capped at 72.
- A3: log(1 + hours to the next high-impact release), capped at 72. Uses
  the schedule only.
- A4: the signed surprise in the bar. Each release's surprise is
  z = (actual − forecast) / σ, where σ is the standard deviation of that
  event's *earlier* surprises (at least 8 needed). It is mapped to the
  EUR/USD direction using the usual effect and the currency, summed over
  the bar, signed by b, and winsorised at ±5.
- A5: |A4| before signing.
- A6: a Fed or ECB rate decision within ±24 hours of t. Binary, using the
  schedule.

*B. Books* (EUR/USD hourly summaries). The snapshot used is the latest one
at or before t − 60 min, and must be at most 2 hours old:

- B1: b × (retail long share − 0.5), from the position book.
- B2: b × (change in long share over 24 hours).
- B3, stop fuel: b × (buy stops above − sell stops below) / their sum,
  near price, from the order book.
- B4, limit wall: b × (sell limits above − buy limits below) / their sum,
  near price, from the order book.
- B5, trapped traders: b × (shorts underwater below − longs underwater
  above) / their sum, near price, from the position book.

**EDA per feature, by these rules:**

- coverage, dtype, moments, quantiles and the share of robust-z values
  above 5;
- transformation:
  - binary: none;
  - durations: log1p;
  - heavy-tailed (|skew| > 1 or excess kurtosis > 5): winsorise at the
    1st and 99th percentiles, then apply a signed log if |skew| is still
    above 1;
  - drifting (two-sample KS statistic between the halves > 0.1): add a
    causal rolling percentile rank (the previous 2,000 snapshots) and
    report both versions;
- redundancy: Spearman correlations with the baseline, and VIF on the
  standardised transformed features (complete cases). A VIF above 5 is
  flagged.
- signal:
  - Spearman correlation with the primary outcome, with a 95%
    month-block CI;
  - outcome by quintile;
  - the same in each half (2019-09 for calendar features, the median
    event date for books);
  - for binary features, the mean difference with a CI.

**Promotion rule (lenient).** A feature is *promising* if all three hold:

- the sign is the same in both halves;
- |ρ| ≥ 0.02, or for a binary feature |difference| ≥ 0.10 ATR;
- VIF < 5.

A family is promoted to confirmation on the other six pairs if at least
one of its features is promising. With 11 features, about one may pass by
chance. The confirmation on six other pairs is the real test.

**Output:** `artifacts/p5_ml/s03_eurusd_screen/`. Run with
`python -m research.p5_ml.s03_eurusd_screen`.

### D-011 result (run 2026-11-16, `python -m research.p5_ml.s03_eurusd_screen`)

**Both families are promoted to confirmation on the other six pairs.**

There are 5,838 EUR/USD F0 development events; books cover 4,312 of them.
Evidence: `artifacts/p5_ml/s03_eurusd_screen/summary.json` and the
event-level features in `eurusd_events_features.csv.gz`.

**Shape and transformation**

- A4 and A5 are very heavy-tailed (excess kurtosis 56 and 112), and B2 is
  heavy-tailed (29). They were winsorised at the 1st and 99th percentiles,
  plus a signed log for A4 and A5.
- The books drift between halves (KS 0.10–0.30). Rolling-rank versions
  were added; they changed no conclusion.

**Redundancy**

- Every new feature has VIF < 3 against the baseline, so each adds
  information the price features don't have.
- The baseline itself is collinear: sma_dist and rsi_signed have
  ρ = 0.70 and VIF 6.4 and 8.3. s04 must resolve this.

**Signal** (outcome: mid-price fade move at 12 bars, in ATR)

| Feature | Effect | 95% CI | Halves | VIF | Promising |
|---|---:|---|---|---:|---|
| A1 news in breakout bar (11.5% of events) | −0.229 ATR (+0.127 → −0.102) | (−0.469, +0.014) | −0.287, −0.165 | 2.9 | ✓ |
| A3 hours to next release | ρ +0.028 | (−0.008, +0.063) | +0.024, +0.029 | 1.1 | ✓ |
| A4 signed surprise | ρ +0.033 | (+0.010, +0.056) | +0.042, +0.023 | 1.7 | ✓ |
| B2 crowd change over 24h | ρ −0.040 | (−0.077, −0.002) | −0.055, −0.007 | 1.1 | ✓ |
| B4 limit wall | ρ −0.034 | (−0.067, −0.000) | −0.059, −0.007 | 1.2 | ✓ |
| A2, A5, A6, B1, B3, B5 | – | – | – | – | ✗ |

**Event detail for A1:**

- Without news (5,166 events), the 12-bar mid move is +0.127 and the net
  R is **−0.006**.
- With news (672 events), the mid move is −0.102 and the net R is
  −0.205.
- Among news bars with a numeric surprise:
  - a surprise in the breakout's direction gives a fade of +0.27
    (n = 309);
  - a breakout *against* the surprise gives −0.53 (n = 164, noisy).

**Interpretation and caveats:**

- News-driven breakouts tend to continue. Breakouts without news tend to
  revert, and on EUR/USD they almost cover the spread.
- This is one pair, and 5 of 11 features passed a lenient rule, so some
  passes may be chance.
- B2 and B4 have signs opposite to the naive story, and need the other
  pairs before any interpretation.
- Confirmation on the other six pairs is required.
  - The calendar needs no download: the archive covers all currencies.
  - The books need a download for six pairs. The downloader's `events`
    mode (snapshots at decision times and 24 hours before) is far cheaper
    than the full hourly history.

## D-012 Calendar confirmation on six other pairs, declared before running (2026-11-17)

**Calendar data repair (s02, before any outcome was read):** official
release times were added for:

- CAD jobs, CPI, retail sales and GDP (08:30 Toronto);
- AUD jobs and CPI (11:30 Sydney);
- NZD jobs (10:45 Auckland);
- the SNB decision (09:30 Zurich);
- GBP flash PMIs (09:30 London);
- the BoC rate, which takes the time of the BoC statement.

Releases whose time changed during the period (RBNZ, UK GDP and CPI) and
BoJ decisions stay date-only. Timed share of high-impact development
events: AUD 99.8%, USD 98.1%, CHF 96.4%, GBP 95.6%, CAD 92.7%, EUR 87.0%,
NZD 83.5%, JPY 76.8%. The missing timings can only dilute A1 toward zero.
EUR and USD entries are unchanged, so D-011 still stands.

**Pairs:** GBP/USD, USD/JPY, AUD/USD, NZD/USD, USD/CAD and USD/CHF.
EUR/USD is excluded, because it was used to select these features.

**Features:** A1, A3 and A4 exactly as in D-011, using the high-impact
events of the pair's two currencies. For A4, the base currency's surprise
direction is +1 and the quote currency's is −1. The transformations are
the D-011 ones, refitted on these pairs' data: log1p for A3, and for A4
winsorisation at the 1st and 99th percentiles plus a signed log.

**Outcome:** the mid-price fade move at 12 bars, in ATR, from
development F0 events.

**A feature is confirmed if all three hold:**

1. the pooled effect over the six pairs has the same sign as on EUR/USD,
   and its month-block bootstrap CI excludes 0 at **98.3%** (Bonferroni
   correction for three features);
2. the same sign in at least 4 of the 6 pairs;
3. the same sign in both halves (cut at 2019-09).

**Also reported:**

- for A1, the per-pair means and the executable net R at 12 bars with
  and without news;
- whether the result holds when USD events are excluded, which tests
  that one currency's calendar isn't the whole story.

**Output:** `artifacts/p5_ml/s03_calendar_confirm/summary.json`. Run with
`python -m research.p5_ml.s03_calendar_confirm`.

### D-012 result (run 2026-11-17, `python -m research.p5_ml.s03_calendar_confirm`)

**No calendar feature is confirmed.** There are 33,940 F0 development
events on six pairs. Evidence:
`artifacts/p5_ml/s03_calendar_confirm/summary.json`.

| Feature | EUR/USD (D-011) | Six-pair pooled (98.3% CI) | Pairs with EUR/USD sign | Halves | Confirmed |
|---|---:|---|---:|---|---|
| A1 news in bar | −0.229 | −0.039 (−0.190, +0.114) | 3/6 | +0.034, −0.137 | ✗ |
| A3 hours to next release | +0.028 | +0.004 (−0.023, +0.031) | 4/6 | +0.005, +0.004 | ✗ (CI) |
| A4 signed surprise | +0.033 | +0.009 (−0.008, +0.026) | **6/6** | +0.009, +0.009 | ✗ (CI) |

- **A1:** the EUR/USD news effect does not generalise. USD/CHF shows it
  (−0.23), but USD/JPY, NZD/USD and USD/CAD show the opposite or nothing.
  The pooled net R12 is −0.089 without news and −0.094 with news. The
  EUR/USD result was most likely chance, or specific to EUR/USD, as the
  multiple-testing caveat in D-011 warned.
- **A4:** the sign agrees in all six pairs and both halves, but the
  effect is about a quarter of EUR/USD's and is not significant. It could
  be a real but tiny effect, far below the roughly 0.03–0.04 needed to
  cover costs.
- The results don't change when USD events are excluded.

**Conclusion:** the calendar family is not a gate feature for the F0
fade. The calendar data and the repair stay available. The D-011 book
promotions (B2, B4) came from the same lenient screen, so they must be
expected to be fragile too.

## Note (2026-11-17): feasibility count for semantic central-bank news

Script: `python -m research.p5_ml.s03_cb_count`. Output:
`artifacts/p5_ml/s03_cb_count/summary.json`. It reads counts only, no
outcomes.

The count is of F0 development events (7 pairs, 39,778) with a
central-bank communication of either currency in the window [t − w, t).

| Window | Rate decisions only | Any communication (decisions, pressers, minutes, speeches) |
|---|---:|---:|
| In the breakout bar | 448 | 2,346 (5.9%) |
| Within 4 h | 922 | 5,764 (14.5%) |
| Within 24 h | 2,367 | 17,919 |

**Power.** The outcome has σ ≈ 3.2 ATR (mid, 12 bars). For a balanced
agree/disagree split, the smallest difference detectable at 95% with 80%
power is about 17.9/√n ATR:

- decisions in the bar: 0.85;
- decisions within 4 h: 0.59;
- any communication in the bar: 0.37;
- any communication within 4 h: 0.24;
- within 24 h: 0.13.

Costs are about 0.15–0.20 ATR.

**Conclusion:** testing rate decisions alone can't detect any realistic
effect. A test is feasible only if it scores all communications,
including speeches, within about 4 hours, which is about 14% of trades.

## D-013 Intrabar breakout (stop entry at the band), declared before running (2026-11-17)

**Question:** is the F0 close-through simply too late? Would entering *as
the band breaks*, inside the bar, catch a continuation?

**Mechanism:** stop orders cluster beyond visible levels. When the level
breaks, those orders are forced to execute, and they push price further.

**Data:** M15 bid/ask for 7 pairs, development data only.

**Levels:**

- Bollinger(20, 2σ) of the bid closes of the 20 *completed* H1 bars, so
  the level is known when the hour opens.
- H1 ATR(14) of completed bars is the unit.

**Entry:**

- In each H1 bar that opens inside the bands, a buy stop sits at the
  upper band and a sell stop at the lower band.
- The first M15 bar that touches a level triggers it: bid high ≥ upper
  band, or bid low ≤ lower band. If both are touched in the same M15 bar,
  the hour is skipped. If both are touched in one hour, only the first
  counts.
- Fill: long = max(level, that M15 bid open) + that bar's open spread;
  short = min(level, bid open). So a gap fills at the open, not at the
  level.
- Sensitivity: an extra 0.05 ATR of slippage.

**Outcome:**

- R in the breakout direction at the close of the M15 bar 4h × hours
  after the trigger bar, for horizons of 1, 3, 6 and 12 hours. A long
  exits on the bid, a short on the ask.
- **Primary: net R at 3 hours.**
- Null: every M15 bar inside a valid hour, entering at the open in both
  directions, with the same horizons. Excess = trigger mean − null.

**"Too late" decomposition:** for triggers whose H1 bar closed beyond
the level, report the mid move in the breakout direction from fill to
the H1 close, and from the H1 close to +3 hours. Report the same for
triggers whose bar closed back inside the bands.

**Pass:**

- pooled net R at 3 hours > 0, with the 95% month-block CI above 0;
- positive in at least 5 of 7 pairs;
- positive in both halves (cut at 2019-09).

**Output:** `artifacts/p5_ml/s01_intrabar_breakout/`. Run with
`python -m research.p5_ml.s01_intrabar_breakout`.

## D-014 Daily time-series trend following, declared before running (2026-11-17)

**Question:** at a horizon where the spread is small relative to the
move, does a simple trend signal carry direction?

**Mechanism:** slow-moving participants (central bank policy cycles, and
hedgers and institutions with fixed rebalancing mandates) let
information spread into FX prices gradually.

**Data:** OANDA D1 bid/ask (`oanda_universe_d1`) for all 32 G10 pairs.

- Primary period: decisions from 2015-01 that are held to a month-end no
  later than 2024-04-30, inside the D-003 development window.
- Secondary replication period: 2005-01 to 2014-12, reported separately.

**Signal:** at each month's last D1 close, take the sign of the bid-close
return over L trading days.

- **Primary L = 63** (3 months).
- L = 21, 126 and 252 are also reported. None is chosen from them.

**Trade:**

- Enter at the next D1 open: ask if long, bid if short. Exit at the
  following month's last D1 close: bid if long, ask if short.
- The D1 open and close sit at the 17:00 New York rollover, when
  spreads are widest, so the cost is pessimistic.
- Unit R = return / (σ of daily mid returns over the previous 63 days ×
  √days held).
- Null: both directions every month. Excess = signal mean − null.

**Pass (primary L = 63, primary period):**

- pooled mean net R per pair-month > 0, with the 95% month-block CI
  above 0 (every pair in a month resampled together);
- positive in at least 20 of 32 pairs;
- positive in both halves (cut at 2019-09).

**Also reported:** the monthly equal-weight portfolio's annualised
Sharpe ratio, as context.

**Known omission:** financing (the overnight interest differential) is
not included, because OANDA has no historical financing data. A pass
must be followed by a financing check before it means anything.

**Output:** `artifacts/p5_ml/s01_d1_trend/`. Run with
`python -m research.p5_ml.s01_d1_trend`.

### D-013 result (run 2026-11-17, `python -m research.p5_ml.s01_intrabar_breakout`)

**Fail.** There are 68,633 intrabar triggers on 7 pairs (from about
350,000 eligible hours). Evidence:
`artifacts/p5_ml/s01_intrabar_breakout/summary.json`.

| Horizon | 1 h | 3 h (primary) | 6 h | 12 h |
|---|---:|---:|---:|---:|
| Net R | −0.129 | **−0.139** (CI −0.161, −0.119) | −0.148 | −0.168 |
| Excess over null | +0.014 (+0.002, +0.025) | +0.004 | −0.006 | −0.024 |

- Net R is negative in all 7 pairs and both halves. Extra slippage of
  0.05 ATR makes it worse.
- **"Too late" decomposition:** at the touch, 49% of triggers go on to
  close beyond the band, moving +0.60 ATR from fill to close. The other
  51% close back inside, moving −0.52.
- After the close, beyond-band bars drift −0.04 over 3 hours and
  back-inside bars +0.00.
- So the touch is a coin flip. The F0 close-through only *looks* like
  the end of a move because it selects, after the fact, the half that
  happened to finish beyond the band. Entering earlier gains no
  information. Entry timing is not the obstacle; the band event carries
  no direction at any point.

### D-014 result (run 2026-11-17, `python -m research.p5_ml.s01_d1_trend`)

**Fail.** In the primary period the trend signal is *significantly
negative*. Evidence: `artifacts/p5_ml/s01_d1_trend/summary.json`.

| Lookback | 2015–2024 net R (95% CI) | Excess | Pairs positive | Sharpe | 2005–2014 net R (95% CI) | Excess |
|---|---|---:|---:|---:|---|---:|
| 21 | −0.098 (−0.169, −0.027) | −0.040 | 5/32 | −0.85 | −0.014 (−0.085, +0.058) | +0.024 |
| **63** | **−0.130 (−0.206, −0.051)** | −0.073 | 4/32 | −1.10 | +0.006 (−0.064, +0.084) | +0.043 |
| 126 | −0.097 (−0.162, −0.032) | −0.040 | 7/32 | −0.92 | +0.005 (−0.074, +0.085) | +0.043 |
| 252 | −0.064 (−0.142, +0.013) | −0.007 | 7/32 | −0.52 | −0.006 (−0.079, +0.068) | +0.032 |

- Cost at the rollover (the null) is −0.058 R per pair-month in
  2015–2024. But the *excess* is negative too, so cost is not the
  reason: FX months that followed a trend tended to reverse in
  2015–2024.
- 2005–2014 is flat to slightly positive and not significant.
- Simple monthly trend following has not worked in G10 FX since 2015,
  before financing. This fits the documented weakening of FX momentum
  after about 2010.

## D-015 Final fair test of the P5 trigger, declared before running (2026-11-17)

**Question:** with the original P5 features properly cleaned, can a gate
on the F0 trigger reach the predictive power needed to cover costs?

**Verdict rule, fixed now:**

- **Pass:** continue the full pipeline (s04 labels, s05–s08, and the
  held-out test once).
- **Fail:** retire the H1 band close-through trigger. The framework moves
  to the trigger comparison with relative-edge features.

**Stages (each reported before the next starts):**

1. **s04a feature recipe and EDA (this step). No outcomes are read.**
2. **s04b walk-forward test.** Its exact pass criteria are declared
   before it runs. It will include a shuffled-label null and a
   **positive control**: a synthetic signal planted at break-even
   strength (ρ ≈ 0.035) must be detected.

**Source definitions** (from `production/strategies/trend_following_engine.py`
and the MQL5 snapshot code):

- MACD(10, 21, 7): EMA fast and slow lines, SMA signal line.
- ADX(14) and ATR(14), MT5 style.
- RSI(14) and Bollinger(20, 2).
- Parity note: the MT5 snapshot fields `ema_50` and `ema_100` are
  **SMA(50) and SMA(100)** (`MODE_SMA`). The recipe uses SMAs.
- H4 bars are built from M15 in OANDA's default alignment (4-hour
  buckets from 17:00 New York), which is what live P5 requests.
- Only the last H4 bar *completed* by the decision close t is used.

**Cleaned recipe.** b = the breakout direction (+1 up). Every directional
feature is signed by b, so one model serves both sides.

| # | Original | Problem | Cleaned feature |
|---|---|---|---|
| 1 | H4_MACD_Norm | unsigned | b·MACD_H4/ATR_H4 |
| 2 | H4_Hist_Norm | unsigned | b·hist_H4/ATR_H4 |
| 3 | H4_Hist_Velocity = hist0/hist1 | blows up near 0 | b·(hist_k − hist_k−1)/ATR_H4 |
| 4 | MTF_Trend_H4 ("EMA50") | actually SMA50 | b·(close_H4 − SMA50_H4)/ATR_H4 |
| 5 | Flow_Alignment | – | b·sign(close_H4 − SMA25_H4) |
| 6 | H4_Price_Change | unsigned | b·(close_k − close_k−3)/ATR_H4 |
| 7 | H4_ADX_Main = ADX/RSI; H1_Trend_Brake = ATR×ADX | odd ratio; mixed units | ADX_H4 |
| 8 | H4_DI_Diff = (DI+−DI−)/ADX | blows up at low ADX | b·(DI+ − DI−)/(DI+ + DI−) |
| 9 | H4_DI_Floor, H4_DI_Cap | Cap = 1 − Floor once normalised | min(DI+, DI−)/(DI+ + DI−) |
| 10 | H4_Trend_Persistence | – | log(1 + consecutive H4 bars with ADX > 25 and the DI aligned with b) |
| 11 | MTF_Spatial_Deviation (bps of "EMA100") | price-scaled; actually SMA100 | b·(close_H1 − SMA100_H4)/ATR_H4 |
| 12 | H1_Hist_Velocity = hist_t/hist_t−3 | blows up near 0 | b·(hist_t − hist_t−3)/ATR_H1 |
| 13 | H1_Vol_Change = v_t/v_t−2 | heavy-tailed ratio | log(v_t / v_t−2) |
| 14 | H1_Trend_Start = mean ATR × mean volume | mixed units | log(3-bar mean volume / median volume of the previous 100 bars) |
| 15 | H1_Candle_Change = H1 range / H4 range | ratio | log(H1 range / H4 range) |
| 16 | H1_ATR, H4_ATR | raw price levels | log(ATR_H1 / ATR_H4) |
| 17 | H1_IBB_Breach (price) | price units | breach of the bar's high or low beyond the band in direction b, / ATR_H1 |
| 18 | H1_IBB_Breach2 | price units | the same for the previous bar |
| 19 | H1_RSI_Raw | unsigned | b·(RSI_H1 − 50)/50 |
| 20 | Dist_MA_ZScore | unsigned | b·(close − mean of the previous 20 closes) / their std (ddof 1) |
| 21 | H1_Spatiotemporal_Efficiency | – | Kaufman efficiency ratio over 10 bars |
| 22 | H1_Momentum_Acceleration | – | b·((RSI_t − RSI_t−3) − (RSI_t−3 − RSI_t−6)) |
| 23 | *(added)* | a volatility regime was lost with raw ATR | ATR_H1 percentile among the previous 500 bars |
| – | MTF_Elasticity | asymmetric bug: RSI /100 against 100 − RSI; an interaction of #7 and #19 | dropped; trees can learn the interaction |

**s04a EDA (target-free):**

- per feature: coverage, moments, quantiles and the share of robust-z
  values above 5;
- transformations by the D-011 rules;
- drift: KS between halves (2019-09) and the worst pair against the
  pooled data;
- Spearman correlation matrix, VIF, and the clusters with |ρ| ≥ 0.7.
  Pairs with |ρ| ≥ 0.9 are near duplicates, and only one of each is kept.
  Otherwise all features are kept, because trees tolerate collinearity.
  The collinearity is reported so importances are not over-read.

**Output:** `artifacts/p5_ml/s04_p5_features/`. Run with
`python -m research.p5_ml.s04_p5_features`.

### D-015 s04a result (run 2026-11-17, `python -m research.p5_ml.s04_p5_features`; target-free)

There are 39,777 F0 development events. That is one USD/JPY event fewer
than D-008, because that event had no complete H4 history. Evidence:
`artifacts/p5_ml/s04_p5_features/summary.json`. The kept features are in
`features.csv.gz`.

- **Cleaning removed the original blow-ups.** With bounded differences
  and ATR normalisation in place of ratios and price units, 19 of 23
  features have a fine shape as they are.
- Four needed transforms:
  - `dist_ma_z` had excess kurtosis 49.5, and 3.4% of values beyond a
    robust z of 5;
  - `h1_breach` had kurtosis 7.3;
  - `h4_adx` and `h4_trend_persistence` were skewed.

  All four were winsorised at the 1st and 99th percentiles, plus a
  signed log where still skewed.
- **No drift over time:** the KS statistic between halves is ≤ 0.04 for
  every feature.
- **Drift across pairs is mild.** The worst cases are NZD/USD relative
  volume (0.17) and its H1/H4 ATR ratio (0.10), because NZD tick volume
  differs.
- **Collinearity: the original P5 has fewer independent ideas than
  features.**
  - **The H4 trend cluster:** `h4_macd_atr`, `h4_trend_sma50`,
    `flow_alignment` and `dev_sma100_h4`, with ρ 0.72–0.95. MACD/ATR and
    SMA50 distance are near duplicates (ρ 0.954), so `h4_macd_atr` is
    dropped.
  - **The breakout-stretch cluster:** `h1_breach` and `dist_ma_z`
    (ρ 0.70).
- After the drop, the maximum VIF is 8.5. The highest are
  `h1_rsi_signed` 8.5, `h4_trend_sma50` 7.8 and `h4_ret3` 6.7. All 22
  are kept for the tree model, but importances within those clusters must
  not be read individually.

## D-015 s04b Walk-forward verdict test, declared before running (2026-11-17)

**Features:** the 22 kept cleaned P5 features (s04a). Secondary: the same
22 plus the 13 D-010 features, reported without selection.

**Labels:**

- **Primary:** the fade's executable net R at the close of bar 12, as
  in D-010, in ATR(14) H1 at the decision bar. Entry is at the next H1
  open. The 1–5 minute live fill delay is not modelled yet, the same as
  D-010. The training target is clipped to ±5.
- **Secondary:** the original P5 label in the breakout direction. It is
  1 if take-profit at +2.0 ATR is hit before stop-loss at −1.5 ATR
  within 48 bars, otherwise 0. Bid/ask paths are used, and a same-bar
  hit counts as the stop. Realised R: +2.0, −1.5, or the close of bar 48
  on timeout. The model is a classifier, scored by AUC and by the mean
  realised R of selected trades.

**Walk-forward:** the D-010 folds (test years 2017–2023 and
2024-01-01 to 2024-05-02). Training labels must end at least 72 hours
before the fold starts: 24 bars for the primary label, 48 for the
secondary.

**Models (fixed, no tuning):**

- G: the D-010 HistGradientBoosting regressor, or the classifier with
  the same settings for the secondary label.
- L: ridge on standardised features.

**Selection:** the top 20% by prediction, with the threshold set as the
80th percentile of the training-fold predictions.

**Null:** 20 shuffled-label runs of G on the primary label.

**Positive control:** a feature s ~ N(0, 1) is drawn independently
(seed 42) and added to the inputs. The label becomes y + λ·s, with λ
calibrated so that Spearman(s, y + λ·s) ≈ 0.035 on all development
events, which is break-even strength. G is run on that.

- The control is **detected** if its out-of-fold Spearman CI excludes 0
  *and* its selected mean R is higher than without the planted signal.

**Criteria (G, primary label, out-of-fold):** P1–P4 as in D-010.

- P1: the selected mean net R is above 0, and its 95% month-block CI
  excludes 0.
- P2: the selected mean is above the null's 95th percentile.
- P3: positive in at least 5 of 7 pairs, and positive in both halves.
- P4: the Spearman CI excludes 0.
- **P5: the positive control is detected.**

**Verdict:**

| Result | Verdict |
|---|---|
| P1–P5 all pass | **P5 trigger alive.** Continue the full pipeline |
| P5 passes and any of P1–P4 fails | **Trigger retired**, per D-015. If P2 and P4 pass, the note records that the features carry signal below cost |
| P5 fails | **Inconclusive** (underpowered). Increase power, for example with the 2005–2014 history, before any verdict |

**Output:** `artifacts/p5_ml/s04b_walk_forward/summary.json`. Run with
`OMP_NUM_THREADS=2 python -m research.p5_ml.s04b_walk_forward`.

### D-015 s04b result (run 2026-11-17, `python -m research.p5_ml.s04b_walk_forward`)

**Verdict: the P5 trigger is retired.** P1–P4 fail and P5 (the positive
control) passes. There are 39,777 events, of which 31,432 are
out-of-fold. Evidence: `artifacts/p5_ml/s04b_walk_forward/summary.json`.

| Model | Selected mean net R (95% CI) | Spearman (95% CI) | Notes |
|---|---|---|---|
| All out-of-fold trades, ungated | −0.112 | – | – |
| **G, 22 cleaned P5 features** | **−0.131** (−0.275, +0.017) | +0.009 (−0.010, +0.028) | halves −0.05 / −0.17; positive in 2 of 7 pairs |
| L, ridge | −0.124 (−0.241, −0.005) | +0.000 | – |
| G, 22 + the 13 D-010 features | −0.178 (−0.302, −0.028) | +0.006 | – |
| G, original label (TP 2 / SL 1.5, 48 bars) | −0.161 realised R | AUC **0.505** | base rate 37.2%, against a break-even of 42.9% |
| Shuffled-label null, 95th percentile | −0.076 | +0.003 | – |

- **The positive control was detected.**
  - λ = 0.074 was planted at ρ 0.035, and the out-of-fold Spearman was
    +0.019 (+0.003, +0.034).
  - The selected mean was −0.114, above the real run's −0.131.
  - So the test can see a break-even-strength signal, and the failure
    is not a power problem.
- **Caveat on the control:** the model recovered only about half the
  planted strength, and even then the selected trades stayed negative.
  The *practical* bar for a profitable gate on this trigger is therefore
  higher than ρ ≈ 0.035, probably about 0.06 or more. The real features
  reach 0.009.
- Only the bottom quintile stands out (−0.23); the others range from
  −0.04 to −0.13. As in D-010, the features only spot the worst trades.
- The original P5 label is also unpredictable (AUC 0.505). Its base win
  rate of 37% is below the 42.9% needed for TP 2 / SL 1.5, which is why
  the old P5 model could not have worked.

**Per D-015, the H1 Bollinger close-through trigger is retired.** The
rebuild's tooling carries over to the next step, the trigger comparison
with relative-edge features: the split guard, the declare-then-test log,
the calendar repair, the cleaned feature recipe, the walk-forward
harness and the positive control.

## D-016 (declared 2026-11-18): trigger comparison (s04c)

**Question:** which trigger gives the ML gate the most usable information
after cost? A trigger no longer needs an edge of its own. Its job is to
sample moments whose outcome the gate can predict.

**Candidates.** All use 7 pairs, M15 bid/ask, development data only and
out-of-fold 2017-01 to 2024-05-02. Each trigger has an event sign b.

| | Trigger | Decision time t | b |
|---|---|---|---|
| T0 | every H1 close at UTC hour ≡ 0 (mod 4) | H1 close | 0 (none) |
| T1 | H1 close through the Bollinger(20, 2) band from inside (F0) | H1 close | breakout side |
| T2 | first M15 bar of an H1 bar touching the previous H1 band (open inside) | that M15 close | touch side |
| T3 | H4 close through the H4 Bollinger(20, 2) band from inside (NY-aligned H4) | H4 close | breakout side |
| T4 | first M15 touch of the previous NY-day (17:00 NY) high or low, once per side per day | that M15 close | touch side |
| T5 | first H1 close at or after a high-impact release for either currency (time quality stated/imputed/scheduled) | H1 close | sign of that bar's bid return (0 skipped) |

**Both sides.** Every event yields a long (d = +1) and a short (d = −1)
candidate, and the gate chooses. This makes all triggers comparable: the
mean candidate net R is then pure cost.

**Label, the same for all.** Net R over 12 hours:
- entry at the M15 open at t (ask for a long, bid for a short);
- exit at the M15 close at t + 12 h (bid for a long, ask for a short), at
  most 2 h stale, otherwise the candidate is dropped;
- divided by H1 ATR(14) at the last H1 bar completed by t;
- label end t + 12 h, used for the purge.

**Features, fixed across triggers.** All are signed by d where
directional and computed at the last H1 bar completed by t, and the last
NY-aligned H4 bar completed by t:
- the 22 cleaned P5 features (s04a recipe, generalised from the breakout
  sign to d);
- 10 generic context features: hour, dow, spread_atr, bandwidth,
  band_pos, ret24, sma_dist, sma_slope, body_ratio, range_atr;
- calendar A1–A4, with A4 signed by d;
- `with_event` = d·b, and `ev_stretch` = d·(price − trigger level)/ATR
  (NaN for T0).

*Deviation from the plan:* the D-010 features `overshoot` and
`since_last` are F0-specific, so they are replaced by `ev_stretch` and
the generic set.

**Models.**
- G, primary: HistGradientBoosting with the D-010 parameters, trained on
  the label clipped to ±5.
- L, secondary: median-impute, quantile-normal transform (fitted inside
  each fold), then ridge.
- The walk-forward, purge and 72 h embargo are as in D-010 and D-015,
  with top-20% selection using the training threshold.

**Per-trigger measures (G, out-of-fold).**
- Achieved ρ: the Spearman correlation between prediction and net R.
- Required ρ: ρ_req = −mean(y) / (1.4 · sd(y)), the ρ at which top-20%
  selection breaks even.
- Headroom: ρ / ρ_req.
- A 20-run shuffled-label null.
- A positive control: a per-event N(0, 1) signal s, added to the label as
  λ·d·s and given to the model as d·s, with λ set so that the planted ρ
  equals that trigger's ρ_req.

**Criteria for a trigger to advance (all must hold):**
- C1: the ρ CI excludes 0 at the Bonferroni level for 6 triggers (99.17%
  month-block CI).
- C2: headroom ≥ 1.
- C3: the selected mean net R is above the null's 95th percentile.
- C4: ρ > 0 in at least 5 of 7 pairs, and in both halves (split at
  2019-09).
- C5: the positive control is detected (95% ρ CI excludes 0). If C5
  fails, the trigger is *inconclusive*, not failed.

**Diagnostic reading (declared):**
- If T0's ρ is about 0 (CI includes 0), the features carry no 12 h
  information anywhere. The next step is new data (relative edge), not
  another trigger.
- If T0 shows ρ > 0 but no trigger advances, the signal exists but is
  below cost.

**Order:** T0 runs first, at most 2 processes. The other triggers run
next whatever T0 shows, since the comparison is declared in full here.
Retraining cadence (D-017) is tested only on a trigger that advances.

**Output:** `artifacts/p5_ml/s04c_triggers/<T>/summary.json` and
`compare.json`. Run with
`OMP_NUM_THREADS=2 python -m research.p5_ml.s04c_trigger_compare T0`.

### D-016 result (run 2026-11-18, `python -m research.p5_ml.s04c_trigger_compare`)

**No trigger advances.** T0's ρ CI includes 0. *Scope (revised
2026-11-18):* this means that **these 36 features, with a fixed 12 h
exit**, carry too little information to cover cost. It does **not** show
that OHLCV or indicators carry no information. The ρ of 0.01–0.02 is
real but below the 12 h hurdle, and ρ_req falls with the horizon
(σ grows with √h). The fixed set reaches at most half the ρ needed at
any trigger.
Evidence: `artifacts/p5_ml/s04c_triggers/<T>/summary.json` and
`compare.json`.

| T | Events | Cost (R) | ρ_req | ρ (G) | 99.17% CI | Headroom | Selected | Null p95 | Ridge ρ | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| T1 F0 band close | 34,984 | 0.165 | 0.040 | +0.020 | (−0.006, +0.047) | 0.49 | −0.083 | −0.122 | +0.021 | fails (C1, C2) |
| T4 prev-day high/low | 14,911 | 0.167 | 0.037 | +0.018 | (−0.009, +0.048) | 0.48 | −0.110 | −0.116 | +0.003 | fails (C1, C2) |
| T2 intrabar touch | 69,911 | 0.162 | 0.037 | +0.012 | (−0.004, +0.027) | 0.33 | −0.147 | −0.130 | +0.009 | fails (C1–C3) |
| **T0 every 4th H1** | 92,328 | 0.133 | 0.033 | **+0.010** | (−0.007, +0.025) | 0.29 | −0.099 | −0.103 | −0.005 | fails (C1, C2) |
| T5 post-release | 12,851 | 0.128 | 0.034 | +0.006 | (−0.033, +0.046) | 0.17 | −0.090 | −0.085 | +0.029 | inconclusive (positive control missed) |
| T3 H4 close-through | 8,161 | 0.167 | 0.048 | −0.007 | (−0.037, +0.025) | −0.13 | −0.229 | −0.115 | −0.006 | inconclusive (positive control missed) |

- **Power.** The positive control (planted at each trigger's ρ_req) was
  detected for T0, T1, T2 and T4. For T5 and T3 the trigger fires too
  rarely to see a break-even signal. Their point estimates (0.006 and
  −0.007) give no reason to expect more data to rescue them.
- **T1's ρ is mostly side choice.** Within a side, ρ is 0.008 (with the
  event) and 0.006 (against it). The fade side loses less (−0.126 vs
  −0.204), which is the D-009 tilt.
- **T4 is the only trigger with within-side ranking** (0.020 and
  0.015). It is decaying: halves 0.036 → 0.006, and ridge finds nothing.
- **T5 ridge ρ is +0.029** and its selected mean is about 0, while G is
  0.006. This is a secondary model on an underpowered trigger, so it is
  **not a result**. It is noted as a lead for the semantic-news work.
- Ordinary bars (T0) cost the least (0.133 R), because they include
  quiet hours. Event triggers cost about 0.165 R, since they fire in
  wider-ATR, wider-spread moments, and need more ρ.
- Run deviation: for T0, `ev_stretch` is a constant 0 instead of NaN,
  because an all-NaN column crashes the tree binner. The information is
  the same.

**Consequence (declared in D-016):** D-017 (retraining cadence) is not
run, since no trigger advances. The next lever is new information, the
relative edge: semantic scoring of central-bank and news text, and
order-book data (EUR/USD B2/B4 first). This needs its own declaration.
The best carrier triggers for a new feature family are T1 and T4
(highest headroom, with power). T0 is the clean baseline for whether a
new family adds information anywhere.

## D-017 (declared 2026-11-18): exhaustive trigger mining (s04d)

**Question:** across a broad, pre-listed catalogue of OHLCV, indicator,
level, session, calendar and cross-pair triggers, and 4 horizons, which
configurations are worth confirming? A configuration qualifies if it
either has a raw edge after cost, or gives the gate enough information
(headroom).

**Catalogue (fixed before the run).** All triggers are decided on H1
closes. H4 and D1 triggers (NY-aligned) fire at the H1 close that ends
the higher-timeframe bar. Each event has a sign b.

- **Per timeframe (H1, H4, D1), 53 triggers each:**
  - Bollinger close-through from inside: n ∈ {10, 20, 50},
    k ∈ {1.5, 2, 2.5, 3} (12)
  - Donchian first close beyond the prior N-bar high/low,
    N ∈ {10, 20, 55, 100} (4)
  - Keltner (EMA20 ± m·ATR) close-through, m ∈ {1.5, 2, 3} (3)
  - RSI with length ∈ {7, 14} and levels ∈ {20/80, 30/70}, in two
    modes: entering the extreme and leaving it (8)
  - MACD (10, 21, 7 SMA-signal) and (12, 26, 9 EMA-signal) crosses of
    the signal line and of zero (4)
  - Close crossing SMA n ∈ {20, 50, 100, 200} (4)
  - EMA crosses (5/20, 10/50, 20/100, 50/200) (4)
  - Stochastic (14, 3) %K/%D cross inside an extreme (1)
  - Squeeze release: Bollinger(20, 2) bandwidth below its 250-bar
    10th/20th percentile within the last 5 bars, then a close-through (2)
  - Range expansion: range > k·ATR(14) with k ∈ {1.5, 2, 3}, and
    b = bar direction (3)
  - Inside-bar break and NR7 break (2)
  - Engulfing, pin bar (wick ≥ 2/3 of range and range ≥ 0.5 ATR, with
    b against the wick) and outside bar (3)
  - N consecutive closes in one direction, N ∈ {3, 5, 7} (3)
- **H1-only levels and time (13):**
  - first H1 close through the previous NY-day high/low, and through
    the previous week's;
  - a big-figure crossing;
  - an Asian-range (00–07 UTC) breakout during 07–12 UTC;
  - the direction of the London-open, NY-open, London-fix (15–16 UTC)
    and Tokyo (00–01 UTC) bars;
  - the week-open gap;
  - month-end 16:00 UTC, with b = the sign of the month-to-date return;
  - the first H1 close after a high-impact release (b = that bar's
    sign);
  - 2 h before a high-impact release (b = the sign of the 24 h return).
- **Cross-pair (3):**
  - the USD factor (the USD-signed mean ATR-scaled 24 h return of the 7
    pairs) crossing z = ±2;
  - the pair's residual from that factor crossing z = ±2;
  - breadth, where at least 4 pairs close through Bollinger(20, 2) in
    the same USD direction in the same hour.
- That gives about 175 triggers × horizons {4, 12, 24, 48} h × sides
  {with b, against b}, about 1,400 raw configurations.

**Label:** as in D-016. Entry at the M15 open at t, exit at the M15
close at t + h (at most 2 h stale), net of bid/ask, in H1 ATR units. A
higher-timeframe event whose entry bar does not exist (a weekend) is
dropped.

**Tier 1, discovery (2015-01 to 2019-12 only; nothing after 2019 is
read).**
- *Raw edge:*
  - the mean net R per configuration, pooled over 7 pairs;
  - a month-block bootstrap with 1,000 shared resamples;
  - **a Romano–Wolf single-step max-t across all configurations**,
    with family-wise error 5%.
- *Gate proxy:*
  - both-side candidates, the D-016 features (without `ev_stretch`)
    plus `with_event`;
  - HistGradientBoosting (D-010 parameters), trained on events with
    label end ≤ 2018-01-01 − 72 h, tested on 2018–2019;
  - headroom proxy = ρ_test / ρ_req,test;
  - configurations with fewer than 2,000 training or 1,000 test
    candidates are not ranked.
- T0 (every 4th H1 close) is included as the reference row.

**Selection for tier 2 (mechanical, declared):**
- the top 12 (trigger, horizon) pairs by headroom proxy, with at most 2
  horizons per trigger;
- plus every raw configuration significant under Romano–Wolf (mean > 0).

**Tier 2, confirmation (2020-01 to 2024-05-02 out-of-fold; never seen by
tier 1).**
- The D-016 harness, with walk-forward folds 2020, 2021, 2022, 2023 and
  2024-01..2024-05-02, expanding training from 2015, purge and a 72 h
  embargo.
- A 20-run shuffled null, and a positive control planted at ρ_req.
- Criteria C1–C5 as in D-016, with the C1 Bonferroni correction over
  the number of tier-2 configurations.
- A raw-edge configuration must also show net R > 0 over 2020–2024 with
  a 95% block CI above 0, in at least 5 of 7 pairs.

**Interpretation, declared:** tier 1 only *nominates*. Its rankings
are expected to be inflated by selection, so any claim rests on tier 2.
If nothing confirms, the combined result covers a broad catalogue, not
only the P5 band trigger.

**Compute:** 2 processes with 2 threads each. Run with
`python -m research.p5_ml.s04d_trigger_mine mine <k> 2`, then `merge`,
then `confirm`.

**D-017 run deviation (2026-11-18, before any outcome was read):** the
horizon h is measured in **trading hours**. The exit is the close of the
4h-th M15 bar after entry, with the weekend skipped, and must fall within
h + 52 clock hours. The declared clock-time exit (at most 2 h stale)
would have dropped 39% of 48 h and 19% of 24 h labels, mostly Thursday
and Friday entries, which is a non-random loss. The label end used for
the purge is the actual exit time. Note also that `bb10_3.0` cannot
fire: with a 10-bar population SD, a close can be at most about 2.85 SD
from the mean. It is dropped by the 200-event minimum.

### D-017 result (run 2026-11-18, `python -m research.p5_ml.s04d_trigger_mine`)

**Nothing is confirmed. All 12 tier-2 configurations are inconclusive
(underpowered).** Evidence: `artifacts/p5_ml/s04d_trigger_mine/`, which
holds `tier1.csv`, `tier2_selection.json` and `tier2/*.json`.

**Tier 1 (2015–2019):**
- **Raw edge: none.** With 1,254 configurations, the Romano–Wolf
  critical t is 3.81. The best is H4_bb50_3.0, 24 h, with the event
  (+0.40 R, t 2.38, n 511).
- **Gate proxy:** 13% of rows have headroom ≥ 1. The top 12 are almost
  all 48 h, with headroom 1.9–3.3. T0 is at 0.30–0.55.

**Tier 2 (2020–2024-05, out-of-fold):**

| Config | Proxy headroom | ρ | ρ_req | Headroom | Pairs ρ > 0 | Halves |
|---|---|---|---|---|---|---|
| H4_donch100 48 h | 2.22 | **+0.051** | 0.018 | 2.78 | 5/7 | +0.10 / −0.00 |
| H1_macd12_zero 24 h | 1.97 | **+0.020** | 0.025 | 0.81 | **6/7** | **+0.015 / +0.027** |
| H4_bb10_2.0 48 h | 2.12 | +0.015 | 0.019 | 0.81 | 4/7 | +0.06 / −0.03 |
| H1_bigfigure 48 h | 2.64 | +0.008 | 0.017 | 0.48 | 4/7 | +0.03 / −0.01 |
| 8 others (H4_macd10_zero, H1_inside_break, H1_rsi7_30_leave, H1_kelt2.0, H1_kelt3.0, H1_rsi7_20_enter, H4_outside, H1_donch10) | 1.9–3.3 | −0.036 to −0.001 | 0.015–0.022 | < 0 | – | – |

- **The tier-1 rankings did not replicate.** 8 of 12 have ρ ≤ 0 on
  unseen data. Single-fold headrooms of 2–3 were mostly winner's curse.
- **The positive control failed for every configuration.** At 24–48 h,
  ρ_req halves (σ grows with √h), but overlapping labels and fewer
  independent months widen the ρ CI to about ±0.05. A break-even signal
  (ρ ≈ 0.017) **cannot be detected** with 7 pairs × 4.3 years.
- This is the **horizon trade-off**: a long hold lowers the bar, but it
  also lowers the power to confirm that the bar is cleared. Confirming
  ρ ≈ 0.017 needs a CI about 4× narrower, so roughly ≥ 4× more
  independent data.
- **Leads, not results:**
  - H1_macd12_zero 24 h is the most *consistent* (6/7 pairs, both
    halves positive, headroom 0.81).
  - H4_donch100 48 h has the largest ρ but is unstable (halves
    0.10 → 0.00; USD/JPY −0.16; n 3,490).

**Consequence:** the bottleneck at the horizons where the hurdle is
reachable is **sample size**, not the catalogue. The next step is to
increase power with the same kind of data: more G10 pairs (M15 bid/ask)
and longer history (back to about 2005). The 24–48 h leads should then
be re-tested under a new declaration, not by re-reading these results.

## D-018 (declared 2026-11-18): power-up re-test of the D-017 shortlist (s04e)

**Question:** with about 6× more independent data of the same kind, do
any of the 12 D-017 tier-2 configurations clear the cost hurdle?

**Data (OHLCV bid/ask M15 only):**
- **7 majors**, 2007-01 to 2024-05-02, joining `oanda_history/*_m15_2005_2014`
  with the core `oanda_profile5*` files at 2015-01-01.
- **8 liquid crosses** (new download, same read-only downloader):
  EUR_JPY, GBP_JPY, EUR_GBP, AUD_JPY, EUR_CHF, EUR_AUD, EUR_CAD,
  AUD_NZD, over 2005 to 2026-09-05. Only rows before TEST_START are
  read.
- The start is 2007, because the calendar features (A1–A4) begin then.
- Known caveat (s02): 2005–2009 spreads look fixed or rounded. Those
  years are **training only** (see below), and the spread audit is
  reported before any outcome is read.

**Shortlist (frozen; the D-017 tier-2 picks, not re-selected):**
- H4_macd10_zero 48 h, H1_inside_break 48 h, H1_rsi7_30_leave 48 h,
  H1_bigfigure 48 h, H1_kelt2.0 48 h, H1_kelt3.0 48 h, H4_donch100 48 h,
  H4_bb10_2.0 48 h, H1_rsi7_20_enter 48 h, H1_macd12_zero 24 h,
  H4_outside 48 h, H1_donch10 48 h.
- REF_T0_every4h at 24 h and 48 h as reference rows, not tested.
- The trigger, label (trading-hour exit) and feature code are unchanged
  from s04d. The cross-pair X_ triggers are not on the list.

**Scoring sample, chosen to avoid reusing D-017's selection data:**
- The walk-forward uses expanding training from 2007 and yearly test
  folds 2010 … 2023, then 2024-01..2024-05-02, with purge by the actual
  exit time and a 72 h embargo.
- **Primary scored rows:** majors in 2010–2014 and 2020–2024-05, and
  crosses in 2010–2024-05.
- The majors' 2015–2019 rows (D-017 tier 1) are **trained on but never
  scored**.
- Secondary: all out-of-fold rows, descriptive only.

**Criteria (G, primary scored rows):**
- C1: the ρ CI excludes 0 at Bonferroni over 12 (a 99.58% month-block
  CI).
- C2: headroom ρ / ρ_req ≥ 1.
- C3: the selected top-20% mean net R is above the 95th percentile of a
  20-run shuffled null.
- C4: ρ > 0 in at least 10 of 15 pairs, and in both halves (split at
  the median month of the scored rows).
- C5: a positive control planted at ρ_req is detected (95% CI above
  0). Otherwise the configuration is *inconclusive*.
- A configuration **advances** to the label/feature stage only if
  C1–C5 all pass.

**Interpretation, declared:**
- If the positive control is now detected and nothing advances, the
  24–48 h gate idea is falsified for this feature set.
- If something advances, the next steps are feature engineering
  (step 2) and a test of how the gate is used (step 3) on that trigger.

**Run:** `python -m research.fx_lab.download_history <cross jobs>`, then
`OMP_NUM_THREADS=2 python -m research.p5_ml.s04e_powered_retest <k> 2`
and `report`.

**D-018 run deviations (2026-11-18).** The first run is **void** and has
been deleted unread beyond these diagnostics. Its outcome sd was 10–29
ATR, where about 5 was expected.

1. **OANDA weekend filler candles.** The 2011 history (January to
   October) has flat, volume-1 M15 bars from Friday night to Sunday, in
   all 15 pairs: about 1,000 H1 hours per pair. Fourteen flat hours push
   ATR(14) to about 0, so R explodes (up to about 10¹⁵). Fix
   (target-free): drop M15 bars that are flat, have volume ≤ 1, and fall
   between Friday 21:00 and Sunday 21:00 UTC. After the fix, the 48 h
   label sd is 4.2–5.9 in every pair except EUR_CHF. The pre-run audit
   checked gaps but not filler bars, so this is added to the s02
   checklist.
2. **EUR_CHF SNB floor.** EUR_CHF is excluded from 2011-09-06 to
   2015-02-16 (the peg, plus one month after its removal). ATR in a
   pegged market is about 0, so ATR-scaled labels are meaningless. The
   January 2015 removal gave R up to 2,698. This is chosen on market
   structure, not on outcomes. USD_CHF's SNB move (R up to 164) is kept
   as a real unpegged shock.

Everything else is unchanged from the declaration.

### D-018 result (clean run 2026-11-18, `python -m research.p5_ml.s04e_powered_retest`)

**Nothing advances, but the test now has power, and the picture is
clearer.** The positive control was detected in 9 of 12 configurations,
against 0 of 12 in D-017. Evidence: `artifacts/p5_ml/s04e_powered_retest/`
(`configs/*.json`, `compare.json`, `audit.json`).

| Config | Scored | Cost (R) | ρ_req | ρ | 99.58% CI | Headroom | Pairs ρ > 0 | Top-quintile R | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| H4_macd10_zero 48 h | 22,534 | 0.186 | 0.026 | +0.020 | (−0.009, +0.045) | 0.78 | 10/15 | +0.007 | fails |
| H1_kelt2.0 48 h | 140,844 | 0.151 | 0.020 | +0.015 | (−0.008, +0.040) | 0.76 | 11/15 | −0.059 | fails |
| H1_rsi7_30_leave 48 h | 179,216 | 0.166 | 0.023 | +0.014 | (−0.003, +0.029) | 0.62 | 11/15 | −0.080 | fails |
| H1_macd12_zero 24 h | 74,696 | 0.167 | 0.031 | +0.016 | **(+0.003, +0.029)** | 0.49 | 11/15 | −0.107 | fails (C2, C3) |
| H1_rsi7_20_enter 48 h | 64,918 | 0.153 | 0.020 | +0.010 | (−0.008, +0.031) | 0.49 | 10/15 | −0.101 | inconclusive |
| H4_bb10_2.0 48 h | 47,970 | 0.162 | 0.023 | +0.011 | (−0.010, +0.036) | 0.49 | 9/15 | −0.026 | fails |
| H1_donch10 48 h | 234,514 | 0.164 | 0.021 | +0.009 | (−0.004, +0.025) | 0.42 | 11/15 | −0.129 | fails |
| H1_bigfigure 48 h | 193,990 | 0.142 | 0.020 | +0.008 | (−0.008, +0.026) | 0.40 | 9/15 | −0.128 | fails |
| H4_donch100 48 h | 18,614 | 0.159 | 0.023 | +0.008 | (−0.032, +0.051) | 0.33 | 8/15 | −0.121 | inconclusive |
| H1_inside_break 48 h | 97,236 | 0.169 | 0.023 | +0.005 | (−0.015, +0.022) | 0.20 | 8/15 | −0.154 | fails |
| H4_outside 48 h | 76,906 | 0.174 | 0.023 | +0.004 | (−0.012, +0.020) | 0.17 | 8/15 | −0.184 | fails |
| H1_kelt3.0 48 h | 43,488 | 0.140 | 0.019 | +0.003 | (−0.030, +0.035) | 0.15 | 9/15 | −0.107 | inconclusive |
| *ref* T0 every 4 h, 24 h | 551,574 | 0.149 | 0.029 | **+0.023** | **(+0.011, +0.034)** | **0.79** | **14/15** | −0.066 | reference |
| *ref* T0 every 4 h, 48 h | 548,906 | 0.149 | 0.020 | +0.001 | (−0.013, +0.017) | 0.07 | 6/15 | −0.172 | reference |

**What this establishes:**
1. **The OHLCV and indicator features do carry real, stable
   information.** All 12 shortlisted configurations have ρ > 0. The
   every-bar reference at 24 h reaches ρ +0.023 (99.58% CI
   +0.011 to +0.034), positive in **14 of 15 pairs** and in both halves.
   The quintiles rise steadily (−0.29 → −0.07). Earlier
   "no-information" readings came from too little data (7 pairs ×
   4–9 years).
2. **It is about 50–80% of what the spread requires.** No configuration
   reaches headroom 1. The best top quintiles are about −0.07 to +0.01
   R against a cost of about 0.15–0.19 R. The gap is about 0.05–0.10 R
   per trade.
3. **Longer holds did not help.** At 48 h ρ_req falls to about 0.020,
   but ρ falls faster (T0: 0.023 at 24 h, 0.001 at 48 h). The
   information is mostly a ≤ 24 h effect, so the D-017 "48 h" tier-1
   ranking was largely noise.
4. **The shortlisted triggers add nothing over ordinary bars.** No
   trigger beats T0 at 24 h on ρ, consistency or headroom.

**Consequence.** The task is to close a gap of about 1.3–2× at a 24 h
horizon. The candidate levers are:
- (a) more information per trade (s04 feature engineering for the 24 h
  label);
- (b) lower cost per trade, since ρ_req ∝ cost: for example, trading
  only low-spread hours, or a passive or limit entry. This needs a fill
  model, because of adverse selection;
- (c) a gate that also chooses *not* to trade when expected cost is
  high.

Each needs its own declaration.

## D-019 (declared 2026-11-18): feature engineering for the 24 h label (s04f)

**Question:** can new features built from the same data (OHLCV bid/ask,
calendar) close the gap from headroom 0.79 to ≥ 1 on the strongest
carrier?

**Carrier and label (fixed):** every 4th H1 close (T0), both sides, a 24
trading-hour net R label, on 15 pairs over 2007 to 2024-05-02. Data
cleaning, folds and scored rows are as in D-018.

**Candidate families.** All are causal at decision time t, computed from
bars completed by t. "Signed" means multiplied by the trade side d.

| Family | Features | Mechanism |
|---|---|---|
| **F1 D1 context** | `d1_atr_ratio` (log H1/D1 ATR), `d1_range_pos`* (position in the 20-day range), `d1_trend`* ((close − D1 SMA20)/D1 ATR), `d1_ret5`*, `d1_ret20`*, `d1_hl_age`* (days since the 20 d low minus days since the 20 d high, /20), `d1_rsi`* | slower trend and range location that H1/H4 features miss |
| **F2 currency strength** | `cs_lpo24`*, `cs_lpo120`* (base − quote strength from the other 14 pairs, ATR-scaled 24 h / 120 h returns), `cs_resid24`* (own 24 h return − cs_lpo24), `cs_disp24` (dispersion of the 8 currency strengths) | currency-level flow, less used than single-pair indicators |
| **F3 volatility regime** | `rv_ratio` (log 24 h / 20 d realised vol), `vov` (vol of daily realised vol, 20 d), `ret_skew120`*, `bw_pct` (Bollinger width percentile over 250 bars), `vr24` (log variance ratio, 4 h vs 1 h, over 96 bars), `er72` (efficiency ratio over 72 bars) | trending vs mean-reverting regime |
| **F4 momentum ladder** | `r1`*, `r4`*, `r12`*, `r72`*, `r120`* (ATR-scaled; `ret24` already exists) | multi-horizon momentum and reversal |
| **F5 session and calendar time** | `dom`, `days_to_month_end`, `asian_range_atr`, `asian_pos`* (after 07 UTC), `prevday_pos`* (position in the previous NY-day range), `session_ret`* (return since 07 UTC) | intraday structure and flow timing |
| **F6 cost and liquidity** | `spread_rel` (log entry spread / 30-day median at the same hour), `vol_trend` (log 24 h / 20 d tick volume) | the gate can avoid expensive or thin moments |

\* signed by d

**Stage 1, s04f-EDA (target-free; no outcome is read).** This is run and
reported first. Its output is the kept list, decided by the following
mechanical rules.
- Coverage, skew and kurtosis, with the s04a transform rule: winsorise
  1/99 and apply a signed log if |skew| > 1 or kurtosis > 5.
- Drift: KS between halves, and the worst pair against the rest. Flag
  KS > 0.1.
- Spearman correlation with the 36 baseline features and among the new
  ones. A new feature with |ρ| ≥ 0.9 to a baseline feature is dropped,
  so the baseline stays intact. Among new near-duplicates (|ρ| ≥ 0.9),
  the higher-VIF member is dropped.
- Clusters at |ρ| ≥ 0.7 are reported, and VIF is computed on the kept
  set.

**Stage 2, s04f-test (declared now, run only after the stage 1 review).**
- G (D-010 parameters) on the baseline 36, against the baseline plus
  each family (6 models), against the baseline plus all kept features.
- The D-018 walk-forward and scored rows.
- **Incremental criterion:** Δρ = ρ(model) − ρ(baseline), on the same
  rows, with a paired month-block bootstrap CI. A family *adds* if the
  Δρ CI is above 0 at Bonferroni over 7.
- **Advance criterion** (for the all-kept model, or the best single
  family if all-kept does not add): headroom ≥ 1 *and* D-018's C1–C5
  (Bonferroni over 7, a 20-run null, a positive control at ρ_req,
  ρ > 0 in at least 10 of 15 pairs, and both halves).
- If something advances, the next steps are s05/s06 (partition and
  training choices), then tuning. If nothing advances, cost reduction
  (lever b) is next.

### D-019 stage 1 result: s04f EDA (target-free, run 2026-11-18)

- 401,409 T0 decisions over 15 pairs, 2007 to 2024-05, seen from the
  d = +1 side. Evidence: `artifacts/p5_ml/s04f_features/eda.json`.
- **Causality check:** a rebuild truncated at 2016-06-15 09:00 matches
  the full build on every feature row before the cut. The only
  difference is `spread_rel` on the final row, which is the live entry
  quote at t (as in the baseline `spread_atr`).
- **Coverage:** ≥ 98.6%, except the Asian-session features (79%;
  defined only from 06 UTC).
- **Transforms (s04a rule):**
  - winsorise and signed log: `vov` and `spread_rel`;
  - winsorise only: `cs_disp24`, `ret_skew120`, `asian_range_atr`,
    `prevday_pos` (kurtosis 1.1×10⁵ on holiday-short D1 bars) and
    `asian_pos`.
- **Drift (KS > 0.1 → causal per-pair rolling rank over 2,000
  decisions):**
  - `d1_atr_ratio`: 0.21 → 0.027;
  - `spread_rel`: 0.11 → 0.037.
- **Dropped by the mechanical rules (8):**
  - near-duplicates of baseline features (|ρ| ≥ 0.9): `d1_trend`
    (dev_sma100_h4, 0.98), `d1_range_pos` (0.95), `r120` (sma_slope,
    0.95), `r72` (sma_dist, 0.93), `d1_ret5` (h4_trend_sma50, 0.91);
  - near-duplicates among the new features: `dom` (days_to_month_end,
    −1.00), `asian_pos` (session_ret, 0.92);
  - an exact linear identity: `cs_resid24` = ret24 − cs_lpo24 (VIF = ∞;
    the pairwise rule cannot catch it).
- **Kept (22):**
  - d1_atr_ratio, d1_ret20, d1_hl_age, d1_rsi;
  - cs_lpo24, cs_lpo120, cs_disp24;
  - rv_ratio, vov, ret_skew120, bw_pct, vr24, er72;
  - r1, r4, r12;
  - days_to_month_end, asian_range_atr, prevday_pos, session_ret;
  - spread_rel, vol_trend.
- **VIF of the kept new features** (with the baseline): max 13.4 (r4,
  r12, which cluster with band_pos), then d1_rsi 10.0. The overall max
  of 49.9 sits inside the baseline H4 trend cluster (s04a).
- **Reported clusters (|ρ| ≥ 0.7):**
  - D1 trend: d1_ret20, d1_rsi, d1_hl_age;
  - short momentum: r4, r12, session_ret, prevday_pos, with
    band_pos/dist_ma_z;
  - cs_lpo24 ~ ret24 (0.86) and cs_lpo120 ~ sma_slope (0.82). The
    currency-strength features are largely the pair's own trend seen
    through the other pairs. Whether they add *independent* information
    is exactly what stage 2's Δρ tests.

Families in stage 2: F1 4, F2 3, F3 6, F4 3, F5 4, F6 2 kept features.

### D-019 stage 2 result (run 2026-11-18, `python -m research.p5_ml.s04f_test`)

**No family adds information at the declared level, so nothing
advances.** Under the declared logic the null and the positive control
are not run, since there is no advance model. Evidence:
`artifacts/p5_ml/s04f_test/compare.json` and `verdict.json`.

There are 802,818 candidates; the scored rows are as in D-018. Cost is
0.149 R and ρ_req 0.0286.

| Model | ρ (99.64% CI) | Headroom | Δρ vs base (99.64% CI) | Top-quintile R | Selected R | Pairs ρ > 0 | Halves |
|---|---|---|---|---|---|---|---|
| base (36) | +0.0225 (0.011, 0.033) | 0.79 | – | −0.066 | −0.059 | 14/15 | 0.034 / 0.009 |
| + F1 D1 context | +0.0208 | 0.73 | −0.0018 (−0.008, +0.004) | −0.078 | −0.073 | 14/15 | 0.031 / 0.010 |
| + F2 currency strength | +0.0225 | 0.79 | −0.0001 (−0.004, +0.003) | −0.072 | −0.067 | 14/15 | 0.033 / 0.010 |
| **+ F3 vol regime** | **+0.0275 (0.016, 0.040)** | **0.96** | **+0.0049 (−0.004, +0.013)** | **−0.034** | **−0.033** | 14/15 | **0.036 / 0.018** |
| + F4 momentum ladder | +0.0220 | 0.77 | −0.0005 (−0.002, +0.001) | −0.068 | −0.061 | 14/15 | 0.034 / 0.009 |
| + F5 session time | +0.0243 | 0.85 | +0.0018 (−0.004, +0.009) | −0.053 | −0.054 | 14/15 | 0.033 / 0.014 |
| + F6 cost/liquidity | +0.0222 | 0.78 | −0.0004 (−0.003, +0.002) | −0.060 | −0.063 | 14/15 | 0.034 / 0.009 |
| + all 22 | +0.0237 | 0.83 | +0.0012 (−0.010, +0.011) | −0.055 | −0.049 | 14/15 | 0.027 / 0.020 |

- **F3 (volatility regime) is the only real candidate.** It lifts
  headroom from 0.79 to 0.96 and halves the top-quintile loss (−0.066
  → −0.034). Most of the gain is in the weaker second half (0.009 →
  0.018). Its Δρ CI still includes 0 at the declared Bonferroni level,
  so it is a **lead, not a result**.
- **F1, F2, F4 and F6 add nothing.** Their information is already in
  the baseline. This fits the stage 1 correlations: D1 context and
  currency strength track the existing H4 and SMA trend features. F5
  is a weak positive (+0.002).
- **"All 22" is worse than F3 alone.** With fixed D-010 parameters
  (depth 3, 200 iterations, leaf ≥ 200), extra noise features dilute
  the useful ones. This is a capacity and selection issue for s07, not
  evidence against F3.
- **Gap to break-even with F3:** ρ 0.0275 against ρ_req 0.0286, which
  is about 4% short. The selected trades lose −0.033 R against a cost
  of 0.149 R.

**Consequence (declared):** nothing advances, so lever (b), cost
reduction, is next. F3 is carried forward as the feature set to use
there, under a new declaration. With F3, a cost cut of about 5% is
enough to reach headroom 1, and a profitable top quintile needs about
0.035 R less cost per trade.

## D-020 (declared 2026-11-18): cost reduction by execution (s04g)

**Question:** with information held fixed (baseline 36 + F3, the D-019
lead), can changes to *how* a decision is executed cut the per-trade
cost enough to take the gate to headroom ≥ 1 and a profitable
selection? D-019 found the gate about 4% short of ρ_req, with
selected trades at −0.033 R against a cost of 0.149 R.

**Fixed (from D-019):** T0 carrier, both sides, a 24 trading-hour
horizon, 15 pairs, cleaning, folds, purge/embargo, scored rows, G
(D-010 parameters) and top-20% selection with the training threshold.
The feature set is base + F3 (42 + with_event). No new information
enters: every lever uses only the quotes and fills available at or
after t under a fixed execution rule.

**Where the cost comes from.** The net label is
y = (exit bid − entry ask)/ATR for a long (mirrored for a short), so
cost = entry half-spread + exit half-spread. The entry spread is
*known at t* (`spread_atr`); the exit spread is not, but its
pair × hour level is stable. Two mechanisms follow.
1. The gate currently learns gross edge and cost jointly from one noisy
   target. Separating them puts all model capacity on the uncertain
   part (the gross move) and adds the known part exactly.
2. A market order pays the spread at entry. A passive limit order at
   the near touch earns it back when filled, at the price of missed
   trades and adverse selection (fills happen when price moves
   against the order). Whether the trade-off is positive is measured,
   not assumed.

**Levers (3 tested, Bonferroni over 3).**

| ID | Execution | Gate target and score | Label scored |
|---|---|---|---|
| E0 (reference) | market entry at t, market exit at t + 24 trading h | net R (D-019) | net R |
| **E1 cost-aware score** | as E0 | G fits the gross mid-to-mid R; score = prediction − entry half-spread at t − exit half-spread forecast (training-window median for that pair × exit hour) | net R |
| **E2 passive entry** | limit at the near touch (buy at the bid at t, sell at the ask at t), live for 4 M15 bars (1 h). Filled only on a **strict trade-through**: for a buy, an ask low below the limit in a later bar; for a sell, a bid high above it. Unfilled → no trade, R = 0. Exit at market at t + 24 trading h (the horizon does not move) | net R of E2 execution | E2 net R (0 if unfilled) |
| **E3 both** | E2 execution | E1 decomposition on the E2 label: gross move from the fill price, minus the exit half-spread forecast | E2 net R |

- The E2/E3 labels use M15 bid/ask OHLC. Order of events within a bar
  is unknown, so the trade-through rule is the conservative choice;
  queue position is not modelled.
- For each lever, cost and ρ_req are recomputed on that lever's own
  label: ρ_req = −mean(y)/(1.4·sd(y)).

**Advance criterion (per lever).** Headroom ≥ 1 on its own label,
*and* D-018's C1–C5 (Bonferroni over 3, a 20-run null, a positive
control at that lever's ρ_req, ρ > 0 in ≥ 10 of 15 pairs and both
halves), *and* **C6: selected mean net R > 0** (point estimate; the
95% block CI is reported). If more than one lever advances, the one
with the higher selected mean goes forward.

**Reported, not tested:**
- each lever on the baseline 36 without F3. F3 was the best of 7 on
  these same rows, so its gain carries a winner's-curse risk; this
  shows how much of any E-lever result depends on it;
- E2's fill rate, the mean R of filled versus unfilled decisions
  (with the market label), and the realised cost saving per fill;
- a fill stress test: trade-through by at least 25% of the entry
  spread, not merely strictly through;
- results by entry hour (T0 fires at 0, 4, …, 20 UTC), since spreads
  are widest around the 21 UTC rollover and in Asian hours.

**Known risks, declared now:**
- **Fill-model optimism.** M15 bars cannot show queue position or
  intrabar order. The strict trade-through and the 25% stress test
  bound this, but a live fill audit (P1/P2-style demo) is still
  required before any capital decision.
- **Quoted versus traded spread.** The OANDA history quotes are
  assumed executable; slippage on market exits is not modelled.
- **Selection on dev rows.** D-016 to D-020 all read the same
  development rows. The test set (from TEST_START) stays untouched and
  remains the only confirmation.

**Consequence.** If a lever advances: s05/s06 (partition and training
choices) on that lever, then tuning, then the one-time test. If none
advances: the gate is information-limited at this horizon with these
data and execution, and the next declaration reviews the label
horizon or carrier together with execution, not features alone.

### D-020 result (run 2026-11-18, `python -m research.p5_ml.s04g_execution`)

**No lever advances.** None reaches headroom 1 together with a
positive selected mean, so under the declared logic the null and the
positive control are not run. Evidence:
`artifacts/p5_ml/s04g_execution/compare.json`.

The 802,818 rebuilt market labels match the D-019 cache exactly (max
difference 0).

| Lever | Cost R | ρ_req | ρ (99.17% CI) | Headroom | Selected R (95% CI) | Top quintile | Pairs ρ > 0 | Halves |
|---|---|---|---|---|---|---|---|---|
| E0 market (D-019 F3) | 0.149 | 0.0286 | +0.0275 | 0.96 | −0.033 | −0.034 | 14/15 | 0.036 / 0.018 |
| **E1 cost-aware score** | 0.149 | 0.0286 | +0.0278 (0.016, 0.038) | **0.97** | **−0.025 (−0.083, +0.037)** | −0.027 | 14/15 | 0.037 / 0.017 |
| E2 passive entry | 0.114 | 0.0249 | +0.0187 (0.009, 0.029) | 0.75 | −0.043 (−0.086, −0.002) | −0.048 | 13/15 | 0.025 / 0.011 |
| E3 both | 0.114 | 0.0249 | +0.0194 (0.009, 0.030) | 0.78 | −0.050 (−0.094, −0.008) | −0.047 | 13/15 | 0.028 / 0.010 |
| E1, base only | 0.149 | 0.0286 | +0.0231 | 0.81 | −0.046 | −0.047 | 15/15 | 0.035 / 0.009 |
| E2, base only | 0.114 | 0.0249 | +0.0153 | 0.62 | −0.054 | −0.050 | 14/15 | 0.025 / 0.004 |
| E3, base only | 0.114 | 0.0249 | +0.0155 | 0.62 | −0.054 | −0.053 | 14/15 | 0.025 / 0.005 |

- **E1 helps a little.** Separating the known cost from the uncertain
  move lifts the selected mean from −0.033 to −0.025, but its CI spans
  0 widely. Headroom moves only from 0.96 to 0.97: the cost was
  already mostly priced in by the `spread_atr` feature.
- **Passive entry fails through adverse selection.** It fills 77.6%
  of decisions (73.2% under the 25% stress rule). Measured with the
  market label, the filled decisions average **−0.283 R** and the
  unfilled ones **+0.317 R**. A limit fills when price moves against
  it, and that move persists over the next 24 h. The spread saved
  (about 0.075 R per fill) is far smaller than this selection, so the
  filled trades net −0.146 R, the same as market entry. E2's lower
  average cost (0.114) is only the 22% of zeros. The gate also loses
  ranking power on this label (ρ 0.019), and the stress test makes it
  worse (−0.062 selected).
- **F3 matters under every lever.** It adds +0.004 to +0.005 ρ
  everywhere, consistent with D-019. The winner's-curse caveat still
  stands.
- **By entry hour (reported, not tested; post hoc):**
  - E1's selections at 0 and 4 UTC are positive (+0.055, +0.054); at
    12 to 20 UTC they are negative.
  - This is not a cost effect: the mean cost is 0.15–0.16 R at those
    hours, about the same as elsewhere.
  - It is unstable. 2010–15: +0.107 / +0.153. 2016–24: +0.011 /
    −0.037. Positive in 9 of 15 pairs.
  - It is therefore **not a lead**; it is mostly the stronger early
    period.

**Consequence (declared):** the gate is information-limited at the 24
h horizon with these data and market-order execution. Execution
changes that use only bid/ask OHLC do not close the gap: market
entry is the best of the three. The next declaration must change the
label horizon or the carrier together with execution, not features
alone.
