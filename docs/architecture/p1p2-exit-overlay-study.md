# Profile 1/2: exit-overlay study and out-of-sample check

Date: 2026-09-08. Rules under test: `RuleBasedTrendEntries.profile1()` and
`profile2()` with the shared `UptrendExitFamily` / `DowntrendExitFamily`.
Neither the entry rules nor the exit families were modified. Every variant is
an overlay applied after the family decision in a research copy of the
replay; overlays may only tighten a stop or close a trade earlier.

## 1. Question and design

Can the P1/P2 exits be improved without changing them, and does the
2020-2025 EUR/USD result (237 trades, PF 1.598, +68.5 R) hold outside that
sample?

Seven overlays were fixed before any run, each with one parameter setting
and an economic reason:

| Overlay | Rule | Reason |
|---|---|---|
| never_loosen | The family may not move a stop away from price | Families loosen stops on 1,405 bars in 209 of 237 trades |
| initial_stop_cap | Stop never worse than the entry stop | Cap losses at 1 R |
| time_stop_12h4 | Close after 12 H4 bars (48 h) if profit is at or below zero | Losing trades have a 24 h median hold, winners 96 h |
| breakeven_2r | Once open profit reaches 2 R, stop floor at entry plus spread | 4 of 74 trades reaching 2 R ended negative |
| trail_2atr_from_3r | Once 3 R is reached, stop floor at best close minus 2 H4 ATR | Standard profit trail |
| giveback_50_from_6r | Once 6 R is reached, close when profit falls to half of the maximum | Runner protection |
| protective_combo | never_loosen + breakeven_2r + trail_2atr_from_3r | Combined protection |

Controls: the unchanged baseline and the entry-only fixed stop/target run.

Datasets: the original EUR/USD 2020-2025 M5 replay (in-sample), plus three
panels downloaded for this study and not previously used: EUR/USD 2015-04 to
2018-12, GBP/USD 2020-2025, AUD/USD 2020-2025. Same execution model
throughout: OANDA bid/ask M5 bars, stop-first, 0.1 pip slippage per side,
1,000 units, one position at a time. The research harness reproduces the
stored 2020-2025 ledger exactly (237 trades, PF 1.598, +$318.35).

Selection rule, fixed in advance: pick the overlay with the highest net R on
2020-2025; judge it on the three untouched panels.

## 2. Results

### 2.1 In-sample, EUR/USD 2020-2025

| Variant | Trades | PF | Net R | vs baseline | Max DD (R) |
|---|---:|---:|---:|---:|---:|
| baseline (families unchanged) | 237 | 1.598 | +68.5 | | 13.1 |
| entry-only fixed stop/target | 105 | 1.740 | +52.9 | -15.5 | 18.4 |
| never_loosen | 245 | 1.459 | +47.2 | -21.3 | 13.7 |
| initial_stop_cap | 237 | 1.594 | +67.5 | -1.0 | 12.7 |
| time_stop_12h4 | 243 | 1.602 | +66.2 | -2.3 | 14.0 |
| breakeven_2r | 238 | 1.595 | +66.9 | -1.6 | 13.1 |
| trail_2atr_from_3r | 237 | 1.586 | +66.3 | -2.2 | 13.4 |
| giveback_50_from_6r | 237 | 1.598 | +68.5 | 0.0 | 13.1 |
| protective_combo | 245 | 1.423 | +41.6 | -26.9 | 13.7 |

No overlay improves the families in-sample. The giveback rule never
triggers. The overlays that constrain the families most (never_loosen, the
combination) cost the most, which shows that the families' habit of
loosening stops is where part of their profit comes from.

### 2.2 Out of sample, baseline and every overlay

Net R difference versus the baseline on each untouched panel:

| Variant | EUR/USD 2015-2019 | GBP/USD 2020-2025 | AUD/USD 2020-2025 |
|---|---:|---:|---:|
| baseline net R (PF) | +24.5 (1.151) | +7.1 (1.031) | -13.0 (0.792) |
| entry-only fixed | -43.3 | +13.4 | -12.8 |
| never_loosen | -8.4 | -11.5 | -6.2 |
| initial_stop_cap | -3.1 | +1.3 | +2.1 |
| time_stop_12h4 | +2.6 | +6.7 | -12.9 |
| breakeven_2r | +7.0 | -4.3 | +3.1 |
| trail_2atr_from_3r | -2.4 | -0.2 | +5.5 |
| giveback_50_from_6r | 0.0 | 0.0 | 0.0 |
| protective_combo | -7.4 | -10.3 | +0.8 |

No overlay is positive on all three panels; the signs change from panel to
panel and the magnitudes are within noise for 150-250 trades. The predeclared
selection picks nothing (the giveback overlay ties the baseline because it
never fires).

### 2.3 What the exits are worth

