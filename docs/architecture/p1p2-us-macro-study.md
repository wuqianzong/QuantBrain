# US macro surprises (NFP, unemployment, CPI...) and P1/P2

Date: 2026-12-08. Status: research screen, weak P2-only lead, not significant.

## Decision

**Profile convention: P1 = BUY EUR/USD, P2 = SELL EUR/USD.**

US macro surprises **do not provide a statistically reliable filter** for
P1/P2. With a correct directional mapping (positive = USD strength), P1 buys
actually do *better* after USD-strength surprises, the opposite of the macro
story, in discovery and validation. P2 sells are aligned in validation
(+0.60R vs -0.90R, p = 0.012) but flat in discovery and too sparse in the
untouched window.

This is a weak, one-window lead, not a production filter.

## 1. Data and parsing

Forex Factory calendar cache, USD medium/high-impact events, 2007-01 to
2025-04. Seven numeric indicators: non-farm payrolls, unemployment rate, CPI
m/m, core CPI m/m, average hourly earnings, retail sales, ISM manufacturing.

The cache stores each event's local (Asia/Tehran) date at midnight, so the
**date part** is used for day-level alignment; US releases at 12:30-19:00 UTC
fall on the same Tehran date. Intraday release windows are not possible with
this cache.

1,537 parsed events. Surprise = actual - forecast, z-scored per indicator with
an expanding mean/std (causal). Composite **USD-strength surprise** =
z(NFP) + z(CPI) - z(unemployment); positive means data pointed to USD strength
(EUR/USD down).

## 2. Release proximity

"Near" = any of the seven events within 5 calendar days.

| Profile | Near release | Far from release |
|---|---:|---:|
| P1 | +0.438R (n=123) | +0.075R (n=110) |
| P2 | +0.226R (n=119) | +0.110R (n=90) |

Both profiles look better near releases, but 55% of trades are "near" under
this definition, and neither difference is significant (P1 t = 1.53, p = 0.13;
P2 t = 0.51, p = 0.61). This is at most a weak period/selection effect.

## 3. Surprise sign, correctly mapped to USD direction

A positive NFP/CPI/retail/ISM surprise means USD strength; a positive
unemployment surprise means USD weakness. The earlier table mixed those signs;
this one applies the mapping (positive = USD strength):

| Profile | USD-weak surprise | Neutral | USD-strong surprise |
|---|---:|---:|---:|
| P1 (BUY) | +0.234R (42) | +0.134R (160) | **+0.993R (31)** |
| P2 (SELL) | -0.070R (31) | +0.202R (145) | +0.290R (33) |

P1 buys do best after *strong* US data, which is the opposite of the macro
story. P2 sells are directionally right (strong data helps shorts). Both
extreme cells are small (31-42 trades) and neither pooled difference is
significant.

## 4. The economically aligned test

### Composite USD-strength surprise (NFP + CPI - unemployment)

| Profile | Aligned group | Mean R | Opposite group | Mean R | Diff | t | p |
|---|---|---:|---|---:|---:|---:|---:|
| P2 (SELL) | USD-strength positive | +0.240 (61) | USD-strength negative | -0.019 (64) | +0.259 | 0.87 | 0.384 |
| P1 (BUY) | USD-strength negative | +0.144 (90) | USD-strength positive | +0.233 (60) | -0.088 | -0.29 | 0.769 |

P2 is aligned and positive in every window on the composite:

| P2 composite: USD-strong vs USD-weak | Discovery | Validation | Untouched |
|---|---|---|---|
| Favoured | +0.14 (34) | +0.36 (19) | +0.39 (8) |
| Opposite | +0.08 (27) | +0.03 (16) | -0.32 (6) |

P1 is not aligned on the composite: the USD-weak group is worse than the
USD-strong group.

### Latest-event directional surprise

| Profile | Aligned | Mean R | Opposite | Mean R |
|---|---|---:|---|---:|
| P2 (SELL) | USD-strong | +0.290 (33) | USD-weak | -0.070 (31) |
| P1 (BUY) | USD-weak | +0.234 (42) | USD-strong | +0.993 (31) |

P2 per window (USD-strong vs USD-weak): discovery +0.24 vs +0.23 (flat),
validation +0.60 vs -0.90 (t = 2.95, p = 0.012), untouched too few. The pooled
aligned-vs-rest test is +0.290R vs +0.154R, t = 0.45, p = 0.65.

P1 per window: discovery +1.00 vs +0.32, validation +0.59 vs -0.02, untouched
too few. The aligned-vs-rest test is +0.234R vs +0.274R, t = -0.12, p = 0.90.
P1 buys do better after strong US data, the opposite of the macro story.

## 5. Interpretation

- The P2 direction matches the macro story, but only the validation window is
  significant (+0.60R vs -0.90R, n = 12/7). Discovery is flat and the untouched
  cell is too small.
- P1 buys do better after strong US data, which is the opposite of the macro
  story. That is either a flow effect around releases or a period artefact; it
  is not a coherent mechanism and should not be traded.
- The neutral group is often the best, which argues against a simple
  surprise-direction filter.

## 6. Caveats

- The cache ends 2025-04; the last 17 months of the backtest are excluded.
- Release timing is date-level, not intraday, so the pre-release drift and the
  first minutes after the release cannot be separated.
- Cells are small (6-160 trades) and the pooled tests are not significant.
- The composite weights NFP, CPI and unemployment equally; that is a choice,
  not an estimated relationship.

## 7. Recommendation

Do not add a macro-surprise filter. The P2 validation-window effect is
interesting but rests on 19 trades and does not appear in discovery. A larger
test would need more pairs, an intraday release time source and a post-2025
sample. P1 should be treated as having no usable macro relationship.

## Reproduction

```
python3 -m research.oanda_rule_based.us_macro_study
```

Artifacts: `artifacts/oanda_rule_based/us_macro/`
(`events.csv`, `trade_macro.csv.gz`, `summary.json`).
