# W/M strategy with RSI and MACD confirmation

Date: 2026-09-30

## Decision

RSI and MACD remove some bad W/M trades, but they do not create a reliable
standalone FX strategy. No indicator rule stayed profitable through design,
validation and the untouched final test. Do not enable this strategy for demo
or live execution.

This is an independent strategy exploration. It does not use or modify P1/P2.

## Fixed research protocol

The causal W/M geometry and execution model from the preceding study were kept
fixed. Indicator rules were selected using 2015-2020 only, checked on 2021-2023,
and evaluated on the untouched period from January 2024 through 4 September
2026.

The standard indicators were:

- RSI(14), using Wilder-style exponential smoothing.
- MACD(12,26,9).

The tested rules included:

- RSI divergence between the first and second pivot, with zero and three-point
  minimum improvement;
- RSI 35/65 and 40/60 overbought/oversold context;
- RSI crossing the 50 centerline by the neckline break;
- MACD histogram divergence between the pivots;
- MACD direction and histogram sign at the neckline break;
- a MACD crossover after the second pivot and before the neckline break;
- RSI/MACD combinations and a two-of-three confirmation score.

All trades retained next-bar bid/ask execution, 0.1 pip slippage per side,
conservative financing, stop-first ambiguous bars and non-overlapping exposure.
The indicator filters were applied before backtesting so removing one trade
could legitimately make a later signal tradable.

## Design-selected results

| Timeframe | Selected indicator rule | Design mean R | Validation mean R | Final-test mean R | Final PF |
|---|---|---:|---:|---:|---:|
| M15 | RSI extreme + MACD pivot divergence | -0.100 | -0.192 | -0.011 | 0.97 |
| H1 | MACD crossover after second pivot | +0.044 | -0.047 | -0.080 | 0.76 |
| H4 | RSI pivot divergence | -0.002 | -0.173 | -0.039 | 0.89 |
| D1 | RSI pivot divergence | +0.018 | +0.031 | -0.136 | 0.61 |

The D1 RSI result is the most instructive failure. It improved the unfiltered
strategy in all three periods and was profitable in the first two, but the
final test lost 8.15 R over 60 trades. The behavior did not persist.

The H1 MACD crossover was profitable in design (+18.2 R over 410 trades), then
lost 10.7 R in validation and 14.8 R in the final test. It is a classic example
of a plausible confirmation rule that does not survive time.

The block bootstrap shows that several filters significantly reduce losses
relative to the unfiltered strategy. That is different from producing positive
expectancy. For example, H1 MACD improved final-period daily return versus the
baseline with a 95% bootstrap interval of +0.005 to +0.023 R per calendar day,
but the filtered strategy still averaged -0.080 R per trade.

## Pair observations

The filtered H1 rule was recently positive for AUD/USD (+0.120 R), USD/CAD
(+0.065 R) and USD/JPY (+0.149 R). The same portfolio still lost because those
results were offset by EUR/USD, NZD/USD and USD/CHF, and the pair-level signs
were not stable in earlier periods.

The filtered H4 rule was recently positive on four pairs, but it lost badly in
validation and remained negative as a portfolio. Selecting only the current
winners would use the final test as a tuning set.

No pair/timeframe/indicator combination has enough stable chronological
evidence to be called suitable.

## Interpretation

RSI divergence expresses weakening downside or upside momentum between the two
pivots. MACD crossover expresses momentum turning after the second pivot. Both
ideas are logically aligned with W/M reversal structure, and the results show
that they can rank trades. Their information is insufficient to overcome the
strategy's unstable regime dependence and retail execution costs.

A future round should change the economic hypothesis rather than tune more RSI
or MACD periods. Possible additions are a prior-trend requirement, volatility
contraction between pivots, breakout displacement and volume, or a
higher-timeframe support/resistance condition. Any such round needs another
untouched period or different instruments because the current final period has
now been examined.

## Reproducibility

- Code: `research/fx_lab/wm_indicator_study.py`
- Full results: `artifacts/fx_lab/wm_indicator_study_20260930/results.json`
- All variants: `artifacts/fx_lab/wm_indicator_study_20260930/variant_results.csv`
- Selected trades: `artifacts/fx_lab/wm_indicator_study_20260930/selected_trades.csv.gz`
