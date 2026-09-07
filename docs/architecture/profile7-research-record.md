# Profile 7 Research Record

## Decision

Profile 7 is a new Python/OANDA-native strategy namespace. It is research only,
has no model, has no runtime order service, and cannot submit practice or live
orders. The infrastructure is reusable, but every Profile 7 hypothesis tested
on 2015-2020 development data has been rejected.

This outcome is valuable: the project now has a clean successor namespace and
a reproducible record showing which economically motivated directions did not
survive OANDA execution costs. Profitability was not manufactured by loosening
the gate or hiding weak markets.

## Version 1: H4 trend pullback

The frozen baseline required an ordered EMA(20/60/120) H4 trend, a pullback and
recovery of EMA(20), a 2 ATR initial stop, and a 3 ATR chandelier exit. It used
the next executable H4 open, historical OANDA bid/ask candles, 0.10 pip adverse
slippage per side, and a symmetric adverse financing charge.

Development result across seven majors, 2015-2020:

- 1,304 trades
- PF 0.804
- -241.2 ATR
- 1 of 6 positive years
- 0 of 7 instruments met the required profitable-majority rule

Removing the medium-EMA exit did not rescue the hypothesis: the chandelier-only
diagnostic produced PF 0.795 and -261.4 ATR across 1,180 development trades.
This rejected the entry-and-exit family rather than one parameter.

The first baseline runner incorrectly reported 2021-2024 and 2025-2026 before
checking the development gate. Those periods are therefore recorded as
consumed for Profile 7 and must never be described as untouched validation.

## Version 2: time-series and cross-sectional momentum

Three time-series momentum speeds were tested on development data only. Their
best PF was 0.771. A bounded correction to weekly/monthly refresh was made
because the first implementation refreshed a month-scale signal every H4 bar;
the corrected candidates were worse, with a best PF of 0.579.

An FX-specific cross-sectional strategy then ranked the seven non-USD
currencies monthly, long the top two and short the bottom two. The best of the
predeclared one-, three-, and six-month formation horizons produced PF 0.761.
This rejected both absolute and relative-strength momentum for this data and
cost model.

## Version 3: institutional fixing reversals

The final independent mechanism reproduced the Tokyo, ECB, and London fixing
windows documented by Krohn, Mueller, and Whelan. The historical OANDA result
is scientifically informative:

- gross midpoint PF 1.085 across 35,751 development trades;
- positive gross effects in post-London, post-Tokyo, and pre-ECB windows;
- full OANDA bid/ask plus 0.10 pip slippage reduced net PF to 0.724;
- every instrument and every year lost after costs.

A single source-motivated high-volatility gate used the causal trailing 24-hour
realized volatility and its trailing 60-day 75th percentile. It improved net PF
only to 0.798; 0 of 7 instruments and 0 of 6 years were profitable. The paper
itself warns that full transaction costs remove most fixing-reversal profits,
and the OANDA result confirms that this is not a retail-executable edge.

## Evidence and reproducibility

- Frozen initial contract: `research/oanda_profile7/profile7_spec.json`
- Pure baseline rules: `quantbrain/strategies/profile7.py`
- Cost-aware baseline: `research/oanda_profile7/backtest.py`
- Time-series momentum: `research/oanda_profile7/development_tsmom.py`
- Cross-sectional momentum: `research/oanda_profile7/development_xsmom.py`
- Fix reversals: `research/oanda_profile7/development_fix_reversal.py`
- Reports: `artifacts/oanda_profile7/reports/`

## What remains untouched

No Profile 7 cross-pair validation data was downloaded. EUR/JPY, GBP/JPY,
EUR/GBP, AUD/JPY, CAD/JPY, and GBP/AUD remain reserved for a materially new,
predeclared hypothesis. They must not be spent validating a tuned descendant
of any rejected rule above.

## Promotion rule

Profile 7 cannot advance through parameter changes to a rejected version. A
future candidate needs a new schema, a new economic mechanism, development-only
selection, fresh validation, cross-market replication, cost-complete testing,
orderless shadow operation, supervised practice testing, and explicit user
approval before live trading. Software tests establish implementation quality,
not an investment edge.
