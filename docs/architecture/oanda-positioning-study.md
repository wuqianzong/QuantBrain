# OANDA client positioning (position book / order book): live availability and value for P1/P2

Date: 2026-09-17. Question: does OANDA's client positioning data, which is not in
any price series, add entry or exit information to P1/P2, or predict EUR/USD at all?
Code: `research/fx_lab/oanda_books.py` (downloader), `books_p1p2.py` (cohort
tests), `books_unconditional.py` (unconditional tests). Data:
`artifacts/oanda_books/` (git-ignored).

## 1. What the API provides, verified read-only on the practice account

| Endpoint | Content | History | Live latency |
|---|---|---|---|
| `/v3/instruments/{i}/positionBook` | open client positions by 5-pip bucket, long% and short% | 20-minute snapshots from 2017-06 (2017-01 returns 404) for currency pairs and metals; not for index CFDs | latest snapshot 2 minutes old at query time; at most 20 minutes stale |
| `/v3/instruments/{i}/orderBook` | pending client orders by bucket (about 6,700 buckets) | same | same |
| candles S5 to M | bid/mid/ask OHLC with tick volume | full | real time |
| pricing + stream | bid/ask ladders with liquidity per level, closeout prices | none (record from now) | real time |
| account instruments | financing long/short rates, days charged, margin, GSLO parameters | current only | real time |
| Forex Labs v1 (calendar, position ratios, COT, spreads) | | retired, returns 403 | |

Throughput with 8 threads: about 20 requests per second; the order-book
download degraded to about 5 per second after 30k requests and the process
exited once, so the downloader is resumable. The same token serves both
research and the live runtime, and the "latest" snapshot needs no `time`
parameter, so every feature below is available for live decisions with a
lag of 0 to 20 minutes plus about 2 minutes of publication delay. Features are
therefore computed from the snapshot at floor20(t) minus 20 minutes.

## 2. Pre-declared features

- long_share: long / (long + short) over all position buckets. EUR/USD retail
  is chronically net long: mean 0.61, sd 0.017, yearly means 0.56 (2017) to
  0.62 (2026).
- z_long_share: long_share minus its trailing 30-day mean over the trailing sd.
- underwater: (long positions above price minus short positions below price) / total.
- stop_pressure (order book): pending long orders within 300 pips above price
  minus pending short orders within 300 pips below, over total pending.
- d_long_share_20m: change over the previous 20 minutes.

## 3. P1/P2 cohort (366 of the 442 trades fall after 2017-06)

Features oriented so that high means the crowd is positioned with the trade;
the contrarian hypothesis predicts a negative Spearman with realized R.
Bonferroni over 4 features x 3 groups: p < 0.0042.

| Group | Feature | n | Spearman | p | mean R by tercile (lo / mid / hi) |
|---|---|---:|---:|---:|---|
| pooled | long_share | 366 | +0.077 | 0.14 | 0.08 / 0.29 / 0.35 |
| pooled | underwater | 366 | +0.109 | 0.037 | 0.06 / 0.16 / 0.50 |
| P1 | underwater | 193 | +0.186 | 0.0096 | 0.15 / 0.31 / 0.62 |
| P1 | z_long_share (trailing 30d) | 192 | -0.088 | 0.23 | 0.71 / 0.26 / 0.15 |
| P2 | all four | 173 | -0.11 to +0.06 | 0.17 to 0.83 | |

Nothing passes the bar. The one suggestive entry feature (P1 does better when
more longs are under water, p 0.0096) has the opposite sign to the contrarian
story and is not confirmed by the z-score version. Exit test: the change in
crowd positioning toward the trade between entry and exit has no relation to
the post-exit 24-hour return (Spearman +0.047, p 0.37, n 362).

## 4. Unconditional EUR/USD, hourly snapshots, non-overlapping sampling

Design 2017-06 to 2020-12, validation 2021-01 to 2026-09. Forward returns from
the next H1 open. Because hourly rows overlap at longer horizons, p-values are
the median over non-overlapping subsamples (one observation per horizon
length). Bonferroni over 4 features x 4 horizons: p < 0.0031.

