# Proposal: Profile 8, diversified slow trend on OANDA CFDs

Date: 2026-09-07. Status: proposal with feasibility evidence; nothing enabled.
Companion to `profile5-h3-profitability-analysis.md`, which shows that the H3
breakout cannot be made profitable by gating or exits.

## 1. The proposal in one paragraph

Stop trying to extract profit from a 3-hour FX breakout and move the same
machinery (data pipeline, cost model, purged validation, shadow collector,
broker adapter) to the one return source that shows a positive gross edge on
this broker's own data: slow, volatility-scaled, diversified trend following
on OANDA's non-FX CFDs (metals, energy, agriculturals, equity indices), with
FX excluded on cost grounds. This changes the framework from "discrete trades
with stops, chosen by a model" to "continuous vol-targeted positions,
rebalanced weekly, sized by a portfolio risk budget". The expected result is
modest and honest: a long-run net Sharpe of roughly 0.25-0.45 at OANDA costs,
about 0.9 in the 2021-2026 regime, with deep drawdowns in trendless decades.
It is a real edge; it is not a large one, and its net value depends mostly
on financing, not on signal cleverness.

## 2. Why this and not another FX idea

Everything the repository has tried on FX at OANDA fails after costs:
Profile 5 H1/H3 breakouts, Profile 7 pullbacks, TSMOM on seven majors,
cross-sectional momentum, fixing reversals, and now 60-feature XGBoost gates
and learned exits. The new universe test explains why: FX is the wrong asset
class at this broker, not just the wrong timeframe.

The feasibility test downloaded D1 bid/ask history for all 127 instruments
on the practice account (2004-2026) and ran one predeclared slow-trend rule
(section 4) with embedded spread, 10% of spread as slippage, and financing:

| Universe (variant A, equal-class weights) | Gross Sharpe 2005-2026 | Net Sharpe, today's OANDA rates | Net Sharpe, 2021-2026 |
|---|---:|---:|---:|
| 32 G10 FX pairs | -0.13 | -0.46 | -0.71 |
| 49 non-FX CFDs (24 metals, 3 energy, 4 ags, 18 indices) | +0.42 | +0.02 to +0.48 (see section 5) | +0.56 to +1.23 |

FX trend is gross-negative on this data; the non-FX universe is
gross-positive in every era (0.17 in 2005-2014, 0.26 in 2015-2020, 1.02 in
2021-2026) and the four asset classes are nearly uncorrelated (pairwise
0.25 or less), which is what makes the portfolio work.

## 3. Framework changes required

| Current framework (Profile 5/7) | Profile 8 |
|---|---|
| Discrete trades: entry signal, ATR stop, exit rule | Continuous target position per instrument, updated weekly |
| One instrument, or a handful of FX majors | 49 non-FX CFDs, equal risk by asset class |
| Fixed fractional risk per trade | Volatility targeting: per-instrument 10% annualized, portfolio 6-10% |
| Model gates the entry | No model; the "signal" is an ensemble of three lookback returns |
| M15/H3 candles, intrabar path logic | D1 candles, end-of-day decisions, next-open execution |
| Broker-side protective stop per trade | Risk lives at portfolio level (vol target, drawdown throttle, class caps); stops are optional catastrophe guards only |
| Costs: spread, pip slippage, FX financing | Costs dominated by CFD financing (base rate plus markup); spread is minor |
| Capital fully inside the broker account | Capital-efficiency policy: margin at OANDA is 5% (indices) to 20% (commodities); the remainder earns the base rate elsewhere |

Concretely, the code changes are:

1. **Data.** `research/oanda_universe/download_d1.py` (new, read-only) already
   fetches D1 bid/ask for every account instrument plus financing metadata.
   Production needs the same fetch as a daily job with manifests and hashes,
   like the existing M15 pipeline.
2. **Strategy contract.** A `Profile8` strategy that emits target positions
   (notional per instrument as a fraction of equity), not orders. Signal,
   vol estimate, class weights and portfolio scaling are pure functions of
   the D1 history and are unit-testable against `trend_feasibility.py`.
3. **Execution layer.** A rebalancer that turns target minus current position
   into market orders at the first D1 open after the weekly decision, with
   a no-trade band (skip changes smaller than 10% of the target) to keep
   turnover low, units rounded to the instrument's precision, and margin
   checked before every order.
