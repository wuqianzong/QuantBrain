# P1/P2 DI lookback by session: is a different H4 DI[-k] better in Asia, Europe, or the US?

Date: 2026-12-03. Status: research result, no production change.

## Decision

**No session-specific DI lookback is recommended. Production `DI[-2]` stands.**

The specific hypothesis — `DI[-1]` for Asia, `DI[-2]` for the US, `DI[-3]` for
Europe — is not supported:

- **Asia:** `DI[-1]` is the *worst* of the tested lookbacks, not the best. It
  adds 42 trades and removes 19 in a net -12.90R move (t = -1.19). `DI[-3]` is
  the best Asian alternative (+10.95R pooled, t = 1.04), but the gain is not
  significant and is concentrated in discovery.
- **Europe:** no lookback is consistently better. `DI[-3]` and `DI[-5]` change
  little in aggregate (-2.47R and -5.78R pooled) and flip sign across windows.
- **US:** `DI[-2]` is clearly best. Switching to `DI[-3]` removes 85 trades
  that earned +30.14R and adds 34 that earned +2.38R, a net -27.76R
  (t = -1.45). The US part of the hypothesis is correct.

Globally, no lookback from 1 to 6 beats production on R per trade across the
three windows. `DI[-1]` is worse overall, which reproduces the earlier
`h1_di_study` finding.

## 1. Indexing convention

`DI[-k]` is the sign of `+DI - -DI` on the k-th most recent **completed** H4
bar:

- `k = 1` is the most recent completed H4 bar (MQL5 shift 1).
- `k = 2` is production (MQL5 shift 2).
- `k = 3` is one H4 bar older, and so on.

The forming H4 bar (shift 0) is not tested; using it would be look-ahead in
this replay. Adjacent lookbacks agree on direction 85.8% of the time, so a
switch changes about one entry in seven.

## 2. Method

The entry engine is replayed once per variant with the DI sign replaced by
`DI[-k]` on a chosen subset of bars. Session labels are DST-aware local
business hours, attributed by entry time, as in the session study
(Tokyo 09:00-17:59, London 08:00-16:59, New York 08:00-16:59; later session
in control on overlap).

Variants:

- `baseline` — `DI[-2]` everywhere (production).
- `global:k` — `DI[-k]` everywhere.
- `session:S,k` — `DI[-k]` for entries in session S, `DI[-2]` elsewhere.

Windows: discovery 2015-04..2021-01, validation 2021-01..2024-01, untouched
2024-01..2026-09.

## 3. Global sweep

R per trade, all trades:

| k | Discovery | Validation | Untouched |
|---|---:|---:|---:|
| 1 | +0.086 | +0.117 | +0.284 |
| **2 (production)** | **+0.205** | **+0.255** | **+0.229** |
| 3 | +0.133 | +0.285 | +0.280 |
| 4 | +0.072 | +0.242 | +0.182 |
| 5 | +0.266 | +0.136 | +0.111 |
| 6 | +0.076 | +0.003 | +0.175 |

R/DD, all trades:

| k | Discovery | Validation | Untouched |
|---|---:|---:|---:|
| 1 | 1.31 | 0.89 | 3.71 |
| **2 (production)** | **3.59** | **2.36** | **2.31** |
| 3 | 1.44 | 1.89 | 3.83 |
| 4 | 0.79 | 1.53 | 1.97 |
| 5 | 3.72 | 0.81 | 0.68 |
| 6 | 1.07 | 0.02 | 1.21 |

No row dominates production. `DI[-3]` is close on R/DD in the recent windows
but much worse in discovery. `DI[-1]` is worse on both measures in discovery
and validation.

## 4. Session sweep

R per trade of the **changed session only**, against that session's own
production baseline. Trades in parentheses.

| Session | k | Discovery | Validation | Untouched |
|---|---|---:|---:|---:|
| **ASIA** | **baseline** | **+0.076 (79)** | **+0.270 (39)** | **-0.074 (40)** |
| ASIA | 1 | -0.036 (90) | +0.069 (47) | +0.015 (44) |
| ASIA | 3 | +0.237 (63) | +0.343 (30) | -0.017 (40) |
| ASIA | 4 | +0.011 (57) | +0.351 (28) | -0.140 (32) |
| ASIA | 5 | +0.354 (54) | +0.042 (29) | -0.074 (27) |
| ASIA | 6 | +0.140 (58) | -0.137 (32) | +0.164 (22) |
| **EUROPE** | **baseline** | **+0.079 (52)** | **+0.305 (20)** | **+0.331 (19)** |
| EUROPE | 1 | -0.033 (60) | -0.044 (27) | +0.464 (25) |
| EUROPE | 3 | +0.009 (31) | +0.115 (11) | +0.694 (18) |
| EUROPE | 4 | -0.164 (27) | +0.628 (9) | +0.383 (18) |
| EUROPE | 5 | +0.047 (26) | +0.862 (10) | +0.059 (15) |
| EUROPE | 6 | -0.122 (32) | +0.590 (13) | -0.105 (15) |
| **US** | **baseline** | **+0.469 (75)** | **+0.290 (51)** | **+0.316 (32)** |
| US | 1 | +0.352 (93) | +0.188 (61) | +0.190 (43) |
| US | 3 | +0.372 (56) | +0.072 (31) | +0.463 (20) |
| US | 4 | +0.356 (45) | +0.237 (25) | +0.071 (18) |
| US | 5 | +0.342 (46) | +0.106 (29) | -0.283 (16) |
| US | 6 | +0.406 (46) | -0.122 (35) | +0.099 (14) |

