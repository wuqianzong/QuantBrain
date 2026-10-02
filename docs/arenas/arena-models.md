# Arena models and ratings

Date: 2026-10-01. Applies the [retail trading strategy](../retail-trading-strategy.md):
model each arena first, then rate it on the six thesis criteria. Arenas are
the instrument groups available at OANDA. Measured facts come from
`research/arenas/arena_facts.py` and `research/arenas/arena_risk.py` (output
in `artifacts/arenas/`).

## 1. Measured facts

Costs combine a live spread snapshot (2026-10-01 06:29 UTC, Asian session) with
the financing markup, which is the part of financing that does not depend on
direction: -(long rate + short rate) / 2. Volatility is daily, 2021-2026.
"Cost to move" is the spread plus 7 days of markup, divided by the typical
one-week move: the share of a week's movement that costs eat. "Effective
independent" is the number of uncorrelated bets the group offers (eigenvalue
measure, daily returns 2015-2026).

| Arena | Instruments | Effective independent | Median spread (bps) | Markup (%/yr) | Daily vol (bps) | Cost to move, median (best) | Days beyond 5 sd | History from |
|---|---|---|---|---|---|---|---|---|
| Metals core (gold, silver) | 2 | 1.3 | 2.8 | 0.95 | 172 | 0.012 (0.010 gold) | 0.14% | 2006 |
| Metal crosses (gold and silver in other currencies) | 19 | 1.6 | 4.8 | 1.00 | 162 | 0.014 (0.012) | 0.20% | 2006 |
| Energy (WTI, Brent, natural gas) | 3 | 1.8 | 4.5 | 2.50 | 249 | 0.017 (0.017) | 0.20% | 2004 |
| FX majors | 7 | 2.8 | 1.0 | 0.78 | 52 | 0.022 (0.015 USD/JPY) | 0.14% | 2004 |
| Major indices | 7 | 1.5 | 1.5 | 2.50 | 104 | 0.026 (0.018 Nasdaq) | 0.14% | 2004 |
| Industrial and other precious metals (copper, platinum, palladium) | 3 | 2.0 | 11.0 | 2.50 | 218 | 0.033 (0.023 copper) | 0.21% | 2004 |
| Pegged FX (HKD, DKK pairs) | 10 | 3.8 | 1.7 | 0.98 | 48 | 0.034 | 0.10% | 2004 |
| Other indices | 11 | 2.7 | 3.2 | 2.50 | 104 | 0.036 (0.021 Russell 2000) | 0.14% | 2004 (some later) |
| FX G10 crosses | 25 | 6.0 | 2.4 | 0.81 | 47 | 0.037 (0.020 AUD/JPY) | 0.07% | 2004 |
| FX exotics | 26 | 7.2 | 2.9 | 1.60 | 51 | 0.054 (0.029 SGD/JPY) | 0.07% | 2004 |
| Agriculture | 4 | 2.7 | 14.6 | 2.50 | 157 | 0.058 (0.044 wheat) | 0.03% | 2004 |
| Crypto | 4 | 1.6 | 26.6 | 25.0 (bitcoin 7.5) | 476 | 0.067 (0.025 bitcoin) | 0.20% | 2016-2020 |
| Bonds | 6 | 1.6 | 2.1 | 2.50 | 42 | 0.072 (0.053) | 0.00% | 2004 |

Caveats:

- The spread snapshot is a single moment in the Asian session. Indices and
  commodities quoted off US markets are wider then. A full cost check per
  shortlisted arena must use intraday history.
- Daily-close spreads are taken at the rollover and are 2-6 times the live
  ones for exotic FX.
- Financing terms are as of 2026-09-06.

## 2. Arena models

Each model covers:

- how the market is structured and how OANDA prices it;
- who trades there and why (institutions, payers, retail);
- what drives prices;
- data beyond price;
- documented effects in the literature;
- risks;
- this repository's evidence.

### 2.1 FX majors (EUR/USD, GBP/USD, AUD/USD, NZD/USD, USD/CAD, USD/CHF, USD/JPY)

- **Structure.** The deepest OTC market in the world, with interbank and
  electronic venues. OANDA quotes its own spot prices.