| Feature | Horizon | Design Spearman (p) | Validation Spearman (p) |
|---|---|---|---|
| long_share | 24h | -0.016 (0.62) | -0.045 (0.10) |
| long_share | 120h | -0.062 (0.42) | -0.094 (0.11) |
| z_long_share | 120h | +0.042 (0.62) | -0.084 (0.11) |
| underwater | 120h | -0.007 (0.81) | +0.086 (0.13) |
| stop_pressure | 24h | -0.037 (0.23) | +0.018 (0.69, partial) |
| stop_pressure | 120h | -0.035 (0.44) | -0.045 (0.61, partial) |

Nothing passes. The raw long-share level has the contrarian sign at 1 to 5 days
in both windows and never reaches significance.

Registered rule after the design preview (judged on validation only):
position = -(long_share - design mean) / design sd, clipped to [-1, 1],
sampled daily at 21:00 UTC, costs at bid/ask plus 0.1 pip:

| Window | Net pips/yr | Sharpe | t | Yearly pips |
|---|---:|---:|---:|---|
| Design (in-sample) | +222 | 0.45 | 0.86 | 2017 +850, 2018 +589, 2019 -9, 2020 -606 |
| Validation | +218 | 0.33 | 0.80 | 2021 +848, 2022 +916, 2023 -240, 2024 +647, 2025 -1098, 2026 +205 |

The pre-declared 4-hourly z-score version lost money in design (Sharpe
-0.75) and was flat in validation (+0.03), with costs equal to gross.

## 4b. Mechanism hypotheses on the bucket-level books (added 2026-09-17, `books_hypotheses.py`)

Five pre-declared hypotheses using bucket-level data (order book: pending buy orders above
price are buy-stops, pending sells below are sell-stops, the reverse are limits; position
book buckets are entry prices, so longs opened above the current price are under water).
Hourly snapshots, forward returns from the next H1 open, non-overlapping p-values,
Bonferroni p < 0.0031 over 4 features x 4 horizons.

| Hypothesis | Feature | Design Spearman (p), 24h / 120h | Validation Spearman (p), 24h / 120h | Top vs bottom quintile 120h fwd (pips), design / valid |
|---|---|---|---|---|
| H1 stop-run magnet | buy-stops minus sell-stops within 30 pips | +0.023 (0.57) / -0.007 (0.29) | -0.010 (0.73) / -0.017 (0.68) | 3.9 vs 9.4 / -7.2 vs 0.3 |
| H2 cascade fuel | under-water longs minus under-water shorts within 50 pips | -0.052 (0.23) / -0.068 (0.12) | -0.018 (0.39) / -0.042 (0.24) | -10.1 vs 12.5 / -11.6 vs 0.7 |
| H4 retail flow | 24h change in long share | 0.000 (0.51) / -0.005 (0.64) | -0.012 (0.58) / -0.005 (0.47) | 0.9 vs 5.1 / 1.2 vs 1.1 |
| H5 limit-wall fade | sell-limits minus buy-limits within 20 pips | +0.026 (0.69) / +0.034 (0.47) | -0.014 (0.64) / -0.009 (0.69) | 11.4 vs 2.0 / -0.7 vs 0.8 |

H3 (crowd fights the trend): 5-day forward returns by (20-day trend sign, 30-day crowd
z-score) group, non-overlapping daily samples, show no stable pattern (all |t| < 1.7,
signs flip between windows). Nothing passes. The cascade feature has the predicted sign in
both windows but never reaches significance; a post-hoc quintile rule on it loses in design
(-202 pips/yr) and is flat in validation (+13 pips/yr).

Stop-sweep event study: hours in which price traversed a top-5% mass of client stops
(1,096 design events, 1,283 validation events, mean move 23-27 pips). Continuation over the
next 1h/4h/24h is -0.6/-0.5/+0.6 pips in design and 0.0/0.0/-1.7 in validation, statistically
identical to a control of equally large hourly moves without a stop cluster. Sweeps neither
continue nor reverse beyond what any large move does.

