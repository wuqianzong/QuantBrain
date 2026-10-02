# FX lab: systematic search for a robust, automatable FX strategy at OANDA retail costs

Date: 2026-09-17. Scope: an open-ended research loop, not bound by the existing
profiles, to find a profitable and reliable FX strategy tradeable automatically
on the OANDA practice/live account. Code: `research/fx_lab/` (data layer,
vectorized position engine, numba trade engine with stops/trailing/limit
entries, frozen protocol, six rounds of experiments). Outputs:
`artifacts/fx_lab/`. Everything below is reproducible with the commands in
section 8 and runs in seconds.

## 1. Verdict

**No FX strategy tested clears the pre-declared bar, and the reason is not
only cost: at zero cost the best families have gross expectancy of about zero
in both the design and the validation window.** Across six rounds and about
thirty pre-declared specifications (trend at H1/H4/D1, breakouts, squeeze,
multi-timeframe, mean reversion at H4 and D1, weekend gaps, announcement drift,
London-open range breakouts, carry, rate momentum, long-term reversal,
cross-asset lead-lag, intraday and calendar seasonality, limit-order entry),
every family is zero or negative net of OANDA bid/ask spreads plus 0.1 pip
slippage, in 2015-2020 (design) and in 2021-2026 (validation, looked at once,
after freezing). The one instrument on the FX platform with a positive,
both-window result is gold (XAU/USD, slow trend, net Sharpe 0.6), and that
result is gold's own drift: an always-long vol-targeted position has the same
Sharpe (0.62 vs 0.60); the trend overlay only reduces drawdown (25.7% vs 33.7%).

The repository's earlier conclusions (Profile 5/7 breakouts and pullbacks,
D1 TSMOM across 32 pairs, cross-sectional momentum, fixing reversals: all
negative at OANDA) are therefore confirmed by an independent implementation,
and extended to intraday structure, carry, and fundamentals. The only FX
system in this repository with positive evidence remains P1/P2 on EUR/USD
(t = 2.75 over 442 trades, 2015-2026, with 2020-2025 being its development
window), and that evidence is documented with its caveats in
`p1p2-statistical-exit-gate-study.md` and the P1/P2 review record.

## 2. Protocol (frozen before any run)

- Universe: EUR/USD, GBP/USD, AUD/USD, NZD/USD, USD/CAD, USD/CHF, USD/JPY on
  OANDA M15 bid/ask 2015-01 to 2026-09, resampled to H1/H4/D1 (H4 buckets from
  01:00 UTC, D1 buckets from 21:00 UTC). D1 studies use the 28 G10 pairs of
  the OANDA universe download (2004-2026, D1 bid/ask).
- Costs: fills at bid/ask (buy at ask, sell at bid), 0.1 pip slippage per
  side on market and stop fills, none on limit fills. D1 studies pay the
  D1-close spread, which is 2-3x the intraday spread (conservative), plus
  financing modelled from an encoded policy-rate history and an 0.8%/yr
  per-side markup inferred from OANDA's current long/short rates.
- Windows: DESIGN 2015-01-01 (2015-02-01 after the SNB bar was found to
  distort USD/CHF ATR for weeks) to 2020-12-31; VALIDATION 2021-01-01 to
  2026-09-04, run once per frozen family. D1: DESIGN 2005-2016, VALID 2017-2026.
- Pass bar: portfolio Sharpe >= 0.6 net on DESIGN, mean R > 0 on >= 5 of 7
  pairs, >= 4 of 6 design years positive, no single-point parameter optimum,
  beats a matched-frequency random-entry placebo with the same exits.
- Portfolio: equal risk per pair, trade P&L in R (initial-risk units), daily
  aggregation, annualized Sharpe from weekday daily R.

## 3. Engine validation

- Manual trade check: entry at next-bar ask open + slippage, stop fill at
  stop - slippage, R = -1.005 as expected.
