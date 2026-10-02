# Published FX flow effects at retail costs

Date: 2026-10-01

## Decision

No strategy from this round is validated for trading. Four effects from the
academic literature were tested at OANDA bid/ask costs, each with its rules
fixed before its first run:

| Effect | Source | Result | Status |
|---|---|---|---|
| Month-end equity-hedge rebalancing into the London 4pm fix | Melvin & Prins (2015) | Negative even before costs in both periods | Rejected |
| Short USD on scheduled FOMC days | Mueller, Tahbaz-Salehi & Vedolin (2017) | About +10 bps per event in both periods, t 1.6 and 1.3; all-years t 2.0 | Lead (H-002), unconfirmed |
| USD/JPY drift into the 09:55 JST fix on gotobi days | Ito & Yamada (2017) | Real before costs (t 2.5-4.9 in both periods), zero or negative after the spread | Real, not retail-executable |
| Dollar carry (basket vs USD by average rate differential) | Lustig, Roussanov & Verdelhan (2014) | Net Sharpe -0.31 (2005-2014), +0.06 (2015-2026) | Rejected |

This round confirms the FX lab record ([fx-lab-research-record.md](fx-lab-research-record.md)).
Where a real edge exists in FX (gotobi, fixing reversals), it is smaller than
the retail spread. The one effect large enough to survive costs, the FOMC-day
premium, happens only eight times a year, which is too few events to confirm
statistically from 22 years of history.

## Why these four

The FX lab exhausted price-pattern strategies (trend, breakout, mean
reversion, seasonality, gaps, positioning books and fixing reversals). Its
section 7 names structural flows and non-price information as what could
change the conclusion. Each effect here has a published economic mechanism
(hedge resizing, a monetary-policy risk premium, importer settlement demand, a
carry risk premium), trades at a low frequency and needs no special data feed,
so it suits a retail account.

## Data and protocol

- FX: OANDA M15 bid/ask for the 7 USD majors, 2005-2026. The 2005-2014 data
  was downloaded on 2026-10-01 by `research/fx_lab/download_history.py`;
  2015-2026 is the FX lab cache. USD/JPY M5 for gotobi. D1 28-pair universe
  for dollar carry.
- Equity indices: OANDA H1 CFDs (SPX500, EU50, UK100, JP225, AU200, CH20),
  2004-2026.
- FOMC dates: scheduled statement days from federalreserve.gov, 2005-2026.
  2020-03-18 was cancelled and is excluded.
- Execution: buy at the ask, sell at the bid, plus 0.1 pip slippage per side.
  Financing is added where a position crosses the 17:00 New York rollover.
- Periods: primary 2015-2026, after or around publication and the period that
  matters for trading today; replication 2005-2014. Pass: primary mean net > 0
  with t > 2, and replication mean net > 0.

## Results

### Month-end hedge rebalancing (H-A)

On the last weekday of each month, the trade goes against the USD from 08:00
to 16:00 London if US equities outperformed the foreign market month-to-date,
and with it otherwise. Five pairs.

| Period | Events | Net bps | t | Gross bps |
|---|---|---|---|---|
| 2015-2026 | 141 | -2.88 | -1.55 | -1.09 |
| 2005-2014 | 120 | -2.55 | -1.05 | -0.65 |

The sign is wrong even before costs, and all five pairs lose in 2015-2026. It
is also negative in 2005-2014, which overlaps the paper's own sample, so the
2015 fix reform alone cannot explain the failure. One possibility is that the
paper measured the move in a much shorter window close to 16:00, and an 8-hour
retail window dilutes it. Another is that the published effect does not show
up in OANDA prices. Either way it gives nothing a retail account could trade.

### FOMC-day short USD (H-B)

Short USD against 7 currencies, equal weight, from 15:45 New York time on the
day before a scheduled statement to 15:45 New York time on the statement day.

| | Events | Net bps (with financing) | t | Hit rate |
|---|---|---|---|---|
| 2015-2026 | 92 | +9.61 | 1.62 | 58% |
| 2005-2014 | 79 | +11.33 | 1.29 | 48% |
| All | 171 | +10.41 | 2.02 | 53% |
| Control: all other weekdays, 2015-2026 | 2,911 | -2.58 | -3.34 | 47% |

