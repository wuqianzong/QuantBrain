# P1/P2 AUD/USD parameter study

Date: 2026-09-29

## Decision

AUD/USD is **rejected for production P1/P2 trading**. Neither profile shows
a usable discovery-level edge on the full 2015-2020 protocol window, so no
parameter search was run -- searching a flat-to-negative baseline would be
curve fitting, not calibration, per the standard applied to every other
rejected pair in this line of studies.

This contradicts an earlier, narrower check from mid-session research (a
single 2020-2025 window under simple ATR scaling only) that had suggested
AUD/USD P2 was positive while P1 was the weak component -- the asymmetric
pattern that saved USD/JPY. That check is superseded by this full-protocol
result; it was testing a different, shorter time window than the
2015-2020/2021-2023/2024-2026 split used consistently across every other
pair study, and does not hold up on the full window.

## Protocol and execution model

- OANDA AUD/USD M5 bid and ask: full 2015-01 through 2026-09-05 history
  downloaded fresh (the existing data only covered 2019-2025); H4 extended
  to match. The prior 2019-2025 files are preserved at
  `artifacts/oanda_rule_based_oos/audusd/raw_2019_2025_backup/`.
- Signals start 2015-04-01 after warm-up.
- Production `RuleBasedTrendEntries`, `UptrendExitFamily`, and
  `DowntrendExitFamily` are used directly, via `audusd_parameter_search.py`
  (same template as the GBP/USD, USD/JPY, USD/CAD, USD/CHF, AUD/JPY
  studies).
- Fills use the executable side of bid/ask bars plus 0.1 pip slippage per
  side. AUD/USD shares EUR/USD's USD quote currency; no JPY-style
  conversion needed.
- Discovery: 2015-2020. Validation and untouched test were not run --
  discovery already rejects both profiles.
- Price distances normalized by the common-window median H4 ATR ratio.
  AUD/USD's factor versus EUR/USD is 0.905076.
- All runs used at most two single-threaded workers.

## Discovery result

| Discovery 2015-2020 | Trades | PF | Net R | t-stat | Max DD |
|---|---:|---:|---:|---:|---:|
| Scaled P1 | 123 | 0.901 | -1.60 | -0.10 | 14.41R |
| Scaled P2 | 124 | 0.660 | -24.20 | -1.68 | 28.27R |

P1 is not a directional edge in either sense -- it alternates between up
years (2015 +5.16R, 2017 +2.68R, 2020 +1.70R) and down years (2016 -3.98R,
2018 -5.33R, 2019 -1.84R) with no discernible pattern, netting to
statistical noise (t=-0.10).

P2 is broadly negative: five of six discovery years lose money (2016
-6.68R, 2017 -9.51R, 2018 -6.03R, 2019 -2.84R, 2020 -0.05R), only 2015 is
positive (+0.92R). 2017 alone is a statistically strong loss (t=-2.21,
PF 0.296) inside an already-losing pattern, not an isolable outlier the
way GBP/USD's or AUD/JPY's single bad years were -- there is no clean
"remove this one regime" diagnosis available because the losses are spread
across the whole window rather than concentrated.

Unlike GBP/USD (P2 discovery PF 1.100, positive before any fix) or USD/CAD
(P2 discovery PF 1.111, positive before any fix), AUD/USD offers no
profile with a genuine discovery-level edge to refine. No RSI-band, EMA200,
or exit-threshold diagnostic was run, consistent with the same standard
applied to AUD/JPY's P2 ("rejected without further tuning... the loss is
too broad to justify a parameter search").

## What this means for the pair-selection hypothesis

The structural reasoning that motivated this candidate -- USD-major,
carry/commodity-cycle currency character, avoiding AUD/JPY's cross-pair
noise-compounding -- is not confirmed by this result. Five pairs have now
been tested under the full protocol (USD/CAD, AUD/JPY, USD/CHF, GBP/USD,
AUD/USD) and all five are rejected; only EUR/USD (the strategy's original
calibration target) and USD/JPY (calibrated with a structural P2 fix) hold
up. The two working pairs may owe more to being close to the rule set's
original implicit calibration than to a generalizable "trending currency
character" that a-priori reasoning can reliably pick out in advance. Future
candidate selection should weight this base rate accordingly.

## Reproduction

```bash
python -m research.oanda_rule_based.download_oos audusd
python -m research.oanda_rule_based.audusd_parameter_search
```

Machine-readable ledgers are in `artifacts/oanda_rule_based_audusd/`.