- Random entries on synthetic driftless random walks with 256 sub-steps per
  bar: stop + time stop mean R +0.016 (t 0.9 over 60 paths); stop + 3 ATR
  trail + time stop -0.009 (t -0.6). A first run with 16 sub-steps showed
  +0.065, which was the discretization of the synthetic path (stop fills at
  the level are optimistic when the path overshoots), not the engine.
- Random entries on real H4 data at zero cost: +0.035 to +0.05 R per trade
  with a 3 ATR trail (a genuine short-horizon trendiness), and about 0 with
  a stop and time stop only.

## 4. Results by family (portfolio of 7 majors, mean R per trade, net)

| Family | Timeframe | Design 2015-20 | Valid 2021-26 | Notes |
|---|---|---:|---:|---|
| Regime trend (EMA50/240 + DI14, 1.5 ATR stop, 3 ATR trail, flip exit) | H4 | -0.052 (3,517 tr, Sh -0.67) | -0.064 (t -2.2) | distilled P1/P2 regime; 490 trades/pair |
| Donchian 55/20, 2 ATR stop | H4 | -0.015 (1,412) | -0.113 (t -2.2) | |
| Squeeze breakout (BB width at 130-bar low) | H4 | -0.011 (398) | -0.104 (t -1.4) | |
| TSMOM trade (60/120/250-day sign agreement) | H4 | -0.071 (2,308, Sh -1.07) | -0.084 (t -2.9) | |
| Weekend gap fade (>= 0.5 H4 ATR) | M15 | -0.179 (416, t -2.7) | -0.289 (315) | cost-dominated |
| Announcement drift (NFP 12:30, FOMC 18:00) | M15 | -0.027 (422) | -0.149 (388) | |
| Asian range breakout at London open | M15 | -0.070 (9,388, t -4.1) | -0.062 (8,478, t -3.0) | |
| Multi-timeframe: H4 regime + H1 24-bar breakout | H1 | -0.022 (2,298) | -0.050 (t -1.2) | best trend family |
| Same + H1 MACD histogram cross trigger | H1 | -0.065 (1,880) | -0.061 | |
| Same + cost filter (1.5 ATR >= 15 x spread) | H1 | -0.012 (2,241) | -0.051 | |
| Multi-timeframe with limit entry at the bid, 3-bar TTL | H1 | -0.024 | | adverse selection eats the saving |
| H4 RSI(2) mean reversion, 8-bar hold | H4 | -0.073 real / -0.012 zero cost | -0.051 / +0.004 | H4 is a martingale both ways |

D1, 28 G10 pairs, position mode, weekly rebalance, net Sharpe (markup 0.8%):

| Signal | Design 2005-16 | Valid 2017-26 | All |
|---|---:|---:|---:|
| TSMOM 60/120/250 | -0.28 | +0.05 | -0.17 |
| Carry (currency rank, 1.6% dead-band) | +0.16 | -0.33 | -0.03 |
| Trend where it agrees with carry | -0.12 | -0.16 | -0.13 |
| 50/50 trend + carry | -0.14 | +0.01 | -0.08 |
| Rate momentum 3m / 6m / 12m | +0.06 / -0.46 / -0.25 | -0.20 / -0.17 / -0.17 | |
| Long-term reversal 3y / 5y | -0.37 / +0.25 | -0.74 / -0.55 | |
| Mean reversion z(5,60) weekly / z(20,100) weekly | -0.13 / -0.26 | -0.80 / -0.42 | |
| TSMOM on total return (spot + carry) | -0.22 | +0.04 | -0.13 |

## 4b. Round 5: mean reversion (added 2026-09-17, `research/fx_lab/round5_meanrev.py`)

Four pre-declared families, design window 2015-02..2020-12, 7 majors unless noted, net of bid/ask plus 0.1 pip slippage.