Conclusion for this round: at the hourly resolution OANDA provides, client stop clusters,
limit walls, under-water position mass, positioning flow and crowd-versus-trend carry no
exploitable information on EUR/USD. The books remain a monitoring input, not a signal.

## 4c. Representativeness gate (added 2026-09-17)

Question: can OANDA's books be treated as a sample of "the population" of FX positioning
and orders? The price-setting population is unobservable, so the gate tests what can be
tested: measurement precision, temporal resolution, internal consistency, and agreement with
an independent sample of speculative positioning (CFTC Traders in Financial Futures, EUR FX,
weekly, 475 matched weeks 2017-06 to 2026-09, `artifacts/cot/`).

**G1 Precision of levels: pass.** Random-walk-plus-noise decomposition of the hourly series
(Var of k-hour changes regressed on k): estimated sampling-noise sd 0.0005 for long share
against a level sd of 0.017 (ratio 34), 0.009 vs 0.27 for under-water mass (31), 0.003 vs
0.054 for pending buy share (17), 0.004 vs 0.030 for stop pressure (7.5, borderline).

**G2 Temporal resolution: hourly changes fail, daily and weekly pass.** The noise share of
hourly-change variance is 0.81 (long share), 0.94 (under-water), 0.95 (buy share), 1.03
(stop pressure); hourly changes have negative autocorrelation (-0.09 to -0.16) and 24-hour
variance ratios of 0.46 to 0.62, the signature of measurement noise around a slowly moving
level. At a one-day difference the noise share falls to about 5%. Any feature built on
hourly changes (including the 24h flow test in section 4b) was mostly sampling error.

**G3 Internal consistency: pass.** The two books agree where they must: under-water long
mass and the mass of stops below price correlate 0.68 in levels; position long share and
pending buy share are negatively related (-0.32), as expected when longs rest sell-limits
and sell-stops.

**G4 External representativeness: fail.** Weekly OANDA retail long share against CFTC
categories, Spearman: leveraged funds +0.04, asset managers +0.21, dealers -0.23, small
non-reportable traders +0.19 (levels); 4-week changes all within +/-0.14. Every CFTC
speculative category is positively related to the past 13-week return (+0.48 to +0.64,
trend-following); OANDA retail is negatively related (-0.23, contrarian). When OANDA retail
is in its top decile of long share, leveraged funds are at 0.40 long share versus 0.50 in
the bottom decile: the two crowds lean opposite ways. OANDA's book is therefore a sample of
a distinct population (contrarian retail at one broker), not of the participants whose
positioning co-moves with price.

**G5 Coverage of the price-setting population: not testable** from available data;
retail spot is a single-digit share of FX turnover.

Gate outcome: the books are a precise, internally consistent measure of OANDA's own retail
crowd at daily or weekly resolution, and unrepresentative of institutional or speculative
positioning. Use them only as a retail-crowd descriptor at daily or slower cadence.

## 4d. CFTC speculative positioning, open interest and carry as trend-continuation indicators (added 2026-09-17)

Data: CFTC Traders in Financial Futures, weekly, 2013-01 to 2026-09 (annual files before
2010 are not served; NZD begins 2022), seven currencies vs USD (`artifacts/cot/g7_fx_tff.csv`),
prices from the OANDA D1 universe, policy-rate differentials from `research/fx_lab/rates.py`.
Features: leveraged-fund, dealer and small-trader net position as a share of open interest
and their 52-week z-scores, 13-week open-interest change, rate differential and its sign
alignment with the prior 13-week trend. Targets: 4- and 13-week forward returns.
Non-overlapping subsampling within currency; Bonferroni bar p < 0.005 for 10 tests.

