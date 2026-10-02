# W/M double-pattern edge study

Date: 2026-09-30

## Decision

Do not trade W bottoms or M tops as a standalone strategy on the tested FX
majors. No timeframe passed chronological validation. The apparent visual rule
has a high hit rate because its natural target is often smaller than its stop,
but the payoff-weighted expectancy is negative.

M15 AUD/USD is a research lead only. It was profitable in the 2024-2026 final
test and beat matched random entries in that period, but it lost badly during
both 2015-2020 and 2021-2023. Its recent result is a regime-specific reversal,
not a replicated edge.

## Data and causal definition

The study uses OANDA bid and ask candles for EUR/USD, GBP/USD, AUD/USD,
NZD/USD, USD/CAD, USD/CHF and USD/JPY from January 2015 through 4 September
2026. It tests M15, H1, H4 and D1.

A W requires two confirmed swing lows and an M requires two confirmed swing
highs. Each swing is confirmed only after price reverses by a configured ATR
distance. The second extreme must be within a configured ATR tolerance of the
first. Entry occurs only after the second pivot has been confirmed and a close
breaks the intervening neckline. Execution is at the next bar's ask for a long
or bid for a short. The test includes the historical bid/ask spread, 0.1 pip of
slippage per side, a conservative financing charge, stop-first handling when a
bar touches stop and target, and one position per pair.

This corrects the earlier `round6_surge_wm.py` experiment, which retained the
pivot's historical bar but did not retain the later bar when the pivot became
knowable. The new audit verifies every entry occurs after the signal and every
signal occurs at or after second-pivot confirmation.

## Research protocol

- Parameter selection: 2015-2020 only.
- Validation: 2021-2023.
- Final untouched test: 2024 through 4 September 2026.
- Parameter grid: pivot reversal 1.0/1.5/2.0 ATR, extreme tolerance
  0.25/0.50/0.75 ATR, stop padding 0.25/0.50 ATR, and target 0.75/1.0 pattern
  height.
- The final-period signals are also compared with 300 matched random-entry
  draws per pair using the same side count, stop/target geometry, holding cap
  and trading costs.

## Results

The table reports the design-selected specification for each timeframe and its
portfolio result in each chronological window. Returns are in initial-risk
units (`R`).

| Timeframe | Window | Trades | Mean R | Profit factor | Sharpe | Total R |
|---|---|---:|---:|---:|---:|---:|
| M15 | Design | 697 | -0.115 | 0.74 | -1.28 | -80.0 |
| M15 | Validation | 349 | -0.159 | 0.65 | -1.77 | -55.5 |
| M15 | Final test | 301 | -0.038 | 0.90 | -0.43 | -11.5 |
| H1 | Design | 650 | -0.025 | 0.92 | -0.32 | -16.0 |
| H1 | Validation | 377 | -0.074 | 0.78 | -1.01 | -27.8 |
| H1 | Final test | 304 | -0.114 | 0.69 | -1.47 | -34.6 |
| H4 | Design | 621 | -0.019 | 0.94 | -0.21 | -11.7 |
| H4 | Validation | 310 | -0.165 | 0.62 | -1.80 | -51.1 |
| H4 | Final test | 287 | -0.068 | 0.82 | -0.76 | -19.4 |
| D1 | Design | 238 | -0.077 | 0.75 | -0.63 | -18.3 |
| D1 | Validation | 134 | -0.044 | 0.85 | -0.37 | -5.8 |
| D1 | Final test | 109 | -0.182 | 0.53 | -1.46 | -19.8 |

The final test was negative even before modeled execution and financing costs:
mean midpoint R was +0.025 on M15, -0.076 on H1, -0.026 on H4 and -0.122 on
D1. The small M15 gross return was below its 0.053 R average execution cost;
the other timeframes were intrinsically negative before costs.

W and M directions both failed. On H1 final test, W averaged -0.120 R and M
-0.108 R. On H4, W averaged -0.066 R and M -0.070 R. There is no evidence that
one letter should replace the other as a standalone rule.

## Pair assessment

No pair was profitable and stable across design, validation and final test.
EUR/USD was mildly positive on H4 in the final test (+0.030 R per trade, profit
factor 1.09) but lost in validation and did not beat matched random entries.
USD/JPY was negative on every tested timeframe in the final period.

