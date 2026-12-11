# P1/P2 DI gate effectiveness by market session

Date: 2026-12-03. Status: research result, no production change.

## Decision

The DI gate does behave differently by session, but the difference is smaller
than the session-level headline suggests and is not stable enough to act on.

- **US session: the gate works best and most consistently.** Admitted trades
  earn +0.380R each against +0.054R for the blocked cohort, a +0.326R edge
  (p = 0.078). The sign is positive in all three protocol windows and under
  both session definitions.
- **European session: the gate is positive but unstable.** +0.276R pooled
  (p = 0.259), positive in discovery and validation, negative in 2024-2026
  under both session definitions.
- **Asian session: a small positive edge over a weak base.** +0.167R pooled
  (p = 0.356). The gate helps, but the strategy itself earns least there and
  turned negative in 2024-2026.
- **Pooled the gate is significant** (+0.248R per trade, p = 0.023), but the
  edge is decaying: +0.316R in 2015-2020, +0.219R in 2021-2023, +0.118R in
  2024-2026.

A session-conditional gate — enforce DI only in the US — looks strong in
2024-2026 (+42.6R, R/DD 6.04) and weak in 2015-2020 (+32.0R, R/DD 1.77). That
is a regime bet on the gate's decay, not a stable session effect, and it was
selected after all windows had been inspected. It is not recommended.

## 1. Question

Does the H4 DI[-2] gate discriminate between good and bad EUR/USD entries
differently in the Asian, European, and US sessions?

## 2. Session definition

Sessions are DST-aware local business hours, not fixed UTC blocks:

| Session | Local window |
|---|---|
| ASIA | Tokyo 09:00-17:59 |
| EUROPE | London 08:00-16:59 |
| US | New York 08:00-16:59 |
| OFF | none of the above |

When sessions overlap, the later session is treated as in control
(US over Europe over Asia), matching the liquidity handoff. Trades are
attributed by **entry time**, because that is when the gate is evaluated; the
exit may occur in a different session.

A fixed-UTC robustness definition is also reported: Asia 00:00-07:59,
Europe 08:00-12:59, US 13:00-20:59. Both definitions give the same ordering.

## 3. Method

Three replays over 2015-04-01..2026-09-04, production entry and exit engines,
1,000 units, bid/ask fills plus 0.1 pip per side:

| Variant | Meaning |
|---|---|
| `baseline` | production gate: DI[-2] sign must match the profile |
| `no_di` | identical entry except the DI sign test is removed |
| `blocked_all` | only the cohort DI rejects (all other entry rules pass) |

The diagnostic compares the R per trade of the admitted cohort with the
rejected cohort in the same session. A positive **gate edge** means DI is
separating good entries from bad ones in that session. Significance is
Welch's unequal-variance t-test on per-trade R.

Windows: discovery 2015-04..2021-01, validation 2021-01..2024-01, untouched
2024-01..2026-09.

## 4. Pooled result by session, 2015-2026

| Session | Admitted trades | Admitted R/trade | Blocked trades | Blocked R/trade | Gate edge | Welch p |
|---|---:|---:|---:|---:|---:|---:|
| ASIA | 158 | +0.086 | 151 | -0.081 | +0.167 | 0.356 |
| EUROPE | 91 | +0.181 | 104 | -0.095 | +0.276 | 0.259 |
| US | 158 | +0.380 | 149 | +0.054 | +0.326 | 0.078 |
| OFF | 35 | +0.247 | 20 | +0.178 | +0.068 | 0.872 |
| **Pooled** | **442** | **+0.224** | **424** | **-0.025** | **+0.248** | **0.023** |

Two things stand out:

1. The strategy's own edge is concentrated in the US session. US entries earn
   +0.380R each, more than twice Europe's +0.181R and four times Asia's
   +0.086R. This is true of the admitted cohort and holds across windows.
2. The gate's discriminating edge is also largest in the US, but the ordering
   is gentler than the profitability ordering: US +0.326R, Europe +0.276R,
   Asia +0.167R. The gate rejects a mildly negative cohort everywhere except
   the US, where the rejected cohort is mildly positive (+0.054R) — the US
   edge comes from the admitted cohort being much better, not from the
   rejected cohort being bad.

The pooled gate edge is statistically significant (p = 0.023), which is the
main positive result of this study.

## 5. Gate edge by window

| Session | Discovery 2015-2021 | Validation 2021-2024 | Untouched 2024-2026 |
|---|---:|---:|---:|
| ASIA | +0.231 | +0.141 | +0.081 |
| EUROPE | +0.449 | +0.358 | **-0.191** |
| US | +0.411 | +0.212 | +0.294 |
| OFF | -0.216 | +0.132 | +0.741 |