| Family | Spec | Design result |
|---|---|---|
| M1 pairs on tight crosses | AUD/NZD, EUR/GBP, EUR/CHF, GBP/CHF, AUD/CAD, NZD/CAD, CAD/CHF built from USD legs, H4, z of 20-day log ratio, enter at abs(z) >= 2, exit at 0 or 20 days, blow-out at 4, both legs' spreads | portfolio Sharpe -0.02 (zero cost: +0.19); per-cross Sharpe -0.27 to +0.46, no consistency |
| M2 H1 z-score reversion | z(48) on H1, entries at abs(z) >= 2, exit at z = 0 or 24 bars, 2.5 ATR stop | -0.074 R over 8,733 trades, t -4.6; with a D1 ADX < 20 regime filter -0.078 R over 3,443 trades, t -3.3 |
| M3 overnight overshoot fade | 21:00-00:00 UTC move >= 2x its trailing median, faded 00:00-03:00, stop 1x move | -0.098 R over 2,423 trades, t -4.6; at zero cost +0.041 R, t 1.8 (below the spread) |
| M4 daily exhaustion | D1 range >= 1.5 ATR(20) closing in the extreme 20%, faded from the 08:00 open for 24h, 1 ATR stop | -0.137 R over 756 trades, t -4.3 |

A first run of M3 reported Sharpe 4.8 and t 11.9; that was a look-ahead (the reference
close was taken from the end of a 21:00-anchored day bucket, 21 hours in the future). It is
recorded here because it is exactly the kind of number that should trigger suspicion rather
than excitement. After the fix the family is negative.

Together with the H4 RSI(2) test in section 4 (zero-cost mean R -0.012 / +0.004), mean
reversion has no gross edge at H1 to D1 horizons on these pairs; the low-ADX regime filter
does not create one. Validation was not opened for any family because none passed design.

## 4c. Round 6: surge-following and double bottom/top (added 2026-09-17, `research/fx_lab/round6_surge_wm.py`)

**Surge-following, EUR/USD M5 2019-2026.** Event: 1-bar (or 3-bar) close-to-close move of
at least 3x the pre-surge ATR(14), rollover hours excluded. 1,558 one-bar events (median
13.5 pips, 35% within 30 minutes of a scheduled release) and 8,852 three-bar events.
Event study, mean forward return in the surge direction from the next open:

| Horizon | 1-bar events | 3-bar events |
|---|---:|---:|
| 15 min | -0.19 pips (t -0.7) | -0.18 (t -2.1) |
| 60 min | -0.23 (t -0.5) | -0.14 (t -0.9) |
| 240 min | -1.09 (t -1.5) | -0.41 (t -1.5) |

Share of events that continue: 45-48% at every horizon. The bar right after the surge
retraces on average (-0.67 pips, 44% continue). News-time events are flat, other events
mildly reverse; the largest tercile of surges (over 6x ATR) shows +0.3 pips at 60 minutes.
Trade arms: a first pass with the stop at 1x pre-surge ATR was invalid (a few pips against
a widened spread, 7% win rate) and is recorded as a test-design error. Corrected arms with
the stop at the surge origin or 1.5x post-surge ATR, holds of 12 to 96 bars and a trailing
variant: mean R -0.12 to -0.52 net in every arm and window; -0.06 / +0.02 R at zero cost.
Conclusion: M5 surges on EUR/USD do not continue; following them pays the spread for a
slightly negative gross. M15 version on 7 majors (first-pass stop) was also negative in
both windows and was not re-run because the event study settles the question.

**Double bottom / double top, 7 majors.** Zigzag swings at 2 ATR, two lows (highs) within
0.5 ATR, 10-60 bars apart, entry on the first close through the neckline, stop 0.5 ATR
beyond the extreme, target one pattern height, 100-bar time stop. H4: design -0.009 R over
395 trades (PF 0.98, t -0.03), validation +0.033 R over 341 (PF 1.08, t +0.72), 4 of 7
pairs negative in one window or the other. H1: -0.045 R (t -2.1) and -0.063 R (t -2.8).
Conclusion: the pattern has a 57-60% hit rate against a target smaller than its stop, which
nets to zero on H4 and to a loss on H1.

