# Strategy configuration

`p1p2_pairs.production.json` is the version-controlled source of truth for
the P1/P2 pair registry and production parameters. It deliberately expands
every entry, exit, snapshot, sizing, and runtime parameter instead of relying
on Python defaults. Changes to this file must be reviewed and committed so a
deployed configuration can be reconstructed from Git.

The active mock-account console loads this file through
`QB_RULE_PAIR_CONFIG_PATH`. The console control store may change pair/profile
values at runtime; its audit journal remains under `logs/`. When a runtime
change is accepted as the new production setting, copy it back into the
production file and commit it.

Current pair policy:

- EUR/USD: P1 and P2 enabled with the established production parameters.
- USD/JPY: P1 and P2 enabled with the frozen 2026-09-28 research candidates.
  P2 requires price below the H4 EMA200 and H4 RSI at least 40 before entry.
- GBP/USD: absent from the registry.

For USD/JPY P1, `profile_1_units=1000` is the submitted order size and
`profile_1_exit_threshold_scale=0.75` independently preserves the tested
exit-profit threshold calibration. P2 uses 1,000 units and an exit threshold
scale of 1.0. See
`docs/architecture/p1p2-usdjpy-parameter-study.md` for the validation record.

The complete human-readable definition, usage guidance, change behavior, and
side-by-side EUR/USD and USD/JPY values are maintained in
`docs/architecture/p1p2-production-parameter-reference.md`.

`performance_trade_exclusions.json` is the reviewed exception registry for
trades proven invalid by a causal audit. The console keeps those trades visible
and leaves the OANDA ledger unchanged, but omits them from report totals,
performance summaries, and strategy-drift warnings. Entries are scoped by the
anonymous account key and OANDA trade ID so an exclusion cannot leak into a
different subaccount or the live environment. Set
`QB_PERFORMANCE_EXCLUSIONS_PATH` only when an instance needs a different
registry.