Fixed-UTC robustness definition, edge only:

| Session | Discovery | Validation | Untouched |
|---|---:|---:|---:|
| ASIA | +0.244 | +0.147 | +0.113 |
| EUROPE | +0.526 | +0.268 | **-0.341** |
| US | +0.506 | +0.357 | +0.420 |
| OFF | -0.638 | +0.095 | +0.741 |

The US is the only session whose gate edge is positive in every window under
both definitions. Europe flips negative in the most recent window under both
definitions. Asia is consistently small and positive.

No individual session-window cell reaches conventional significance; the
per-trade samples are 19-83 trades per cell. The pattern is directional
evidence, not proof.

The pooled edge decays by window:

| Window | Admitted R/trade | Blocked R/trade | Edge | t | p |
|---|---:|---:|---:|---:|---:|
| Discovery 2015-2021 | +0.205 | -0.111 | +0.316 | 2.08 | 0.038 |
| Validation 2021-2024 | +0.255 | +0.036 | +0.219 | 1.04 | 0.299 |
| Untouched 2024-2026 | +0.229 | +0.110 | +0.118 | 0.49 | 0.625 |
| Pooled | +0.224 | -0.025 | +0.248 | 2.27 | 0.023 |

This confirms and extends the 2026-12-03 cross-pair study: the DI gate was
valuable in 2015-2020 and has been roughly neutral since 2021.

## 6. Is the session effect a profile-mix artifact?

No. The P1/P2 mix is close to 50/50 in every session (P1 share: Asia 0.50,
Europe 0.54, US 0.56, off-hours 0.46), so the session ordering is not driven
by which profile dominates. The per-profile gate edges are:

| Session | P1 edge | P2 edge |
|---|---:|---:|
| ASIA | +0.302 | +0.050 |
| EUROPE | +0.277 | +0.215 |
| US | +0.305 | +0.412 |

The US edge is the broadest: it is positive for both profiles and largest for
P2. Asia's edge is concentrated in P1.

## 7. Does a session-conditional gate help?

Tested directly by enforcing DI only in selected sessions and dropping it
elsewhere:

| Variant | Discovery | Validation | Untouched |
|---|---|---|---|
| Baseline | 226 trades, +46.37R, R/DD 3.59 | 118, +30.04R, 2.36 | 98, +22.39R, 2.31 |
| DI only in US | 322, +32.04R, 1.77 | 160, +34.88R, 3.77 | 131, +42.60R, 6.04 |
| DI in US + Asia | 285, +28.52R, 1.94 | 152, +28.73R, 2.03 | 120, +28.42R, 4.32 |
| DI everywhere except Europe | 279, +21.95R, 1.49 | 149, +29.89R, 2.34 | 116, +26.84R, 4.34 |

"DI only in US" is the best recent variant and the worst discovery variant.
Its R/DD climbs monotonically from 1.77 to 6.04 while the baseline's falls
from 3.59 to 2.31. That is the gate's decay being traded against itself, not
a session effect: the variant is effectively "no DI except in the US", and
the no-DI cohort improved after 2021.

Because all three windows were inspected before this test, the conditional
gate is exploratory and cannot be treated as a validated improvement. It is
reported to bound what a session rule could be worth, not to recommend one.

## 8. Interpretation

The US session dominates both the strategy's profitability and the DI gate's
discrimination. The most plausible mechanisms are:

- **Trend persistence after the London open.** US-session entries occur after
  Europe has established direction, and the H4 DI[-2] state at that point
  summarizes a completed London trend rather than a forming one.
- **Volatility and follow-through.** The London/NY overlap carries the
  largest real-money flow of the day, which gives trend-following exits more
  to work with.

The European session's negative recent edge is not a Europe-specific defect.
The no-DI cohort improved after 2021 in Asia (-0.121R to +0.073R) and Europe
(-0.071R to +0.536R), while the US no-DI cohort stayed positive but declined
(+0.377R to +0.140R). Europe's blocked cohort simply improved fastest, so the
gate's edge there collapsed first.

Asia's problem is different and arguably more important than the gate. The
strategy earns only +0.086R per trade there, and -0.074R in 2024-2026. The
gate cannot fix a weak base.

## 9. Caveats

- Session-window cells hold 19-83 trades; no individual cell is significant.
- Session boundaries are approximate. DST-aware local hours and fixed UTC
  blocks agree on the ordering but not on every magnitude.
- H4 bars straddle sessions, so an entry labelled "US" uses a DI state partly
  formed during Europe. The label describes entry timing, not the information
  window.