**2026-09-30 causal correction and expansion.** The original implementation did not retain
the later bar on which each historical pivot became knowable. A replacement study records
that confirmation bar explicitly, confirms reversals from completed closes, executes only
at the next bar, adds M15 and D1, separates design/validation/final-test periods, and uses
matched random entries. The result is stronger: every selected timeframe is negative after
costs in validation and the 2024-2026 final test. H4 final-test mean is -0.068 R over 287
trades; H1 is -0.114 R over 304; M15 is -0.038 R over 301; D1 is -0.182 R over 109.
No pair is stable across all three periods. See
[W/M double-pattern edge study](wm-double-pattern-edge-study.md).

**2026-10-01 human-eye definition.** A shape rule fitted to 240 hand-labelled charts
(lows at least 7 bars apart, within 0.25 ATR, break within 7 bars) was tested once on
untouched 2005-2014 data. H4 improved from -0.070 R (control) to +0.007 R (t 0.2), H1 did
not improve (-0.073 R), real-level anchoring added nothing, and the failed-test breakout
lost in every cell. No pass.

## 4d. Spike 50% retracement (added 2026-09-30, `research/fx_lab/spike_retracement_study.py`)

Full write-up, including the H4 spike entry-family test on P1/P2:
[spike-move studies](spike-move-studies.md). The post-hoc USD/JPY continuation lead is
tracked as H-001 in the [research hints register](research-hints.md).

Question: after a sudden large move, does price usually give back 50%? EUR/USD and USD/JPY
M5 mid prices 2015-2026. Spike = a bar body of at least k x lagged ATR(14), k in {2, 3, 4},
on M5, M15 and H1, rollover hours excluded. The race compares a 50% retracement of the body
with a further 50% extension, whichever is touched first on the M5 path within 1, 4 or 24
hours. Under a random walk each side wins half the time. Control: ordinary bars with a body
of 1-1.5 ATR. The fade trade enters at the spike close, takes profit at the retracement and
stops at the extension. Discovery covers events before 2019; validation covers 2019 onward.

| Retracement wins the race (4h) | M5 k2 / k3 / k4 | M15 k2 / k3 / k4 | H1 k2 / k3 / k4 | Control M15 / H1 |
|---|---|---|---|---|
| EUR/USD | 0.53 / 0.53 / 0.50 | 0.51 / 0.49 / 0.46 | 0.48 / 0.50 / 0.46 | 0.52 / 0.51 |
| USD/JPY | 0.50 / 0.49 / 0.48 | 0.47 / 0.46 / 0.46 | 0.45 / 0.37 / 0.33 | 0.52 / 0.49 |

- The retracement is not more likely than the extension, and it gets less likely as the
  spike grows and the timeframe lengthens. Ordinary bars reverse slightly more often (0.51-0.53)
  than spikes do. USD/JPY H1 spikes of at least 3 ATR extend first about two times in three.
- Gross fade R before spread lies between -0.2 and +0.05. After spread it is negative in every
  cell (-0.06 to -0.41 R). No setting passed discovery, so validation was not used to select anything.
- Splits by US release time and by session do not change the picture. Release-time spikes are
  no more likely to retrace than other spikes.
- Why the pattern looks real: 77-78% of M15 3-ATR spikes do touch their 50% retracement
  within 24 hours, but 80% also touch a further 50% extension. The H1 figures are 58% and
  62-68%. The retracement is ordinary volatility, and it is matched on the other side.
- This agrees with round 6 and with the published intraday-overreaction literature. Reversal
  happens mainly within seconds to minutes of a scheduled release, which is below M5 resolution
  and too fast for retail spreads.
- The USD/JPY H1 continuation (retracement share 0.31-0.40 in both periods) was found after the
  results were seen. It is a lead for a separate pre-registered continuation test, not a result
  (H-001 in the [research hints register](research-hints.md)).

**Pullback entry with the spike** (`research/fx_lab/spike_pullback_entry_study.py`). This uses
the same spikes. A limit order in the spike direction sits at the 50% level for 12 bars. A fill
needs the mid price to trade through that level by half the spread. The stop is at the spike
open. There are two exits: the target at the spike close (1:1), or a further 50% extension
(2:1). The time stop is 24h. Each setting was run on all spikes and on H4 EMA200-aligned spikes
only.

