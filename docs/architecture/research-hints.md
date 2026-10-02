# Research hints register

This register keeps leads that were noticed while analysing results, not
tested by a pre-registered rule. A hint is not evidence of an edge, and no
production change may rely on one. It becomes a result only after a
pre-registered test on data that played no part in finding it.

Each entry records where the hint came from, the numbers seen, the reasons for
doubt, and the frozen test that would confirm or kill it. Update the status
when a hint is tested, and keep killed hints so they are not rediscovered as
new.

| ID | Hint | Found | Status |
|---|---|---|---|
| H-001 | USD/JPY H1 spikes continue rather than retrace | 2026-09-30 | Killed 2026-10-01: bias replicates weakly, trade has no edge |
| H-002 | Short USD on scheduled FOMC days earns about +10 bps per event | 2026-10-01 | Open, forward tracking only |
| H-003 | USD/JPY drifts up into the 09:55 JST fix on gotobi days | 2026-10-01 | Real before costs; parked, not retail-executable |

## H-001: USD/JPY H1 spike continuation

### Origin

This hint appeared in the spike retracement race
([spike-move studies](spike-move-studies.md), study 1). That study was
pre-registered to test whether spikes *retrace* 50%. It scanned
3 timeframes x 3 spike sizes x 3 horizons x 2 pairs. The continuation pattern
below was noticed after the results were seen, so it is post-hoc.

### Observation

The measurement is a race on the M5 mid path after the close of a USD/JPY H1
bar. The race is between a 50% retracement of the bar body and a further 50%
extension, whichever is touched first within 4 hours. A driftless random walk
gives 50%.

"Following" means entering at the spike close in the spike direction, with the
target at +0.5 x body, the stop at -0.5 x body, and a mark-to-market close at 4
hours. R is 0.5 x body, and the spike-bar spread is charged once.

| USD/JPY H1 bar | Events 2015-2026 | Median body | Extension first | Follow R gross / net |
|---|---|---|---|---|
| Ordinary (1-1.5 x ATR) | 4,981 | 19 pips | 51% | +0.02 / -0.15 |
| Spike >= 2 x ATR | 1,169 | 40 pips | 55% | +0.08 / -0.01 |
| Spike >= 3 x ATR | 355 | 59 pips | 63% | +0.16 / +0.10 |
| Spike >= 4 x ATR | 163 | 82 pips | 66% | +0.18 / +0.13 |
| EUR/USD spike >= 3 x ATR | 246 | - | 50% | no effect |

For >= 3 x ATR spikes, +0.10R net is about 3 pips per trade on about 30
events a year. Of those events at 4h, 39% extended first, 23% retraced first,
37% touched neither (closed at 4h) and 0.3% were ambiguous. The ambiguous
share is too small to bias the result.

Extension-first share for >= 3 x ATR spikes, by year:

| 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.65 (20) | 0.86 (21) | 0.36 (11) | 0.78 (9) | 0.40 (20) | 0.67 (18) | 0.74 (19) | 0.65 (20) | 0.75 (20) | 0.43 (28) | 0.64 (11) | 0.64 (25) |

Counts in brackets are decided races, excluding "neither" and ambiguous.

Splits for >= 3 x ATR spikes:

- US release time: 0.56 (96). Outside release times: 0.67 (126).
- Session: Asia 0.60 (50), London 0.69 (35), NY overlap 0.61 (113), late NY
  0.67 (24).

### Why it is worth keeping

- **The effect rises steadily with spike size:** 51%, then 55%, 63% and 66%.
  A graded dose-response is harder to produce by chance than one lucky cell.
- **It is present in 9 of 12 years** (not 2017, 2019 or 2024) and in every
  session. It is stronger away from US releases, so it is not only a news
  effect.
- **The other spike studies point the same way:**
  - Joining USD/JPY H1 spikes at the 50% pullback did best in validation. In
    that cell the 1:1 target was hit first on 51% of trades and the 2:1 exit
    returned +0.04R net.
  - USD/JPY was the only pair where the H4 spike entry family added R in
    validation (+21.9R for coarse k2 w6).