Dynamic exits versus entry-only fixed stop/target, net R:

| Panel | Families | Entry-only | Exits add |
|---|---:|---:|---:|
| EUR/USD 2020-2025 | +68.5 | +52.9 | +15.5 |
| EUR/USD 2015-2019 | +24.5 | -18.8 | +43.3 |
| GBP/USD 2020-2025 | +7.1 | +20.4 | -13.4 |
| AUD/USD 2020-2025 | -13.0 | -25.8 | +12.8 |

On EUR/USD the exit families are the edge: the fixed-target version loses in
2015-2019 and the families turn it positive. That is a genuine out-of-sample
validation of the exits as exits.

### 2.4 Is the strategy itself validated?

| Sample | Trades | PF | Mean R | t-statistic |
|---|---:|---:|---:|---:|
| EUR/USD 2020-2025 (in-sample) | 237 | 1.598 | +0.289 | 2.63 |
| EUR/USD 2015-2019 (untouched) | 152 | 1.151 | +0.161 | 1.11 |
| EUR/USD 2015-2025 combined | 389 | 1.441 | +0.239 | 2.73 |
| GBP/USD 2020-2025 | 247 | 1.031 | +0.029 | 0.30 |
| AUD/USD 2020-2025 | 227 | 0.792 | -0.057 | -0.60 |
| All three untouched panels | 626 | 1.050 | +0.030 | 0.48 |

The 95% bootstrap interval for the out-of-sample mean is -0.09 to +0.15 R.
EUR/USD 2015-2019 is positive in three of four years (2015 -3.1, 2016 +8.2,
2017 +12.8, 2018 +6.7 R) and both profiles are positive there. On AUD/USD,
Profile 1 loses (PF 0.63, t -2.18) while Profile 2 is positive (PF 1.27).

One caveat protects the cross-pair result from being over-read: the rules
carry EUR/USD-scale constants (Profile 1 target 0.05 price units, Profile 2
target 0.02, minimum stop 0.003). On AUD/USD at 0.65 those are different
multiples of ATR than on EUR/USD, so GBP/USD and AUD/USD test the frozen
parameters more than the concept. Retuning them would, however, reopen the
selection problem.

## 3. Conclusions

1. **The exit families cannot be improved by protective overlays.** Every
   tested rule is neutral to harmful in-sample and inconsistent out of
   sample. The families already protect profit well: trades reaching 2 R end
   negative only 4 times in 74, and trades reaching 3 R never do. Their
   apparent weakness, loosening stops, is part of how they win.
2. **The exits are real.** They add +15 to +43 R on EUR/USD in both periods,
   including the untouched one, and turn a losing fixed-target rule into a
   winning one.
3. **The strategy is an EUR/USD result, so far.** Over 389 EUR/USD trades
   from 2015 to 2025 it has PF 1.44 with t 2.7; that is the strongest FX
   evidence in this repository. Across GBP/USD and AUD/USD it is flat to
   negative, and the pooled untouched mean (+0.03 R) is not distinguishable
   from zero.
4. **What would move it forward** is not another exit rule. It is (a) an
   ATR-relative restatement of the fixed price constants so the rule can be
   tested on other pairs without per-pair tuning, frozen before running, and
   (b) EUR/USD forward shadow trading on the practice account, for which the
   console runtime already exists. If the untouched ATR-relative panel is
   positive on a majority of majors, P1/P2 becomes the lead candidate; if
   not, treat it as an EUR/USD-only system at small size.

## 3.1 Rejected statistical P2 uncertainty experiment

The proposed state transition was implemented experimentally and replayed with one
frozen specification:

- apply only to Profile 2 after its existing Initialization and Trending
  branches fail and it reaches the uncertain branch;
- require positive open profit;
- use the latest 30 completed M15 RSI observations;
- transform a short's RSI to directional RSI as `100 - RSI`;
- test `H0: mean directional RSI >= 55` with a one-sided 5% Student-t upper
  bound and a three-lag HAC standard error;
- if H0 is rejected, latch the position into the existing Exit-state stop;
- do not close immediately and do not replace the existing take-profit;
- if H0 is not rejected, record Trending and retain the existing uncertain
  branch's protection until a new completed M15 bar is available.

| Dataset | Baseline PF / net R | Statistical PF / net R | Difference |
|---|---:|---:|---:|
| EUR/USD 2020-2025 | 1.598 / +68.5 | 1.619 / +71.4 | +2.9 R |
| EUR/USD 2015-2019 | 1.151 / +24.5 | 1.080 / +18.5 | -6.0 R |
| GBP/USD 2020-2025 | 1.031 / +7.1 | 1.037 / +8.1 | +1.0 R |
| AUD/USD 2020-2025 | 0.792 / -13.0 | 0.738 / -21.7 | -8.7 R |

