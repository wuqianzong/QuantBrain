# Spike-move studies: fade, pullback entry and H4 spike entry

Date: 2026-09-30 to 2026-10-01

## Decision

Do not trade sudden large moves ("spikes") on EUR/USD or USD/JPY in any of the
three tested forms. None passed its pre-registered discovery rule:

1. **Fade the spike**, expecting a 50% retracement. A spike is no more likely
   to retrace 50% than to extend another 50%, and the fade loses after spread
   in every cell.
2. **Join the spike at its 50% pullback** with a limit order in the spike
   direction. Filled orders do worse than a random walk, because the order
   fills most often when the spike is failing (adverse selection).
3. **Add an H4 spike as a P1/P2 entry family** with relaxed H4 gates. Spike
   trades are much weaker than production entries and displace some of them.
   No variant beat production on both pairs in discovery.

The P1/P2 production entry and exit are unchanged. One post-hoc observation,
USD/JPY H1 spike continuation, is recorded as a lead in
[research hints](research-hints.md) as H-001. Its frozen test on untouched
2005-2014 USD/JPY data failed on 2026-10-01: the continuation bias
replicated weakly (59% extension first), but the trade earned +0.04 R with
t = 0.74.

## Motivation

The user observed that after a sudden big move the price often retreats about
50%. The published evidence supports partial overreaction and reversal of FX
moves, mostly within seconds to minutes of scheduled releases, with reversal
size increasing with the initial move. Fixed retracement levels (38.2%, 50%,
61.8%) have no empirical support. Some shocks reverse, especially liquidity
shocks and pure policy surprises, while information shocks persist. The FX lab
round 6 had already found that EUR/USD M5 surges continue only 45-48% of the
time, but that effect is too small to beat the spread
([FX lab record, section 4c](fx-lab-research-record.md)).

## Common definitions

- Data: OANDA M5 bid/ask candles, EUR/USD and USD/JPY, January 2015 to
  September 2026, mid prices. M15 and H1 bars are built from complete groups
  of M5 bars.
- Spike: a bar whose body |close - open| is at least k x ATR(14) of the
  preceding bars. The ATR is lagged one bar so the spike does not inflate its
  own yardstick. Bars from 21:00 to 23:59 UTC (rollover) are excluded.
- Protocol: discovery = events or trades before 2019-01-01; validation = from
  2019-01-01. Selection uses discovery only, and grids and rules were fixed
  before each run.

## Study 1: 50% retracement race (fade)

Script: `research/fx_lab/spike_retracement_study.py`. Output:
`artifacts/fx_lab/spike_retracement_20260930/`.

For each spike, the M5 path after the spike close P0 is scanned. The
retracement level is P0 - 0.5 x body and the extension level is
P0 + 0.5 x body, both signed by the spike direction. The first level touched
within 1h, 4h or 24h wins; under a driftless random walk each wins half the
time. The control is ordinary bars with a body of 1-1.5 ATR. The fade trade
enters at P0, takes profit at the retracement and stops at the extension, with
the spike-bar spread charged. Grid: M5/M15/H1 x k {2, 3, 4} x horizon
{1h, 4h, 24h}.

About 60,000 spikes (all timeframes and k values, both pairs). Share of races
won by the retracement at 4h:

| Pair | M5 k2 / k3 / k4 | M15 k2 / k3 / k4 | H1 k2 / k3 / k4 | Control M15 / H1 |
|---|---|---|---|---|
| EUR/USD | 0.53 / 0.53 / 0.50 | 0.51 / 0.49 / 0.46 | 0.48 / 0.50 / 0.46 | 0.52 / 0.51 |
| USD/JPY | 0.50 / 0.49 / 0.48 | 0.47 / 0.46 / 0.46 | 0.45 / 0.37 / 0.33 | 0.52 / 0.49 |

- Retracement is not more likely than extension, and it becomes less likely as
  the spike grows and the timeframe lengthens. Ordinary bars reverse slightly
  more often than spikes.
- Gross fade R, in units of 0.5 x body before spread, is between -0.2 and
  +0.05. After spread, fade R is -0.06 to -0.41 in every cell.
- Splitting by US release time (the bar covers 08:30, 10:00 or 14:00 New York
  time) or by session does not change the result.
- Verdict: no candidate.

**Why the pattern looks real.** Within 24 hours, 77-78% of M15 3-ATR spikes
touch their 50% retracement, but 80% also touch a further 50% extension. On H1
the figures are 58% and 62-68%. The retracement is ordinary volatility, matched
by an equally common move the other way; the retracements are what stay in
memory.

## Study 2: join the spike at the 50% pullback

Script: `research/fx_lab/spike_pullback_entry_study.py`. Output:
`artifacts/fx_lab/spike_pullback_entry_20260930/`.

- Entry: a limit order in the spike direction at close - 0.5 x body, valid for
  12 bars of the spike timeframe. It fills when the M5 mid trades through the
  level by half the spread.
- Stop: the spike open.
- Exits: A = target at the spike close (1:1); B = target at a further 50%
  extension (2:1). The time stop is 24h after the fill.
- Conservative fills: on the fill bar only the stop is checked, and a bar
  touching both levels counts as the stop.
