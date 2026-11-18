# P1/P2 completed-bar live parity audit

Date: 2026-11-02

## Finding

The OANDA P1/P2 worker previously evaluated the final candle returned for M5,
M15, M30, and H4 even when OANDA marked that candle incomplete. It also
re-evaluated entries and dynamic exits on every polling cycle. The causal
backtest evaluates once after a completed M5 bar and uses the latest completed
M15, M30, and H4 bars. Recent mock-account trades therefore did not represent
the timing contract used to establish the strategy's historical results.

The runtime now:

1. removes incomplete candles before constructing every indicator snapshot;
2. evaluates entries and dynamic exits once per newly completed M5 bar;
3. preserves the forming H4 period only as the frequency-control clock;
4. persists the last evaluated M5 bar across restarts; and
5. reports the completed input-bar timestamps in `strategy_clock`.

Existing broker-side stop-loss and take-profit orders remain continuously
active between evaluation times.

## Recent causal replay

The corrected logic was replayed on OANDA bid/ask data with the production
EUR/USD and USD/JPY parameter file.

- Warm-up: 2026-08-01 onward
- Evaluation: 2026-10-01 through 2026-11-02 07:30 UTC
- Decision clock: completed M5 bars
- Higher timeframes: latest completed M15, M30, and native OANDA H4 bars
- Position model: at most one active position per pair
- Units and entry/exit parameters: `config/p1p2_pairs.production.json`
- Financing and extra slippage: excluded

| Pair | Closed trades | Wins | Net USD |
| --- | ---: | ---: | ---: |
| EUR/USD | 3 | 1 | +3.79 |
| USD/JPY | 3 | 1 | -3.72 |
| Combined | 6 | 2 | +0.07 |

Combined profit factor was 1.006 and maximum closed-trade drawdown was $10.54.
This short sample is approximately flat and is not evidence of a newly
profitable regime.

The corrected closed trades were:

| Entry UTC | Pair/profile | Side | Exit UTC | Net USD | Exit |
| --- | --- | --- | --- | ---: | --- |
| 2026-10-01 05:00 | EUR/USD P2 | Sell | 2026-10-05 09:00 | +10.61 | Dynamic protective stop |
| 2026-10-12 09:45 | USD/JPY P1 | Buy | 2026-10-13 02:50 | -2.49 | Dynamic protective stop |
| 2026-10-11 21:45 | EUR/USD P2 | Sell | 2026-10-15 02:10 | -3.65 | Dynamic protective stop |
| 2026-10-19 23:30 | USD/JPY P1 | Buy | 2026-10-20 04:50 | -2.83 | Dynamic protective stop |
| 2026-10-26 20:20 | USD/JPY P1 | Buy | 2026-10-28 05:00 | +1.60 | Dynamic protective stop |
| 2026-10-29 13:20 | EUR/USD P2 | Sell | 2026-10-29 14:05 | -3.17 | Dynamic protective stop |

## Counterfactual result for the latest loss

The mock worker opened the latest EUR/USD P2 short at 2026-10-30 17:48 UTC
using the forming 17:00 H4 bar and forming 17:45 M5/M15 bars. It entered at
1.11502 and later lost $4.25.

Under the corrected completed-bar clock, no EUR/USD P1 or P2 signal occurred
on 2026-10-30. No replacement signal appeared before the replay ended on
2026-11-02 07:30 UTC. The latest losing trade would therefore not have been
opened.

The preceding 2026-10-29 EUR/USD P2 short was not eliminated. It moved from
13:01 to the completed-bar signal at 13:20, entered at 1.11124, and lost $3.17
in the replay. Completed-bar enforcement removes unstable signals, but it does
not remove the strategy's ordinary losing trades.

## Interpretation and limitations

The corrected replay reduced the observed eight-loss sequence and removed the
latest short, but the six-trade sample had only a 33% win rate and essentially
zero net profit. Completed-bar parity fixes a validation defect; it does not by
itself establish current strategy profitability.

The replay permits one active position per pair. A hedging-enabled live account
can potentially hold additional positions from later H4 periods, so portfolio
results should retain this position-policy caveat. Financing and execution
slippage should also be included before using this sample for a live-account
decision.

The machine-readable replay is saved at
`artifacts/oanda_rule_based/recent_completed_bar_replay_20261102.json`.

## Cross-subaccount profit reconciliation

On 2026-11-03 the OANDA practice API was queried directly for every closed
P1/P2 trade visible to the token. The USD subaccount contained eleven closed
strategy trades and the SGD subaccount contained one. The three profitable
trades in the combined broker history were all EUR/USD P2 shorts:

| Actual entry UTC | Account currency | Broker result | Completed-bar result |
| --- | --- | ---: | --- |
| 2026-09-22 13:30 | SGD | +7.9574 SGD, plus 0.0293 financing | A causal short entered after the 15:10 M5 bar completed and earned about +$5.12 |
| 2026-09-29 03:30 | USD | +$3.64 | The causal policy was already in a short entered after the 2026-09-28 07:15 M5 bar completed; it earned about +$2.72 |
| 2026-10-01 02:15 | USD | +$6.82, plus 0.0213 financing | A causal short entered after the 04:55 M5 bar completed and earned about +$10.61 |

None of the exact broker entries is admissible as completed-bar performance:
the old worker constructed its indicators from a forming M5 bar. Nevertheless,
none of the three winning opportunities disappears. Each has a profitable
replacement in the completed-bar replay. Raw broker profit must therefore be
replaced by causal replay profit, rather than simply retained or deducted to
zero.

Across both subaccounts there were twelve actual closed strategy trades. Eight
market opportunities survive the corrected clock. Four actual trades disappear
entirely, and all four were losses: EUR/USD P1 on October 6, USD/JPY P1 on
October 6 and October 14, and EUR/USD P2 on October 30. Their combined realized
loss was $12.7033 before financing, or $12.2959 after financing.

Normalizing the SGD winner through its trade-time USD/SGD conversion, the raw
two-account history was approximately -$8.17 after financing. Merely removing
the four intrabar-only losses leaves approximately +$4.12, but that mixes old
fills with the corrected admission rule. The stricter full causal replay of the
eight surviving opportunities produced three winners, five losses, +$5.84 net,
and profit factor 1.46. It includes bid/ask spread but excludes financing and
additional execution slippage. The sample remains too small for a live-profit
claim.

The cross-account machine-readable audit is saved at
`artifacts/oanda_rule_based/completed_bar_audit/cross_subaccount_profit_audit_20261103.json`.

## Console treatment of invalid trades

The four intrabar-only trades are registered in
`config/performance_trade_exclusions.json` by anonymous account key and OANDA
trade ID. The raw broker history and append-only performance ledger are not
edited. The closed-trade report shows the records with an **Excluded** tag and
omits them from P/L, financing, win-rate, drawdown, log-report, and drift-warning
calculations.

After applying the registry, the console API reported nine included records
across the selected SGD and USD subaccounts, four excluded records, and an
adjusted combined result of +5.2007 SGD after financing at the current OANDA
conversion rate. One of the nine included records is an unmanaged negligible
SGD trade; the warning engine uses only managed P1/P2 records. Conversion at a
current quote is suitable for the console headline but is not a substitute for
the trade-time conversion used by the causal audit above.