- All 7 pairs are positive in 2015-2026 before financing, from +7.0 bps (CAD)
  to +13.3 bps (GBP).
- The robustness figures below include financing and cover all 171 events.
- Median +9.1 bps, 5% trimmed mean +7.2 bps, excluding 2008 +7.1 bps.
- 15 of 22 years are positive. 2025 (-29.7) and 2026 to September (-34.9) are
  negative.
- Financing costs about 0.3 bps per event.
- The paper's own refinement, trading only the three currencies with the
  highest rate differential versus the USD, does not help: +7.6 bps (t 1.1) in
  2015-2026.
- At about 8 events a year and +10 bps each, the expected return is about 0.8%
  a year per unit of notional with an event-level Sharpe near 0.4. That makes
  it a small add-on, not a standalone strategy.

### Gotobi-day USD/JPY (H-C)

Buy USD/JPY at 08:00 JST and sell at 09:55 JST on the 5th, 10th, 15th, 20th,
25th and month-end, moved to the previous weekday when the date falls on a
weekend.

| | Events | Gross bps | t | Net bps | Non-gotobi gross |
|---|---|---|---|---|---|
| 2015-2026 | 833 | +1.81 | 3.33 | -0.09 | -0.07 |
| 2005-2014 | 715 | +2.23 | 2.97 | -0.11 | +0.67 |

The follow-up mapped the average path and the spread through the morning.

| Time (JST) | Gotobi path 2015-2026 (bps) | Gotobi path 2005-2014 (bps) | Other days 2015-2026 (bps) | Median spread (bps) |
|---|---|---|---|---|
| 07:00 | 0.00 | 0.00 | 0.00 | 2.88 |
| 08:00 | +0.28 | +1.29 | +0.04 | 1.72 |
| 09:00 | +0.72 | +1.84 | -0.40 | 1.38 |
| 09:30 | +1.02 | +1.70 | -0.76 | 1.32 |
| 09:55 | +2.09 | +3.49 | -0.04 | 1.41 |
| 10:30 | -0.40 | +0.69 | -0.56 | 1.30 |

- The drift into the fix and the reversal after it are clear in both periods
  and absent on other days.
- Every entry time is positive before costs at t 2.5-4.9.
- The best entry time on 2005-2014 (07:00 JST, +0.9 bps net) lost on
  2015-2026 (-1.04 bps, t -1.7). After costs, every entry time is between
  -1.0 and +0.9 bps.
- The move is about 2-3.5 bps and the retail round trip costs 1.3-2.9 bps plus
  slippage. This is an edge for banks that quote the fix, not for a retail
  account.

### Dollar carry

The trade is long the 7-currency basket against the USD when the average
policy-rate differential is positive, and short otherwise. It is decided at
each month end and financed at the policy-rate differential minus a 0.8%/yr
markup.

| | Net Sharpe | Annual return | Max drawdown | Positive years |
|---|---|---|---|---|
| Dollar carry 2005-2014 | -0.31 | -2.55% | 40.8% | 4/10 |
| Dollar carry 2015-2026 | +0.06 | +0.42% | 17.9% | 5/12 |
| Always long USD, all years | 0.00 | +0.01% | 39.1% | 10/22 |

The markup cancels the rate differential the strategy is paid for, and the
timing adds nothing over holding the USD.

## What would change these conclusions

- **FOMC premium.** More events (only forward time adds them) or a lower-cost,
  lower-risk way to hold the exposure. The pre- and post-announcement split of
  the return has not been measured yet. If most of it arrives in the hours
  after the statement, a shorter hold would cut risk and financing. That split
  is descriptive only and must not be used to select a window on the same
  data.
- **Gotobi.** Only a venue with a USD/JPY spread well under 1 bps at 07:00-09:00
  JST.

## Reproduce

```bash
PY=/Users/bensonwu/miniconda3/envs/QuantBrain/bin/python3
set -a; source .env; set +a   # practice credentials, read-only
$PY -m research.fx_lab.download_history          # 2005-2014 FX, yen crosses, index CFDs
$PY -m research.fx_lab.flow_effects_study        # H-A, H-B, H-C
$PY -m research.fx_lab.flow_effects_followup     # FOMC financing and robustness, gotobi timing
$PY -m research.fx_lab.dollar_carry_study
```

Outputs are in `artifacts/fx_lab/flow_effects_20261001/`.
