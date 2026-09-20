# P1/P2: trading the reversal after a stop-loss exit

Date: 2026-09-17. Question: P1/P2 loses on most trades and wins on a few long trends; if its
stop-outs mark local extremes, does opening the opposite direction right after a stop-loss
exit add profit? Research only; nothing wired into production. Code: event study inline in
the session transcript; integrated replay variants `reverse_after_stop`, `reverse_after_stop_2d`,
`reverse_yield`, `reverse_yield_2d` in `research/oanda_rule_based/review_threshold_variant.py`;
ledgers in `artifacts/oanda_rule_based_fable_review/`.

## 1. Event study on the 442 exits (M15 mid, move measured against the original direction, in R of the original risk)

| Exit type | n | +4h | +24h | +48h | +96h |
|---|---:|---:|---:|---:|---:|
| Stop-loss (net R <= -0.5) | 248 | +0.04 | +0.11 | +0.14 | +0.06 |
| Trailed exit of a winner | 142 | -0.01 | -0.10 | +0.09 | +0.17 |
| Take-profit | 16 | +0.17 | +0.56 | +0.86 | +0.87 |
| All | 442 | +0.03 | +0.04 | +0.16 (t 2.0) | +0.14 |

Reverse trades after stop-loss exits (opposite direction at the next M15 open, stop 1.5 x
H4 ATR, 3 ATR trail, 10-day cap), standalone: n 223, mean +0.139 R, t 1.1, 7 of 12 years
positive, both profiles positive (+0.10 P1, +0.17 P2). Mirror (re-enter the same direction):
-0.197 R. Placebos with the same count and exit rule: random time and direction -0.050 R,
random time counter-trend -0.016 R; the real result sits at the 93rd and 92nd percentile of
200 draws (p about 0.07).

## 2. Integrated single-slot replays (EUR/USD, 1,000 units, original execution model)

| Variant | P1/P2 sleeve R (2015-19 / 2019-26; baseline 24.5 / 75.3) | Reverse sleeve R | Reverse sleeve USD | Total R pooled (baseline 99.8) | Max DD R (baseline 12.9 / 13.1) |
|---|---|---|---|---:|---|
| Reverse blocks P1/P2 entries, 10-day cap | 22.8 / 40.4 | +10.7 / +36.3 | +48 / +103 | 110.2 (+10%) | 17.0 / 14.1 |
| Same, 2-day cap | 23.2 / 43.1 | +16.3 / +22.0 | +83 / +43 | 104.6 (+5%) | 15.4 / 14.3 |
| P1/P2 priority (signal closes the reverse), 10-day cap | 24.5 / 75.3 | +10.3 / +1.0 | +28 / -48 | 111.0 (+11%) | 19.1 / 15.9 |
| P1/P2 priority, 2-day cap | 24.5 / 75.3 | +28.0 / -4.3 | +177-68=+109 / -67 | 123.5 (+24%) | 17.7 / 16.2 |

Notes. In the blocking variants the reverse position displaces 20 to 38 P1/P2 re-entries
per era worth 0.9 R each in 2019-2026, because it occupies the slot exactly when the trend
resumes. The priority variants keep the P1/P2 sleeve identical to baseline; their reverse
sleeve is +10 to +28 R in 2015-2019 and -4 to +1 R in 2019-2026, losing dollars in the
recent era (-48 and -67 USD) while the R sum stays near zero because winners have smaller
stops than losers. Per-year reverse-sleeve P&L is negative in 2015, 2019, 2020, 2022 and
2025 in the priority variants. Max drawdown rises in every variant.

## 3. Conclusion

There is a small, consistent-signed tendency for price to move against a P1/P2 trade after
its stop is hit (about +0.1 R over one to two days, placebo p about 0.07), which agrees with
GPT-6's observation that continuing trades past their exits has negative incremental P&L.
As a strategy it does not hold up: the sleeve's profit flips sign between eras and between
2-day and 10-day caps, it loses dollars in 2019-2026 when P1/P2 keeps priority, it displaces
valuable re-entries when it does not, and it raises drawdown in every configuration. Not for
adoption. If it is ever revisited, the pre-registered spec is `reverse_yield` (P1/P2
priority, 10-day cap) and the test is the untouched 2005-2014 panel described in
`todo-p1p2-m5-relaxation.md`, not further replays of 2015-2026.

## 4. Family-managed reversal with P1/P2 priority (added 2026-09-17, variants `reverse_family_keep` / `reverse_family_replace`)

Specification from the operator: P1/P2 always has priority; a P1/P2 signal in the opposite
direction closes the reversal at market and the entry proceeds; the reversal is a real
position managed by the rule-based exit family of its own direction (uptrend family for a
long reversal with P1's stop and target conventions, downtrend family with the P2 profit
track for a short reversal); reversals do not chain. For a P1/P2 signal in the SAME
direction two readings were run: keep the reversal (skip the entry) or replace it with the
fresh P1/P2 entry. The P1/P2 sleeve is verified identical to baseline in the replace
variant (152/152 and 290/290 matched entries).

| Variant | P1/P2 sleeve R (base 24.5 / 75.3) | Reversal sleeve R | Reversal sleeve USD | Total R pooled (base 99.8) | Total USD pooled (base 418) | Max DD R (base 12.9 / 13.1) |
|---|---|---|---|---:|---:|---|
| keep (same-direction signal skipped) | 22.4 / 45.2 | +6.3 / +17.0 | +20 / +22 | 90.9 (-8.9%) | 331 | 19.8 / 13.8 |
| replace (same-direction signal replaces) | 24.5 / 75.3 | +11.8 / -6.8 | +29 / -67 | 104.7 (+4.9%) | 380 (-9.2%) | 19.3 / 14.0 |
| for reference: trail-managed, P1/P2 priority (`reverse_yield`) | 24.5 / 75.3 | +10.3 / +1.0 | +28 / -48 | 111.0 (+11.3%) | 398 | 19.1 / 15.9 |

Reversal sleeve pooled (replace): 242 trades, mean +0.020 R, t 0.23, PF 1.04, 36% winners;
removing its ten best trades leaves -35 R. Per-year reversal P&L is negative in 2015,
2019, 2020, 2022, 2024, 2025 and 2026. Exit labels show the family treating most reversals
as young trades that stop out (Momentum ATR S1, Init, Mmt1 dominate); 31 of 161 recent-era
reversals were replaced by a same-direction P1/P2 signal after a median 22-hour hold.

The operator's hypothesis that the recent-era weakness came from the generic trail is not
supported: with the family managing the reversal the recent era is -6.8 R / -67 USD against
+1.0 R / -48 USD under the trail. The keep rule reintroduces displacement of same-direction
P1/P2 entries (-30 R in 2019-2026) and is dominated. Conclusion unchanged: not for
adoption; the reversal tendency after P1/P2 stops is real but too small to survive any
exit rule, any slot rule and costs.
