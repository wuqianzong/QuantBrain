# P1/P2: scale-out (partial exit) and position-sizing study

Date: 2026-11-24. Script: `research/oanda_rule_based/scale_out_study.py`.
Outputs: `artifacts/p1p2_scale_out/` (`summary.csv`, `continuation.csv`,
`sizing.csv`, `risk_adjusted_shortlist.csv`, `verdict.json`).

## 1. Question

P1/P2 open and close the full 1,000 units in one order. Would closing part of
the position earn more than the current baseline? The part could be closed at
a profit level, after a holding time, or after a giveback from peak.

## 2. Industry practice (short)

- **Sizing.** The core practice in trend following is volatility-based,
  fixed-fractional sizing. Turtle "N" sizing and managed-futures volatility
  targeting both risk a constant fraction of equity per trade, with units set
  as risk divided by the ATR stop distance. P1/P2 use fixed units, so the
  initial risk per trade varies from $1.8 to $13.6 at 1,000 units.
- **Scale-outs.** Practitioner backtests on breakout trend systems mostly find
  that partial profit-taking lowers total return and lowers maximum drawdown.
  The reason is that trend-following P&L is right-skewed: many small losses and
  a few large winners. Selling part of a winner early trims exactly that tail.
  Scale-outs change the shape of the outcome distribution; they do not improve
  expectancy for free. No peer-reviewed study covers this broadly, so the
  answer has to come from our own trades.

## 3. Method

- Baseline: the production-faithful replay ledgers (MACD 10/21/7, production
  pair settings). EUR/USD has 442 trades, USD/JPY has 311, from 2015-04 to
  2026-08. Baseline net is +$417.9 on EUR/USD and +$375.4 on USD/JPY, $793.3
  combined, at 1,000 units.
- In the replay a partial close does not feed back into the exit engine. The
  engine keeps evaluating full-size-equivalent profit. This was checked on the
  2026-09-30 conditional-partial ledgers: entries, exit times and exit reasons
  match the baseline for every trade. Each rule is therefore evaluated exactly
  on the baseline trade paths. A leg closed early earns its fill price; the
  remainder earns the baseline exit. The rebuilt paths reproduce the ledger's
  peak profit and exit P&L to 1e-12.
- Fills:
  - Profit-level legs are limit orders filled at the level, with no gap
    improvement, less 0.1 pip.
  - Time and giveback legs are market orders at the M5 executable close, less
    0.1 pip.
  - A level touched on the bar that also exits the trade is not credited.
  - Financing is excluded, as in the baseline.
- Grid, fixed before the run (84 variants):
  - `tp`: f of the position at a R, with a in {0.5, 1, 1.5, 2, 3, 4, 5, 6} and
    f in {25, 33, 50%}.
  - `tp2`: two tranches, at (1,2), (1,3), (2,4), (2,6) or (3,6) R, with f in
    {25, 33%} each.
  - `time`: f in {25, 50%} after N in {3, 6, 8, 12, 18, 24, 36} H4 bars, when
    profit is any, at least +1 R, or at most 0 R.
  - `giveback`: 50% once the peak reaches 2, 3, 4 or 6 R and profit falls to
    50% or 70% of the peak.
- Selection rule, fixed before the run. Discovery covers trades before 2019;
  validation covers 2019 onward. A candidate must beat the baseline on both
  pairs in discovery, and its grid neighbours must average a positive gain.
  The best candidate must then beat the baseline on both pairs in validation.

## 4. Results

### 4.1 Pre-registered verdict: nothing to adopt

The selection picked "close 50% after 24 H4 bars, regardless of profit". It
gained +$5.8 in discovery and then lost on validation: −$10.2 on EUR/USD and
−$0.5 on USD/JPY. Of the 84 variants, 17 have a positive combined 11-year
gain. The largest is +$11.7, or 1.5% of baseline.

### 4.2 Why profit targets lose: the remainder keeps earning

The table below shows the baseline's average result after a trade first
touches a level, measured as final R minus level R. A partial close at that
level gives up `fraction × continuation`.

| Level | EUR P1 | EUR P2 | JPY P1 | JPY P2 |
|---|---:|---:|---:|---:|
| +0.5 R | +0.31 | +0.26 | +0.25 | +0.67 |
| +1 R | +0.39 | +0.16 | +0.37 | +0.63 |
| +2 R | +0.22 | +0.10 | +0.26 | +0.49 |
| +3 R | +0.45 | +0.13 | +0.34 | +0.57 |
| +4 R | +0.16 | +0.20 | +0.35 | +0.29 |

Continuation is positive at every level with a usable sample. The dynamic exit
engine adds value after each profit milestone, so any partial target
subtracts value. That is why the profit-target family loses most:

| Variant (11 years, both pairs) | Net USD | vs baseline | Max DD (combined) |
|---|---:|---:|---:|
| baseline | 793.3 | | 65.8 |
| 33% @ 0.5 R | 585.5 | −207.8 (−26%) | 41.7 |
| 25% @ 1 R | 666.8 | −126.5 (−16%) | 49.6 |
| 50% @ 1 R | 540.4 | −252.9 (−32%) | |
| 50% @ 2 R | 695.8 | −97.5 (−12%) | 69.2 |
| 33% @ 2 R + 33% @ 4 R | 714.1 | −79.2 (−10%) | 73.0 |
| 50% @ 3 R | 729.1 | −64.2 (−8%) | 77.4 |

