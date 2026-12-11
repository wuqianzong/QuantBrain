# P1/P2 Conditional Same-Direction Add-On Strategy Specification: `Cond_ADX_Max2_StrictChild (1000 + 500)`

- **Date**: 2026-12-11
- **Status**: Implemented in runtime & trading console (schema v8); enabled on Demo (`EUR_USD` & `USD_JPY` P1/P2), off by default on Live
- **Applies To**: `RuleBasedTrendEntries` (Profile 1 long `73834` / Profile 2 short `63834`) and `UptrendExitFamily` / `DowntrendExitFamily` on `EUR_USD` and `USD_JPY`
- **Production Config Base**: `config/p1p2_pairs.production.json`
- **Verification Scripts & Artifacts**:
  - Backtest engine: `research/oanda_rule_based/verify_cond_adx_max2.py`
  - Institutional quant audit: `research/oanda_rule_based/quant_audit_cond_adx_max2.py`
  - Verified summary: `artifacts/oanda_rule_based/verify_cond_adx_max2_child/summary.json`

---

## 1. Summary & Design Rationale

Original P1/P2 production enforces a single-position-at-a-time constraint (`1,000 units`), skipping ~48% of subsequent signals while a trade is open. Independent verification showed that:
1. Same-direction blocked signals during strong trends (`H4 ADX(14) >= 24.3–25.0`) carry positive expectancy, whereas opposite-direction blocked signals (`16.7%` WR) and low-ADX blocked signals are unprofitable.
2. Allowing a `500-unit` add-on (`Slot 2`) to outlive `Slot 1` (the original `Cond_ADX_Max2` draft) degrades both pairs: orphaned `Slot 2` positions have negative net expectancy after `Slot 1` exits (`-$6.30` across 23 cases) and block fresh `1,000-unit` opposite-direction `Slot 1` entries (`-$22.77` opportunity cost).
3. Enforcing a **Strict-Child Slot 2** lifecycle makes `Slot 1` **100% invariant** to the true 1-slot production baseline while improving net profit, drawdown, Calmar, and statistical significance on both `EUR_USD` and `USD_JPY`.

**Recommended Configuration**: **`Cond_ADX_Max2_StrictChild (1000 + 500)` with `H4 ADX(14) >= 25.0`** (clean round threshold; `24.3` is also documented below for reference).

---

## 2. Exact Strategy Specification

### 2.1 Slot 1 (Primary Position — Unchanged)
- **Entry rules**: 100% identical to production `RuleBasedTrendEntries` (no ADX gate added).
- **Size**: `1,000 units` (`profile_1_units` / `profile_2_units` from `config/p1p2_pairs.production.json`).
- **Exit threshold scale**: Production values (`EUR_USD`: P1 `1.0`, P2 `1.0`; `USD_JPY`: P1 `0.75`, P2 `1.0`).
- **Exit engine**: Independent `UptrendExitFamily` (P1) / `DowntrendExitFamily` (P2).
- **Cooldown**: Tracked in `slot1_last_activity_h4[profile]`.

### 2.2 Slot 2 (Conditional Same-Direction Child Add-On)
Slot 2 may only be opened when **all** of the following hold:
1. **Active parent**: `Slot 1` is currently open (`has_slot1 == True`) and `Slot 2` is not open (`has_slot2 == False`).
2. **No pending order**: There is no resting `LIMIT` order (`pending is None`).
3. **Same direction only**: Evaluate only the profile matching `Slot 1.side` (P1 if `Slot 1` is `BUY`; P2 if `Slot 1` is `SELL`). Opposite-direction signals are ignored (never close `Slot 1`, never tighten `Slot 1` SL, never hedge).
4. **Trend-strength gate**: Latest completed `H4` candle satisfies `H4 ADX(14) >= 25.0` (i.e., `snapshots["H4"]["adx_main"][-1] >= 25.0`; `24.3` was the original research split).
5. **H4 bar frequency limit**: `slot2_last_activity_h4.get(profile) != current_h4`. Opening `Slot 1` sets **both** `slot1_last_activity_h4[profile]` and `slot2_last_activity_h4[profile]`, ensuring `Slot 2` cannot open on the same `H4` bar as `Slot 1`.
6. **Size & Exit Scale**:
   - Fixed at **`0.5×` of Slot 1** (`500 units`).
   - `exit_threshold_scale` **must be scaled by `0.5×`** to match the `500-unit` P&L scale:
     - `EUR_USD`: P1 = `0.50`, P2 = `0.50`
     - `USD_JPY`: P1 = `0.375`, P2 = `0.50`
