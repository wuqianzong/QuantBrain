# OANDA Profile 5 research pipeline

This pipeline trains an OANDA-only version of Profile 5. It shares the active
MetaTrader strategy rule and eight feature definitions, but it does not use or
overwrite MetaTrader data or model files.

## Data and execution assumptions

- Indicators and triggers use OANDA bid candles.
- Buy entries use the next H1 ask open and buy exits use future bid candles.
- Sell entries use the next H1 bid open and sell exits use future ask candles.
- Stop loss is 1.5 times the closed signal-bar H1 ATR; take profit is 2.0 times it.
- The outcome horizon is 48 H1 bars.
- If stop and target are both touched in one candle, the label is a loss.
- The current H4 candle is reconstructed from information available at the
  decision time. Its later high, low, and close are never used for features.
- Financing, slippage, latency, and order rejection are not simulated.

All downloaded data, derived features, reports, and model candidates are kept
under `artifacts/oanda_profile5/`, which Git ignores. Credentials must stay in
the ignored `.env` file and are not written into research artifacts.

## Reproduce a run

From the repository root, activate the project Python environment and load the
local `.env`, then run:

```bash
python -m research.oanda_profile5.pipeline download \
  --start 2015-01-01T00:00:00Z --end 2026-09-06T00:00:00Z
python -m research.oanda_profile5.pipeline build
python -m research.oanda_profile5.pipeline train
```

The `all` command runs the three stages together. Specify an explicit end time
for a reproducible dataset. The raw and feature manifests contain file hashes.

For an apples-to-apples research comparison with the historical MetaTrader
trainer, reuse the downloaded OANDA candles and select its legacy label
contract:

```bash
python -m research.oanda_profile5.pipeline build \
  --label-contract metatrader-legacy
python -m research.oanda_profile5.pipeline train \
  --label-contract metatrader-legacy
```

This variant uses the closed H1 ATR and one bid-candle outcome stream, as the
MetaTrader trainer does. It is saved under distinct filenames and is never
promoted automatically because its single bid-candle exit labels do not match
OANDA's bid/ask-aware execution contract.

The superseded H4-risk experiment remains reproducible with
`--label-contract active-h4-spread`; its artifacts use `_h4_research` filenames.

## Promotion rule

The trainer always saves a research artifact so failed runs can be audited. It
does not edit `.env` or promote a model automatically. A candidate must first
pass the chronological walk-forward gate and then complete OANDA practice
forward testing before a person sets `QB_OANDA_MODEL_PATH`. Order submission
remains separately controlled by `QB_ENABLE_ORDER_SUBMISSION`.

The 2026-09-07 run regenerated the H1 strategy with the `mt5-standard-v1`
indicator contract and 1,500-bar causal history. The 2021–2026 spread-aware
walk-forward result remains `RESEARCH_ONLY`: profit factor 0.804, ROC AUC 0.502,
and -282.5 ATR units across 1,537 selected trades. A final leakage audit added
a 48-hour purge at annual and early-stopping boundaries; the definitive result
is profit factor 0.783, ROC AUC 0.497, and -328.5 ATR units across 1,605 trades.
The purged MetaTrader-style single-price control produced profit factor 0.849,
ROC AUC 0.499, and -223.5 ATR units across 1,619 trades. Only its small 2026
fold was positive; all other folds lost. Neither model may be used for order
decisions. The aligned evidence
is stored separately under `artifacts/oanda_profile5_mt5_aligned/`; the older
320-bar/Wilder artifacts remain preserved for lineage comparison.

## Profile 5 v2 research

The v2 experiment is deliberately separate from the legacy eight-feature
model. It fixes directionality and normalization problems and adds breakout
quality, multi-horizon momentum, volatility, session-adjusted quote activity,
spread, and H4 regime features. Its training uses a 48-hour purge anywhere a
training label could overlap a validation or test period.

```bash
python -m research.oanda_profile5.v2_pipeline all
```

An optional cross-currency experiment derives independent EUR and USD context
from OANDA H1 bid candles for EUR/GBP, EUR/JPY, EUR/CHF, GBP/USD, USD/JPY and
USD/CHF:

```bash
python -m research.oanda_profile5.v2_pipeline download-cross \
  --start 2015-01-01T00:00:00Z --end 2026-09-06T00:00:00Z
python -m research.oanda_profile5.v2_pipeline build-cross
python -m research.oanda_profile5.v2_pipeline train-cross
```

Both 2026-09-06 v2 experiments remain `RESEARCH_ONLY`. The EUR/USD-only
shallow XGBoost model produced walk-forward AUC 0.495; adding cross-currency
context produced 0.495. Logistic baselines produced AUC 0.509 and 0.511,
respectively. A small high-confidence cross-currency logistic subset was
profitable in aggregate but had only 87 trades and failed in 2023, 2025 and
2026. No v2 artifact has been connected to the live or practice trader.

## Timeframe sweep for the 2-ATR target

The ungated entry rule was also tested on OANDA EUR/USD M15, M30, H1, H2, H3,
H4 and H6 candles from 2015-02-09 through 2026-09-06. Every timeframe used its
own Bollinger Bands and ATR. Entries used the next strategy-candle open and
exits used M15 bid/ask candles, with a 1.5-ATR stop, 2-ATR target, and stop-first
handling when both barriers appeared inside one M15 candle.

Two holding-window interpretations were kept separate:

| Timeframe | 48-hour win rate | 48-hour implied PF | 48-bar elapsed time | 48-bar win rate | 48-bar implied PF |
|---|---:|---:|---:|---:|---:|
| M15 | 32.85% | 0.652 | 12 hours | 31.86% | 0.623 |
| M30 | 36.31% | 0.760 | 24 hours | 36.08% | 0.753 |
| H1 | 39.14% | 0.857 | 48 hours | 39.14% | 0.857 |
| H2 | 38.58% | 0.838 | 96 hours | 40.41% | 0.904 |
| H3 | 37.13% | 0.788 | 144 hours | 42.58% | 0.989 |
| H4 | 29.83% | 0.567 | 192 hours | 40.00% | 0.889 |
| H6 | 23.76% | 0.416 | 288 hours | 39.61% | 0.875 |

For an equal 48-hour opportunity, H1 is the best of the tested timeframes but
does not have an ungated edge. For the historical 48-*bar* rule, H3 is the best
research candidate, but its 42.58% win rate is just below the 42.86% theoretical
break-even rate and its performance is not stable in every year. The reported
profit factor is the payoff-ratio implication of the binary target-before-stop
label, not a complete portfolio simulation; financing, slippage and latency are
still excluded. Therefore the runtime remains on H1 and no model is promoted.

Reproduce the sweep after loading the ignored local `.env` credentials:

```bash
python -m research.oanda_profile5.timeframe_sweep download \
  --start 2015-01-01T00:00:00Z --end 2026-09-06T00:00:00Z
python -m research.oanda_profile5.timeframe_sweep sweep
```

The reproducible report and raw M15 candles are stored in the ignored
`artifacts/oanda_profile5/` tree.

## OANDA Profile 5 H3 research branch

**Indicator-lineage note (2026-09-07):** most detailed experiment tables below
describe the earlier Wilder-ATR lineage. The aligned `mt5-standard-v1` rebuild
is preserved under `artifacts/oanda_profile5_h3_mt5_aligned/`. Its fixed
2-ATR/48-bar baseline PF is 0.974; the uncapped RSI runner's recent PF is 1.017.
With one concurrent position, recent PF is 1.104 under moderate costs and 1.089
under the stored current-rate financing stress. Treat previous release-gate and
cross-instrument numbers as stale until they are regenerated from aligned
datasets.

H3 is now an isolated strategy contract rather than a runtime switch on the H1
strategy. It shares the canonical fresh Bollinger 20/2 breakout and 1.5/2 ATR
risk rule, but it uses H3 OANDA candles, H3 ATR, a 48-H3-bar (144-hour) label
window, and a unique future model. H12 is reserved as a possible proportional
context timeframe; it has not yet been accepted as a predictive feature group.

Build the initial ground-truth dataset from the downloaded M15 bid/ask history:

```bash
python -m research.oanda_profile5.h3_pipeline build
```

This creates derived H3 bid/ask and H12 bid candles plus the labeled candidate
dataset under `artifacts/oanda_profile5_h3/`. The initial build contains 2,021
candidates from 2015-01-21 through 2026-08-26, with a 42.65% target-before-stop
rate and implied profit factor of 0.992. Its status is
`RESEARCH_ONLY_NO_MODEL`: it cannot be selected by the OANDA runtime and does
not alter H1 or MetaTrader behavior.

See the [strategy catalog](../../docs/strategy-catalog.md) for unique IDs,
status definitions, retained MQL5 strategies, and the H3 promotion sequence.

### H3 entry-depth audit

The current trigger requires only a fresh crossing: the completed H3 candle
opens inside and closes outside the Bollinger 20/2 band. It does not require the
close to exceed the band by 2 ATR. The `2` in Bollinger 20/2 means two standard
deviations around its moving average.

The H3 dataset now records the directional distance from the relevant band as
`breakout_atr`. Its median is 0.30 ATR, its 90th percentile is 0.93 ATR, and
only 10 of 2,021 signals exceeded the band by 2 ATR. Consequently, a 2-ATR
entry threshold is too rare to support a reliable strategy conclusion.

The entry sweep selected a 0.50-ATR minimum using 2015–2020 development data:
it produced PF 1.18 on 328 development signals, but fell to PF 0.87 on 293
previously untouched 2021–2026 signals. That rule therefore failed validation.
A 1-ATR tail remains an exploratory feature: it produced 45.0% wins on only 80
test signals, with a wide 95% interval of 34.6%–55.9%, and its long/short
behavior reversed between the development and test eras. It is not accepted as
a hard entry rule.

For now, retain the fresh-crossing candidate generator and treat
`breakout_atr` as a continuous feature for the future H3 model. Reproduce the
threshold audit with:

```bash
python -m research.oanda_profile5.h3_entry_sweep
```

### H3 setup with lower-timeframe entry timing

The H3 setup was retained while M15, M30, and H1 were tested solely as causal
entry-timing layers during the next three hours. Each confirmation used a
completed lower-timeframe bid candle and entered at the following candle's
OANDA ask for buys or bid for sells. Stops, targets, and the 48-bar horizon
continued to use the original H3 contract.

| Entry timing | Development PF 2015–2020 | Test PF 2021–2026 |
|---|---:|---:|
| Immediate next H3 open | 1.074 | 0.910 |
| M15 directional confirmation | 1.088 | 0.939 |
| M15 band retest and resumption | 1.075 | 1.022 |
| M15 break of H3 signal extreme | 1.083 | 0.957 |
| M30 directional confirmation | 1.096 | 0.919 |
| M30 band retest and resumption | 1.056 | 0.985 |
| M30 break of H3 signal extreme | 1.074 | 0.864 |
| H1 directional confirmation | 1.019 | 0.909 |
| H1 band retest and resumption | 0.949 | 0.970 |
| H1 break of H3 signal extreme | 1.051 | 0.926 |