### Why it is doubtful

- **It is post-hoc.** It was the best-looking pattern among 54 cells, and
  something in a scan that size will look good by chance.
- **Samples are small.** There are 355 events at >= 3 x ATR, of which about
  100 fall before 2019.
- **It is weakening.** The retracement share was 0.31 before 2019 and 0.40
  after, so continuation is still ahead of 50% but by less.
- **It appears on one pair only, and EUR/USD shows nothing.** It may be
  specific to the yen (intervention episodes, BoJ surprises, carry unwinds) or
  a coincidence.
- **The edge is thin.** At about 3 pips per trade, extra slippage or spread
  widening after spikes can erase it.
- **The measurement is not a strategy.** The symmetric 4-hour race closes 37%
  of events at the time limit, and a tradable exit would change the numbers.

### Frozen confirmation test

The rule below is fixed now and must not be changed after seeing
out-of-sample data:

- Instrument and bar: USD/JPY H1 (built from complete M5 groups), OANDA
  bid/ask, mid prices for signals.
- Signal: H1 body >= 3 x ATR(14) of the preceding bars (ATR lagged one bar),
  outside 21:00-23:59 UTC.
- Entry: at the spike close, in the spike direction. Pay the ask for a buy and
  the bid for a sell.
- Exit: target at +0.5 x body, stop at -0.5 x body, and a 4-hour time stop at
  market. A bar touching both levels counts as the stop.
- Cost: historical bid/ask plus 0.1 pip slippage per side.
- Primary data: USD/JPY 2005-2014 (not yet downloaded), never used in any
  study.
- Secondary data, answering whether it is a yen effect: EUR/JPY and GBP/JPY
  2015-2026, which were not in the spike studies.
- Pass: on USD/JPY 2005-2014, mean net R > 0 with weekly-clustered t > 2, and
  extension-first share > 0.55. The secondary pairs are reported, not
  required; positive results on both would support a yen-wide mechanism.
- If it passes, the next step is a full trade-level design (exits, sizing,
  and interaction with P1/P2 on USD/JPY) under a new pre-registration. If it
  fails, mark H-001 as killed here.

### Out-of-sample result (2026-10-01)

The frozen test was run once, exactly as written above
(`research/fx_lab/h001_spike_continuation_test.py`, output in
`artifacts/fx_lab/h001_spike_continuation_test/`). The data was downloaded by
`research/fx_lab/download_history.py`.

| Data | Spikes | Extension first | Mean net R | Clustered t | Median body / spread |
|---|---|---|---|---|---|
| USD/JPY 2005-2014 (primary) | 294 | 0.589 | +0.036 | 0.74 | 54 / 1.6 pips |
| EUR/JPY 2015-2026 | 257 | 0.546 | -0.020 | -0.39 | 74 / 2.2 pips |
| GBP/JPY 2015-2026 | 268 | 0.554 | +0.006 | 0.11 | 95 / 3.2 pips |

USD/JPY 2005-2014 by year:

| Year | Mean R | Extension share |
|---|---|---|
| 2005 | +0.01 | 0.62 |
| 2006 | +0.26 | 0.76 |
| 2007 | -0.21 | 0.40 |
| 2008 | +0.13 | 0.56 |
| 2009 | +0.50 | 0.88 |
| 2010 | -0.24 | 0.39 |
| 2011 | -0.00 | 0.58 |
| 2012 | -0.09 | 0.50 |
| 2013 | +0.15 | 0.61 |
| 2014 | +0.05 | 0.64 |

Holding one position at a time gives the same result (+0.038 R, t 0.76).

- **Verdict: fail.** Two of the three criteria hold: the extension-first
  share of 0.589 is above 0.55, and the mean net R is above zero. The clustered
  t of 0.74 is far below 2.
- The direction replicated. Large yen H1 spikes extend first 55-59% of the time
  on all three datasets, against about 50% for ordinary bars.
- The tradeable version does not work. The executable-side exits and costs
  remove nearly all of the edge (+0.04 R, -0.02 R and +0.01 R), and year-to-year
  results swing between -0.3 R and +0.5 R.