EUR/USD alone (715 weeks) showed a coherent but non-significant continuation pattern
(leveraged-fund crowding vs 13-week forward return rho +0.27, p 0.07; dealers the mirror,
-0.29). It does not generalise. Pooled across seven currencies (4,082 currency-weeks):
leveraged-fund z-score rho +0.008 at 13 weeks (positive in 2 of 7 currencies), dealer
+0.033 (5 of 7), small traders -0.011 (3 of 7), open-interest change +0.095 (p 0.08, 5 of
7), rate differential -0.071 (1 of 7). Conditional 13-week continuation in the direction of
the prior trend (about 50 to 170 non-overlapping observations per cell): crowded vs not
crowded, carry-aligned vs against, open interest rising vs falling all differ by less than
80 bp with |t| below 1.5, and the direction of the differences is not the same across
sub-groups. The only pooled effect is a mild reversal after 13-week rallies in non-USD
currencies (-77 bp, t -2.5), which is unconditional on positioning and largely the USD's
drift over the period.

Conclusion: at the horizons available (4 to 13 weeks) and on 2013-2026 data, speculative
futures positioning, its crowding, open interest and policy-rate differentials do not
measurably indicate whether a G10 trend continues or exhausts. The EUR/USD-only pattern was
a single-currency artefact.

## 4e. The half hour after a snapshot becomes visible (added 2026-09-17)

Question: the newest book is 2 to 22 minutes old at any decision time; dealers saw it in
real time. Does the delayed snapshot still relate to the next 5 to 60 minutes? Hourly
snapshots 2019-2026 with M5 bid/ask (47,355 snapshots), forward returns from the first M5
open after publication.

- Directional: buy-stops minus sell-stops within 15 pips vs forward 5/15/30/60-minute
  return, Spearman -0.012 to -0.005; top and bottom decile means within 0.13 pips of zero
  against a 1.4-pip spread.
- Attraction: probability that price reaches a large stop cluster (mass >= 3x the median
  bucket) sitting 5-15 pips away. Raw: large clusters are reached LESS often than small ones
  at the same distance (30 min: 11.2% vs 14.9% below, 11.0% vs 14.3% above; z about -7).
  This is a volatility confound: large relative clusters occur in quiet hours (median prior
  hour range 9.7 vs 13.4 pips). Stratified by prior-hour range, distance band and session,
  the weighted difference is +0.001 (below) and +0.006 (above) over 48 cells, with cells
  split evenly in sign. Neither magnet nor barrier.
- After a cluster is reached (3,126 events): price 30 minutes later is +0.1 pips from the
  level (t 0.5), 48% below it. No continuation, no reversal.

Conclusion: the visible book has no measurable relationship with the following half hour
to hour. Whatever the dealer does with real-time stop information is either not
systematic in direction or is completed before the snapshot is published.

## 4f. Within-trade crowd behaviour as an exit governor for P1/P2 (added 2026-09-17, `books_trade_governor.py`)

Question: after P1/P2 opens a position, does the accumulated change in OANDA client positions
and orders separate the trades that become big trends from those that fade, so it could
govern the family's Trending / Uncertain / Close states? Cohort: 335 baseline trades from
2017-06 (27 finish >= 3 R, 97 other winners, 211 losers), 14,291 hourly checkpoints, books
published before each checkpoint, everything signed in the trade direction and measured
relative to the entry-time snapshot.

| Feature | Meaning | Pooled Spearman with remaining favourable excursion (checkpoints at >= +0.5 R), trade-clustered 95% CI |
|---|---|---|
| crowd_join | change in our-side share of open positions | -0.007 [-0.114, +0.133] |
| trapped_opp | change in under-water opposite-side share | +0.072 [-0.021, +0.162] |
| fuel_minus_wall | pending stops ahead minus pending limits ahead, 50 pips | +0.007 [-0.088, +0.085] |
| protection_behind | pending stops behind price, 50 pips | -0.051 [-0.132, +0.045] |
| fresh_share / fresh_change | positions entered within 50 pips of price, level / change | +0.034 / +0.058, both CIs include 0 |

