# P1/P2 research: exit-veto experiments, predictive-validity, and frequency levers

Date: 2026-09-16. Scope: continuation of the research in
`docs/architecture/p1p2-statistical-exit-gate-study.md` (that document
covers the first RSI-based statistical exit-gate phase; this one covers
everything after it -- the state-machine veto redesign, the definitive
predictive-validity study that closed off the RSI direction, an early-life
feature search for what distinguishes big-trend trades, an independent
Fable model review with full verification, and a new frequency-focused
lever). Nothing here has been wired into `RuleBasedTrendEntries`,
`UptrendExitFamily`/`DowntrendExitFamily`, or the production console
runtime -- every script lives under `research/`, production code was only
ever read, never edited. P1/P2's promotion status is unchanged.

## 1. Verdict

**The RSI mean-reversion statistical check is conclusively dead as an exit
signal -- not "unproven," but actively falsified by a properly-powered
direct test.** Three different live mechanisms built around it (freeze,
reclassify-to-trending, close-on-reject-in-Uncertain) all failed to beat
the untouched rule-managed exit, and a dedicated predictive-validity study
(2,274 non-overlapping checkpoints, 384 distinct trades) found the signal
has no forecasting power for forward 8h price direction at any volatility
level tested. **Nothing measurable at entry predicts which trades become
big winners** (Bonferroni-corrected feature search, n=442); the only real
early signal is favorable price movement already having happened in the
first 8-24h, which is confirmatory, not predictive. An independent Fable
review, fully verified against the repo's own simulator, converged on the
same exit-side dead ends and added two new findings: the exit family's
escalation thresholds are pip-denominated (not truly R-proportional), and
naive multi-slot stacking roughly doubles drawdown for weak added-trade
quality. **One new, genuinely promising lever emerged: "roll-instead-of-
stack"** -- swap a near-flat position for a fresh same-profile signal
instead of blocking it or stacking a second position -- which added 63%
more trades at flat drawdown and a fully preserved tail. This is an open,
unfinished lead, not a validated result yet.

## 2. Second-opinion veto redesign: three live mechanisms, all negative

Following on from the statistical-exit-gate study, the idea was
restructured per explicit direction: rather than an external ATR-based
gate, let the rule family's own state classification (Trending vs
everything else) be the only trigger, and use the RSI test as a "second
opinion" only when the family itself is uncertain. Three variants were
built and simulated on the full 442-trade EUR/USD cohort (2015-2026).

### 2a. Freeze (keep prior stop/target when the test doesn't reject)

First version retested only on new profit highs (one-way ratchet inherited
from the earlier gated design) -- this let a single early "trend still
exists" verdict stay locked in for the rest of a trade even as it faded,
producing a decisive loss: PF 1.227 vs baseline 1.409, max DD 21.76R vs
13.09R, PF ex-top-20 0.748 vs 0.996. Fixed by retesting every new M15 bar
while non-trending instead of only on new highs:

| Variant | PF | Net R | Sharpe | Max DD | PF ex-top-20 | Win rate |
|---|---:|---:|---:|---:|---:|---:|
| Pure rule exit (baseline) | 1.409 | 99.81 | 0.131 | 13.09R | 0.996 | 35.75% |
| Freeze, continuous retest | 1.424 | 106.92 | 0.131 | 16.29R | 0.985 | 35.07% |
| Freeze, always-veto (mechanical ablation) | 1.171 | 50.68 | 0.056 | 22.91R | 0.725 | 31.45% |

Freeze looked like a broad win on PF/net R, but max drawdown got
meaningfully worse. Root cause, found via a specific 2021-03-29 SELL
trade: baseline made +1.68R on it; frozen, it lost -1.02R (387 bars frozen
on a stale stop out of 559 non-trending bars) because the RSI test kept
saying "trend still exists" through a long stretch that then reversed
hard. A paired test (442 trades, matched by entry_time) of freeze vs the
mechanical always-veto ablation found the RSI selection *is* real: mean
diff +0.127R, paired t=2.60 (p=0.0096), Wilcoxon p<0.00001, sign test
154/209 favor RSI (p<0.00001) -- the first mechanism all session where the
statistical layer showed a genuine, significant selection effect. But the
fatter drawdown tail (from cases like the 2021 trade) was judged a real
structural cost, not an artifact.