Read this table only against its own session's baseline row:

- **US:** production wins in discovery and validation; only `DI[-3]` wins the
  untouched window. Every alternative loses in at least two windows.
- **Europe:** no alternative beats baseline in all three windows. `DI[-3]`
  wins the untouched window but loses discovery and validation.
- **Asia:** `DI[-3]` is the only alternative that beats the session baseline
  in all three windows, but by small amounts on 22-63 trades.

## 5. What the switches actually change

R per trade can be flattered by a variant that simply trades less. The direct
test is the changed-trade decomposition: which trades the switch adds, which
it removes, and what those trades earned. `net changed R` is
`added R - removed R`, so removing losing trades is a positive contribution.

| Session | k | Window | Added | Added R | Removed | Removed R | Net changed R | Per changed | t |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ASIA | 1 | pooled | 42 | -18.71 | 19 | -5.81 | **-12.90** | -0.211 | -1.19 |
| ASIA | 3 | pooled | 24 | -2.73 | 49 | -13.68 | **+10.95** | +0.150 | 1.04 |
| ASIA | 3 | discovery | 10 | -1.40 | 26 | -10.30 | +8.90 | +0.247 | 1.27 |
| ASIA | 3 | validation | 7 | -0.38 | 16 | -0.13 | -0.25 | -0.011 | -0.04 |
| ASIA | 3 | untouched | 7 | -0.95 | 7 | -3.25 | +2.29 | +0.164 | 0.51 |
| EUROPE | 3 | pooled | 11 | +4.43 | 42 | +6.91 | -2.47 | -0.047 | -0.21 |
| EUROPE | 5 | pooled | 15 | -1.15 | 55 | +4.62 | -5.78 | -0.083 | -0.38 |
| US | 3 | pooled | 34 | +2.38 | 85 | +30.14 | **-27.76** | -0.233 | -1.45 |

This is the clearest evidence in the study:

- **US `DI[-3]` is destructive.** It removes 85 trades that made +30.14R and
  replaces them with 34 that made +2.38R. `DI[-2]` is selecting the better US
  trades, and the effect is large even if the t-statistic (1.45) is modest.
- **Asia `DI[-3]` works mainly by deletion.** It removes 49 trades that lost
  -13.68R and adds 24 that lost -2.73R. The mechanism is plausible — a slower
  Asian DI filters out whipsawed entries — but the validation window
  contributes nothing (-0.25R), and the pooled t-statistic is 1.04.
- **Europe changes little either way.** The switched trades are close to
  break-even in aggregate, and the sign flips across windows.

## 6. Verdict on the hypothesis

| Claim | Verdict |
|---|---|
| `DI[-1]` is better for Asia | **Rejected.** It is the worst Asian lookback, -12.90R pooled. |
| `DI[-2]` is better for the US | **Supported.** Best in 2 of 3 windows and +27.76R better than `DI[-3]` on the changed trades. |
| `DI[-3]` is better for Europe | **Not supported.** Neutral pooled, positive only in the untouched window. |

The one genuinely interesting residual is Asia with `DI[-3]`: it is the only
session/lookback pair that beats its baseline in all three windows. The gain
is small, statistically weak, and produced mostly by removing losing trades
rather than adding winners. It is a hypothesis for a dedicated study, not a
change to make now.

## 7. Caveats

- Per-session cells hold 9-93 trades. No session/lookback cell is
  individually significant at conventional levels.
- Five lookbacks plus a baseline across three sessions and three windows is a
  large multiple-comparison surface; the Asia `DI[-3]` result is the kind of
  pattern such a surface produces by chance.
- The changed-trade decomposition ignores position-slot interaction: a
  removed trade frees the slot for a later entry, which the simulation
  captures but the decomposition does not.
- H4 bars straddle sessions, so a "US" entry uses a DI state partly formed in
  Europe. This is unchanged from the session study.
- `DI[-1]` is causally available in this replay (last completed H4 bar), but
  any live use would need the completed-bar parity check to confirm the
  adapter exposes the same bar.

## 8. Recommendation

1. Keep `DI[-2]` in production. The US evidence in particular argues against
   moving to a fresher or staler bar.
2. Do not add session-specific lookbacks. The evidence does not survive
   significance or stability thresholds.
3. If the Asian session is pursued, the honest next test is a pre-specified
   `DI[-3]` Asian variant on a fresh holdout, with the same three-window
   protocol. It should not be promoted from this scan.

## Reproduction

```
python3 -m research.oanda_rule_based.di_index_session_study --jobs 6
python3 -m research.oanda_rule_based.di_index_candidates --jobs 5
```

Artifacts: `artifacts/oanda_rule_based/di_session/`
(`di_index_scan.csv`, `di_index_scan.json`, `di_index_candidates.csv`,
`cand_<session>_k<k>.csv.gz`).