M30 directional confirmation was selected by the predeclared development
metric, but failed in the test period. The only aggregate test result above
one was the M15 band-retest/resumption rule. It entered 408 of 981 test setups
(41.6%), produced PF 1.022, and earned only 7.5 ATR units before financing,
slippage, and latency. It then declined from PF 1.42 in 2021 to 0.85 in 2026,
with every year from 2023 onward below one. This is a useful feature hypothesis,
not a validated replacement trigger.

The H3 runtime entry remains unchanged. Reproduce the analysis with:

```bash
python -m research.oanda_profile5.h3_lower_timeframe_entry
```

### H3 direction viability checkpoint

Before further entry tuning, the H3 result was decomposed into timeframe and
holding-period effects. Extending H1 from 48 to 144 hours left implied PF near
0.865, while H3 improved from 0.789 at 48 hours to 0.990 at 144 hours. H3
therefore adds structure beyond merely waiting longer. However, its 42.61% win
rate at 144 hours is not statistically above the 42.86% break-even rate; its
95% interval is 40.47%–44.78%.

Native OANDA H3 bid candles were compared with M15-derived H3 candles over 528
bars from June through August 2026. Every timestamp matched and maximum OHLCV
difference was zero, confirming the research aggregation contract for the
sample.

A 5,000-draw null benchmark compared the real triggers with random non-signal
H3 bars matched by year and BUY/SELL counts:

| Period | Profile 5 win rate/PF | Matched-random mean win rate/PF | Random draws at least as good |
|---|---:|---:|---:|
| 2015–2026 | 42.65% / 0.992 | 40.99% / 0.926 | 6.4% |
| 2021–2026 | 40.57% / 0.910 | 41.26% / 0.937 | 69.6% |

The complete history contains a weak historical effect, but the recent period
does not beat the matched null. In addition, 45.5% of candidate entries arrive
while a previous labeled trade would still be open, and maximum concurrency is
six. Independent-signal PF therefore cannot represent portfolio risk.

**Decision:** pause broad entry fine-tuning. H3 remains a potentially useful
candidate generator, not validated alpha. Continue only with bounded
falsification tests: cross-pair replication without retuning, predeclared
rolling regime tests, and a portfolio simulation including concurrency,
financing and slippage. If those fail, retire this trigger rather than search
more parameter combinations.

Reproduce the two main diagnostics with:

```bash
python -m research.oanda_profile5.h3_direction_audit
python -m research.oanda_profile5.h3_null_benchmark
```

### H3 loss-case audit

Losses were compared with winners using 15 causal entry-time diagnostics,
including breakout depth, candle body/range, close location, entry gap, H3 ATR
level and percentile, band width/expansion, short momentum, efficiency, and
quote activity. No feature met the predeclared combination of false-discovery
control, direction stability, and material AUC in both 2015–2020 and
2021–2026. The strongest continuous signal was H3 ATR percentile, but its AUC
was only 0.532 and its FDR-adjusted q-value was 0.197.

Two post-hoc hypotheses deserve falsification on new data, not promotion:

- Signals at 09:00 UTC had PF 1.12 in development and 1.27 recently, but the
  combined sample is only 281 and it was discovered after comparing all eight
  H3 start hours.
- Signals with H3 ATR at or above the rolling 90th percentile had PF 1.20 in
  development and 1.18 recently, but still failed badly in 2016, 2017, 2023,
  and 2024. The threshold has no untouched historical holdout remaining.

The post-entry paths reveal two different failure families among 1,159 losses:

| Loss path | Count | Share of losses |
|---|---:|---:|
| Never reached +0.25 ATR | 354 | 30.5% |
| Reached +0.25 to +1.0 ATR | 486 | 41.9% |
| Reached +1.0 to +1.5 ATR, then reversed | 181 | 15.6% |
| Reached at least +1.5 ATR, then reversed | 138 | 11.9% |

The median losing trade first traveled +0.53 ATR in its favor. About 27.5% of
losses reached +1 ATR before eventually hitting the stop, and 73.0% of losses
hit the stop within 24 hours. This suggests both a false-breakout problem and a
profit-giveback problem. The latter may justify a separately validated dynamic
exit experiment, but post-entry information cannot be used as an entry feature
and moving stops could also damage eventual winners.

Reproduce the audit with:

```bash
python -m research.oanda_profile5.h3_loss_analysis
```

### H3 directional-speed early exit

A causal early-exit experiment tested whether a trade should be closed when
its recent progress is statistically too slow to reach the +2 H3-ATR target
before the 48-H3-bar deadline. Directional executable-price changes were
measured on the latest 30 completed M15 bars and normalized by the entry H3
ATR. The null hypothesis was that mean speed remained at least the speed
required to cover the remaining target distance. An exit occurred only when a
one-sided Newey-West upper confidence bound fell below that requirement.

| Rule | Development PF 2015–2020 | Test PF 2021–2026 | Test speed exits |
|---|---:|---:|---:|
| No speed exit | 1.079 | 0.910 | 0 |
| 1% level, one rejection | 1.075 | 0.896 | 217 |
| 1% level, three consecutive rejections | 1.097 | 0.900 | 125 |
| 5% level, one rejection | 0.984 | 0.805 | 469 |
| 5% level, three consecutive rejections | 1.065 | 0.840 | 332 |

The predeclared 5% interpretation was decisively worse than doing nothing. The
strictest sensitivity rule improved development net P&L but did not survive the
recent period. Across the full sample, its 220 exits included 54 trades that
would later have reached +2 ATR and 166 eventual losses. Avoiding part of those
losses was not enough to compensate reliably for truncating the right tail.