- The 2015-2026 discovery figure of +0.10 R was the post-hoc best of 54 cells.
  The untouched decade shows about a third of it, which is the expected shrinkage
  of a cell selected after seeing the results.

### Status

Killed 2026-10-01. The mild continuation bias of large yen spikes is real
enough to note, but it is too small to trade with symmetric half-body exits at
retail costs. Revive it only with a new economic reason, such as an exit that
captures longer continuation, under a fresh pre-registration and untouched
data. Nothing in production depends on it.

## H-002: FOMC-day dollar premium

### Origin

This is a published effect ([Mueller, Tahbaz-Salehi & Vedolin 2017, Journal of
Finance](https://onlinelibrary.wiley.com/doi/abs/10.1111/jofi.12499)): short USD
earns a premium on scheduled FOMC days as compensation for monetary-policy
uncertainty. It was tested once as H-B in the
[retail flow-effects study](retail-flow-effects-study.md), with rules fixed
before the run.

### Observation

The trade is short USD against 7 currencies, equal weight, from 15:45 New York
time the day before to 15:45 New York time on the statement day, at bid/ask
plus 0.1 pip slippage and financing.

| Period | Events | Net bps | t |
|---|---|---|---|
| 2015-2026 | 92 | +9.6 | 1.62 |
| 2005-2014 | 79 | +11.3 | 1.29 |
| All years | 171 | +10.4 | 2.02 |

In 2015-2026 all 7 pairs are positive, while ordinary days lose -2.6 bps,
which is the cost. The median event makes +9.1 bps, and excluding 2008 the mean
is +7.1 bps. 15 of 22 years are positive, but 2025 and 2026 are negative.

### Why it is worth keeping

- **It has a published mechanism.** The paper documents it, gives a
  risk-premium explanation, and our data shows it after publication.
- **The same sign in both periods and on every pair.**
- **It is large enough to survive retail costs,** which no other effect in this
  round is.

### Why it is doubtful

- **It misses the pre-registered bar.** The 2015-2026 t is 1.62.
- **There are few events,** only 8 a year, so history cannot settle it.
- **The last two years are negative.**
- **The paper's own heterogeneity does not show up.** Trading only the top-3
  rate-differential currencies does worse.

### Frozen forward test

- The rule is exactly H-B above. Track every scheduled FOMC statement after
  2026-09-16 as a shadow position, with no orders. Take the dates from
  federalreserve.gov/monetarypolicy/fomccalendars.htm.
- Record the net result per event at OANDA prices, including financing.
- Review after 24 events (about 3 years). Keep the hint if the forward mean
  net is > 0, and the pooled 2005-to-forward t is above 2.4. Otherwise mark it
  killed.
- No live money before that review, and only with explicit approval.

### Status

Open, forward tracking only. Nothing in production depends on it.

## H-003: gotobi-day Tokyo fix drift

### Origin

This is a published effect ([Ito & Yamada, NBER w22820](https://www.nber.org/system/files/working_papers/w22820/w22820.pdf)):
on Japanese settlement days, importers' dollar demand at the 09:55 JST fix
pushes USD/JPY up into the fix. It was tested as H-C in the
[retail flow-effects study](retail-flow-effects-study.md).

### Observation

Buying USD/JPY at 08:00 JST and selling at 09:55 JST on gotobi days returns
+1.8 bps before costs (t 3.3) in 2015-2026 and +2.2 bps (t 3.0) in
2005-2014. Other weekdays show about zero. The price reverses after the fix.
Every entry time from 07:00 to 09:30 JST is positive before costs, with t
between 2.5 and 4.9. After the spread (1.3-2.9 bps depending on the time),
net results lie between -1.0 and +0.9 bps. The best entry chosen on 2005-2014
lost on 2015-2026.

### Status

Parked 2026-10-01. The effect is real but smaller than the retail round-trip
cost. It is worth revisiting only on a venue with a USD/JPY spread well under
1 bps in the Tokyo morning. The reversal after the fix was noticed after the
results were seen; no untouched USD/JPY history remains to test it.
