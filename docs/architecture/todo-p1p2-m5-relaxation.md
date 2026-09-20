# TODO: decide whether the P1/P2 "drop the M5 MACD clause" entry relaxation is real

Owner: unassigned. Created 2026-09-17 from the validation in
`p1p2-next-research-validation.md`. Status: not started. This is a test-and-decide task,
not an implementation task; production is not to be changed by it.

## 1. What is known (do not re-derive)

- Candidate: `_identify_entry` in `quantbrain/strategies/rule_based_trend.py` minus the
  `trade_cross in {...}` clause (the M5 MACD-state requirement). Everything else in P1/P2,
  including the M5 `recent_trend` condition and all exits, stays as is.
- Reproducible in two harnesses (GPT-6's `next_research_structure.py` spec `relax` and the
  validator's `review_threshold_variant.py` variant `gpt6_relax_only`).
- Effect on 2015-2026 EUR/USD, 1,000 units, original execution model: swaps 17 for 18
  entries in 2015-2019 (net +$0.1) and 32 for 36 in 2019-2026 (net +$13.6); no matched
  trade changes. Pooled +$13.7 / +1.8 R on a $417.89 / 99.8 R baseline, about 1.4 standard
  errors. Statistically indistinguishable from zero on data both rules were developed on.
- The M15 exit-clock half of GPT-6's candidate is a phase artefact and is out of scope here.

## 2. Hypothesis and pre-registered decision rule (fix before running anything)

H: on EUR/USD data never used to develop or tune P1/P2, the relaxed entry has mean R per
trade at least equal to the original entry, and the entries it adds are not worse than the
entries it removes.

Decision, written before the run:
- **Adopt on evidence** only if, on the untouched 2005-2014 panel, relaxed net R >= original
  net R AND the pooled 2005-2026 paired entry-swap difference (added minus removed, in R)
  has t >= 2.0.
- **Adopt on simplicity** if the untouched panel shows the relaxed rule within +/-3 R of the
  original and no worse max drawdown; state explicitly that the expected gain is zero and the
  reason is one fewer condition.
- **Reject** if the untouched panel shows relaxed net R below original by more than 3 R or a
  worse drawdown by more than 2 R.
No parameter, threshold or window may be changed after seeing the panel. One run per rule.

## 3. Steps

1. **Data (read-only OANDA downloads).** The replay clock is M5 and the relaxed rule still
   reads M5 (`infer_recent_trend` on M5 processed candles), so M5 bid/ask is required.
   - Check whether OANDA serves EUR_USD M5 bid/ask back to 2005 (M15 from 2005-01 already
     exists under `artifacts/oanda_profile5_pre2015_eurusd/raw/`). If M5 starts later than
     2005, use whatever untouched span exists before 2015-01 and record it.
   - Download EUR_USD M5 bid/ask and H4 bid for the span, following
     `research/oanda_rule_based/download_oos.py` (add a job, do not edit existing ones).
   - Record file hashes in the results note. Note pre-2015 OANDA spread and gap quality in
     the note; do not filter bars by hand.
2. **Add a dataset entry** `eurusd_2005_2014` to `DATASETS` in
   `research/oanda_rule_based/review_threshold_variant.py` (M5 dir, the pre-2015 M15 file,
   the new H4 file, start = first full month after 400 days of warm-up, end 2015-01-01).
3. **Run exactly two replays** on that dataset: `baseline` and `gpt6_relax_only`:
   `python -m research.oanda_rule_based.review_threshold_variant eurusd_2005_2014 baseline OUT`
   and the same with `gpt6_relax_only`. Then, for the pooled t, run the paired entry-swap
   comparison over 2005-2026 (the 2015-2026 ledgers already exist in
   `artifacts/oanda_rule_based_fable_review/`): removed entries' R vs added entries' R,
   Welch t on the two samples.
4. **Optional cross-check**, same panel, GPT-6's execution-adjusted engine
   (`next_research_structure.py`, specs `baseline` and `relax`), reported side by side. If the
   two engines disagree in sign, report both and do not adopt.
5. **Write the result** as `docs/architecture/p1p2-m5-relaxation-untouched-panel.md`: data
   span and hashes, the two ledgers' summary (trades, net USD, net R, PF, max DD R, yearly),
   the paired swap table, the t, and which of the three pre-registered outcomes applies.
6. **If adopted (either basis):** open the change as a config-gated option in
   `RuleBasedTrendEntries` (default off), with a unit test that the relaxed rule differs from
   the original only in the M5 clause, and start a forward shadow log of both rules' signals
   on the practice account before any default flip. Promotion follows the repo's standing
   change-control rules, not this document.

## 4. Out of scope

Any exit change, the M15 exit clock, the broader `m15_core` entry, parameter sweeps, other
pairs, and any re-run on 2015-2026 beyond the paired comparison in step 3.
