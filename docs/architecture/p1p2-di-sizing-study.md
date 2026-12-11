# DI-gated vs DI-blocked trades: risk and position sizing

Date: 2026-12-07. Status: research result, no production change.

## Decision

The DI-blocked trades are **not more volatile per trade**, but they are lower
quality: a 29.0% win rate against the baseline's 35.7%, a slightly negative
mean, and a much worse drawdown path. Sizing them at half size reduces their
drag but does **not** create profit.

The 1000/500 proposal is worse risk-adjusted than the baseline in every
protocol window. A 1000/250 split is a genuine risk-reduction trade-off —
better USD return/drawdown in three of four windows — but with lower absolute
profit and one notably worse window.

## 1. Per-trade risk

| Cohort | n | Mean R | SD R | Skew | Min | 5th pct | % <= -1R | Win rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| DI-gated | 442 | +0.224 | 1.73 | +1.33 | -5.46 | -1.11 | 22.9% | 35.7% |
| DI-blocked | 424 | -0.025 | 1.49 | +1.54 | -5.01 | -1.10 | 24.1% | 29.0% |

The blocked cohort actually has *lower* per-trade variance. Its extra risk is
in the aggregate: lower expectancy, more frequent stop-outs, and a much larger
R-drawdown in the discovery window (36.48R against 12.90R).

## 2. Combined portfolio with smaller blocked trades

Replayed with one position at a time, so the extra trades compete for the slot.
DI-admitted trades are 1000 units; DI-blocked trades are sized as shown.

### Pooled 2015-2026

| Variant | Trades | Net USD | USD DD | PF | USD/DD |
|---|---:|---:|---:|---:|---:|
| **Baseline (DI gate, 1000)** | 442 | **+413.29** | 68.80 | **1.377** | **6.01** |
| No gate, all 1000 | 655 | +365.68 | 84.72 | 1.217 | 4.32 |
| Blocked at 750 | 646 | +331.47 | 64.61 | 1.228 | 5.13 |
| Blocked at 500 | 636 | +383.38 | 67.48 | 1.322 | 5.68 |
| Blocked at 250 | 593 | +350.71 | **51.16** | 1.386 | **6.86** |

### By window, USD return / USD drawdown

| Variant | Discovery | Validation | Untouched |
|---|---:|---:|---:|
| Baseline | **2.36** | **3.27** | 3.32 |
| Blocked at 500 | 1.97 | 3.05 | 3.19 |
| Blocked at 250 | 2.93 | 1.83 | **3.61** |

The 500-unit split is dominated by the baseline in every window. The 250-unit
split improves three windows but gives back a lot in validation.

## 3. Why the R metrics mislead here

Summed R and R/DD weight every trade equally regardless of size. A 250-unit
blocked trade contributes the same R as a 1000-unit gated trade, so the
combined variants look better on R/DD (8.47 for 250 against 7.55) than they are
in dollars. USD net profit and USD drawdown are the account-true measures and
are the ones used above.

## 4. Interpretation

- Sizing the blocked cohort smaller converts a modest-negative-expectancy
  stream into a smaller drag. It does not turn it into a positive.
- At 500 units the drag is about $30 over eleven years, with only $1.3 less
  drawdown. Not a useful trade.
- At 250 units the portfolio gives up about $62 of profit for about $17.6 less
  drawdown, which is a defensible risk-reduction choice but not an improvement
  in return.
- In the recent window the blocked cohort is positive, so any inclusion helps
  there — but that is the DI-decay regime, not a structural edge.

## 5. Recommendation

Keep the production 1000-unit DI-gated sizing. If the blocked cohort is
included at all, use 250 units as a risk-control allocation, not as a profit
source, and treat it as an experimental sleeve with its own forward ledger.

## Reproduction

```
python3 -m research.oanda_rule_based.di_sizing_study --jobs 6
```

Artifacts: `artifacts/oanda_rule_based/di_sizing/`.