- Filter: all spikes, and only spikes in the direction of the H4 EMA(200)
  trend.
- Grid: M5/M15/H1 x k {2, 3, 4} x exit {A, B} x filter {all, with-trend}
  = 36 cells.

Results:

- Fill rates range from 33% to 65%. They fall with spike size and timeframe.
- After a fill, the target is hit first on 36-52% of trades for 1:1 and 11-37%
  for 2:1. These are at or below the random-walk rates of 50% and 33%.
- Gross mean R is between -0.03 and -0.29 in almost every cell. Net of spread
  it is negative in 35 of 36 discovery cells. The H4 trend filter does not help.
- The conservative fill rules matter most on M5. On H1, where they matter
  least, gross R is still negative in discovery on both pairs.
- Verdict: no candidate. Spikes that really continue rarely come back to the
  50% level, so a limit order there fills mostly on the spikes that fail.

## Study 3: H4 spike as an additional P1/P2 entry family

Script: `research/oanda_rule_based/h4_spike_entry_study.py`, using the
research-only `spike_rule` option of `simulate_candidate` in
`research/oanda_rule_based/usdjpy_parameter_search.py` (off by default).
Output: `artifacts/p1p2_h4_spike_entry/`.

Design:

- A closed H4 bar with body >= k x the previous H4 ATR arms a signal in its
  direction for `window` H4 bars.
- While armed and flat, and only when the production entries did not fire, the
  production M5/M15 entry timing (`_identify_entry`) in the spike direction
  opens a market trade. It uses the production stop (1.5 x H4 ATR), target and
  exit family (BUY uses Profile 1 exits, SELL uses Profile 2). At most one
  trade is taken per spike, with one position at a time.
- Relaxation: `coarse` skips the H4 coarse gates but keeps the profile RSI
  bands; `coarse_rsi` skips both. The scope gate is not a lever, because
  `_scope_allowed` accepts both M30 and H4 scopes.
- Production settings per pair as in the MACD study (MACD 10/21/7). The
  baseline is the production ledger.
- Grid: k {1.5, 2.0} x window {3, 6} x relax {coarse, coarse_rsi}.
- Check: with the hook off, the simulator reproduced the production ledger
  exactly.

Change in total net R versus production. Production itself is EUR/USD +24.5R
discovery / +75.3R validation and USD/JPY +22.3R / +60.2R.

| Variant | EUR disc | EUR val | JPY disc | JPY val | Spike-trade mean R (disc, EUR / JPY) |
|---|---|---|---|---|---|
| coarse k1.5 w3 | -3.9 | -20.0 | +4.5 | -23.4 | -0.004 / +0.005 |
| coarse k1.5 w6 | -8.5 | -59.3 | +0.2 | -5.7 | -0.057 / -0.082 |
| coarse k2 w3 | -1.1 | -3.0 | -3.9 | +1.3 | -0.061 / -0.077 |
| coarse k2 w6 | -7.5 | -13.4 | -2.9 | +21.9 | -0.149 / -0.043 |
| coarse_rsi k1.5 w3 | -12.3 | -22.0 | +4.5 | -35.6 | -0.010 / +0.027 |
| coarse_rsi k1.5 w6 | -21.7 | -55.6 | -0.9 | -21.0 | -0.061 / -0.017 |
| coarse_rsi k2 w3 | -5.4 | +10.8 | -4.8 | +1.4 | -0.047 / -0.026 |
| coarse_rsi k2 w6 | -11.9 | -4.2 | -5.6 | +14.8 | -0.090 / -0.033 |

- Spike-family trades average -0.18R to +0.28R across all cells and periods,
  against about +0.26R per production trade. In discovery none is positive on
  both pairs.
- Spike trades take the single position slot and displace production trades.
  For example, at coarse k1.5 w6 EUR/USD keeps 238 of its 290 validation
  production trades, and production R falls from 75.3R to 64.6R.
- The k = 1.5 variants are clearly harmful, and the loosest ones roughly double
  the maximum drawdown.
- USD/JPY coarse k2 w6 gains +21.9R in validation. It lost in discovery and
  loses on EUR/USD in both periods, so it cannot be selected without
  look-ahead.
- Verdict: no candidate. The comprehensive P1/P2 H4 filter does real work that
  a spike cannot replace.

## Reproduce

```bash
PY=/Users/bensonwu/miniconda3/envs/QuantBrain/bin/python3
# Study 1 and 2: one process per pair, then the report
$PY -m research.fx_lab.spike_retracement_study --pair EUR_USD
$PY -m research.fx_lab.spike_retracement_study --pair USD_JPY
$PY -m research.fx_lab.spike_retracement_study --report
$PY -m research.fx_lab.spike_pullback_entry_study --pair EUR_USD
$PY -m research.fx_lab.spike_pullback_entry_study --pair USD_JPY
$PY -m research.fx_lab.spike_pullback_entry_study --report
# Study 3: 16 full replays (about 2 hours with 2 workers)
$PY -m research.oanda_rule_based.h4_spike_entry_study --grid --workers 2
$PY -m research.oanda_rule_based.h4_spike_entry_study --report
```