- **Participants.** Dominated by bank dealers, high-frequency market makers,
  macro funds and asset managers. The payers are numerous: corporates, central
  banks, reserve managers, hedgers, tourists and fixing flows. Banks capture
  most of that flow through the spread. Retail is very heavily present.
- **Drivers.** Rate differentials, central-bank policy, risk sentiment,
  balance-of-payments flows.
- **Data.** CFTC currency-futures positioning (weekly, free), central-bank
  statements, economic calendars, OANDA order and position books.
- **Literature.** Time-series momentum and carry are documented but weakened
  since 2010. Fixing and calendar flows are documented but small. The FOMC-day
  premium is documented.
- **Risks.** Interventions, central-bank surprises, the 2015 SNB event.
- **Evidence here.** About 50 price-only families fail. P1/P2 works on EUR/USD
  and USD/JPY. Flow effects are real but cost-dead, except the FOMC lead
  (H-002).

### 2.2 FX G10 crosses (EUR/GBP, AUD/NZD, JPY crosses, Scandinavian pairs)

- **Structure.** Priced by banks largely through the two USD legs. Liquid, but
  thinner than the majors.
- **Participants.** Fewer dedicated institutional traders per cross. Payers
  include intra-European and Asia-Pacific trade flows and carry investors
  (JPY crosses are the classic carry vehicles). Retail is present in JPY
  crosses and less so elsewhere.
- **Drivers.** The relative policy of two non-USD central banks and risk
  appetite. The JPY crosses are a risk-on/off barometer.
- **Data.** As for majors; no separate futures positioning for most crosses.
- **Literature.** Carry crashes (Brunnermeier, Nagel and Pedersen 2008). Cross
  momentum is weaker than in majors.
- **Risks.** Carry unwinds; Swiss and Scandinavian central-bank surprises.
- **Evidence here.** H4 pairs mean reversion on synthetic crosses failed
  (round 5). Six crosses are reserved and untested (Profile 7 note). The
  breadth is good: 6 effective independent bets.

### 2.3 FX exotics (MXN, ZAR, TRY, PLN, HUF, CZK, NOK/SEK crosses, SGD, CNH, THB)

- **Structure.** Thinner OTC markets with wider spreads. Spreads widen sharply
  at the rollover. Some pairs are managed: CNH and SGD by policy bands.
- **Participants.** Fewer institutions, mainly EM specialists and real-money
  funds. Payers include corporate hedgers, EM bond investors hedging, and
  carry demand. Retail is light, apart from TRY and ZAR carry.
- **Drivers.** Global risk appetite, local inflation and policy, commodity
  prices (ZAR, MXN), politics.
- **Data.** Central-bank statements, IMF and official data. CFTC data covers
  MXN and ZAR futures only.
- **Literature.** EM carry premium with crash risk (Lustig and Verdelhan;
  Burnside). Momentum in EM currencies is reported to be stronger than in G10.
- **Risks.** Devaluations, capital controls, gaps (TRY), interventions, wide
  stress spreads.
- **Evidence here.** None. The breadth is the best of any arena: 7.2 effective
  independent bets.

### 2.4 Metals core (gold, silver) and metal crosses

- **Structure.** Gold trades in the London OTC market and on COMEX futures.
  OANDA quotes a spot CFD. The metal crosses are gold or silver times an FX
  rate, so they add no participants of their own.
- **Participants.** Bullion banks, CTAs and macro funds are institutional, but
  gold is not one firm's arena. Payers are numerous: central-bank reserve
  buying, jewellery and industrial demand (silver), ETF investors, and miners
  hedging. Retail is heavy in gold and moderate in silver.
- **Drivers.** Real interest rates, the USD, central-bank purchases, crisis
  demand. Silver adds industrial demand (solar, electronics).
- **Data.** CFTC positioning (weekly since 1986), ETF holdings, World Gold
  Council central-bank data (quarterly), real yields (free).
- **Literature.** Long-run trend premium; gold as crisis insurance; positioning
  extremes (mixed evidence).
- **Risks.** Sharp liquidation days (2013, 2020) and gap moves.
- **Evidence here.** Slow gold trend has net Sharpe 0.6, but this equals gold's
  own drift (always-long has the same Sharpe). Gold is the cheapest arena to
  trade by cost to move.