The clearest recent exception was:

| Pair/timeframe | 2015-2020 mean R | 2021-2023 mean R | 2024-2026 mean R | Random-entry p-value |
|---|---:|---:|---:|---:|
| AUD/USD M15 | -0.233 | -0.187 | +0.228 | 0.017 |

This abrupt, late-arriving reversal is consistent with a temporary market
regime. Selecting it after seeing the final test would be pair and timeframe
cherry-picking. GBP/USD H4 was another weak lead (+0.108 R, random-entry
`p=0.066`) but also lost in validation.

## Practical use

The shape can remain a descriptive feature inside a broader independent W/M
model. The next legitimate question is conditional: does a confirmed W/M
improve a reversal entry when combined with regime, momentum, volatility,
session and higher-timeframe context? It should not be deployed as a standalone
strategy based on this evidence.

The independent follow-up with RSI and MACD confirmation is documented in
[W/M strategy with RSI and MACD confirmation](wm-rsi-macd-study.md). Those
indicators reduce some losses but do not produce a stable positive strategy.

## Human-eye definition, tested on untouched 2005-2014 data (2026-10-01)

The algorithmic shape might not match what a trader sees, so the user
labelled 240 candidate charts (160 H4 and 80 H1, 2015-2026, cut at the
neckline break with pair and date hidden). The labels were 42 Clear, 69 Weak
and 129 Not.

Measured shape features show what the eye favoured:

- Lows at least about 7 bars apart (the strongest factor).
- Lows within about 0.2 ATR of each other.
- A neckline break within about 7 bars of the second low.
- Balanced legs.

The prior trend, pattern height, prominence and break strength did not
matter. The user confirmed Rule A: separation >= 7 bars, |second minus first
low| <= 0.25 ATR, and a break within 7 bars. On the labels it selected 45
charts, of which 44% were Clear (base rate 18%) and 69% Clear or Weak.

It was then tested once on OANDA 2005-2014 data that no study had used, with
the earlier exits frozen (`research/fx_lab/wm_eye_study.py`, output in
`artifacts/fx_lab/wm_eye_study_20261001/`). The control is the loose
candidates that fail Rule A.

| 2005-2014, mean net R | H4 eye | H4 control | H1 eye | H1 control |
|---|---|---|---|---|
| Trades | 369 | 2,412 | 2,032 | 6,405 |
| Mean R (t) | +0.007 (0.20) | -0.070 (-4.6) | -0.073 (-5.1) | -0.061 (-7.3) |
| 2005-2010 / 2011-2014 | +0.053 / -0.062 | -0.056 / -0.089 | -0.079 / -0.064 | -0.052 / -0.075 |
| Positive pairs | 4/7 | 0/7 | 1/7 | 0/7 |
| 2015-2026 cross-check (labelled period) | -0.088 | -0.063 | -0.067 | -0.081 |

- The eye definition improves H4 by about 0.08 R per trade in 2005-2014
  (difference t about 1.9), from clearly negative to break-even. It does not
  help on H1, and it did not beat the control in 2015-2026.
- Eye patterns at a real level do no better: H4 -0.022 R, H1 -0.083 R.
- Trading the failed eye double test as a breakout (stop beyond the broken
  extreme, 1.5 R or 2.5 R target) loses in every cell, from -0.09 to -0.21 R.
- Verdict: no pass on either side. W/M has now been tested with the
  mechanical shape, RSI/MACD confirmation, the trader's own eye, real price
  levels and the failed-test breakout. None gives a retail edge on the FX
  majors. Close this line of research unless a new mechanism appears.

### Eye labels and RSI, MACD and ADX (exploratory, 2026-10-01)

`research/fx_lab/wm_eye_indicators.py`, output in
`artifacts/fx_lab/wm_eye_indicators_20261001/`. RSI(14), MACD(12, 26, 9) and
ADX(14) are taken from bars up to the break, with an M mirrored.

- **What the eye tracks** (Clear vs Not AUC). The strongest link is a MACD
  cross in the trade direction between the second low and the break (0.61).
  Next come a more oversold RSI at the second low (0.40, medians 43.9 vs 47.6)
  and a lower ADX at the break (0.44, medians 18.5 vs 21.6). RSI divergence,
  MACD histogram divergence, DI alignment and ADX before the pattern show no
  relation (0.48 to 0.51).