### 2b. Reclassify to Trending (use the family's own Momentum formula)

Corrected design per explicit follow-up direction: instead of freezing an
arbitrary stale stop, when the test doesn't reject, recompute the stop/
target using the family's *own* Trending-branch formula (Momentum ATR
S1/S2 for uptrend, Mmt1/Mmt2 for downtrend, reproduced verbatim from
`rule_based_trend_exits.py`) instead of freezing a snapshot.

| Variant | PF | Net R | Sharpe | Max DD | PF ex-top-20 | Win rate |
|---|---:|---:|---:|---:|---:|---:|
| Pure rule exit (baseline) | 1.409 | 99.81 | 0.131 | 13.09R | 0.996 | 35.75% |
| Reclassify, RSI-driven | 1.355 | 90.66 | 0.113 | 16.21R | 0.922 | 33.71% |
| Reclassify, always (mechanical ablation) | 1.161 | 48.08 | 0.049 | 22.91R | 0.672 | -- |

Worse than baseline on every metric this time, though still beating the
mechanical ablation (Wilcoxon p<0.00001, though the paired t-test weakened
to p=0.067). Root mechanical cause: `Momentum ATR S1`/`Mmt1` are
**entry-anchored** ATR-multiple stops (`entry_price +/- atr_now * 1.5`),
not the tightening ratchets the Non-trending branches use. `atr_now` here
is H4-timeframe ATR, constant within an H4 bar -- so for the same
2021-03-29 trade, reclassify-to-trending produced the *exact same* -1.02R
outcome as freeze did, because the last real Trending decision before the
fade had already used the same entry-anchored formula and H4 ATR hadn't
moved. Granting the wide "confirmed strong momentum" stop on the strength
of a much weaker statistical signal than the momentum boolean's actual
confluence check gives up protection exactly where it's needed most.

### 2c. Close-on-reject in Uncertain-like states only

A diagnostic first split non-trending states into "exit_like" (downtrend
`Exit`; uptrend `Else ATR S1`, which fires on the ADX/RSI-weakening
condition) and "uncertain_like" (everything else: Init, Unct, Else ATR
S2, named triggers), replaying the pure, unmodified rule exit and logging
whether RSI rejection correlates with "closing now would have been
correct" within each category. Checkpoint-level tests were invalidated by
pseudo-replication (a single reversal event retested every M15 bar
inflates apparent sample size 10-17x for one trade); at the correct
**trade-level** unit of analysis:

| Category | n rejected / not-rejected (trades) | Share "closing was correct" (rej / not-rej) | p-value |
|---|---:|---:|---:|
| exit_like | 5 / 63 | 80.0% / 74.6% | 0.79-0.87 (no power, inconclusive) |
| uncertain_like | 72 / 176 | **94.4% / 79.5%** | **0.0038** (proportions), 0.018 (Mann-Whitney) |

A real, trade-level-significant signal in uncertain_like, and inconclusive
(not "wrong," just too little data) in exit_like. Building this into a
live close-on-reject mechanism restricted to uncertain_like states:

| Variant | PF | Net R | Sharpe | Max DD | PF ex-top-20 | Win rate |
|---|---:|---:|---:|---:|---:|---:|
| Pure rule exit (baseline) | 1.409 | 99.81 | 0.131 | 13.09R | 0.996 | 35.75% |
| Close-on-reject, uncertain_like only | 1.381 | 74.31 | 0.115 | 13.06R | 0.934 | 30.99% |

191 of 442 trades (43%) closed via this mechanism -- far more aggressive
than the original gated design's 9 rejections. Drawdown stayed flat, but
net R/PF/Sharpe/tail all got worse, and the untouched 2026 year flipped
from +3.45R to -3.76R. The population-level correlation found in the
diagnostic was real but converting it into a 43%-of-trades active
intervention ran into this strategy's structural tail-dependency: even a
locally-correct "close now" decision forecloses the wobble-then-resume
trades the strategy's edge depends on.

## 3. RSI predictive-validity study: the definitive null result