### 2.5 Industrial and other precious metals (copper, platinum, palladium)

- **Structure.** Futures-based (COMEX/NYMEX, LME). OANDA quotes CFDs. The
  method (front futures with rolls or a cash-adjusted price) needs to be
  verified.
- **Participants.** Fewer institutions: commodity funds and trading houses.
  Payers are strong: miners and manufacturers hedging (autocatalysts for
  platinum and palladium, wire and construction for copper). Retail is light.
- **Drivers.** The Chinese industrial cycle and PMIs (copper), supply shocks
  concentrated in South Africa and Russia (platinum and palladium),
  substitution between platinum and palladium.
- **Data.** CFTC positioning, LME and COMEX inventories (free with delay),
  PMIs.
- **Literature.** Hedging pressure and futures carry effects (de Roon, Nijman
  and Veld 2000; Koijen et al. 2018). Commodity momentum (Miffre and Rallis
  2007).
- **Risks.** Squeezes (the 2022 LME nickel case shows the type) and supply
  shocks. Platinum and palladium spreads are wide.
- **Evidence here.** Included in the Profile 8 universe test, which was
  positive in aggregate. That does not show this arena contributed positively.

### 2.6 Energy (WTI, Brent, natural gas)

- **Structure.** Futures-based (NYMEX, ICE). OANDA prices commodity CFDs from
  the underlying futures contract plus a "basis rate" adjustment. The daily
  financing charge is designed to offset the price movement that adjustment
  creates ([OANDA](https://help.oanda.com/uk/en/faqs/commodity-financing-cost-variation.htm),
  UK entity page; terms vary by entity, so this method is provisional until the
  live account's entity is verified). Price-only backtests omit financing and
  may materially misstate tradable returns, so price and financing must be
  modelled together.
- **Participants.** Strong institutions: trading houses, banks, CTAs. Payers
  are the strongest of any arena: producers and consumers (airlines,
  utilities, refiners) hedging, and index investors rolling. Retail is
  moderate in oil and light in gas.
- **Drivers.** Supply (OPEC decisions, shale), demand cycle, inventories,
  geopolitics, weather (gas).
- **Data.** EIA weekly inventories (free, Wednesday), OPEC calendars, CFTC
  positioning, Baker Hughes rig counts. All free with long history.
- **Literature.** Hedging-pressure premium, term-structure (carry) premium,
  trend premium, natural-gas seasonality.
- **Risks.** The extreme tail (WTI went negative in April 2020), OPEC gaps,
  very volatile gas.
- **Evidence here.** Included in the Profile 8 universe test, which was
  positive in aggregate; this arena's own contribution has not been
  established. Its screening cost to move is the second lowest.

### 2.7 Agriculture (corn, wheat, soybeans, sugar)

- **Structure.** Futures-based (CBOT, ICE). Spreads are wide at OANDA.
- **Participants.** Few institutions apart from commodity specialists. Payers
  are strong: farmers and food companies hedging, with seasonal patterns.
  Retail is very light.
- **Drivers.** Weather, crop reports, the USD, biofuel policy, export demand.
- **Data.** USDA reports (WASDE monthly, crop progress weekly; free, decades of
  history), CFTC positioning, weather data.
- **Literature.** Hedging pressure and seasonality are among the best
  documented of any futures market.
- **Risks.** Report-day gaps and limit moves.
- **Evidence here.** Untested here. Costs are 3-5 times those of metals or
  energy for each unit of movement.

### 2.8 Major equity indices (S&P 500, Nasdaq 100, Dow, DAX, FTSE 100, Nikkei, Euro Stoxx 50)

- **Structure.** CFDs priced from index futures, nearly 24 hours a day.
- **Participants.** The most institutional arena of all: index funds, hedge
  funds, market makers, options dealers. Payers include passive and
  pension rebalancing, option hedgers and buy-and-hold savers (the equity risk
  premium). Retail is very heavy (Nasdaq, S&P).
- **Drivers.** Earnings, rates, risk appetite.
- **Data.** CFTC index futures positioning, the volatility index, flows.
- **Literature.** The equity premium (positive drift); overnight returns exceed
  intraday returns (Lou, Polk and Skouras 2019); turn-of-month; the pre-FOMC
  drift (Lucca and Moench 2015); trend works in prolonged bear markets.
- **Risks.** Crash days, gap risk when cash markets open.
- **Evidence here.** Included in the Profile 8 universe test, which was
  positive in aggregate; this arena's own contribution has not been
  established. P1/P2 has not been tried on indices.

### 2.9 Other indices (Russell 2000, Nikkei in yen, Hang Seng, China A50, CAC, AEX, IBEX, SMI, Singapore, ASX)

- **Structure.** CFDs priced from local futures, with fewer CFD trading hours
  for some.
- **Participants.** Fewer global institutions per index, more local ones.
  Payers are as for the major indices, but smaller. Retail is light outside
  the Asian indices.
- **Drivers.** Local economy, China policy for the Hang Seng and A50, the
  global equity factor.
- **Data.** Local exchange data; CFTC only for the Russell 2000 and Nikkei.
- **Literature.** The same equity effects. Smaller markets show more momentum
  and slower diffusion of information.
- **Risks.** China policy shocks, local holidays, thin CFD hours.
- **Evidence here.** Included in the Profile 8 universe test, which was
  positive in aggregate; this arena's own contribution has not been
  established.

### 2.10 Government bonds (US 2/5/10/30-year, Bund, Gilt)

- **Structure.** CFDs on bond futures.
- **Participants.** Heavily institutional: dealers, central banks,
  liability-driven pension funds. Payers are strong: pension and insurer
  liability hedging, and central-bank operations. Retail is almost absent.
- **Drivers.** Policy-rate expectations, inflation, supply.
- **Data.** CFTC Treasury positioning, Treasury auction calendars, Fed data.
  All free with long history.
- **Literature.** The bond trend premium is strong historically (the
  cornerstone of CTA returns); the term premium.
- **Risks.** Low volatility means the 2.5% financing markup is large next to
  the moves.
- **Evidence here.** None. Profile 8 excluded bonds on cost grounds (financing
  drag). Bonds have the highest screening cost to move of any arena.

### 2.11 Crypto (bitcoin, ether, litecoin, bitcoin cash)

- **Structure.** Traded 24/7 on many exchanges. OANDA's crypto CFDs depend on
  region and carry very high financing (bitcoin 7.5% a year, others 25%).
- **Participants.** Institutions are a growing minority. Payers are
  speculators, few of them hedgers. Retail is very heavy.
- **Drivers.** Liquidity, sentiment, flows into exchange-traded funds,
  regulation.
- **Data.** On-chain data (free), exchange funding rates.
- **Literature.** Strong time-series momentum (Liu and Tsyvinski 2021).
- **Risks.** Extreme volatility, weekend gaps, exchange and regulatory events.
- **Evidence here.** None. History starts in 2016 (bitcoin) and 2020 (others).

## 3. Instrument risk

Measured on the full D1 history (2004-2026, or from listing), by
`research/arenas/arena_risk.py`:

- **Surprise score:** a day's return divided by the previous 60-day
  volatility, which is known before the day. 5 or more is a shock.
- **Gaps:** the weekly reopening gap in the same units. A stop does not
  protect against a gap.
- **Spread blow-out:** the 99th-percentile daily-close spread over its median.
  These are rollover spreads, unconditional on market stress, so this is only
  an indicator of spread variability. It does not measure spreads during stress
  events or at the moment a stop fills.
- **Worst day,** and the largest peak-to-trough fall of the instrument itself.

| Arena | Shock, median / worst | Days beyond 4 | Gap p99 / worst | Spread blow-out | Worst day | Largest fall (median) |
|---|---|---|---|---|---|---|
| Bonds | 7.7 / 10.9 | 0.24% | 1.6 / 7.7 | 1.9x | -5% | 29% |
| Agriculture | 7.5 / 8.4 | 0.26% | 1.6 / 3.7 | 1.9x | -11% | 68% |
| Major indices | 8.3 / 9.7 | 0.47% | 2.0 / 6.5 | 3.3x | -13% | 55% |
| Industrial and other precious metals | 8.5 / 11.1 | 0.41% | 1.2 / 3.3 | 3.7x | -21% | 74% |
| FX G10 crosses | 9.0 / 369 (EUR/CHF) | 0.36% | 1.4 / 10.0 | 4.2x | -19% | 44% |
| Other indices | 9.1 / 13.0 | 0.51% | 2.2 / 7.6 | 3.2x | -15% | 60% |
| FX majors | 9.3 / 39.4 (USD/CHF) | 0.24% | 1.3 / 4.7 | 4.8x | -18% | 40% |
| Crypto | 10.0 / 12.4 | 1.02% | 3.1 / 5.5 | 4.4x | -30% | 87% |
| Metals core (gold, silver) | 10.1 / 10.2 | 0.60% | 1.0 / 2.7 | 7.4x | -26% (silver) | 60% |
| FX exotics | 10.4 / 66 (USD/TRY) | 0.37% | 1.5 / 64.7 | 4.1x | -20% | 36% |
| Energy | 13.8 / 14.2 | 0.33% | 1.9 / 14.4 | 2.7x | -29% | 91% |

The table must be read together with event risks that ordinary volatility
hides:

| Arena | Event risks |
|---|---|
| FX majors and crosses with CHF | Removal of the SNB floor (2015): a 39-369 sigma day in one hour. Any managed rate can do this. |
| FX exotics | Devaluations and regime changes: TRY (repeated), the end of the CZK floor (2017), CNH policy moves, capital controls. |
| Pegged FX | Peg breaks are rare but total. Most of the time there is no movement to trade. |
| Energy | Negative WTI futures in April 2020; OPEC decision gaps; natural-gas spikes of 25-30% in a day. |
| Metals core | Liquidation days (silver -26%). The rollover-spread variability is the highest measured (about 7x). Behaviour of intraday spreads in stress is not yet measured. |
| Industrial metals | Squeezes and exchange interventions (the 2022 LME nickel suspension shows the type). |
| Indices | Crash days (2008, 2020) and gaps at the cash open; China policy shocks for the Hang Seng and A50. |
| Crypto | Falls of 80-94%, exchange failures, regulatory events, and very high financing. |
| JPY crosses | Carry crashes (AUD/JPY -10% in a day in 2008). |

**Risk score**, from 5 (lowest risk) to 1. It is an ordinal summary of shock
size, gap size, rollover-spread variability and event risk, used for
screening only. It is not a loss ceiling.

| Arena | Risk score | Reason |
|---|---|---|
| Bonds | 5 | Smallest shocks and worst days |
| Agriculture | 4 | Small shocks and gaps; report-day limit moves |
| FX majors excluding CHF | 4 | Moderate shocks, small gaps (USD/CHF scores 1) |
| FX G10 crosses excluding CHF | 3 | Carry crashes in the JPY crosses; CHF crosses score 1 |
| Major indices, other indices | 3 | Crash days and cash-open gaps |
| Metals core | 3 | The best gap behaviour, but silver liquidation days and severe spread blow-outs |
| Industrial and other precious metals | 3 | Squeeze risk, moderate gaps |
| Energy | 2 | The largest shocks and gaps among tradeable arenas, negative prices in 2020 |
| FX exotics | 2 | Regime breaks; TRY, CZK, CNH and CHF/ZAR are individually 1 |
| Crypto, pegged FX | 1 | Extreme falls and venue risk (crypto); total peg-break risk (pegged) |

**What these measurements support, and what they do not.** They support
historical stress scenarios. They do not support a loss ceiling, for three
reasons:

- they use daily closes and weekly reopening gaps only, missing intraday
  excursions and session gaps (for example index cash opens);
- the past worst case is not a bound on the next one;
- they ignore execution cost in stress, margin calls and simultaneous losses
  across positions.

Position sizing for any strategy that reaches the shadow stage must be set
from a stress test that combines four inputs:

- historical scenarios (2008, the SNB in 2015, March 2020, negative WTI in
  April 2020, the LME nickel suspension in 2022);
- hypothetical shocks larger than any observed;
- execution costs under stress, measured from intraday data;
- margin constraints and portfolio-wide losses on the same day.

No sizing ratio between arenas is set at this stage.

## 4. Screening summary

Revised 2026-10-01 after review. The earlier version summed ordinal scores
into a total out of 30 and used cost and risk as exclusion gates. That gave the
ranking more precision than the evidence supports, and turned screening
metrics into profitability judgements. This section now separates
measurement from judgement and excludes nothing on screening alone.

- **Cost to move** is a screening metric. Its denominator is volatility, not
  expected profit. A cheap market can hold no predictable return, and a more
  expensive one can support a strong, infrequent effect. The real cost gate is
  applied per strategy (section 5), using that strategy's horizon, turnover,
  direction-specific financing and expected gross edge.
- **Risk** is the ordinal screen from section 3, not a loss limit.
- **Institutions constrained** and **payment mechanism** must name a specific
  mechanism, or say "unknown". Fewer institutions or less retail interest does
  not by itself mean weaker competition: a niche CFD can inherit a price formed
  in a highly competitive underlying market. Hedgers being present does not
  mean a given position earns their payment.
- **Effective independent bets** measure return-correlation diversification
  only. They do not count independent research trials or independent strategy
  profits.

| Arena | Cost to move (1-week screen) | Risk screen | Named institutional constraint | Payment mechanism and why a position could earn it | Evidence that the data is little mined | Research priority |
|---|---|---|---|---|---|---|
| Metals core (gold, silver) | 0.012 | 3 | Unknown; gold is a deep, competitive market | Possibly speculators' positioning extremes unwinding. Gold's drift is a risk premium, not a timing edge (the gold trend equals always-long) | Unknown | Candidate |
| Copper | 0.023 | 3 | Unknown | Hedging pressure from miners and fabricators who must hedge; documented in futures, unverified through CFDs | Unknown | Candidate, after return accounting |
| Brent, WTI | 0.017 | 2 | Producers' hedging is driven by financing covenants regardless of price; this constrains the hedgers, not the competitors | Hedging pressure (de Roon, Nijman and Veld 2000): speculators who absorb hedges earn a premium | Unknown | Candidate, after return accounting |
| Natural gas, platinum, palladium | 0.028-0.035 | 2-3 | Unknown | As for copper and oil | Unknown | Deprioritised (screening cost, risk) |
| Agriculture | 0.058 | 4 | Unknown | Hedging pressure and seasonality are well documented in futures | Unknown | Deprioritised on screening cost, not excluded; revisit for infrequent effects or a futures venue |
| Selected indices (Nasdaq 100, Russell 2000, Nikkei in yen, Hang Seng) | 0.018-0.023 | 3 | Passive and pension inflows arrive at the turn of the month regardless of price | The equity premium (payment for bearing risk); turn-of-month inflows | Low: these effects are widely published | Candidate |
| Other indices | 0.036 median | 3 | Unknown | As above | Unknown | Deprioritised as a group |
| Major indices | 0.026 | 3 | None; the most competitive arena | Equity premium only | Low | Covered by the selected-indices candidate |
| JPY crosses | 0.020-0.027 | 3 | None specific | The carry premium, paid as compensation for crash risk | Low: carry is widely published | Candidate: check whether the rate differential exceeds the OANDA markup |
| FX majors | 0.022 | 4 (USD/CHF 1) | None; the most institutional FX market | P1/P2's selective trend entry (evidence: t = 2.75 on EUR/USD) | Low | Existing edge; monitor only |
| Bonds | 0.072 | 5 | Unknown | Liability-hedging demand, term premium | Unknown | Deprioritised (screening cost); Profile 8 excluded bonds for the same reason |
| FX exotics | 0.054 | 2 | Unknown | EM carry with crash risk | Unknown | Deprioritised |
| Crypto | 0.067 | 1 | Unknown | Unknown | Unknown | Deprioritised |

**CHF pairs and pegged or managed FX stay in scope for analysis.** No
blanket research exclusion applies; the reviewer recommended dropping it.
Whether they are eligible to trade is decided separately for each strategy,
through explicit regime-break scenarios (the SNB floor removal in 2015, the end
of the CZK floor in 2017, and larger hypothetical breaks) and portfolio limits.
Any trading restriction is the operator's decision. P1/P2 does not trade CHF.

## 5. Research candidates

The question every row must answer: **what payment can we capture here, why
can we capture it, and what observation would prove us wrong?**

| # | Instrument | Payment we would capture | Why we could capture it | Horizon | Evidence confidence | Next falsification test |
|---|---|---|---|---|---|---|
| 0 | One commodity CFD and one index CFD first | (Foundation) | (Foundation) | - | - | A reconciled return ledger (section 5.1). Until it reconciles, no commodity or index backtest result is trusted. |
| 1 | Brent, WTI, copper, gold | Hedging-pressure premium: when commercial hedgers are heavily net short, speculators who are long earn a premium | Hedgers trade for covenant and budget reasons regardless of price. We can hold the 1-4 week positions they pay to offload. | 1-4 weeks | Medium in the futures literature; unknown through OANDA CFDs | CFTC commercial net position percentile against next-month CFD total return. Discovery 2006-2015, validation 2016-2026, costs included. **Wrong if** the high-pressure minus low-pressure return is not above zero in validation, or the sign differs between instruments. |
| 2 | Gold | Unwinding of crowded speculative positions | Trend-following funds are mechanically forced to buy into extremes and sell after; we are not | 1-4 weeks | Low | CFTC managed-money positioning percentile against next 1-4 week returns, same split. **Wrong if** there is no monotone relation, or it reverses between periods. |
| 3 | Nasdaq 100, Russell 2000, Nikkei (yen), Hang Seng | Turn-of-month inflows | Payroll and pension inflows are invested at the turn of the month regardless of price | 4-5 days per month | Medium in equities; unknown net of CFD financing | Last trading day to the third trading day of each month, net of spread and financing, 2004-2014 vs 2015-2026. **Wrong if** 2015-2026 net is not above zero. |
| 4 | AUD/JPY, NZD/JPY, CAD/JPY, GBP/JPY, EUR/JPY | Carry premium, paid for crash risk | A pure risk premium, not out-competing anyone: we are paid to hold risk others avoid | Months | Low after costs (dollar carry failed on the markup) | Net carry after OANDA's direction-specific financing, 2004-2026, with a pre-registered crash rule. **Wrong if** the net Sharpe is not above about 0.2, or the stress loss exceeds the risk budget. |
| 5 | FX majors | P1/P2's selective trend entry (existing) | Established edge | Days | Medium (t = 2.75) | Already monitored by the drift monitor. Every new candidate is judged by what it adds to the P1/P2 portfolio, not by its standalone result. |

Order of work: row 0 first, together with hour-by-hour spread profiles from
intraday data and a check of data availability for CFTC (free, weekly, from
1986) and EIA/LME history. Then rows 1 to 4, each pre-registered and tested
once.

### 5.1 Step 0 deliverable: a reconciled return ledger

Build the ledger for **one commodity CFD and one index CFD** before expanding
to the universe. Commodity and index CFDs get separate accounting
specifications, because they are financed differently: commodity CFDs carry a
basis rate, while index CFDs carry a benchmark rate plus markup and dividend
adjustments.

The ledger separates, per position and per day:

1. **Price P&L** from OANDA's own bid/ask prices.
2. **Financing** as booked (daily financing transactions).
3. **Separately booked adjustments,** such as dividend adjustments on index
   CFDs.
4. **Execution costs:** spread paid and slippage against the quote.
5. **Conversion to the account currency.**

It is reconciled against actual account transactions where they exist.

Comparison with the underlying futures is a diagnostic, not a requirement that
the two returns match exactly.

Data limitations stay explicit:

- OANDA's API exposes current financing rates only, not their history.
- A reconstruction of historical financing from futures prices is an
  estimate until validated against booked transactions.
- Today's rates are never applied backward.
- The financing methodology is provisional until the live account's legal
  entity is confirmed from the account agreement or a statement.

### 5.2 Open questions

1. **Partly answered.** OANDA prices commodity CFDs from the underlying futures
   contract plus a basis rate, and its financing is designed to offset the
   price movement the basis creates. Still open:
   - the terms for the live account's own entity;
   - whether metals (gold, silver, copper) and bond CFDs follow the same
     method;
   - whether OANDA's historical financing can be recovered, or must be
     reconstructed from futures prices, to build the total-return series that
     row 0 needs.
2. Intraday spread profiles for the shortlisted instruments, by hour, to
   replace the single snapshot.
3. The history and access of CFTC positioning, EIA inventories and LME stocks
   for the shortlisted commodities.