This rejects the deterministic formulation, not every possible path-aware exit.
Barrier hitting is probabilistic: a trade can reach +2 ATR despite a low or
negative 30-bar mean, and repeated overlapping tests complicate the nominal
significance level. Any successor should estimate conditional target-versus-stop
probability from full path characteristics and validate it out of sample rather
than interpret required distance divided by remaining time as a hard minimum
drift.

**Decision:** do not add this exit to the H3 strategy or runtime. It remains a
reproducible research-only falsification result. Reproduce it with:

```bash
python -m research.oanda_profile5.h3_speed_exit
```

### H3 average-RSI path study

The proposed trend-strength pattern was tested with OANDA M15 bid-close
RSI(14), averaged over 30 completed M15 bars. BUY trades use RSI directly;
SELL trades use `100 - RSI`, so a direction-aligned value of at least 60 means
average RSI at least 60 for BUY or at most 40 for SELL. Each fixed checkpoint
contains only trades still open after that bar.

| Checkpoint after entry | Surviving trades | Winner median | Loss median | AUC | Win rate when directional average RSI >=60 |
|---|---:|---:|---:|---:|---:|
| 30 M15 bars (7.5h) | 1,565 | 60.62 | 56.82 | 0.667 | 59.7% (645 trades) |
| 60 M15 bars (15h) | 1,202 | 53.43 | 50.32 | 0.652 | 73.2% (97 trades) |
| 96 M15 bars (24h) | 653 | 53.20 | 48.83 | 0.669 | 77.4% (53 trades) |
| 192 M15 bars (48h) | 209 | 51.43 | 48.49 | 0.611 | 70.0% (10 trades) |

The 30-bar relationship is monotonic: win rates were 19.8% at directional RSI
45–50, 30.2% at 50–55, 42.2% at 55–60, and 59.7% at 60 or above. It remained
present across BUY (AUC 0.665) and SELL (AUC 0.669). At the first checkpoint,
the 60 threshold produced 65.1% winners in 2015–2020 and 53.6% in 2021–2026.

This is materially stronger path separation than the deterministic speed
test, but it is not yet an exit backtest. It conditions on survival to each
checkpoint, and the observed label says only what eventually happened under
the original stop/target contract. The next experiment must simulate the
actual price received by an RSI-triggered exit and quantify saved losses versus
sacrificed winners. No RSI exit has been added to runtime.

Reproduce the descriptive study with:

```bash
python -m research.oanda_profile5.h3_rsi_path_analysis
```

### H3 statistical average-RSI exit

The descriptive RSI pattern was converted into an executable-price backtest.
The null hypothesis is that the mean of the latest 30 direction-aligned M15
RSI(14) observations is at least a reference strength level. A one-sided
Newey-West upper confidence bound below the reference rejects that null and
exits at the current OANDA bid close for BUY or ask close for SELL. Reference
levels 50, 55, and the proposed 60 were tested at 1% and 5% significance.

Testing after every M15 bar failed. Even the most conservative rolling RSI-50
variant reduced 2021–2026 PF from 0.910 to 0.851. Repeated testing eventually
mistakes ordinary pauses for trend failure and exits 39% of recent trades.

A single test after the first 30 M15 bars behaved differently:

| One-time rule at 7.5h | Development PF / net ATR | Recent PF / net ATR | Full net ATR / max DD |
|---|---:|---:|---:|
| No RSI exit | 1.079 / +67.9 | 0.910 / -78.5 | -10.6 / 131.5 |
| H0 mean >=60, reject at 1% | 1.071 / +52.1 | 0.918 / -62.2 | -10.1 / 99.1 |
| H0 mean >=60, reject at 5% | 1.103 / +71.2 | 0.899 / -73.1 | -1.9 / 99.6 |

The 1% rule exited 204 recent trades: 152 eventual losses and 52 eventual
winners. It saved about 140.6 ATR from the losses while sacrificing about
124.3 ATR from winners, improving recent net P&L by roughly 16.3 ATR. The 5%
rule improved full-history net P&L and drawdown, but its recent PF was slightly
worse than baseline.

**Decision:** reject continuous rolling RSI hypothesis testing. Retain the
one-time RSI-60 test as a promising research-only risk overlay, not a deployed
exit. It has no untouched historical holdout, uses an approximate distribution
for bounded and dependent RSI observations, and still needs walk-forward,
cost, concurrency, and cross-pair validation.

Reproduce the exit study with:

```bash
python -m research.oanda_profile5.h3_rsi_exit
```

### H3 Student-t RSI threshold sweep

The one-time 30-M15-bar exit was retested with Student-t critical values
(`df=29`) and RSI strength thresholds 56 through 64. Significance levels were
1%, 2.5%, and 5%. Parameters were selected only on 2015–2020 by maximum net ATR,
with lower drawdown as the tie-breaker, before examining 2021–2026.

The development-selected setting was threshold 56 at 1%:

| Result | No exit | Selected Student-t exit | Normal bound at same parameters |
|---|---:|---:|---:|
| Development PF / net ATR | 1.079 / +67.9 | 1.095 / +78.6 | 1.091 / +75.0 |
| Recent PF / net ATR | 0.910 / -78.5 | 0.902 / -82.1 | 0.901 / -83.2 |
| Recent max drawdown | 131.5 | 131.9 | 130.1 |

Student-t was modestly more conservative and slightly better than the normal
bound at the selected parameters, but the development improvement did not
validate. Thresholds near 60 continued to compress risk: threshold 60 at 5%
reduced recent net loss to -70.1 ATR and drawdown to 100.4 ATR, but recent PF
declined to 0.904 and development net profit slipped slightly to +66.6 ATR.