Decoupled entirely from the exit engine and from P&L framing: does the
32-bar M15 directional RSI test predict price direction over its own
natural horizon (the lookback window's length, 8h, used symmetrically as
the forward horizon)? Sampled at non-overlapping 32-bar steps across every
P1/P2 trade's real open life (continuous market data, not cut off at the
trade's own exit) to avoid the same pseudo-replication trap found in
section 2c -- 2,274 checkpoints, 384 distinct trades.

| Cut | n rejected / not-rejected | Continuation rate (rej / not-rej) | p-value |
|---|---:|---:|---:|
| Overall (base rate 51.36%) | 428 / 1846 | 50.00% / 51.68% | 0.531 |
| Profile 1 | 232 / 1021 | 51.72% / 51.52% | -- |
| Profile 2 | 196 / 825 | 47.96% / 51.88% | -- |
| Volatility Q1 (lowest) | 115 / 454 | 53.0% / 52.4% | 0.905 |
| Volatility Q2 | 117 / 451 | 47.0% / 51.7% | 0.370 |
| Volatility Q3 | 98 / 470 | 48.0% / 50.6% | 0.629 |
| Volatility Q4 (highest) | 98 / 471 | 52.0% / 52.0% | 0.997 |
| Top 20% by volatility | 82 / 373 | 53.7% / 49.3% | 0.478 |
| Top 10% by volatility | 35 / 193 | 51.4% / 47.2% | 0.641 |

Null everywhere, including specifically the high-volatility regime the
original gated design was built around (Q4: 52.0% vs 52.0%, exactly).
Mean forward price change is statistically indistinguishable between
rejected and not-rejected cases (t-test p=0.770) and doesn't even reliably
get the sign right. Eight independent contrasts, all null: this closes
the RSI-mean-reversion direction. Any future statistical-signal work
should start from a different feature, not a variant of this one.

Reproduce: `python -m research.oanda_rule_based.exit_rsi_predictive_validity`

## 4. Trend pattern search: what distinguishes future big winners?

Compared the top 20 of 442 trades by realized net_r ("trend," net_r range
[3.79, 6.71]) against the remaining 422 ("non-trend") on ~20 early-life
features: entry-time market regime (the five "disagreement" signals --
efficiency ratio, ADX, body/range, MA divergence, RSI/price correlation),
entry ATR/risk, hour/day/profile/side, and the same five signals plus
max favorable/adverse excursion re-evaluated at +8h and +24h. Bonferroni
bar for 24 features: p<0.00208.

| Feature | Trend median | Non-trend median | p-value | Bonferroni-significant |
|---|---:|---:|---:|---|
| mfe_24h_r | 1.75 | 0.73 | 0.000014 | **Yes** |
| mfe_8h_r | 0.78 | 0.35 | 0.002054 | **Yes** |
| mae_24h_r | 0.38 | 0.72 | 0.0035 | No |
| adx_plus24h | 37.3 | 27.9 | 0.0050 | No |
| initial_risk_pips | 33.8 | 42.8 | 0.026 | No |
| entry_h4_atr_pips | 22.6 | 28.3 | 0.028 | No |
| ma_divergence_at_entry | 0.63 | 1.22 | 0.099 | No |
| efficiency_ratio_at_entry, adx_at_entry, body_range_at_entry, rsi_price_corr_at_entry | -- | -- | 0.21-0.94 | No -- entry-time regime carries no signal at all |

Categorical: BUY/Profile 1 trades were 80% of the trend group vs a 52.7%
baseline rate (binomial p=0.0226, uncorrected -- doesn't survive proper
multiple-testing correction given ~27 comparisons total, but a plausible
lead if revisited with more data).

**Conclusion: nothing at or before entry distinguishes future big winners
from future small losers.** The only Bonferroni-significant signal (early
MFE) is the trend already starting to happen -- a confirmation signal, not
a selection tool. This is consistent with everything else found this
session: the strategy's tail-driven edge structurally requires giving
every signal room to prove itself, because there's no cheap early tell.

Reproduce: `python -m research.oanda_rule_based.exit_trend_pattern_search`

## 5. Independent Fable review, verified