The small in-sample improvement does not survive the earlier EUR/USD period
or AUD/USD. The experiment was subsequently removed from the runtime strategy,
which again follows its original uncertain branch. No threshold sweep was used
to rescue the result.

### M15 MACD-histogram replacement

The identical transition was then tested with the M15 MACD histogram instead
of RSI. For a P2 short, directional histogram is `-MACD histogram`; the frozen
null is `H0: mean directional histogram >= 0`. All other mechanics—including
the 30-bar window, Student/HAC bound, positive-profit requirement, Exit-state
stop, unchanged target, and persistent latch—remain identical.

| Dataset | Baseline PF / net R | Histogram PF / net R | Difference |
|---|---:|---:|---:|
| EUR/USD 2020-2025 | 1.598 / +68.5 | 1.553 / +64.7 | -3.7 R |
| EUR/USD 2015-2019 | 1.151 / +24.5 | 1.089 / +19.8 | -4.7 R |
| GBP/USD 2020-2025 | 1.031 / +7.1 | 1.044 / +8.5 | +1.4 R |
| AUD/USD 2020-2025 | 0.792 / -13.0 | 0.759 / -18.4 | -5.4 R |

The histogram test triggered the protective Exit state in 15-25 trades per
panel. It is less harmful than the RSI test on two reused validation panels,
but it is worse than the unchanged baseline in three of four panels and even
lost in the original 2020-2025 sample. It was not retained in the runtime.

### Directional RSI continuation band (rejected experiment)

The metric was changed back to RSI during research and a second rejection
condition was tested. Directional RSI from 60 through 70 was the continuation
band. For the current P2 short implementation, that maps to raw M15 RSI from
40 down through 30:

- reject weak continuation when the HAC/Student upper confidence bound is
  below 60 (raw short RSI is statistically above 40);
- reject likely exhaustion when the lower confidence bound is above 70 (raw
  short RSI is statistically below 30);
- otherwise fail to reject and return to Trending.

Either rejection only latches the existing Exit-state stop; it never closes
immediately and never replaces the existing take-profit.

| Dataset | Baseline PF / net R | RSI-band PF / net R | Difference | Direct lower / upper triggers |
|---|---:|---:|---:|---:|
| EUR/USD 2020-2025 | 1.598 / +68.5 | 1.562 / +66.0 | -2.5 R | 13 / 0 |
| EUR/USD 2015-2019 | 1.151 / +24.5 | 1.076 / +18.4 | -6.1 R | 12 / 0 |
| GBP/USD 2020-2025 | 1.031 / +7.1 | 1.060 / +10.9 | +3.9 R | 13 / 0 |
| AUD/USD 2020-2025 | 0.792 / -13.0 | 0.744 / -20.6 | -7.6 R | 14 / 0 |

The wider lower threshold harms three panels, while the added exhaustion
tail did not trigger in this historical sample. The rule was removed from the
runtime. These results remain only as a research record.

## 4. Reproduce

```bash
conda activate QuantBrain
set -a; source .env; set +a
python -m research.oanda_rule_based.download_oos            # read-only OANDA M5/H4 downloads
python -m research.oanda_rule_based.exit_overlay_harness eurusd_2020_2025   # baseline + paths
python -m research.oanda_rule_based.exit_overlay_variant breakeven_2r eurusd_2015_2019   # one variant/dataset
python -m research.oanda_rule_based.exit_overlay_summary
```

Results: `artifacts/oanda_rule_based_oos/reports/exit_overlay_study/`.

## 5. MQL integer division versus fractional Python division

One controlled comparison changed only the three Profile 2 H4-age divisions.
The `baseline` uses continuous Python fractions; `mql_integer_bar_division`
reproduces MQL5 truncation for `bars/10` and `bars/100`.

| Dataset | Fractional PF / net R | MQL integer PF / net R | Fractional minus integer |
|---|---:|---:|---:|
| EUR/USD 2020-2025 | 1.598 / +68.5 | 1.566 / +65.9 | +2.6 R |
| EUR/USD 2015-2019 | 1.151 / +24.5 | 1.156 / +25.0 | -0.5 R |
| GBP/USD 2020-2025 | 1.031 / +7.1 | 1.034 / +7.3 | -0.3 R |
| AUD/USD 2020-2025 | 0.792 / -13.0 | 0.789 / -13.6 | +0.6 R |
| Aggregate | — / +87.0 | — / +84.6 | +2.4 R |

Only 2-4 matched trades changed in each panel. Paired t-statistics for the
per-trade differences ranged from -0.45 to +1.11, so neither method has a
statistically established advantage. Fractional division is retained because
it wins the aggregate and the primary EUR/USD sample, produces smooth rather
than stepwise age thresholds, and does not show a material validation penalty.
This is an approved Python/OANDA deviation from the literal MQL5 arithmetic.