**Decision:** changing the critical distribution and tuning the threshold does
not establish a reliable expectancy improvement. The RSI-60 area remains
interesting as a drawdown-control overlay, not as validated alpha. Do not
promote any swept setting; further evaluation should use walk-forward selection
or genuinely new data rather than choose the best full-history row.

Reproduce the sweep with:

```bash
python -m research.oanda_profile5.h3_rsi_t_sweep
```

### H3 RSI exit-timing sweep

Timing was varied while holding the statistical rule fixed: direction-aligned
M15 RSI(14), a 30-observation mean, H0 mean RSI at least 60, 5% Student-t
rejection, and one test per trade. The timing candidates were fixed elapsed
times, first adverse closes from -0.5 to -1.25 ATR, and two +1 ATR profit-
giveback events. Adverse triggers use executable closes, not intrabar extremes.

| Timing | Development PF / net ATR | Recent PF / net ATR | Recent max DD |
|---|---:|---:|---:|
| No RSI exit | 1.079 / +67.9 | 0.910 / -78.5 | 131.5 |
| Fixed 30 M15 bars | 1.096 / +66.6 | 0.904 / -70.1 | 100.4 |
| Fixed 96 M15 bars | 1.041 / +29.6 | 0.930 / -51.1 | 84.6 |
| First close at -1.0 ATR | 1.036 / +28.6 | 0.893 / -84.5 | 117.9 |
| Reach +1.0, give back to +0.5 ATR | 1.034 / +26.7 | 0.905 / -76.0 | 116.2 |

The proposed -1 ATR trigger failed in both periods. In 2021–2026 it exited 335
eventual losses at an average -1.11 ATR, but also 44 eventual winners at an
average -1.08 ATR. With the hard stop only 0.5 ATR farther away, the loss
savings could not reliably pay for eliminating those recoveries.

The fixed 96-bar result looks strong only in the recent period and destroys
more than half the development profit, so selecting it after seeing that row
would be regime-specific overfitting. Maximum development net ATR selects the
original fixed 30-bar timing. It reduces drawdown consistently, but still does
not improve PF in both periods.

**Decision:** do not use price reaching -1 ATR as the RSI-check trigger and do
not promote a later checkpoint based on its recent-only result. The fixed
7.5-hour check remains the least-bad research risk overlay; none of the timing
variants establishes stable alpha.

Reproduce the timing study with:

```bash
python -m research.oanda_profile5.h3_rsi_timing_sweep
```

### H3 RSI decision at profitable crossings

The intended profit-management rule was tested separately from the adverse
timing study. At the first completed executable M15 close crossing +0.5, +1.0,
or +1.5 H3 ATR, the latest 30 market RSI(14) observations were evaluated. This
window may include pre-entry history when the crossing happens early. H0
remained mean direction-aligned RSI at least 60, rejected at 5% with a
Student-t critical value. A rejection banks profit at the actual close;
otherwise the original +2/-1.5 ATR contract continues.

| Profit crossing | Development PF / net ATR | Recent PF / net ATR | Full PF / net ATR | Recent max DD |
|---|---:|---:|---:|---:|
| No RSI decision | 1.079 / +67.9 | 0.910 / -78.5 | 0.994 / -10.6 | 131.5 |
| +0.5 ATR | 1.089 / +66.1 | 0.912 / -68.8 | 0.998 / -2.7 | 105.9 |
| +1.0 ATR | 1.064 / +51.2 | 0.915 / -70.1 | 0.988 / -18.9 | 113.1 |
| +1.5 ATR | 1.076 / +63.8 | 0.934 / -56.5 | 1.004 / +7.3 | 110.3 |

Development-only selection among the three crossings chooses +0.5 ATR. It
raises PF in both periods, improves recent net P&L by 9.7 ATR, and reduces
recent maximum drawdown by 25.6 ATR, although development net P&L declines by
1.8 ATR. Its 160 recent exits banked an average +0.68 ATR; 63 would otherwise
have become losses and 97 would have reached the +2 ATR target.

The +1.5 ATR row is stronger recently and makes the full sample marginally
positive, but it was not selected by development. Its benefit relies on only
28 full-history eventual losses being converted from -1.5 ATR to an average
+1.60 ATR, while 182 eventual winners are truncated near +1.63 ATR. This
payoff logic is plausible, but the small rescued-loss count makes the estimate
fragile and choosing it after viewing recent results would be post-hoc.

**Decision:** retain +0.5 ATR as the predeclared candidate for further
walk-forward/cost/concurrency validation. Keep +1.5 ATR as a secondary
falsification candidate, not the selected rule. Neither is deployed, and even
the best recent variant leaves the underlying strategy unprofitable.

Reproduce the corrected crossing study with:

```bash
python -m research.oanda_profile5.h3_rsi_profit_crossing
```

### H3 incremental +0.5 ATR RSI ladder

The profit decision was then evaluated incrementally. Each trade may be tested
once at its first completed executable-close crossing of +0.5, +1.0, and +1.5
ATR. A non-rejection continues toward the next rung or the +2 ATR target; a
rejection of H0 mean direction-aligned RSI at least 60 banks the current close.

Because this creates up to three tests per trade, nominal 5% per rung was
compared with a Bonferroni family-wise 5% level (1.67% per rung) and a strict 1%
level:

| Incremental rule | Development PF / net ATR | Recent PF / net ATR | Full PF / net ATR | Recent max DD |
|---|---:|---:|---:|---:|
| No RSI ladder | 1.079 / +67.9 | 0.910 / -78.5 | 0.994 / -10.6 | 131.5 |
| Nominal 5% each | 1.087 / +61.7 | 0.920 / -59.6 | 1.001 / +2.1 | 91.0 |
| Bonferroni 1.67% each | 1.084 / +61.9 | 0.921 / -61.0 | 1.001 / +1.0 | 97.6 |
| Strict 1% each | 1.071 / +53.8 | 0.917 / -64.7 | 0.993 / -10.9 | 101.4 |

The Bonferroni version made 505 full-history exits: 291 at +0.5, 143 at +1.0,
and 71 at +1.5 ATR. In the recent period it exited 218 trades, raised PF by
0.011, improved net P&L by 17.5 ATR, and reduced maximum drawdown by 33.9 ATR.
Development PF and drawdown also improved, but development net profit declined
by 6.0 ATR.

The improvement is not uniform: the Bonferroni ladder improved net P&L in only
6 of 12 individual years and 3 of 6 recent years. It also truncates many more
eventual winners than losses (351 versus 154 across the full sample); the
economics work because rescued losses are converted from -1.5 ATR into positive
profits. This makes the result sensitive to a relatively small loss subset.

**Decision:** carry the Bonferroni ladder forward as the statistically
principled research candidate. It improves aggregate PF and drawdown across
both chronological periods, but its yearly instability and the still-negative
recent strategy expectancy prevent deployment.

Reproduce the ladder study with:

```bash
python -m research.oanda_profile5.h3_rsi_profit_ladder
```

### H3 uncapped +0.5 ATR RSI runner

The +2 ATR take-profit was removed while retaining the -1.5 ATR stop and the
144-hour horizon. At every newly reached +0.5 ATR executable-close rung, the
latest 30 direction-aligned M15 RSI(14) observations are tested against H0 mean
RSI at least 60. A rejection exits; otherwise the position continues without a
profit cap.

| Uncapped rule | Development PF / net ATR | Recent PF / net ATR | Full PF / net ATR | Recent max DD |
|---|---:|---:|---:|---:|
| Original +2 ATR cap | 1.079 / +67.9 | 0.910 / -78.5 | 0.994 / -10.6 | 131.5 |
| No cap and no RSI exit | 0.978 / -26.2 | 0.820 / -201.6 | 0.901 / -227.8 | 287.0 |
| No cap; nominal 5% each rung | 1.080 / +64.0 | 1.006 / +4.9 | 1.042 / +69.0 | 105.4 |
| No cap; fixed 1.67% each rung | 1.051 / +43.4 | 0.967 / -28.5 | 1.009 / +14.9 | 111.7 |
| No cap; alpha-spending family 5% | 1.078 / +69.0 | 0.838 / -147.3 | 0.956 / -78.4 | 185.3 |

The nominal 5% runner realizes a genuine right tail: across the full sample,
286 trades finish above +2 ATR, 147 above +3 ATR, and 54 above +5 ATR. Its 90th,
95th, and 99th percentile outcomes are +2.51, +3.69, and +6.99 ATR, with a
maximum +12.05 ATR. Recent results include 147 trades above +2 ATR and 28 above
+5 ATR.

The result depends on repeated opportunities to exit. A mathematically valid
alpha-spending policy becomes extremely reluctant to reject at later rungs and
allows too many runners to reverse into the -1.5 ATR stop. Nominal 5% at every
rung therefore cannot retain a literal family-wise hypothesis-test
interpretation; it is better understood as an RSI-based discrete trailing-exit
rule whose threshold was motivated statistically.

Yearly stability remains weak. The nominal runner is profitable in 6 of 12
years and only 2 of 6 recent years; aggregate recent profitability is heavily
supported by 2022 and 2026. Financing, slippage, concurrency, and the partial
2026 sample could remove the small recent +4.9 ATR margin.

**Decision:** this is the strongest exit architecture found so far and deserves
cost-aware walk-forward and portfolio validation. Do not deploy it yet. The
uncapped position without repeated RSI exits is decisively rejected.

Reproduce the uncapped study with:

```bash
python -m research.oanda_profile5.h3_rsi_uncapped_runner
```

### H3 ATR-rung-specific RSI gates

To test whether the RSI null should vary with accumulated profit, uncapped
development trades were observed at each +0.5 ATR close rung. An event was
called a successful continuation when it subsequently reached the next +0.5
ATR rung before the stop. Outcomes still open at the historical data boundary
were censored. Each H0 reference was learned from the
2015–2020 mean RSI of successful continuations and shrunk toward the global
successful-continuation mean with a 50-event prior. Rungs at +3.5 ATR and above
were pooled to control sparsity.

| Profit rung | Learned H0 reference | Development AUC for next-rung continuation |
|---|---:|---:|
| +0.5 ATR | 60.29 | 0.516 |
| +1.0 ATR | 59.04 | 0.452 |
| +1.5 ATR | 59.16 | 0.494 |
| +2.0 ATR | 58.83 | 0.504 |
| +2.5 ATR | 58.93 | 0.474 |
| +3.0 ATR | 59.38 | 0.554 |
| +3.5 ATR and above | 59.74 | 0.521 |

Successful runners tolerate slightly lower average RSI after the first rung,
but the learned differences are small and the within-rung discriminatory power
is weak. Average RSI at the crossing is generally not a useful predictor of
whether price reaches the very next rung.

| Uncapped gate | Development PF / net ATR | Recent PF / net ATR | Full PF / net ATR | Recent max DD |
|---|---:|---:|---:|---:|
| Constant RSI 60 | 1.123 / +100.6 | 1.051 / +42.6 | 1.086 / +143.3 | 104.4 |
| Learned rung-specific RSI | 1.119 / +100.2 | 1.034 / +29.5 | 1.076 / +129.7 | 90.1 |

