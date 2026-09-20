# Profile 5 H3 (OANDA): profitability analysis and implementation method

Date: 2026-09-07. Scope: `oanda_profile5_h3_001` (fresh Bollinger 20/2 close
breakout on H3, 1.5-ATR stop, uncapped +0.5-ATR RSI-60 runner exit), the
XGBoost entry gate that was meant to select its trades, and the RSI exit test.

## 1. Verdict

The strategy is not "at break-even" by bad luck or because the model is weak.
Measured across seven majors and 22 years with the repository's own cost model,
the entry rule has zero-to-negative expectancy before slippage and financing,
and neither the information available at entry nor the information available
along the trade path is rich enough for a model to repair it.

| Evidence (frozen rule, all candidates, costed) | Trades | PF | Mean ATR/trade |
|---|---:|---:|---:|
| Seven majors, 2015-01 to 2026-09 | 14,583 | 0.881 | -0.108 |
| Seven majors, gross (spread only) | 14,583 | 0.936 | -0.056 |
| Seven majors, one position per instrument | 7,139 | 0.886 | -0.105 |
| EUR/USD + USD/JPY, 2005-2014 (untouched holdout) | 3,627 | 0.955 | -0.039 |
| EUR/USD + USD/JPY, 2015-2026 (the selected pair) | 4,167 | 0.999 | -0.002 |

EUR/USD and USD/JPY are simply the two best of seven instruments. The earlier
two-instrument "PF 1.127" is a selection artifact, which is why the
preregistered five-major panel (PF 0.908) and the 2005-2014 holdout (PF 0.936)
both failed.

Four repair routes were then executed in this analysis, each with purged
walk-forward validation on all seven majors and a reverse-time test on the
untouched 2005-2014 data:

| Route | Best out-of-sample result | Status |
|---|---|---|
| Entry gate, 47 features incl. regime and cross-market context | AUC 0.54; no selected subset above PF 0.93 | Bounded by information (section 3) |
| Entry gate, refined with intra-bar M15 and seasonality features | AUC 0.54; forward top-20% PF 0.95 | Same bound (section 4) |
| RSI exit test: recalibration and threshold sweep | No threshold stable across eras | Rule is a threshold, not a test (section 5) |
| Learned rung-exit policy on path features | Next-rung AUC 0.63-0.81, but PF 0.77 vs 0.88 for the RSI rule | Worse than the frozen rule (section 6) |

**Conclusion:** no configuration of the entry gate, the exit statistic, or a
learned exit policy makes this rule production-profitable. Section 7 sets the
quantitative bar; section 8 gives the implementation method that follows from
the evidence, which is a successor protocol rather than another tuning pass.

## 2. Where the -0.108 ATR per trade comes from

| Component | ATR/trade | Note |
|---|---:|---|
| Gross outcome (bid/ask spread embedded) | -0.056 | 59% of trades stop at -1.5; 41% RSI-exit at +1.93 mean |
| Slippage, 0.10 pip per side | -0.009 | Small: H3 ATR is large relative to a pip |
| Financing, adverse -2%/yr symmetric | -0.043 | Mean hold 33 h, median 17.5 h; 40% of the net loss |
| **Net** | **-0.108** | |

Financing is the only cost worth engineering, and it cannot flip the sign:
even at zero cost the rule is negative on the modern panel and flat on the
2005-2014 holdout.

## 3. Why an entry gate cannot fix it

### 3.1 What a gate would need

On this outcome distribution (heavy -1.5 ATR stop mass, long right tail),
mixing the true label with noise to a target ROC AUC and keeping the top half
of trades gives:

| Gate AUC | PF of kept half | Mean ATR/trade |
|---:|---:|---:|
| 0.52 | 0.92 | -0.08 |
| 0.55 | 1.00 | 0.00 |
| 0.60 | 1.15 | +0.12 |
| 0.65 | 1.35 | +0.26 |
| 0.70 | 1.57 | +0.39 |

Production-level (PF about 1.3 after costs) requires an entry-time AUC of
roughly 0.65.

### 3.2 What is achievable

Purged, pooled walk-forward on all seven majors: expanding annual folds with
test years 2019 through 2026, training restricted to trades released before
the fold start minus a seven-day embargo, fixed hyperparameters (depth 3, 300
trees, learning rate 0.03, minimum child weight 25), no search. Feature sets:

- `local14`: the fourteen signal-candle diagnostics already in the H3 dataset.
- `context`: 21 regime features that had not been tested: 5/20/60-day
  directional returns, 20/60-day moving-average distance, band-width and ATR
  percentiles over 15 and 60 days, short/long volatility ratio, 5- and 20-day
  efficiency ratios, 60-day range position, bars since the last band excursion,
  same-side and opposite-side breakout counts over 80 bars, hour, weekday,
  quoted spread in ATR, ATR as a fraction of price, and the causal outcome of
  the previous one and three resolved trades.
- `all_with_cross`: both of the above plus a cross-market USD factor
  (volatility-scaled 5- and 20-day USD return averaged over the other six
  pairs, signed by whether the trade is long or short USD).

| Model | OOS AUC 2019-2026 | Baseline PF | Top-50% PF | Top-33% PF | Top-20% PF |
|---|---:|---:|---:|---:|---:|
| local14 / XGBoost | 0.520 | 0.883 | 0.869 | 0.886 | 0.897 |
| context / XGBoost | 0.533 | 0.883 | 0.923 | 0.859 | 0.855 |
| all single-market / XGBoost | 0.539 | 0.883 | 0.887 | 0.869 | 0.856 |
| all_with_cross / XGBoost | 0.533 | 0.883 | 0.867 | 0.887 | 0.907 |
| all_with_cross / logistic | 0.533 | 0.883 | 0.875 | 0.896 | 0.873 |
| label-permutation null (5 runs) | 0.489-0.515 | | | | |

Reverse-time test (train 2015-2026 on all majors, test on 2005-2014 EUR/USD
and USD/JPY): AUC 0.521-0.543, baseline PF 0.955, top-33% PF 0.797-0.859.
Selection makes the holdout worse.

The models do learn something: top-decile win rate is 44.7% against 36.8% in
the bottom decile. What they learn is "likely to reach +0.5 ATR and exit
small", so the mean P&L of the top decile is still -0.15 ATR.

### 3.3 Single-feature regimes do not survive either

Eight features keep the same rank-correlation sign in 2015-2020, 2021-2026
and 2005-2014 (signal range, ATR percentiles, three-bar return, volume ratio,
band-width percentile, hour, ATR/price). None isolates a bucket that is
profitable in all three periods. High volatility (ATR at or above its 480-bar
80th percentile) gives PF 0.894 on the modern panel and 0.842 on 2005-2014.

### 3.4 A structural fix at the entry also fails

Because 30% of losses never travel +0.25 ATR, deferring entry until the first
+0.5 ATR executable close (with the RSI test not rejected) was tested as a
predeclared variant. It never enters 34% of candidates, but the kept trades
enter 0.5 ATR worse: modern PF 0.881, 2005-2014 PF 0.989. Confirmation at
+1.0 ATR is worse still (0.869 / 0.931).

## 4. Refined entry features

Thirteen further features were added on request: where inside the signal
candle the first M15 close crossed the band, the fraction of M15 closes beyond
it, the deepest intra-candle pullback after the cross, the share of volume in
the last hour, the M15 path length, the exit rule's own 30-bar RSI statistic
evaluated at the moment of entry (mean, HAC upper bound, rejection flag, last
value, slope, dispersion), month and day of month. Three targets were tried:
sign of costed P&L, tail (costed P&L above +1 ATR), and clipped regression.

| Feature set / target | Forward AUC | Forward top-33% PF | Forward top-20% PF | Reverse-time top-33% PF |
|---|---:|---:|---:|---:|
| M15-only / sign | 0.518 | 0.881 | 0.877 | 0.897 |
| all 60 features / sign | 0.537 | 0.844 | 0.856 | 0.885 |
| all 60 features / tail | 0.491 | 0.926 | 0.951 | 1.170 |
| all 60 features / regression | 0.512 | 0.921 | 0.950 | 1.024 |

The tail target's reverse-time top-33% PF of 1.17 is the only number above
one; its forward counterpart is 0.93 and its sign AUC is below 0.5, so it is
noise, not a discovered regime. The exit statistic evaluated at entry flips
sign between eras (rejected-at-entry trades: PF 0.88 vs 0.90 in development,
0.90 vs 0.86 recently, 0.88 vs 0.97 in 2005-2014). The entry-information bound
of about AUC 0.54 stands after 60 features.

## 5. Audit of the RSI exit statistic

The runtime rule rejects "mean direction-aligned RSI(14) is at least 60" when
`mean + 1.699 * HAC_SE < 60`, using a Bartlett kernel with three lags over 30
consecutive M15 RSI values. Findings on 11,226 first-rung checkpoints:

- **The test is not a 5% test.** RSI(14) values fifteen minutes apart are
  strongly autocorrelated, and a three-lag kernel on a 30-observation window
  cannot absorb that dependence. The HAC standard error (median 2.14 RSI
  points) is larger than the i.i.d. error (1.33) but still far below the true
  long-run error, so the nominal level is meaningless. Rejection happens at a
  steady 24-26% of checkpoints at every rung, which is the behaviour of a
  threshold, not of a test.
- **The effective rule is a threshold near 57.5.** No rejection had a window
  mean above 58.9; 95% of rejections had a mean below 57.1 and 95% of
  non-rejections had a mean above 56.3. The HAC machinery only blurs the cut.
- **No threshold is stable.** Replaying "exit when the 30-bar mean is below T"
  on identical stop-only path records for T from 50 to 65: the best T is 60 in
  2015-2020 (PF 0.92), 54 in 2021-2026 (PF 0.87) and 50 in 2005-2014 (PF 1.14).
  The frozen rule scores 0.90 / 0.86 / 0.96. Making the statistic "correct"
  (a properly sized long-run variance) would reject far less often and move the
  rule toward the no-exit runner, which was already decisively rejected.
- **Single path features barely predict continuation.** For "reaches the next
  +0.5 ATR rung before the stop": RSI mean AUC 0.51, latest RSI 0.54, HAC upper
  bound 0.51, path roughness 0.55; bars since entry 0.73 and velocity 0.67,
  but those encode survivorship (trades that reached a high rung slowly are
  already the trending ones), not a decision the trader can act on.

Recommendation: keep the rule as it is documented in
`quantbrain/strategies/profile5_h3_exit.py`, but describe it honestly as a
discrete trailing exit on the 30-bar mean, and stop presenting its 5% level
as a statistical guarantee. Any change of threshold must come from a
preregistered forward sample, because every historical period prefers a
different value.

## 6. Learned rung-exit policy

Every candidate was re-simulated with the stop only (no RSI exit) and each
newly reached +0.5 ATR rung was recorded with 20 causal path features (rung,
progress, bars, MFE, MAE, velocity, bars since the previous rung, pullback from
MFE, path roughness, fraction of closes beyond entry, the six RSI statistics,
hour, weekday, spread now, side) plus nine entry-time features. That gives
identical records on which the frozen RSI rule, a learned policy, and an
oracle can be replayed. The frozen rule replays to the panel P&L exactly.

The model predicts "reaches the next rung before the stop" (XGBoost, depth 3,
pooled, 60-day purge). The exit quantile was chosen on the year before each
test year, never on the test year.

| Policy | Forward 2019-2026 PF | Mean ATR | Reverse 2005-2014 PF | Mean ATR |
|---|---:|---:|---:|---:|
| Frozen RSI rule | 0.883 | -0.107 | 0.955 | -0.039 |
| Learned policy | 0.773 | -0.118 | 0.838 | -0.084 |
| Learned policy OR RSI | 0.774 | -0.117 | 0.838 | -0.084 |

Per-fold next-rung AUC was 0.63-0.81, so the path is far more predictable
than the entry, yet the policy is worse than the RSI rule in every instrument
and both eras. A myopic "next rung" label cannot represent the value of
letting a runner run, and the validation-selected exit quantile (25-45%) cut
too many eventual winners. The perfect-hindsight rung exit on the original
runner is worth +0.66 ATR per trade; this experiment shows that value is not
reachable from causal M15 information with this label, and the repository's
earlier rung-specific RSI gates (continuation AUC 0.45-0.55) point the same
way.

## 7. The bar for "production-level"

Any candidate that wants to reach practice orders must clear all of the
following on the frozen cost model (embedded spread, 0.10 pip slippage per
side, adverse financing) before any forward test:

1. Net mean at least +0.25 ATR per trade (about PF 1.3) pooled across the
   seven majors 2015-2026, purged walk-forward only.
2. At least five of seven instruments positive, and positive on the 2005-2014
   EUR/USD + USD/JPY reverse-time test.
3. Year-block bootstrap 95% lower bound of annual net ATR above zero on both
   eras.
4. At least 1,000 resolved one-position trades per year across the portfolio,
   so a +0.25 ATR effect with 2.6 ATR standard deviation is detectable within
   a year of forward observation.

The current rule scores -0.108, 2 of 7, negative, and about 1,000. Only
criterion 4 is met, and no variant tested here moves criteria 1-3.

## 8. Implementation method

### Stage 0. Close the H3 breakout tuning programme