- The pooled significance (p = 0.023) is driven by discovery; the two later
  windows are individually insignificant.
- Eight session-by-window cells were inspected; the US pattern is the only
  one consistent across windows, but multiple comparisons remain a risk.

## 10. Recommendation

1. Keep the production DI gate unchanged. A session-conditional version is a
   regime bet, not a robust improvement.
2. If session work continues, pursue the **profitability gap** rather than
   the gate: US entries earn roughly four times Asia's R per trade, and that
   gap is larger and steadier than any gate-edge difference. A study of
   Asian-session filtering or sizing would need its own protocol.
3. The DI decay remains the more consequential open question. It is now
   observed in two independent cuts (period and session). A direct
   time-varying or relaxing test of the DI term is the honest next step.

## Addendum 2026-12-04: statistical precision and cost sensitivity

The 2024-2026 window is too small to support the claim that the DI gate is
"not good". The blocked cohort (the trades gained by dropping DI) is the right
test:

| Window | n | Mean R | t | 95% CI | Net R |
|---|---:|---:|---:|---|---:|
| 2021-2024 | 113 | +0.036 | 0.25 | [-0.249, +0.321] | +4.0 |
| 2024-2026 | 90 | +0.110 | 0.66 | [-0.217, +0.438] | +9.9 |
| 2021-now | 203 | +0.069 | 0.63 | [-0.146, +0.283] | +14.0 |
| Full 2015-2026 | 424 | -0.025 | -0.34 | [-0.166, +0.117] | -10.6 |

The gate edge (admitted minus blocked) by window:

| Window | Edge | t | p | 95% CI |
|---|---:|---:|---:|---|
| 2021-2024 | +0.219R | 1.04 | 0.299 | [-0.193, +0.631] |
| 2024-2026 | +0.118R | 0.49 | 0.625 | [-0.355, +0.591] |
| 2021-now | +0.174R | 1.10 | 0.272 | [-0.136, +0.484] |
| Full 2015-2026 | +0.248R | 2.27 | 0.023 | [+0.034, +0.463] |

Only the full-period estimate excludes zero, and only barely. Detecting the
observed 2024-2026 blocked effect (0.110R, sd 1.58) at 80% power would need
about 1,600 trades, roughly 49 years at the current rate. The recent windows
cannot answer the question in either direction.

### Cost stress

The user's practical point is correct: the DI gate trades less, and at higher
execution costs that matters. Re-running both variants at higher per-side
slippage (the observed spread is already in the candles) gives, for
2021-now:

| Slippage/side | DI net USD | No-DI net USD | No-DI advantage |
|---:|---:|---:|---:|
| 0.1 pip | 250.80 | 286.96 | +36.16 |
| 0.5 pip | 240.86 | 266.54 | +25.68 |
| 1.0 pip | 210.46 | 223.38 | +12.92 |
| 2.0 pip | 162.98 | 114.27 | -48.71 |
| 3.0 pip | 110.36 | 35.35 | -75.01 |

The 2021-now comparison flips at about **1.2 pips per side** of additional
slippage. Over the full 2015-2026 period the DI gate is ahead at every level
and the gap widens with cost (-47.6 at 0.1 pip, -83.5 at 1.0, -181.4 at 3.0).
In 2024-2026 alone, no-DI stays ahead even at 3.0 pips.

The DI gate's profit factor is higher at every slippage level in 2021-now
(1.498 vs 1.376 at 0.1; 1.401 vs 1.281 at 1.0; 1.190 vs 1.039 at 3.0), and its
drawdown advantage appears at about 2 pips per side. So the case for keeping
DI is stronger than the raw net-R point estimate suggested:

1. higher profit factor at all cost levels;
2. fewer trades, so less exposure to cost and execution variance;
3. ahead on net USD over the full period at every cost level;
4. ahead on net USD since 2021 once additional slippage exceeds ~1.2 pips per
   side.

What does not change: the recent net-R difference is statistically
insignificant, and the 2024-2026 window still favours no-DI even at 3 pips, so
the recent weakness is not purely a cost artefact.

## Reproduction

```
python3 -m research.oanda_rule_based.di_session_study
python3 -m research.oanda_rule_based.di_session_tests
python3 -m research.oanda_rule_based.di_session_gate
```

Artifacts: `artifacts/oanda_rule_based/di_session/`
(`baseline.csv.gz`, `no_di.csv.gz`, `blocked_all.csv.gz`,
`session_metrics.csv`, `gate_edge_tests.csv`, `gate_edge_utc_blocks.csv`,
`session_conditional_gate.csv`).
