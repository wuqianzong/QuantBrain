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
- USD/JPY: P1 enabled with the frozen 2026-09-28 research candidate; P2 is
  disabled.
- GBP/USD: absent from the registry.

For USD/JPY P1, `profile_1_units=1333.3333333333` and
`profile_1_risk_multiplier=0.75` produce 1,000 effective order units while
preserving the tested 0.75 exit-profit threshold. See
`docs/architecture/p1p2-usdjpy-parameter-study.md` for the validation record.