An independent Fable model review (fresh session, own simulator harness
under `research/oanda_rule_based/review_threshold_variant.py` and
`review_multislot.py`, outputs in `artifacts/oanda_rule_based_fable_review/`)
was requested with an open-ended prompt (no candidate mechanisms
suggested, only settled dead-ends listed so credits weren't spent
re-deriving them). Every checkable claim was independently verified
against the repo's own simulator before being trusted:

| Claim | Verification |
|---|---|
| Ledger reproduction (152/+24.50R 2015-2019, 290/+75.31R 2019-2026) | Exact match |
| Loss/win structure (284 losers avg -0.858R, -13.04R total loss beyond -1R, 72 trades >2R summing 246.34R of 343.59R gross) | Exact match |
| Exit thresholds are pip-denominated, not true R-multiples (3/4/10/15x scale=1.0 = fixed 30/40/100/150 pips) | Confirmed against production defaults: `control.py` defaults to `units=1000.0, exit_threshold_scale=1.0`; `QB_RULE_EXIT_THRESHOLD_SCALE` also defaults to "1" |
| Hedging-account allows unlimited same-profile stacking | Confirmed by reading `_frequency_blocked` in `oanda_rule_based_trend.py` directly: on a hedging-enabled account it only blocks a same-profile entry if the existing position's timestamp is in the *current* H4 bar, not if it's simply still open from an earlier bar |
| "0.125% NAV risk-sizing" deployment hazard | Partially corrected: `risk.py`'s NAV-based sizing function exists but is not called anywhere else in the codebase (`grep -rln` returns only `risk.py` itself) -- a latent architectural risk if wired in later, not a currently-active one |
| K=3 multi-slot numbers | Exact match on all three era/K combinations (see section 6) |
| P2 limit-order fills (16 trades @ 0.875R vs 193 @ 0.118R) | Exact match, but p=0.196 -- not significant at this n, as Fable itself flagged |

Fable's entry-time-feature nulls (independently run against net_r directly
rather than the trend/non-trend group comparison used in section 4)
corroborated the same conclusion via a different test.

## 6. Frequency levers tested

### 6a. Multi-pair portability (parked)