Governor test at H4 boundaries once a trade is at +1 R or better (653 checkpoints per half):
splitting any feature at its median changes the realised remaining excursion by 0.1 to
0.3 R and the final R by 0.2 to 0.4 R, trade-level |t| < 0.9 for all six. Class-mean
trajectories at 4, 12, 24, 48 and 96 hours differ by at most 0.1 to 0.2 percentage points of
the book, except fresh_share, which falls faster in big trends for a mechanical reason: as
price trends away, earlier entries stop being "near price".

Structural reason for the null: the OANDA position book barely moves over the life of a
trade. crowd_join at 48 hours is within +/-0.002 (0.2 percentage points) for every class;
the stock of open retail positions is dominated by old positions and daily flow is a
trickle against it, so "accumulated change since entry" is close to zero by construction.
The order book near price moves more but is mostly sampling noise at sub-daily resolution
(section 4c, G2). No exit governor should be built on these features.

## 4g. Flow features that cancel the stale stock (added 2026-09-17, `books_flow.py`)

Construction: at each hourly snapshot t, fix the price band +/-200 pips around price(t-24h)
and measure the change from t-24h to t of long and short position mass inside that fixed
band (positions are only opened near the current price, so this is net new entries minus
closures near price over the day, in % of all positions; snapshots where price moved more
than 100 pips are dropped). net_flow_24h = d(long) - d(short); gross_flow_24h = d(long) +
d(short); dilution_24h = -dlog(mass beyond 300 pips) as a proxy for relative growth of the
position count. 43,061 hourly rows. Sanity: net flow correlates +0.07 with the same-day
price change (retail adds longs into rallies), gross flow -0.20 with |price change|
(mechanical drift of mass out of a fixed band).

Unconditional (21:00 UTC snapshots, non-overlapping by horizon, design 2017-2020 /
validation 2021-2026): net flow vs forward 1/5/20-day return rho +0.013/-0.024/-0.044 in
design and -0.026/-0.021/-0.036 in validation; gross flow +0.015/+0.076/+0.079 and
-0.029/+0.009/+0.016; dilution +0.063/+0.039/-0.009 and +0.045/+0.009/+0.023. Nothing
approaches significance after non-overlapping correction (best median p 0.037 for a
one-day rho of 0.05).

Within P1/P2 trades (187 trades with at least one daily checkpoint, 22 big trends):
cumulative net flow in the trade direction is negative for all classes (retail fades P1/P2
trades on average) and less negative for big trends in the first two days (-0.03/-0.07 vs
-0.15/-0.39 for losers, in % of positions); against remaining favourable excursion at
checkpoints >= +0.5 R: rho -0.114 [-0.269, +0.027], gross flow +0.106 [-0.029, +0.230],
dilution +0.092 [-0.042, +0.203]. Governor splits at >= +1 R change remaining excursion by
0.1 to 0.4 R with trade-level |t| <= 1.03. Direction is consistent with a contrarian
reading (less retail joining = more room), but the effect is small, the confidence
intervals include zero, and the sample is 22 big trends.

Conclusion: cancelling the stale stock makes the flow measurable and economically sensible
but does not make it predictive at any tested horizon or within trades.

## 5. Conclusion

OANDA's positioning data is live-usable and cheap to keep current, but it
carries no information at P1/P2 decision times and only a weak, insignificant
contrarian tilt at the 1 to 5 day horizon on EUR/USD. It does not improve
P1/P2 entries or exits under the pre-declared tests, and it does not support a
standalone rule at retail cost. The two things it can still do: (a) serve as
a monitoring input (crowding level at the time of a live P1/P2 signal), and
(b) be re-tested on other pairs and on metals, where the retail crowd may be
less one-sided than the 61% chronic EUR/USD long.

## 6. Reproduce

```bash
set -a; source .env; set +a
python -m research.fx_lab.oanda_books history EUR_USD --cadence-min 60      # both books, resumable
python -m research.fx_lab.oanda_books events EUR_USD <cohort.csv>            # snapshots at P1/P2 entries/exits
python -m research.fx_lab.books_p1p2 <cohort.csv>
python -m research.fx_lab.books_unconditional
```
