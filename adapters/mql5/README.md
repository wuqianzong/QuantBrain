# Historical ForexEA “Elite Squad” Design Record

> **Historical document — not current deployment guidance.** This file
> describes an earlier multi-strategy portfolio and preserves its original
> claims for reference. The current migration focuses on the QuantBrain-assisted
> Profile 5; other strategies are retained but are not assumed active. Use
> `adapters/mql5/INTEGRATION.md` and the repository `docs/` directory for the
> current architecture, safety rules, and deployment status.

## 1. Project Overview

**Code Name:** Elite Squad (v5.0)
**Role:** Automated Multi-Strategy Portfolio
**Target Asset:** EURUSD
**Timeframe:** H4 (Primary Heartbeat)
**Core Logic:** Uncorrelated Strategy Stacking (Trend + Mean Reversion + Breakout)

This repository hosts the source code for **ForexEA v5.0**, a quantitative trading engine engineered for high-efficiency capital growth on retail Forex accounts.

**The Philosophy:**
Unlike traditional single-logic EAs, v5.0 operates as a specialized team. It runs **four distinct, uncorrelated strategies** simultaneously, each protected by a mathematical "Hybrid Guard" to manage volatility without suppressing alpha.

---

## 2. Performance Metrics (Backtest 2020-2025)

*Based on "Golden Master" Validation `P1235.GOLD.001*`

| Metric | Result | Notes |
| --- | --- | --- |
| **Net Profit** | **+269%** | On $300 Start ($808 Profit) |
| **Sharpe Ratio** | **2.39** | Elite Efficiency |
| **Profit Factor** | **1.44** | Robust edge |
| **Max Drawdown** | **25.4%** | Aligned with Aggressive Growth targets |
| **Total Trades** | **1,022** | Statistically significant sample |
| **Correlation** | **~0.0** | Strategies are mathematically distinct |

> **Regime Warning:** Performance is non-linear. The system thrives in trending/volatile markets (e.g., 2022-2025) but may experience stagnation periods (6-12 months) during low-volatility chop.

---

## 3. Portfolio Architecture

The historical engine was described as **4 Active Profiles** and a **Global
Governor**. This is not the current active-strategy declaration.

### Historically Active Profiles (The "Elite Squad")

#### **Profile 1 & 2: The Core (Trend)**

* **Role:** The Heavy Lifters.
* **Logic:** Captures major directional moves using H4/Daily trend filters.
* **Risk:** Standard Dynamic Risk (~2.0%).

#### **Profile 3: The Sniper (Inverter)**

* **Role:** Counter-Trend / Mean Reversion.
* **Logic:** Identifies overextended moves (RSI/Bollinger extremes) and bets on the snap-back.
* **Safety:** Hardcoded **1.75% Risk** with a **600 Point (60 Pip)** Volatility Ceiling.
* **Status:** **Stabilized.** (Prevents holding through trend crashes).

#### **Profile 5: The Scout (Hybrid)**

* **Role:** Breakout / Reversal Hybrid.
* **Logic:** "Wild Horse" logic that catches early momentum shifts.
* **Safety:** Hardcoded **1.50% Risk** with a **500 Point (50 Pip)** Volatility Ceiling.
* **Status:** **Stabilized.** (Aggressive entry, strict exit).

### Terminated Profiles

* **Profile 4 (The Helper):** **REMOVED.**
* *Reason:* **Spread Sensitivity Drift.** Analysis proved P4 relied on a tiny R:R window (0.6-0.7) that failed when spreads widened by just 0.5 pips. Deemed too fragile for production.



---

## 4. The "Hybrid Guard" System

v5.0 implements a dual-layer risk management system:

1. **Internal Guards (Component Level):**
* P3 and P5 have specific **"Volatility Ceilings"** (500/600 points). If a trade setup requires a Stop Loss wider than this ceiling, the trade is **rejected** pre-entry. This prevents "Fat Tail" losses.


2. **Global Governor (Portfolio Level):**
* **Global Risk Cap:** **15%**.
* *Function:* Acts as a "Circuit Breaker."
* *Logic:* It is set high enough to allow the "Royal Flush" (all 4 strategies trading at once, requiring ~10.3% risk) but low enough to stop catastrophic software errors (e.g., infinite loops).



---

## 5. Operational Requirements

**CRITICAL:** Do not deploy this EA without meeting these physical constraints.

* **Account Type:** **Raw / ECN ONLY.**
* *Why:* Spreads > 1.5 pips will erode ~15% of annual profit and trigger premature stops on P3/P5.


* **Minimum Deposit:** **$300 USD.**
* *Why:* Below $300, the 1.5% risk calculation for P5 forces lot sizes below 0.01, causing the strategy to fail silently.


* **Leverage:** **1:100+**
* *Why:* Required to maintain free margin when 4 positions are open simultaneously.



---

## 6. Installation & Setup

1. **Compile:** Open `ForexEA.mq5` in MetaEditor and compile.
2. **Deploy:** Attach to **EURUSD H4** chart.
3. **Configure Inputs:**
* `inp_GlobalRiskPercent`: **0.15** (Do not lower this on small accounts).
* `inp_P3_MaxRiskPoints`: **600**.
* `inp_P5_MaxRiskPoints`: **500**.


4. **Verify:** Ensure Account Balance > $300 and AutoTrading is enabled.

---

## 7. Disclaimer

**Trading Forex involves substantial risk.**
The past performance (Sharpe 2.39) is based on historical backtesting and does not guarantee future results. The "Elite Squad" is an aggressive growth tool (25% Drawdown target) and is **not suitable for capital preservation** or risk-averse funds. Use at your own risk.
