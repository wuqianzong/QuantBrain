# P1/P2: additional OANDA and MetaTrader data

Research date: 2026-09-17. This extends `p1p2-next-research-results.md`.
Research only; production rules and account positions are unchanged.

## What is available

| Data | OANDA | MetaTrader 5 | P1/P2 use |
|---|---|---|---|
| Quote activity | Candle `volume` counts prices, not traded units; already cached | Bars expose tick volume; real volume depends on instrument/feed | Distinguish active price discovery from quiet-market indicator noise |
| Bid/ask history | Bid and ask candles down to S5 | `copy_ticks_range` / `CopyTicksRange`, subject to broker history | Spread-sensitive entry timing, stop/fill realism, exit timing |
| Executable liquidity | Pricing ladders have price and liquidity; live stream is sampled | Live depth through `MarketBookGet` / Python `market_book_get`, where supplied | Measure execution cost; record prospectively before testing predictive value |
| Client positioning | Client order/position books, distinct from executable quote ladders | No equivalent universal cross-broker retail positioning API | Already researched locally; not a current EUR/USD alpha lead |
| Macro releases | No economic-calendar endpoint in the documented v20 endpoint set | Native MQL5 calendar: schedule, importance, forecast, actual, revisions | Event-aware entries and managing profitable trends through news |
| Financing/costs | Instrument long/short financing rates and charging days; transactions for actual charges on account trades | Symbol swaps/specification and deal history, broker dependent | True net profitability and carrying-cost-aware comparisons |
| Other markets | Other account-supported FX, metals and CFDs | Broker-supported FX, exchange instruments and CFDs | Currency breadth, rates/risk context; requires synchronized histories |

Official references:

- [OANDA candles and quote-count volume](https://developer.oanda.com/rest-live-v20/instrument-df/).
- [OANDA pricing and streaming](https://developer.oanda.com/rest-live-v20/pricing-ep/): stream supplies at most four updates/second/instrument, not every tick.
- [OANDA instrument financing definitions](https://developer.oanda.com/rest-live-v20/primitives-df/).
- [MT5 historical ticks](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py), [bar fields](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py), and [depth](https://www.mql5.com/en/docs/python_metatrader5/mt5marketbookget_py).
- [MT5 calendar functions](https://www.mql5.com/en/docs/calendar) and [value/revision structures](https://www.mql5.com/en/docs/constants/structures/mqlcalendar).

MT5 is a terminal/platform, not a single market-data feed. Broker coverage and
history must be checked per symbol. FX quote volume and broker depth do not
represent consolidated global FX traded volume/order flow. These MT5 capabilities
should not be assumed available through MT4.

## Local and live verification

Read-only `research/oanda_rule_based/provider_data_probe.py` successfully retrieved:

- EUR/USD current pricing with seven bid levels and six ask levels in this snapshot.
- Current financing `longRate`, `shortRate`, `financingDaysOfWeek`.
- Twelve S5 candles requested with bid and ask components.

Raw market responses: `artifacts/p1p2_provider_data/oanda_probe.json`. A single
snapshot proves access, not historical coverage or stable depth. Current financing
must not be projected backward as actual historical financing.

MT5 is installed locally under Wine. The active Python environment does not have
the `MetaTrader5` package. No calendar exports were found in the inspected terminal
MQL5/Files directory. The existing Python MetaTrader adapter accepts strategy
inference packets; it is not a general tick/calendar ingestion interface.

`adapters/mql5/Scripts/ExportP1P2Calendar.mq5` is a new read-only EUR/USD-currency
calendar exporter with bounded date chunks and explicit errors. It has not been
compiled or run in the terminal. It writes retrieval time, raw server event times,
event IDs, revisions and values. Empty values remain empty. Its CSV is a downloaded
history, not a certified point-in-time archive. Compile/run through MetaEditor and
the terminal; inspect Journal errors and copy its MQL5/Files output into research
artifacts. Do not assign UTC using today's broker offset: historical DST changes
need an explicit verified mapping. No account identifiers or trade operations are
part of this exporter.

The separate `oanda-positioning-study.md` already reports extensive client-book
tests, including crowding, stop clusters, underwater positions and flow changes.
Those tests found no convincing EUR/USD edge. Their observed historical availability
is account/endpoint evidence, not a blanket provider guarantee. Repeating the same
book hypotheses is lower priority than testing independent information.

## Executed activity/spread experiment

Code: `research/oanda_rule_based/next_research_data.py`. The information newly used
by these rules is already present in cached OANDA data; this experiment does not
claim to have obtained a new historical tick or macro dataset.

Frozen before viewing results:

1. **Activity entry expansion:** use the broader M15 core when completed M5 quote
   count is at least its past median; otherwise retain the conservative relaxed
   entry. Median uses the previous 20 observations in the same New York clock
   slot, minimum 10; excludes the current observation.
2. **Spread entry expansion:** use the core when close-derived spread is nonnegative,
   no more than 2 pips and no more than 1.5 times its same-slot past median.
3. **Combined expansion:** require both conditions; conservative entry otherwise.
4. **Activity exit delay:** with conservative entries, defer an immediate profitable
   family exit once per trade when activity is at least twice its past median and
   the current candle moves with the position. Force the original close at the
   next M15 boundary's available open. Stops, take profits and protective updates
   remain active. Gaps can delay any market execution beyond the intended boundary.

Controls: original baseline, conservative relaxed entry plus M15 exit decisions,
and unrestricted M15 core plus M15 exits. Same corrected fill engine, expiring
market intents, 1,000 reference units and 0.1 pip slippage/side. M5 mark-to-market
and separate equal-initial-risk reconstruction are required, as in the prior study.

Close-derived spread is a proxy: separate bid/ask candle closes do not reconstruct
the full synchronized spread path. Activity measures one provider's quote updates.
These limitations particularly matter when moving from a candle replay to ticks.
Activity/spread eligibility is checked when an order is submitted; a resting limit
may fill later in different conditions. No same-bar future data determines fills.

Both eras (2015–2018 and 2019–2026) have been examined by previous research.
This is another exploratory comparison, not an untouched holdout. All seven arms,
including failures, must be retained. Source snapshots accompany each replay.

Reproduce:

```bash
python -m research.oanda_rule_based.next_research_data eurusd_2015_2019
python -m research.oanda_rule_based.next_research_data eurusd_2019_2026
python -m research.oanda_rule_based.next_research_analysis --tag new_data
python -m research.oanda_rule_based.next_research_risk --tag new_data --names baseline relax_m5_clock15 m15_core_clock15 activity_clock15 spread_clock15 activity_spread_clock15 activity_hold_clock15
python -m unittest tests.test_p1p2_data_features tests.test_p1p2_research_execution tests.test_rule_based_trend -q
```

## Highest-value next data experiments

**Calendar first, with honest information timing.** Start with scheduled high-impact
EUR/USD releases and entry timing, not a learned model on revised surprise history.
Compare unchanged entry, deferring a valid entry until the first completed M15 after
release, and an additional post-release re-entry only when H4 context survives and
spread normalizes. Cancel stale intents; do not enter solely because an event exists.
For exits, compare retaining a profitable trend through the event against a bounded
post-event reassessment. Keep broker protection. Report tail capture, gap losses,
missed winners and event-type/year breakdowns. Archive schedule changes and first
received actual/forecast values before attempting surprise-based live models.

**Tick execution second.** Export real MT5 bid/ask ticks around actual P1/P2 decisions,
plus matched ordinary periods. Check history continuity and compare clocks/quotes
with OANDA. Re-run pending fills, stop ordering, spread spikes and slippage assumptions.
Do not mix broker A's signal/fill quotes with broker B's costs without an explicit
cross-broker experiment. This can establish whether apparent profit survives more
accurate execution, even without adding predictive alpha.

**Cross-market context third.** Existing cross-pair caches make an ex-EUR dollar
breadth feature possible; account-supported rates CFDs/metals may add independent
context. Predeclare a small number of directional hypotheses and align only completed
bars with stale-data limits. Test whether confirmation can admit additional H4-qualified
entries, not merely remove losing historical trades. Separate genuinely independent
inputs from redundant triangular currency relationships. Carry out equal-risk and
leave-year-out checks before combining features.

**Record liquidity and financing prospectively.** Store received timestamps, pricing
ladders, spread, instrument financing metadata and actual execution costs where trades
already occur. Live depth without archived history cannot support a multi-year alpha
claim. Finite collection jobs are preferable to silently starting an unmanaged daemon.

Promotion requires net performance after actual or defensible stressed costs, more
independent opportunities, preservation of large winners, and acceptable drawdown at
equal risk. A bigger fixed-unit P&L alone is insufficient.