7. **Independent trade parameters**: `Slot 2` records its own `entry_price`, `1.5 × H4 ATR(14)` initial stop-loss, initial take-profit, `entry_h4_index`, and `SellProfitTrack`, and runs `UptrendExitFamily` / `DowntrendExitFamily` independently while `Slot 1` is open.

### 2.3 Strict-Child Lifecycle Rules (Mandatory)
To guarantee `Slot 2` can never linger as an orphan or block `Slot 1`:
1. **Force-close on Slot 1 exit**: Whenever `Slot 1` closes for any reason (protective SL, TP, or immediate dynamic exit), immediately market-close any open `Slot 2` (reason: `parent_slot1_closed`).
2. **Cancel pending Slot 2 `LIMIT` on Slot 1 exit**: Whenever `Slot 1` closes while a `Slot 2` GTD `LIMIT` order (P2 short) is still pending, immediately cancel that pending order.
3. **Isolated cooldowns**: Opening or closing `Slot 2` updates **only** `slot2_last_activity_h4[profile]` and must **never** modify `slot1_last_activity_h4[profile]`.

---

## 3. Verified Backtest Results (`2015–2026`)

- **Data**: OANDA Practice completed bars (`EUR_USD` & `USD_JPY`, `2015-01-01`–`2025-12-31` IS; `2026-01-01`–`2026-11-02` OOS), `0.1 pip/side` slippage, stop-first intrabar tie-breaking, financing excluded.
- **Invariance Check**: Confirmed 100% trade-for-trade identity between `Slot 1` in all strict-child runs and the true 1-slot baseline (`458` `EUR_USD` trades, `321` `USD_JPY` trades).

| Portfolio / Variant | IS Trades · WR · PF | IS Net | Realized DD | Daily MTM DD | MTM Sharpe | MTM Calmar | Monthly Paired Test vs True Baseline | OOS (`2026`) Net / DD |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`EUR_USD` Baseline (`1000`)** | 432 · 35.9% · 1.36 | \$390.11 | \$82.46 | \$85.30 | 0.672 | 4.57 | — | \$18.32 / \$24.02 |
| `EUR_USD` Orig (`24.3`, linger) | 547 · 35.8% · 1.37 | \$460.95 | \$81.29 | \$88.44 | 0.692 | 5.21 | `t=1.707, p=0.0903` (Wilc `0.390`) | \$9.97 / \$29.25 |
| `EUR_USD` Strict-Child (`24.3`) | 548 · 37.0% · 1.39 | \$474.34 | \$81.29 | \$88.44 | 0.714 | 5.36 | `t=2.022, p=0.0452` (Wilc `0.268`) | \$10.50 / \$29.25 |
| **`EUR_USD` Strict-Child (`25.0`)** | 543 · 37.2% · 1.39 | **\$474.48** | **\$77.55** | **\$84.70** | **0.721** | **5.60** | **`t=2.065, p=0.0409`** (Wilc `0.263`) | \$10.50 / \$29.25 |
| | | | | | | | | |
| **`USD_JPY` Baseline (`1000`)** | 295 · 38.3% · 1.53 | \$344.88 | \$37.02 | \$38.89 | 0.784 | 8.94 | — | \$42.21 / \$9.97 |
| `USD_JPY` Orig (`24.3`, linger) | 383 · 38.9% · 1.54 | \$404.14 | \$47.57 | \$49.67 | 0.787 | 8.21 | `t=1.448, p=0.1501` (Wilc `0.059`) | \$35.90 / \$13.43 |
| `USD_JPY` Strict-Child (`24.3`) | 385 · 40.0% · 1.57 | **\$419.97** | \$43.78 | \$46.07 | **0.815** | 9.19 | `t=2.438, p=0.0161` (Wilc `0.027`) | \$35.90 / \$13.43 |
| **`USD_JPY` Strict-Child (`25.0`)** | 378 · 39.7% · 1.57 | \$412.12 | **\$42.32** | **\$44.61** | 0.805 | **9.32** | **`t=2.318, p=0.0220`** (Wilc **`0.036`**) | \$35.57 / \$12.64 |
| | | | | | | | | |
| **`COMBINED` Baseline (`1000`)** | 727 · 36.9% · 1.42 | \$734.99 | \$67.20 | \$72.28 | 1.009 | 10.20 | — | \$60.53 / \$27.47 |
| `COMBINED` Orig (`24.3`, linger) | 930 · 37.1% · 1.44 | \$865.09 | \$64.59 | \$73.54 | 1.024 | 11.81 | `t=2.241, p=0.0267` (Wilc `0.043`) | \$45.87 / \$35.41 |
| `COMBINED` Strict-Child (`24.3`) | 933 · 38.3% · 1.46 | **\$894.31** | \$64.59 | \$73.54 | 1.060 | 12.21 | `t=3.140, p=0.0021` (Wilc `0.016`) | \$46.40 / \$35.41 |
| **`COMBINED` Strict-Child (`25.0`)** | 921 · 38.2% · 1.46 | \$886.60 | **\$63.07** | **\$69.80** | **1.061** | **12.75** | **`t=3.125, p=0.0022`** (Wilc **`0.014`**) | \$46.07 / \$34.22 |

