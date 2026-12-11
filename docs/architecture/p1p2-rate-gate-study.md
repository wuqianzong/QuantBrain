# ECB/Fed policy rates and the DI-blocked cohort

Date: 2026-12-08. Status: research screen; weak, sparse lead.

## Decision

The policy-rate level, differential and change dynamics **do not yet
reliably differentiate the DI-blocked trades.** Initial in-sample terciles
looked unstable; a causal re-run with expanding thresholds is more favourable
for P1 but remains sparse and covers only two of three windows.

The rate gate is a weak lead, not a validated filter.

## 1. Rate data

| Series | Source | Coverage |
|---|---|---|
| ECB deposit facility | ECB official key-rate table | 2014-09 to 2026-09 |
| Fed funds target midpoint | Forex Factory cache (authoritative to 2025-03), extended with press-reported late-2025 cuts and the Sep-2026 hike | 2014-12 to 2026-09 |

The Fed extension is approximate in dates; the level path (cuts to 3.50-3.75%
in late 2025, then a 25bp hike in Sep 2026) is from published reports. The ECB
uses effective dates, a few days after each decision.

### Current state

| | ECB deposit | Fed funds |
|---|---:|---:|
| Level | 2.50% | 3.875% (3.75-4.00 range) |
| Last change | +25bp, 2026-09-16 | +25bp, 2026-09-16 |
| Previous change | +25bp, 2026-06-17 | -25bp, 2025-12-10 |
| Days between changes | 91 | 280 |
| Speed (bp per 30 days) | +8.24 | +2.68 |
| Acceleration vs prior speed | +6.22 | +20.54 |
| **EUR - USD differential** | **-1.375pp** | |

Both central banks are now hiking, but the ECB is tightening faster in
bp-per-30-days terms, so the differential is rising from a deeply negative
level.

## 2. Features tested

At each blocked entry: `eur`, `usd`, `diff`, `diff_90d`, `eur_dir`, `usd_dir`,
`days_since_change`, `speed`, `acceleration`, `policy_gap` (EUR direction minus
USD direction).

Outcome: +3R before -1R within 60 H4 bars.

## 3. Screen results

| Cohort | Feature | AUC | Bottom tercile +3R | Top tercile +3R | Spread |
|---|---|---:|---:|---:|---:|
| P1 blocked | policy_gap | 0.549 | 33.7% | 44.0% | **+10.3pp** |
| P1 blocked | eur_dir | 0.566 | 36.3% | 40.7% | +4.4pp |
| P1 blocked | eur | 0.520 | 37.7% | 43.2% | +5.5pp |
| P2 blocked | diff_90d | 0.527 | 27.2% | 36.9% | **+9.7pp** |
| P2 blocked | eur_accel | 0.553 | 29.0% | 37.9% | +8.9pp |
| P2 blocked | eur | 0.493 | 35.1% | 29.1% | -6.0pp |

The rest of the features (levels, days since change, speeds, acceleration) are
near AUC 0.50.

## 4. Out-of-sample stability

| Cohort / feature | Discovery 2015-2021 | Validation 2021-2024 | Untouched 2024-2026 |
|---|---:|---:|---:|
| P1 policy_gap | **+23.5pp (z=3.58)** | +3.5pp | **-7.5pp** |
| P1 eur_dir | +2.4pp | +17.9pp (z=2.52) | +5.4pp |
| P2 diff_90d | +3.3pp | **-12.7pp** | **+25.4pp (z=3.91)** |
| P2 eur_accel | +1.6pp | +9.2pp | 0.0pp |

The only strong result is P1 `policy_gap` in discovery, which reverses in the
untouched window. P1 `eur_dir` is positive in all three windows but small in
two of them (+2.4pp, +5.4pp) and only significant in validation. P2 `diff_90d`
flips sign between windows. None is tradeable as a stable filter.

## 5. Interpretation

- The blocked cohort's direction remains a coin flip; a slow macro variable
  cannot fix a 29% win rate against a 29.9% break-even.
- The apparent rate effects are era effects: the 2015-2021 discovery window
  spans the zero-rate/hike transition differently from 2024-2026.
- The current regime (both hiking, ECB faster, differential rising from
  -1.375pp) is a single observation, not a track record.

## 6. Causality check (2026-12-08)

The feature *values* were always computed causally: the rate level is the last
change on or before the signal, `past = changes[changes.index <= t]` restricts
direction/speed/acceleration to changes already observed, and the 90-day
differential uses the rate at `t-90d`. No future rate change enters a feature.

