# P1/P2 multi-currency runtime

The production P1/P2 path supports a strict, versioned pair registry while
preserving the original EUR/USD behavior when no registry is configured. The
full parameter classification and calibration guidance is in
`p1p2-multi-currency-parameter-inventory.md`.

## Enable portfolio mode

Use the complete, version-controlled `config/p1p2_pairs.production.json` for
the console. For experiments, copy `config/p1p2_pairs.example.json`, keep only
the pairs intended for the next run, and set:

```shell
export QB_RULE_PAIR_CONFIG_PATH=/absolute/path/to/p1p2_pairs.json
```

Restart the console process so it loads and validates the registry. With this
variable unset, `QB_RULE_INSTRUMENT` and every existing console behavior retain
the single-pair EUR/USD path.

The registry rejects unknown fields, duplicate instruments, invalid profile
numbers, malformed OANDA symbols, and candle histories too short for the chosen
indicator periods. `schema_version` is currently `1`.

## Pair isolation

Each configured pair receives an independent:

- snapshot builder and indicator periods;
- entry and exit parameter set;
- MACD crossover history and trade-profit state;
- display-precision cache and frequency/exposure check;
- state file and instrument-namespaced client order ID.

EUR/USD continues to use `QB_RULE_STATE_PATH`, preserving the live console's
existing state during migration. Other pairs use the same filename with a pair
suffix, such as `oanda_rule_based_state.gbp_usd.json`. Open trades and pending
orders are filtered by instrument before cancellation, exit management, or
frequency blocking.

## Console controls

Profile enable switches remain portfolio-wide master switches. A pair runs a
profile only when both the console and that pair's `enabled_profiles` contain
it. This allows configurations such as P1+P2 on EUR/USD and P2 only on AUD/USD.

The console also persists an audited control record for each pair/profile. Its
pair switch controls new entries and pending entries only. Exit management is
always active for existing managed positions, including when either the pair
entry switch or the portfolio-wide profile switch is off. Each pair/profile has
independent order units, exit-threshold scale, entry parameters, and exit
parameters. The JSON pair registry supplies defaults when a pair is first
added; subsequent console edits are stored in `logs/strategy_control.json` and
its audit journal.

P1 and P2 share one assigned OANDA v20 account because they also share the
one-position-per-pair portfolio worker. Select the account in **Settings →
Strategy Settings → P1/P2 OANDA account**. The selector discovers every
practice subaccount authorized by the current API token and shows its alias,
home currency, masked ID, and netting or hedging mode. Account assignment is
persisted in the audited control record.

An account change is accepted only when the current account has no open trades
or pending orders. The console turns practice execution off after a successful
change, so the operator must review the new account before allowing orders.
Strategy runtime state is namespaced by account; the primary account retains
the legacy state filename and every subaccount receives a deterministic suffix.
This prevents crossover history and trade-management state from one account
being reused on another. Pair parameters remain shared: account assignment
changes execution and account currency, not the calibrated pair preset.

Pair/profile configuration is the sole source for order units and exit
threshold scale. The portfolio-wide P1/P2 controls only enable or disable new
entries. `QB_RULE_UNITS` and `QB_RULE_EXIT_THRESHOLD_SCALE` remain fallback
defaults for the standalone single-pair service; they do not scale configured
pairs in the console.

The console places an information button beside every editable parameter. Its
embedded manual explains the rule, direction of change, example, and whether
the value affects future entries or the next exit cycle for open positions.
The committed value-by-value reference is
`docs/architecture/p1p2-production-parameter-reference.md`.

## Parameter blocks

Each pair can set these nested blocks. Omitted values use the frozen EUR/USD
legacy preset.

- `snapshots`: MA, RSI, MACD, ADX, Bollinger, ATR periods; output history;
  historical reference shift; five trend windows.
- `entries`: all P1/P2 price distances, ATR multipliers, RSI/ADX/DI thresholds,
  limit placement, expiry, and M30/H4 scope selection parameters.
- `exits`: profit milestones and retention, H4 age thresholds, ATR stops and
  targets, fixed price targets, MACD price floor, RSI/ADX/DI thresholds, and
  IBB/TBW thresholds.
- pair root: profile enablement, exact order units, exit threshold scale, candle source/count,
  and M5/M15 MACD crossover lookbacks and shift.

The example includes the validated USD/JPY P1 and bearish-regime P2 practice candidates. New pair presets
should be promoted only after the
walk-forward, cost, tail-retention, and portfolio tests described in the
parameter inventory.