- **What predicts outcomes** (about 28,000 independent W/M trades, H1 and H4,
  2005-2014 and 2015-2026). Among eye patterns on H4, no indicator has a
  consistent relationship; tercile signs flip between periods. Across all
  patterns, the only relationships consistent in both periods and both
  timeframes are small and negative: a higher RSI at the break (Spearman
  -0.04 to -0.10) and DI already aligned with the trade (-0.03 to -0.09) mean
  slightly worse results.
- No RSI, MACD or ADX tercile is profitable in both periods for any group.
- The indicators partly describe what the eye sees, but they do not separate
  winning from losing W/M trades.

### Overstretch confirmation (exploratory, 2026-10-01)

User hypothesis: a double bottom (top) should work after an overstretched move.
The readings are taken at the pattern, not at the break, with thresholds fixed
before the run (`research/fx_lab/wm_stretch_study.py`):

- the lowest low at least 2 ATR below EMA(50);
- the MACD line at the first low in the bottom 10% of its prior 250 bars;
- -DI minus +DI of at least 20;
- the lowest RSI between the lows at or below 30;
- a stretch score counting how many of the four are extreme.

Mirrored for an M.

| Mean net R, 2005-2014 / 2015-2026 | Baseline | 2+ extremes | 3+ extremes | No extremes |
|---|---|---|---|---|
| H4 eye | +0.006 / -0.092 | -0.084 / -0.163 | -0.049 / -0.160 | +0.067 / -0.068 |
| H4 all | -0.063 / -0.066 | -0.115 / -0.025 | -0.123 / +0.005 | -0.042 / -0.081 |
| H1 eye | -0.070 / -0.070 | -0.080 / -0.091 | -0.077 / -0.093 | -0.076 / -0.059 |
| H1 all | -0.060 / -0.076 | -0.083 / -0.081 | -0.084 / -0.089 | -0.058 / -0.076 |

- Overstretch makes W/M worse, not better, on H1 and on the eye's H4 picks.
- The only positive cells (H4 all, RSI-extreme or 3+ extremes in 2015-2026)
  are clearly negative in 2005-2014.
- The eye's labels do not weigh stretch: AUC 0.43-0.54, and the median
  stretch score is 0 for every label.
- This is consistent with the spike studies: in FX an overstretched move into
  an extreme tends to continue, so a double test after it breaks down more
  often than it reverses.

### W/M as context for P1/P2 (pre-registered, 2026-10-01)

`research/oanda_rule_based/p1p2_wm_context_study.py` tags each production
P1/P2 trade (EUR/USD 442, USD/JPY 311). The tag records whether an H4 W/M
completed within the previous 12 H4 bars (primary; 6 reported): in the trade's
direction ("with"), against it, or neither. Patterns come from the loose
detector and from the eye subset.

- **Veto** (skip "against" trades). The change in total R, pre-2019 / 2019+, is:
  - window 12, loose: EUR/USD +2.7 / -15.2, USD/JPY -2.9 / -1.6;
  - window 12, eye: 0 / +2.2 and -3.0 / -0.9 (0-4 trades affected);
  - window 6, loose: +0.8 / -3.1 and +1.8 / -3.1. This was a discovery
    candidate on both pairs, then failed validation on both.
- **Confirmation.** Trades after a matching W/M are not better: window 12,
  loose, mean R -0.05 / +0.31 (EUR/USD) and +0.07 / +0.26 (USD/JPY), against
  +0.26 / +0.23 and +0.24 / +0.32 with no recent pattern.
- Eye-defined W/Ms almost never precede a P1/P2 entry: 1-6 of 753 trades
  within two days. P1/P2 enters on trend continuation after the turn, while a
  W/M marks the turn itself, so the pattern adds no information to P1/P2.
- Verdict: no pass. P1/P2 is unchanged.

## Reproducibility

- Study code: `research/fx_lab/wm_shape_study.py`
- Full results: `artifacts/fx_lab/wm_shape_study_20260930/results.json`
- Trade ledger: `artifacts/fx_lab/wm_shape_study_20260930/trades.csv.gz`
- Parameter grid: `artifacts/fx_lab/wm_shape_study_20260930/grid.csv.gz`
- Causality audit: `artifacts/fx_lab/wm_shape_study_20260930/audit.json`