### 4.3 Risk-adjusted view: does lower drawdown allow larger size?

Early partials cut the realised maximum drawdown. For example, 33% @ 0.5 R
reduces it from $65.8 to $41.7. Scaling that variant up to the baseline's
realised drawdown would net about $924 against $793. That realised drawdown is
one path, though. On 2,000 reshuffled trade orders, the 95th-percentile
drawdown gives net / DD95 of 5.95 against 6.30 for the baseline. The per-trade
t-statistic is 3.82 against 3.90. The drawdown benefit does not survive
resampling, so "scale out, then size up" is not supported.

### 4.4 The only rules that held up (all small)

| Variant | EUR disc | EUR val | JPY disc | JPY val | 11-yr total | Trades affected |
|---|---:|---:|---:|---:|---:|---:|
| Close 50% of a **losing** trade after 24 H4 bars | +2.8 | +0.9 | +1.0 | +2.2 | **+6.9** | 8 |
| Close 25% of a losing trade after 24 H4 bars | +1.4 | +0.5 | +0.5 | +1.1 | +3.5 | 8 |
| Close 50% of a losing trade after 12 H4 bars | +0.7 | +8.9 | +2.0 | −1.9 | +9.7 | 38 |
| Close 50% at 6 H4 bars if profit ≥ +1 R | −6.9 | −25.7 | **+19.8** | **+19.0** | +6.2 | 121 |

- Only the two 24-H4 loss-cut rules pass all four cells. They act on 8 trades
  in 11 years and are worth under 1%, which is noise.
- The 6-H4 / +1 R rule is pair-specific. On USD/JPY it adds +$38.8 (+10%),
  with both periods positive, a sign-flip p of 0.011 and positive 25% and
  8-H4 neighbours. On EUR/USD the same rule loses −$32.6 in both periods.
  It is one of about 168 pair-level tests, so a p of 0.01 is roughly what
  chance produces. Treat it as a lead to watch, not a result.

### 4.5 Position sizing: equal risk per trade

This compares equal initial risk per trade (units = target risk / stop
distance) with fixed 1,000 units. The average risk is the same in both
cases, so the comparison is fair.

| Pair | Period | Fixed units net (t) | Equal-risk net (t) |
|---|---|---:|---:|
| EUR/USD | discovery | 67.8 (0.68) | 126.6 (1.11) |
| EUR/USD | validation | 350.1 (2.77) | 323.9 (2.60) |
| EUR/USD | all | 417.9 (2.59) | 459.0 (2.75) |
| USD/JPY | discovery | 111.8 (1.61) | 108.8 (1.49) |
| USD/JPY | validation | 263.6 (2.55) | 287.0 (2.73) |
| USD/JPY | all | 375.4 (3.02) | 396.3 (3.10) |

Over 11 years, equal-risk sizing earns +$62 (+8%) at the same average risk.
Its t is slightly higher, and its drawdown is equal or lower. The result is
not consistent by period, though: EUR/USD validation and USD/JPY discovery are
worse. Its main benefit is that every trade risks the same dollars. This is
the industry-standard reason to use it, rather than a reliable profit gain.

## 5. Options for the decision

| Option | Expected effect vs baseline | Evidence |
|---|---|---|
| A. Keep full-size entry and exit (baseline) | — | All scale-out families tested lose or tie |
| B. Equal-risk sizing (units = $risk / stop distance) | ≈ +8% at equal average risk, more uniform risk | Positive over 11 years on both pairs, but mixed by period |
| C. Cut 50% of a losing trade after 24 H4 bars | ≈ +1% | Passes all four cells; 8 trades; noise-level |
| D. USD/JPY only: 50% at 6 H4 bars if ≥ +1 R | ≈ +10% on USD/JPY | Both periods positive, but fails on EUR/USD; multiple-testing risk; forward-test only |
| Rejected: any profit-target partial (+0.5 to +6 R, one or two tranches) | About 0% (at +6 R, which fires rarely) to −40% (at +0.5 R) | Continuation after every level is positive |

**Decision (2026-11-25): Option A — keep the baseline.** P1/P2 continue to
open and close the full position in one order at fixed units. No production
configuration or code changes.

## 6. Implementation caveat

The live exit engine's milestones are in account-currency profit, scaled by
`exit_threshold_scale`. After a real partial close, the live position's
profit falls in proportion to the units closed. The engine would then fire
its profit branches later than the backtest assumes. Adopting C or D would
need the live engine to evaluate profit per original unit, which is the
full-size equivalent the replay uses. Otherwise live behaviour would differ
from this study. Option B changes only entry units. Because the thresholds
are currency amounts, `exit_threshold_scale` would have to scale with units
for the exits to stay unchanged.

## 7. Scope limits

- Only overlays that leave the remainder on the unchanged exit engine were
  tested.
- Moving the remainder's stop after a partial was not tested. The 2026-09-08
  overlay study tested breakeven and trailing stops on the full position;
  both were within noise.
- Scaling in (pyramiding) was not tested; it needs full replays.
- The study is price-only: financing is excluded.
- There are two pairs and about 750 trades. Effects under about 5% of
  baseline are not distinguishable from noise.