- Record the entry gate as closed for information reasons: the achievable
  entry-time AUC (0.54) has been measured with 60 features, two learners and
  three targets against a requirement of 0.65. Do not train another entry
  model on this rule.
- Record the exit as closed: the RSI rule is a threshold whose best value
  differs by era, and the first learned path policy underperforms it out of
  sample under a predeclared protocol.
- Keep `oanda_profile5_h3_001` orderless. Nothing here changes the
  `RESEARCH_REJECTED_SHADOW_OBSERVATION_ONLY` classification. Stopping the
  collector is acceptable; the state file, journal and datasets must be kept.
- Evidence and code: `research/oanda_profile5/h3_context_gate_panel.py`,
  `h3_context_gate_experiment.py`, `h3_confirmation_entry.py`,
  `h3_exit_policy_panel.py`, `h3_exit_policy_experiment.py`,
  `h3_entry_refinement_experiment.py`; reports under
  `artifacts/oanda_profile5_h3_context_gate/reports/`.

### Stage 1. Reuse the machinery, replace the return source

Everything except the hypothesis is reusable: the M15 bid/ask panel for nine
instrument-eras, the exact-parity H3 aggregation and MT5-standard indicators,
the stop-only rung simulator, the cost model, the purged pooled walk-forward,
the reverse-time holdout, the shadow collector and its audited journal.

A successor must be frozen before its validation data are inspected, with:

1. an economic mechanism that explains why the counterparty pays (the breakout
   rule never had one);
2. an expected gross effect of at least +0.35 ATR per trade so that costs of
   about 0.05-0.10 ATR leave the +0.25 ATR bar intact;
3. instruments, candle construction, entry, exit, concurrency, cost
   assumptions, the complete model search space, minimum trade counts, the
   pass thresholds of section 7, and a terminal kill rule, all written down
   in a spec file the way `h3_pre2015_holdout_spec.json` is;
4. evaluation only through `h3_context_gate_experiment.py`-style pooled
   purged folds and the 2005-2014 reverse-time test, with every attempted
   market reported.

Any model in the successor sits where the information is measurable: if the
hypothesis is a holding decision, the label must be the realized value of the
full policy (not a myopic next-step label), and its evaluation must replay on
stop-only path records as in section 6.

### Stage 2. Cost hygiene, worth doing only inside a successor that passes Stage 1

- **Side-aware financing.** Financing is 40% of the net loss under the adverse
  stress. Capture OANDA's daily long/short rates and skip candidates whose side
  pays financing when the expected holding exceeds two financing days. This
  removes cost; it cannot create edge.
- **Portfolio breadth.** Seven majors with one position per instrument at
  0.125% stop risk each produce about 1,000 one-position trades per year,
  which is what makes forward decisions statistically meaningful.

### Stage 3. Production wiring, unchanged

For a successor that passes sections 7 and Stage 1, the existing path applies
without modification: research/production decision parity with persisted
feature vectors, orderless shadow with 100% checkpoint parity, practice orders
at 0.125% risk, twelve months and 150 resolved trades before live review, and
a separate user decision for live orders. These are operational gates; the
statistical evidence has to come from section 7.

## 9. What not to do

- Do not tune thresholds, features or hyperparameters on the 2015-2026 majors
  again; every one of them has now been inspected by entry and exit models.
- Do not treat EUR/USD plus USD/JPY as evidence of a general edge.
- Do not reintroduce an entry-time gate for this rule under any label
  contract; AUC 0.54 cannot become 0.65 by changing the learner or the target.
- Do not "fix" the RSI test's variance estimator expecting better trading; a
  correctly sized test rejects less and moves toward the rejected no-exit
  runner.
- Do not raise position risk to make the numbers meaningful; the
  return-to-drawdown ratio degrades faster than the expectancy.

## 10. Reproduce

```bash
conda activate QuantBrain
python -m research.oanda_profile5.h3_context_gate_panel
python -m research.oanda_profile5.h3_context_gate_experiment
python -m research.oanda_profile5.h3_confirmation_entry
python -m research.oanda_profile5.h3_exit_policy_panel
python -m research.oanda_profile5.h3_exit_policy_experiment
python -m research.oanda_profile5.h3_entry_refinement_experiment
```

The panel builder reproduces the aligned EUR/USD baseline exactly (2,021
candidates, gross PF 1.049, +82.9 ATR) before adding features, and the
stop-only rung records replay the frozen rule to the panel P&L. Outputs are
written to `artifacts/oanda_profile5_h3_context_gate/`.