The *classification* was not causal in the first screen: tercile thresholds
were computed over the whole evaluation window. Re-running with expanding
thresholds (each event classified against prior events only, minimum 100)
gives:

| Cohort / feature | Pooled spread | Discovery | Validation | Untouched |
|---|---:|---:|---:|---:|
| P1 policy_gap | +10.3pp | +27.3pp (92/51) | +15.1pp (45/150) | too few |
| P1 eur_dir | +15.7pp | too few | +17.9pp (110/85) | +24.8pp (82/23) |
| P2 diff_90d | +6.7pp | -1.7pp (165/159) | +8.8pp (23/172) | +22.3pp (98/101) |
| P2 eur_accel | +25.1pp | too few | +25.3pp (119/18) | too few |

The causal re-run is **less negative for P1 than the in-sample table
suggested**. `policy_gap` is positive in discovery and validation but has too
few classifiable events in the untouched window; `eur_dir` is positive in
validation and untouched but has too few in discovery. `diff_90d` remains
inconsistent and `eur_accel` rests on 18 observations.

The `too few` cells are structural: policy rates were near zero and constant
for much of 2015-2021, so expanding terciles have little variation to classify.
That limits the statistical power of any rate-feature test on this sample.

Net: the rate gate is a **weak, sparse lead**, not a validated filter. The
causal numbers for P1 `eur_dir` are the most interesting, but they cover two of
three windows and rest on 100-200 observations per cell.

## 7. Recommendation

Do not add a policy-rate gate yet. The P1 `eur_dir` lead is the only causal
result covering two of three windows, and it needs a larger sample (multi-pair,
or a post-2022 rate-cycle window) with causal thresholds before any decision.
If rates enter the system at all, they belong in a regime overlay for the core
strategy, tested walk-forward, not as a blocked-trade filter.

## Reproduction

```
python3 -m research.oanda_rule_based.rate_gate_study
```

Artifacts: `artifacts/oanda_rule_based/rate_gate/`
(`rate_features.csv.gz`, `rate_screen.csv`, `rate_series.json`).

## 8. Do rates filter the current P1/P2? (2026-12-08)

The 442 admitted P1/P2 trades were split by rate-feature tercile at entry,
profile by profile, since rate direction should affect longs and shorts
oppositely.

Tercile mean R, pooled:

| Profile | Feature | Low tercile | High tercile | High - Low | Spearman |
|---|---|---:|---:|---:|---:|
| P1 | `usd` level | +0.00 | +0.40 | **+0.40** | +0.10 |
| P1 | `eur` level | +0.28 | +0.46 | +0.18 | +0.05 |
| P1 | `diff` | +0.31 | +0.00 | -0.30 | -0.04 |
| P2 | `diff` | +0.12 | +0.38 | **+0.26** | +0.05 |
| P2 | `usd` level | +0.35 | +0.07 | **-0.29** | -0.06 |
| P2 | `usd_dir` | +0.38 | +0.07 | -0.31 | -0.04 |

The strongest associations are with the **Fed level**, and they point in
opposite directions for P1 and P2. But the Fed level is a slow time variable:
the "high" tercile is essentially 2022-2024 and the "low" tercile 2015-2021.
That is a period split, not a rate effect.

The per-window means confirm it:

| Profile / feature | Discovery | Validation | Untouched |
|---|---|---|---|
| P1 `policy_gap` (hi/lo) | +0.32/+0.20 | +0.24/+0.27 | +0.01/+0.58 |
| P1 `eur_dir` | +0.24/+0.32 | +0.51/-0.03 | +0.32/+0.36 |
| P2 `diff` | +0.32/+0.27 | +0.49/+0.25 | +0.52/-0.32 |
| P2 `usd_dir` | +0.15/+0.19 | +0.07/+0.49 | -0.21/+0.40 |

Some features flip sign across windows (P1 `policy_gap`, P1 `eur_dir`) and
some are consistent (P2 `diff`, P2 `usd_dir`). But the terciles of a slow level
variable are era buckets, and the consistent ones point opposite to the
economic story (P2 shorts did *worse* while the Fed was hiking). That is the
signature of a period effect, not a rate mechanism. No feature produces a
stable, economically coherent improvement for either profile.

**Verdict: rates do not work as a filter for the current P1/P2.** The apparent
effects are period artefacts driven by the 2022-2024 hiking cycle. A rate
filter applied today would be a bet on the current regime, not a validated
improvement.

Current context (2026-12-08): ECB 2.50%, Fed 3.875%, differential -1.375pp,
both hiking, ECB faster (8.24 vs 2.68 bp/30d).