- Fill rates range from 33% to 65%. Larger spikes and longer timeframes fill less often.
- Once filled, the 1:1 target is hit first on only 36-52% of trades, and the 2:1 target on
  11-37%. These are at or below the random-walk rates of 50% and 33%. The order fills when the
  spike is failing.
- Gross mean R is between -0.03 and -0.29 in almost every cell. Net of spread it is negative
  in 35 of 36 discovery cells, with no candidate. The H4-trend filter does not help.
- The rules are conservative: a bar touching both the stop and the target counts as a stop,
  and the fill bar can only stop out. This matters most on M5. On H1, where it matters least,
  gross R is still negative in discovery on both pairs.

## 4e. Published flow effects (added 2026-10-01)

Four literature effects were tested with rules fixed before each run, at bid/ask
costs, on 2015-2026 with 2005-2014 as replication:

- Month-end hedge rebalancing (Melvin & Prins): negative even before costs.
- FOMC-day short USD (Mueller et al.): +10 bps per event, t 1.6 / 1.3, all-years
  t 2.0. Tracked forward as H-002.
- Gotobi USD/JPY into the Tokyo fix (Ito & Yamada): gross t 3-5 in both periods,
  zero after the spread. Parked as H-003.
- Dollar carry (Lustig et al.): net Sharpe -0.13.

See [retail flow-effects study](retail-flow-effects-study.md).

## 4f. Session relay: Asia explores, Europe confirms, the US reverses (added 2026-10-01)

User hypothesis: Asia sets a mild direction, Europe follows, and the US first reverses
the Asia+Europe move, then resumes it. Pre-registered in `research/fx_lab/session_relay_study.py`
with sessions by local time: Asia 08:00 Tokyo to 08:00 London, Europe to 08:00 New York,
US early 08:00-11:00 NY and US late 11:00-16:45 NY. The data is 7 majors, M15 bid/ask,
2005-2014 and 2015-2026. Output is in `artifacts/fx_lab/session_relay_20261001/`.

| | 2005-2014 | 2015-2026 |
|---|---|---|
| Mean absolute move per hour: Asia / Europe / US early / US late | 2.8 / 4.9 / 8.5 / 3.8 bps | 2.2 / 3.8 / 7.2 / 3.0 bps |
| Europe has the same sign as Asia | 48.6% (corr -0.03) | 49.9% (corr -0.02) |
| US early opposite to Asia+Europe | 48.8% (corr -0.00) | 49.3% (corr -0.02) |
| US late same as Asia+Europe | 48.8% (corr +0.01) | 50.2% (corr +0.03) |
| Fade at the US open, on days when Asia and Europe agree | -2.8 bps net (t -4.9), 0/7 pairs | -2.1 bps (t -4.9), 0/7 |
| Rejoin at 11:00 NY, same days | -3.7 bps (t -6.9), 0/7 | -1.8 bps (t -4.8), 0/7 |

- The volatility ordering is real: Asia is calmest and the US open is about three times as
  active.
- The directional relay is a coin flip at every step. Both trades are about zero before
  costs (-0.5 to +0.3 bps) and lose the spread.
- The pattern still appears on about one day in four by chance, which makes it memorable.
- This agrees with the section 5 finding that session returns are uncorrelated.

## 5. Diagnostics that explain the negatives

- **Cost curve.** The multi-timeframe breakout at 0x, 0.2x, 0.5x, 1.0x the
  retail spread: design mean R +0.027, +0.015, -0.005, -0.028; validation
  -0.001, -0.011, -0.027, -0.050. Even a free venue does not make generic
  trend profitable in 2021-2026.
- **Trendiness by pair-year.** Zero-cost random-entry trailing-stop
  expectancy averages about 0 across 84 pair-years (gross between -0.10 and
  +0.11 R by year, cost about 0.05 R), net negative in 10 of 12 years,
  correlation with the year's ATR level only 0.11. A volatility regime
  filter has no basis.