Tested Fable's proposed instrument-scale-factor (k = median H4 ATR ratio
vs EUR/USD, applied to all price-denominated constants and to
the then-coupled `risk_multiplier`, now `exit_threshold_scale`) on GBP/USD and AUD/USD, the two pairs with existing
M5 data. Sanity check: k=1.0 on EUR/USD reproduces the baseline exactly
(PF 1.598, matching Fable's reported 1.60).

| Pair | k | Unscaled PF / Net R / t | Scaled PF / Net R / t |
|---|---:|---|---|
| GBP/USD | 1.3058 | 1.031 / +7.07 / 0.30 | 1.065 / +12.11 / 0.50 |
| AUD/USD | 0.9051 | 0.792 / -13.04 / -0.60 | 0.775 / -15.50 / -0.71 |

Pre-registered decision rule (both pairs improve, at least one clears
t~1.5) failed: GBP nudges the right direction but stays nowhere near
significant; AUD gets worse and is losing money either way. **Decision
(operator): direct constant-scaling isn't sufficient for portability --
each instrument would need genuine parameter recalibration, not just a
volatility-ratio rescale. Parked as a separate, later effort**, consistent
with the earlier Profile 8 finding that D1 trend-following was
gross-negative across a 32-pair OANDA panel.

Reproduce: `python -m research.oanda_rule_based.portability_scaled_majors`

### 6b. K=3 multi-slot stacking (dead end, confirmed)

| Era | K=1 trades / Net R / Max DD | K=3 trades / Net R / Max DD |
|---|---|---|
| 2015-2019 | 152 / +24.50 / 12.90R | 274 / +16.81 / 33.71R |
| 2019-2026 | 290 / +75.31 / 13.09R | 512 / +114.60 / 27.33R |

Added-slot trades (opened while another position was already active) are
low quality and mostly not diversifying: 132 added trades in 2015-2019
averaged 0.017R (vs 0.161R baseline) with 83.3% same-profile overlap;
231 added trades in 2019-2026 averaged 0.172R (vs 0.259R baseline) with
89.2% same-profile overlap. Blind stacking roughly doubles-to-triples
drawdown for weak marginal quality. Confirmed dead end.

Reproduce: `python -m research.oanda_rule_based.review_multislot <dataset> <K> <outdir>`

### 6c. Roll-instead-of-stack (open, promising lead)

New mechanism, proposed by Fable but not tested by it: instead of
blocking a fresh same-profile signal while a position is open, or
stacking a second position, close the existing position if it's near-flat
(|profit| <= 0.5R band) and take the fresh signal instead -- exposure
never exceeds one slot. Apples-to-apples against the K=1 baseline on
`eurusd_2019_2026`:

| | Trades | Net R | PF | t-stat | Max DD | PF ex-top-20 | Trades >3R |
|---|---:|---:|---:|---:|---:|---:|---:|
| Baseline (K=1) | 290 | 75.31 | 1.546 | 2.60 | 13.09R | 0.909 | 24 |
| Roll (band=0.5R) | 474 | 72.77 | 1.458 | 2.48 | **13.02R** | **0.908** | **27** |

+63% trade count, drawdown flat (not roughly-doubled like K=3 stacking),
tail fully preserved (PF ex-top-20 essentially unchanged, and *more*
large winners survive, not fewer), net R cost statistically negligible
(-2.5R against 474 trades). Win rate rose to 50.2% from 35.5% -- explained
by roll-exits being near-flat by construction (179 of 474 trades exit via
"rolled," mean 0.124R), not by a change in the underlying edge. This is a
materially better frequency/risk trade-off than stacking, because it never
holds two correlated positions simultaneously. **Status: promising but
not yet validated** -- band width (0.5R) was not derived from first
principles, only a single band was tested, and a follow-up review was
requested from Fable on: principled band selection, whether the idea
extends to opposite-profile signals (currently blocked entirely on a
non-hedging account), and whether "near-flat" should be defined by the
rule family's own state classification rather than a fixed R-band.

Reproduce: `python -m research.oanda_rule_based.roll_instead_of_stack <dataset> [band]`

## 7. Conclusion and open threads

Closed, with high confidence: RSI-mean-reversion as an exit-timing signal
(any application), entry-time technical regime filters, blind multi-slot
stacking, and direct multi-pair constant-scaling without real
recalibration. All four were tested multiple ways, independently
corroborated by a second model, and none survived proper validation.

Open: roll-instead-of-stack is the one genuinely new, positive-looking
lever from this round. A follow-up prompt was sent to Fable to push on
principled band selection and possible extensions before this gets
treated as validated. As with everything in this research line, nothing
here changes P1/P2's production status; any promising result still needs
forward validation per the repo's standing change-control rules before
any practice-order consideration.

## 8. Reproduce

```bash
conda activate QuantBrain
set -a; source .env; set +a

# Second-opinion veto redesign (current file state = reclassify-to-trending;
# the earlier freeze design's numbers in section 2a are not re-runnable from
# the current script, which was rewritten for the reclassify correction --
# they're recorded here as the historical record of that experiment)
python -m research.oanda_rule_based.exit_second_opinion --mode rsi_reclassify
python -m research.oanda_rule_based.exit_second_opinion --mode always_reclassify
python -m research.oanda_rule_based.exit_second_opinion_analysis

python -m research.oanda_rule_based.exit_state_category_diagnostic
python -m research.oanda_rule_based.exit_uncertain_checkpoint

python -m research.oanda_rule_based.exit_rsi_predictive_validity
python -m research.oanda_rule_based.exit_trend_pattern_search

# Fable's own review scripts (verified, not modified)
python -m research.oanda_rule_based.review_threshold_variant <dataset> <variant> <outdir>
python -m research.oanda_rule_based.review_multislot <dataset> <K> <outdir>

python -m research.oanda_rule_based.portability_scaled_majors
python -m research.oanda_rule_based.roll_instead_of_stack <dataset> [band]
```

Outputs are written to `artifacts/oanda_rule_based_exit_switch/` and
`artifacts/oanda_rule_based_fable_review/` (both ignored by Git).