Removing the 48-H3-bar deadline improves both variants. The dynamic gate still
does not beat the constant gate: it gives up 13.1 recent ATR and 13.5 full-period
ATR, although its recent drawdown is 14.2 ATR lower. Its full-period drawdown is
also worse (131.5 versus 108.1 ATR), so the apparent recent drawdown benefit is
not stable enough to justify the extra fitted parameters.

**Decision:** reject rung-specific mean-RSI references as an expectancy
improvement. Keep constant RSI 60 as the simpler uncapped research candidate.
If gates are revisited, they should be learned from richer path features and
walk-forward economic outcomes, not the rung-wise RSI mean alone.

Reproduce the dynamic-gate study with:

```bash
python -m research.oanda_profile5.h3_rsi_dynamic_gate
```

### H3 uncapped holding horizon

The 48-H3-bar/144-hour deadline was removed from the constant-RSI-60 uncapped
runner. The -1.5 ATR stop and nominal 5% RSI decision at every newly reached
+0.5 ATR close rung remain unchanged. Positions continue until an RSI exit or
stop; historical-data-end positions would be censored, but all 2,021 trades
resolved before the available M15 data ended.

| Holding horizon | Development PF / net ATR | Recent PF / net ATR | Full PF / net ATR | Full max DD |
|---|---:|---:|---:|---:|
| 48 H3 bars / 144h | 1.080 / +64.0 | 1.006 / +4.9 | 1.042 / +69.0 | 105.4 |
| No time cap | 1.123 / +100.6 | 1.051 / +42.6 | 1.086 / +143.3 | 108.1 |

Only 50 trades run beyond 144 hours. Extending them adds +74.3 ATR in total:
+36.6 in 2015–2020 and +37.7 in 2021–2026. The extension improves net P&L in
8 of 12 years. At 144 hours, 46 of these trades were profitable and worth
+130.1 ATR collectively. At final resolution only 26 remained profitable and
24 had reached the -1.5 ATR stop, but the surviving runners increased the
group total to +204.4 ATR.

Typical holding time barely changes: median remains 17.75 hours and the 95th
percentile remains 95.5 hours. Tail exposure changes materially: the 99th
percentile becomes 242.4 hours, 50 trades exceed 144 hours, four exceed 30
days, and the maximum is 1,506.75 hours (62.8 days). Maximum realized trade
profit rises from +12.05 to +28.08 ATR, with 17 trades finishing above +10 ATR.

**Decision:** removing the time cap is historically promising and improves
both chronological periods, but it creates concentrated tail dependence,
rollover/financing exposure, and long-lived overlapping positions. It remains
research-only until financing, portfolio concurrency, and a profit-protection
rule for runners that stop making new +0.5 ATR highs are evaluated.

Reproduce the horizon study with:

```bash
python -m research.oanda_profile5.h3_rsi_unlimited_horizon
```

### H3 uncapped portfolio, financing, and equity validation

Independent overlapping trades materially misstate deployable performance.
Applying the OANDA-compatible rule of at most one open EUR/USD position leaves
1,023 trades, a median 84 trades per year, and at least 69 trades in every full
calendar year from 2015 through 2025. Under embedded historical bid/ask spread,
the one-position portfolio has full PF 1.159 and recent PF 1.207. With 0.10 pip
slippage per side and a conservative symmetric 0.25 pip daily financing debit,
the corresponding results are PF 1.130 and 1.175.

The practice account instrument metadata observed on 2026-09-07 reports an
annual EUR/USD financing rate of -2.19% for longs and +0.67% for shorts. At the
then-current 1.16138 midpoint, these are approximately -0.697 and +0.213 pips
per charged financing day. Applying those rates by side, using the normal
17:00 New York rollover and three-day Wednesday charge plus 0.10 pip slippage
per side, produces:

| Period | Trades | PF | Net ATR |
|---|---:|---:|---:|
| Development 2015–2020 | 556 | 1.082 | +37.3 |
| Recent 2021–2026 | 467 | 1.163 | +66.4 |
| Full history | 1,023 | 1.120 | +103.6 |

This is a forward cost stress, not a reconstruction of historical swaps: OANDA
does not provide a historical instrument-rate series through the account
instrument response, and historical holiday adjustments are unavailable. The
model uses the normal weekly schedule rather than applying the rate snapshot's
temporary calendar adjustment to all years. OANDA documents that instrument
rates are decimals, financing days are account-specific, and daily financing
is applied at 17:00 New York.

At fixed fractional stop risk under the current-rate scenario, 0.25% risk per
trade produces approximately 1.48% annualized return with 10.2% M15
mark-to-market drawdown; 0.50% risk produces 2.83% annualized return with 19.4%
drawdown. The return-to-drawdown ratio remains weak. Increasing risk scales the
drawdown faster than it resolves the strategy's modest edge.

A development-selected 12-hour post-exit cooldown reduced development
drawdown but failed recent validation, cutting recent moderate-cost PF from
1.175 to 1.059. The zero-cooldown, one-position policy therefore remains the
simpler candidate.

**Decision:** keep the unlimited horizon and one-position cap for shadow
testing, with 0.25% stop risk as the maximum initial paper-risk reference. Do
not promote to order submission: 2016 remains sharply negative, the annual
bootstrap interval still crosses zero, the inspected recent period is not a
pristine holdout, and exact historical financing is unavailable.

Reproduce these studies with:

```bash
python -m research.oanda_profile5.h3_portfolio_cost_validation
python -m research.oanda_profile5.h3_financing_calibration
python -m research.oanda_profile5.h3_portfolio_equity_validation
python -m research.oanda_profile5.h3_portfolio_cooldown_sweep
```

### Frozen USD/JPY replication and two-instrument portfolio

The complete H3 entry and uncapped RSI exit rule was frozen before downloading
USD/JPY. No Bollinger, ATR, RSI, checkpoint, stop, or horizon parameter was
retuned. The separately downloaded OANDA M15 bid/ask history contains 290,481
aligned bars per price side and generates 2,147 H3 candidates.

With at most one USD/JPY position, the frozen rule has 882 resolved trades,
gross PF 1.171, and 2021–2026 gross PF 1.232. Applying 0.10 pip slippage per
side and the 2026-09-07 OANDA rate snapshot (+2.04% long, -3.56% short) as a
forward financing stress produces full PF 1.134 and recent PF 1.233. The
development period falls to PF 1.048, so this is useful replication rather
than independent proof of a strong standalone strategy. One trade open at the
data boundary is censored and excluded from realized statistics.

EUR/USD and USD/JPY monthly costed ATR P&L have only 0.069 correlation. Combining
the two frozen one-position streams produces:

| Period | Trades | PF | Net ATR |
|---|---:|---:|---:|
| Development 2015–2020 | 1,019 | 1.066 | +57.4 |
| Recent 2021–2026 | 886 | 1.196 | +151.4 |
| Full history | 1,905 | 1.127 | +208.8 |

The year-block bootstrap mean is +17.4 ATR per year with a 95% interval from
+2.7 to +32.4 ATR and a 99.1% resampled probability of a positive annual mean.
Ten of twelve calendar years are positive after the forward cost stress;
2016 and 2019 remain negative. At 0.25% stop risk per position (0.50% maximum
nominal risk with both instruments open), realized-exit compounding gives
approximately 2.89% annualized return and 7.03% realized drawdown. Both
positions are simultaneously open during 38.4% of invested time. The completed
synchronized M15 portfolio simulation gives approximately 2.98% annualized
return and 8.01% mark-to-market drawdown at the same risk. At 0.50% risk per
position, estimated return rises to 5.75% but drawdown rises to 15.24%; the
lower risk is the more defensible shadow reference.

**Decision:** cross-instrument replication materially strengthens the evidence
that the rule captures trend persistence rather than an EUR/USD-only accident,
and the combined trade count is sufficient for research inference. It does not
yet authorize practice orders: historical side-specific financing remains
unavailable and no future shadow sample exists.

Reproduce with:

```bash
python -m research.oanda_profile5.h3_cross_instrument_replication \
  --instrument USD_JPY \
  --source artifacts/oanda_profile5_usdjpy \
  --dataset artifacts/oanda_profile5_h3_usdjpy/features/profile5_oanda_h3_candidates.csv.gz \
  --report artifacts/oanda_profile5_h3_usdjpy/reports/frozen_uncapped_replication.json
python -m research.oanda_profile5.h3_two_instrument_portfolio
python -m research.oanda_profile5.h3_two_instrument_mtm
```

### Forward-gate sample calibration

The positive-net and PF-at-least-1.05 shadow rule was calibrated on every
contiguous trade window in the frozen, cost-stressed two-instrument history.
The centered-null column subtracts the full historical mean while preserving
the observed ordered variation; it is an approximate no-edge diagnostic, not
a formal independent test.

| Resolved trades | Strategy-window pass rate | Centered-null false-pass rate | Median calendar span |
|---:|---:|---:|---:|
| 50 | 52.2% | 41.7% | 104 days |
| 75 | 55.1% | 41.6% | 156 days |
| 100 | 59.1% | 40.6% | 210 days |
| 150 | 64.4% | 43.5% | 324 days |
| 250 | 73.5% | 39.1% | 559 days |
| 500 | 83.0% | 36.2% | 1,102 days |

**Decision:** 75 trades over at least six months is retained only as the gate
from orderless shadow observation to very small practice trading. It is too
noisy to certify profitability. Live review requires at least 12 continuous
months and 150 untouched shadow-plus-practice trades and must combine that
evidence with the long historical portfolio, yearly breadth, cost stress, and
perfect implementation parity. The shadow interval remains unavailable for
threshold tuning.

Reproduce with:

```bash
python -m research.oanda_profile5.h3_forward_gate_calibration
```

### Entry-information bound, exit audit and learned exit policy (2026-09-07)

Six scripts extend the H3 evidence to all seven majors (2015-2026) plus the
untouched 2005-2014 EUR/USD and USD/JPY holdout, with a purged pooled
walk-forward and reverse-time testing. Pooled costed expectancy of the frozen
rule is -0.108 ATR per trade (PF 0.881, 14,583 trades). Entry gates with up to
60 features reach out-of-sample AUC 0.54 against a required 0.65; the RSI exit
test behaves as a fixed threshold near 57.5 with no era-stable setting; a
learned rung-exit policy underperforms the frozen rule. The full analysis and
the successor protocol are in
`docs/architecture/profile5-h3-profitability-analysis.md`.

```bash
python -m research.oanda_profile5.h3_context_gate_panel
python -m research.oanda_profile5.h3_context_gate_experiment
python -m research.oanda_profile5.h3_confirmation_entry
python -m research.oanda_profile5.h3_exit_policy_panel
python -m research.oanda_profile5.h3_exit_policy_experiment
python -m research.oanda_profile5.h3_entry_refinement_experiment
```

Outputs are written to the ignored `artifacts/oanda_profile5_h3_context_gate/`.