- **Intraday seasonality.** A consistent USD hour-of-day pattern exists
  (about +0.5 pips/hour USD-weakening at 01, 05, 17, 19 UTC and -0.5 at 06,
  15 UTC, same sign on all 7 pairs) but the best contiguous window is worth
  about 0.7 pips/day per pair against 1.6 pips round-trip cost.
- **Session structure.** Spearman correlations between Asian, London, New
  York and late-session returns, including next-day Asia, are all below 0.08
  in magnitude (design window from 2015-02).
- **Calendar.** First trading day of the month USD-weakening: +11 pips,
  t 1.9 in design, +3.5 pips, t 0.55 in validation. Nothing else survives
  the correlated-pairs caveat.
- **Cross-asset lead-lag.** Lag-1 Spearman from S&P 500, gold, Brent and
  US 10y into 10 FX pairs, 2005-2016: none pass the Bonferroni bar (best
  p 0.0096 vs 0.0013 required).
- **Volume.** Signal-bar tick-volume ratio has no relation to breakout
  outcome (Spearman -0.01).
- **Data hygiene.** The 2015-01-15 SNB bar (USD/CHF ATR 32 -> 113 pips) and
  rollover bars with 10-80 pip spreads exist in the data; entries at the
  21:00-22:00 UTC rollover pay those spreads. A live system should not
  execute in that window.

## 6. Gold (XAU/USD): the only positive number, and what it is

Slow trend (60/120/250-day sign ensemble), weekly rebalance, 10% vol target,
D1-close spread, financing from the USD policy rate plus the markup implied by
OANDA's current long (-4.98%) and short (+3.17%) rates:

| | Net Sharpe | Ann. return | Max DD | Years positive |
|---|---:|---:|---:|---:|
| Design 2005-2016 | 0.62 | 5.6% | 17.9% | 7/11 |
| Validation 2017-2026 | 0.61 | 8.7% | 25.7% | 5/10 |
| All | 0.60 (t 2.5) | 7.0% | 25.7% | 12/21 |
| Benchmark: always long, same vol target and costs | 0.62 | 7.8% | 33.7% | 13/21 |

The short leg contributes 0.04% over 21 years; a 60-day block-shuffled
signal placebo gives p = 0.08. Lookback neighbours (40/80/160 to 100/200/300)
sit between 0.45 and 0.64. Daily rebalancing halves the Sharpe (0.34).
Conclusion: this is gold's drift with trend as a drawdown control, not a
timing edge. It is consistent with the metals result in
`profile8-diversified-trend-proposal.md`.

## 7. What would change the conclusion

1. Non-price information: an economic-calendar feed with consensus and
   actual prints (surprise-based event trading), positioning data, or
   order-flow. The price-only and slow-fundamental spaces are exhausted here.
2. A venue with institutional spreads together with a signal that has
   gross edge; the cost curve shows generic trend does not, but a selective
   trigger like P1/P2's raised EUR/USD gross per trade about 6x above generic.
3. Diversification outside FX (metals, energy, indices), where the
   repository's universe test and this record both find positive gross
   trend, with financing as the dominant cost.

## 8. Reproduce

```bash
conda activate QuantBrain
python -m research.fx_lab.data            # build H1/H4/D1 bid/ask cache from M15
python -m research.fx_lab.round1 design   # H4 families (add 'valid' for 2021-2026)
python -m research.fx_lab.round2 design   # weekend gap, announcement drift, Asian range
python -m research.fx_lab.round3          # D1 carry/trend on 28 G10 pairs
python -m research.fx_lab.round4 design   # H4 regime + H1 trigger families
```

Rates history: `research/fx_lab/rates.py` (encoded from public knowledge,
verify against FRED/BIS before any deployment). Diagnostics and the gold
study were run as inline scripts recorded in the session transcript; their
outputs are in `artifacts/fx_lab/` (`trendiness_by_pair_year.csv`,
`round3_d1_carry_trend.csv`, `xau_tsmom_net_daily.csv`, `round1_*.json`).