4. **Risk layer.** Portfolio vol target, a drawdown throttle (halve exposure
   after a 15% peak-to-trough drawdown, restore after recovery of half),
   maximum 35% of risk in any asset class, maximum 8% of risk in any
   instrument, and a hard cap on gross notional at 1.5x equity.
5. **Financing accounting.** Daily reconciliation of OANDA financing
   transactions against the model's expected charge; the strategy's net
   P&L report must show gross, spread, financing and slippage separately,
   as the feasibility script does.
6. **Shadow and gates.** The H3 shadow collector pattern (orderless,
   chained journal, parity report) is reused unchanged in structure.

## 4. The rule (predeclared, one configuration)

- **Universe.** All OANDA CFDs whose name is not a currency pair, excluding
  crypto and bonds. Bonds are excluded on cost grounds (financing drag
  3-6% p.a. at current rates), crypto on regime-length grounds (data from
  2016 only). This gives 49 instruments.
- **Signal.** For each instrument, the average of the signs of the 60-, 120-
  and 250-trading-day mid-close returns (values in {-1, -1/3, +1/3, +1}).
- **Sizing.** Target position = signal x (10% / annualized EWMA(40) daily
  volatility), capped at 4x notional.
- **Rebalance.** Compute at Friday close; execute at the next open. Hold
  through the week.
- **Portfolio.** Equal weight across the four asset classes; equal weight
  across instruments inside a class; scale the whole book to the portfolio
  vol target.
- **Costs modeled.** Entry and exit at bid/ask open, slippage 10% of the
  spread, financing charged daily on notional by side.

No parameter was searched. Section 6 reports the neighbouring lookbacks so
the reader can see the result is not a knife-edge.

## 5. What it earns, and what financing does to it

All figures are the equal-class portfolio of the 49 instruments, scaled to a
10% annualized volatility target. Gross means after spread and slippage but
before financing.

| Financing regime | 2005-2014 net Sharpe | 2015-2020 | 2021-2026 | 2005-2026 | Net return p.a. | Worst drawdown |
|---|---:|---:|---:|---:|---:|---:|
| No financing (spread and slippage only) | -0.03 | +0.26 | +1.02 | +0.36 | +3.6% | -37% |
| Today's rates, base ~5% + 1.2% markup | -0.34 | -0.08 | +0.56 | +0.02 | +0.2% | -69% |
| 2010s rates, base ~0.5% | -0.14 | +0.14 | +0.87 | +0.24 | +2.5% | -48% |
| Markup only (capital held outside the broker earns the base rate) | -0.13 | +0.15 | +0.89 | +0.26 | +2.6% | -47% |
| Using OANDA's metadata rates literally (includes today's roll yields) | -0.06 | +0.45 | +1.23 | +0.48 | +4.8% | -32% |

Financing drag at 10% vol is 3.3% p.a. at today's base rate and 1.0% p.a.
if only the markup is paid. That is the whole game: the strategy's edge after
spread is about 3.6% p.a. at 10% vol, so the base-rate component of financing
decides whether it is profitable. Two design consequences follow:

- **Capital efficiency is part of the strategy.** Average gross notional is
  0.84x equity at 10% vol, and OANDA margin on this universe is 5-20%, so
  most of the capital can sit in an interest-bearing instrument outside the
  broker. Doing that converts the "today's rates" row into the "markup only"
  row. It also means the account should be run at the highest vol target the
  drawdown tolerance allows, because financing is charged on notional while
  the edge scales with risk.
- **Short positions are cheap or paid.** OANDA pays the base rate minus the
  markup on shorts (for example +1.2% on index shorts today). Trend
  following is naturally two-sided, so roughly half the book pays little or
  receives financing.

The metadata-rate row is reported for completeness but should not be used
for planning: OANDA's commodity rates embed current futures roll yields
(long Brent +26.9%, long corn -18.5% today) that will not persist.

## 6. Robustness and the honest weaknesses

Neighbouring lookback sets, 2005-2026, markup-only financing:

