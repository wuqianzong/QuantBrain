# P1/P2 Forward-Performance Ledger and Release Review

## Purpose

Backtests establish whether a frozen P1/P2 parameter set has historical edge.
Practice execution must then establish that the production code reproduces that
edge with real quotes, spreads, fills, financing, account currencies and restart
behavior. The forward ledger joins those two views without relying on the
console's short-lived activity feed.

The durable source is `logs/oanda_forward_ledger.jsonl`. The monitor uses a
separate state file per OANDA subaccount and writes only a stable hash of the
account ID. Each record contains an event name and UTC timestamp.

## Recorded events

`performance.account.snapshot` records balance, NAV, unrealized and cumulative
P/L, financing, commission, margin, position value, open counts, peak NAV and
drawdown. Its control revision and parameter hash identify the configuration
active at capture time.

`performance.trade.snapshot` records a five-minute mark for every open trade:
pair, profile, units, entry, unrealized and realized P/L, financing, margin,
stop, target and the most recent exit decision. These marks measure observed
maximum adverse and favorable excursion and show whether the exit engine is
preserving or surrendering trend tails. Excursions are sampled at the capture
interval; they are not tick-level extrema.

`performance.transaction.recorded` records the immutable broker event. Strategy
fills are attributed to P1 or P2 through the client order ID and persisted trade
context. Entry fills include the signal price and signed slippage. Closure fills
retain the entry's parameter snapshot and add realized P/L, financing,
commission, exit reason and closed trade IDs.

The standard `logs/quantbrain.jsonl*` files remain necessary for explaining why
a signal passed, failed or was vetoed. The forward ledger answers what was
filled and what it earned; the decision log answers why the strategy acted.

## Report

Run:

```bash
python -m quantbrain.services.log_report
```

The `forward_ledger` section reports each account/pair/profile independently.
Never pool P1 and P2 when deciding whether one profile is ready. A configuration
with multiple parameter hashes is a mixed experiment; restart its evaluation
window from the final frozen hash or analyze the hashes separately.

## Real-account review gate

Moving to real execution is a risk decision rather than a single statistic.
At minimum, require all of the following for every enabled pair/profile:

1. The final parameter hash remains frozen throughout the evaluation window.
2. At least 50 resolved practice trades exist for the pair/profile, spanning
   multiple volatility and financing regimes. A calendar window of three months
   is a minimum operational soak; six months is stronger for this low-frequency
   trend strategy.
3. Net profit after actual financing and commission is positive, profit factor
   is at least 1.20, and results do not depend on one exceptional trade. Review
   performance both with and without the largest winner.
4. Drawdown and adverse excursion stay within the historical stress envelope
   used to size the strategy. Combined EUR/USD and USD/JPY drawdown must also be
   assessed at the portfolio level because their strategy returns can overlap.
5. Entry slippage and spread remain inside the backtest's cost stress assumptions.
   Investigate systematic positive slippage before release.
6. No unexplained order, unmanaged open position, duplicate entry, missed exit,
   transaction gap or prolonged monitoring gap remains unresolved.
7. Restart and subaccount-switch tests demonstrate that open trades retain their
   P1/P2 attribution and exit management.

Fifty trades is an evidence floor, not proof of profitability. Confidence
intervals, bootstrap drawdown, year/regime breakdowns and largest-winner removal
should still be compared with the frozen backtest. Begin any approved real run
at a smaller unit size than practice and increase only after the same ledger
checks remain healthy.

Live and practice now run as separate instances of the same reviewed console
code. Their settings, state, locks and logs are isolated, and live starts with
new entries disarmed. See
[Dual OANDA console instances](dual-oanda-console-instances.md) for the live
guard, unit cap and credential setup.