### Key Quantitative Properties (from Audit)
- **Economic nature**: `Slot 2` is strongly correlated with `Slot 1` (`r = 0.81–0.86`; `P(Slot 2 wins | Slot 1 loses) = 0%`). It acts as a **regime-conditional trend-pyramiding overlay** (~`1.13–1.16×` effective exposure/volatility) that improves MTM Calmar (`10.20 → 12.75`) and survives a `15×` Bonferroni multiple-testing adjustment on monthly excess PnL (`p_adj = 0.033 < 0.05`), while MTM Sharpe lift (`1.009 → 1.061`) is modest (Memmel `p = 0.31`).
- **Slippage & carry**: Resilient to `0.5 pip/side` slippage (average hold 44–84h); net financing/swap across long-heavy `EUR_USD` + `USD_JPY` add-ons is roughly neutral.

---

## 4. Production Implementation Checklist

1. **Config Schema Extension (`config/p1p2_pairs.production.json` & `rule_based_trend_presets.py`)**:
   Add optional per-pair add-on block (disabled by default for backward compatibility):
   ```json
   "addon": {
     "enabled": true,
     "max_positions": 2,
     "min_h4_adx": 25.0,
     "size_ratio": 0.5,
     "exit_scale_ratio": 0.5,
     "strict_child_close_with_parent": true,
     "cancel_pending_on_parent_close": true
   }
   ```
2. **State Persistence (`oanda_rule_based_state.*.json`)**:
   - Track `slot` (`1` or `2`) and `parent_trade_id` per open OANDA trade.
   - Maintain separate `slot1_last_activity_h4` and `slot2_last_activity_h4` maps.
   - On startup/reconciliation: if a `Slot 2` trade or pending `LIMIT` order exists on the broker while its `parent_trade_id` (`Slot 1`) is already closed (e.g., hit broker-side SL/TP between polls), immediately close the `Slot 2` trade / cancel the `Slot 2` pending order.
3. **Exit Engine Fix (`quantbrain/strategies/rule_based_trend_exits.py`)**:
   - Audit and fix `SellProfitTrack.discount()` (lines 148–159), which currently divides `(maximum_profit_units - raw_profit) / maximum_profit_units` (mixing `profit / threshold_scale` with raw `profit`). Normalize `profit / threshold_scale` consistently before enabling `exit_scale_ratio = 0.5` in live production.
4. **Broker Account Requirement**:
   - Requires an OANDA **v20 non-FIFO** account (trade-level independent SL/TP on concurrent same-direction trades). Do not enable on US FIFO accounts.
5. **Rollout & Risk Controls**:
   - Deploy in **shadow/demo mode** first with separate P&L attribution (`slot=1` vs `slot=2`).
   - Expect choppy-year drag (as observed in `2016` and `2026` OOS). Pre-register a review/kill-switch after `30–50` live `Slot 2` trades if realized `Slot 2` expectancy or MTM drawdown breaches tolerance.