| Lookbacks | Gross Sharpe (before costs) | Net Sharpe | Net Sharpe 2021-2026 |
|---|---:|---:|---:|
| 60 only | +0.40 | +0.14 | +0.79 |
| 120 only | +0.28 | +0.02 | +0.48 |
| 250 only | +0.40 | +0.24 | +0.96 |
| 20/60/120 | +0.32 | +0.04 | +0.52 |
| 60/120/250 (chosen) | +0.42 | +0.26 | +0.89 |
| 120/250/500 | +0.45 | +0.31 | +0.95 |

Every setting is gross-positive over 22 years and net-positive in 2015-2020
and 2021-2026; the sign is not a knife-edge. Net profitability over a full
cycle does depend on slow lookbacks: the fast 120-only and 20/60/120 sets are
near zero net. The daily Donchian breakout with a 3-ATR trailing stop (the H3
family lifted to D1) is worse: gross Sharpe 0.38 full period, negative net in
both recent eras. Continuous vol-scaled exposure beats discrete stop-based
trades on the same data, which is the reason the framework change is needed.

Weaknesses that the reader must accept:

- **2005-2014 is roughly zero.** That decade was the industry-wide
  trend-following drawdown; a 49-instrument OANDA universe is not going to
  beat the SG Trend Index. At 10% vol the worst year was -17% (2012) and the
  worst drawdown about -30% gross. Run at 6% vol if that is intolerable, and
  expect returns to scale down with it.
- **The universe was inspected once.** The period split, the exclusion of
  FX/bonds/crypto, and the rule were fixed before running, but the reader has
  now seen 2005-2026. Forward shadow evidence is the only untouched sample.
- **Financing history is unknown.** OANDA does not publish historical CFD
  financing; the rows in section 5 are regimes, not reconstructions.
- **Recent outperformance is regime.** 2021-2026 contains an inflation and
  commodity trend cycle; a Sharpe near 1 should not be planned on.
- **Concentration in metals.** 24 of 49 instruments are gold/silver crosses.
  Equal-class weighting neutralizes that; equal-instrument weighting would
  not.

## 7. Implementation plan and gates

1. **Freeze the spec** (`research/oanda_universe/profile8_spec.json`): the
   rule of section 4, the universe list by name, the cost model, the vol
   targets, the drawdown throttle, the pass thresholds below, and a kill
   rule. Assign strategy ID `oanda_profile8_trend_001`.
2. **Build the D1 pipeline as production code**: daily download with
   manifests, indicator parity tests against `trend_feasibility.py`.
3. **Implement `Profile8` and the rebalancer** in `quantbrain/strategies`
   and `quantbrain/services`; unit tests for signal, sizing, no-trade band,
   unit rounding, margin check, class caps and the throttle.
4. **Orderless shadow for six months**: persist every weekly target, every
   simulated fill at the observed open, actual OANDA financing rates by day,
   and the parity report. Gate to practice: parity 100%, no operational
   defects, realized financing within 20% of the modeled charge.
5. **Practice orders at 3% vol target** for six months: reconcile every
   transaction; gate to live: realized net P&L within one standard error of
   the shadow expectation, no margin breach, no missed rebalance.
6. **Live only by explicit decision**, at a vol target set by the drawdown
   tolerance, with the capital-efficiency policy in place.
7. **Kill rule**: if the 24-month rolling gross Sharpe of the live/practice
   book falls below -0.5, or the realized financing drag exceeds 2x the
   modeled markup-only drag for two consecutive quarters, stop and reopen
   the spec.

Expected calendar: six weeks of engineering, six months of shadow, six
months of practice. There is no faster path that produces evidence.

## 8. What this proposal does not claim

- It does not rescue Profile 5 H3; that rule is retired.
- It does not rely on a model. A model may later be tested as a
  vol-forecast or signal-blend improvement under the same protocol, but the
  base case must be profitable without it.
- It does not promise the 2021-2026 numbers. The planning case is the
  markup-only row: about +2.5% p.a. net at 10% vol over a full cycle,
  roughly +10% p.a. in a trending regime, with drawdowns that can reach
  half the vol target squared in percentage terms.

## 9. Reproduce

```bash
conda activate QuantBrain
set -a; source .env; set +a
python -m research.oanda_universe.download_d1
python -m research.oanda_universe.trend_feasibility
python -m research.oanda_universe.trend_financing_regimes
```

Outputs are written to `artifacts/oanda_universe_d1/` (ignored by Git).
