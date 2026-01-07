# 📘 Master Specification Document: AI-Enhanced Mean Reversion (Pilot)

**Project Code:** `AI_PILOT_MR_EURUSD`
**Primary Objective:** Build a reusable "AI Infrastructure" and apply it to improve the Win Rate of the "Profile 3" Mean Reversion Strategy on EURUSD H1.

---

### **1. Executive Summary**

* **Goal A (Infrastructure):** Create a strategy-agnostic ecosystem where MQL5 (Expert Advisors) and Python (Machine Learning) communicate seamlessly.
* **Goal B (Performance):** Use this infrastructure to filter false signals from the "Profile 3" logic, specifically for EURUSD H1, using a trained AI model.
* **Success Metric:**
* **Infrastructure:** Successful data logging to CSV and successful live inference via Python Bridge.
* **Strategy:** Improvement in Profit Factor or Win Rate vs. the hardcoded logic on Out-of-Sample data.



---

### **2. System Architecture**

The system follows a **Hybrid Logic** model:

1. **The Generator (MQL5):** The legacy "Profile 3" code finds *potential* setups based on strict rules (Bollinger Band touch + Close Reversal).
2. **The Brain (Python):** An ML model (XGBoost/Random Forest) analyzes the setup's *context* (Features) and outputs a probability score.
3. **The Executor (MQL5):** Receives the score. If `Score > Threshold`, it executes the trade.

#### **High-Level Diagram**

> `MQL5 EA` <==> `ZeroMQ Bridge` <==> `Python Server` <==> `AI Model File (.joblib/.json)`

---

### **3. Module Specifications**

#### **Module A: The Data Collector (`DataCollector.mqh`)**

* **Role:** The "Black Box" recorder. It is a shared library class.
* **Functionality:**
* **Input:** Accepts a list of Indicator Handles (RSI, Bollinger, ATR).
* **Mode 1 (Training):** Active during Backtests. It detects a signal, "looks ahead" to see the result (Win/Loss), and writes a row to `TrainingData.csv`.
* **Mode 2 (Inference):** Active during Live/Demo. It captures the same features but sends them to the Bridge instead of writing to a CSV.


* **Key Design:** It must handle the "Look Ahead" logic internally during backtests to label data automatically.

#### **Module B: The Python Bridge (`ZmqBridge.mqh` + `Server.py`)**

* **Role:** The communication pipe.
* **Technology:** **ZeroMQ (ZMQ)** (REQ-REP pattern).
* **Protocol:** JSON String.
* *Request:* `{"action": "PREDICT", "features": [70.5, 0.0023, 1.2, ...]}`
* *Response:* `{"confidence": 0.85, "verdict": "ACCEPT"}`


* **Latency Target:** < 50ms per request (negligible for H1 strategy).

#### **Module C: The AI Engine (`ModelTrainer.py`)**

* **Role:** The brain.
* **Model Type:** Gradient Boosting (XGBoost or LightGBM) or Random Forest.
* *Why:* Best for tabular data, handles non-linear relationships well, resistant to overfitting if tuned.


* **Input Features (The "Feature Vector"):**
1. **RSI State:** Value, Slope (Current - Previous), Delta from Neutral (50).
2. **Volatility:** Bandwidth % (Upper-Lower), Distance from Mean (Price vs SMA), ATR % of Price.
3. **Candle Physics:** Wick Ratios (Upper Wick / Body), Body Size relative to ATR.
4. **Time Context:** Hour of Day (0-23), Day of Week.


* **Target Label:** Binary Classification (1 = Hit TP, 0 = Hit SL).

---

### **4. The Workflow Process**

This project follows a cyclical Development Lifecycle:

#### **Phase 1: Data Harvesting (MQL5)**

1. Set `DataCollector` to **Training Mode**.
2. Run MQL5 Strategy Tester on EURUSD (H1) for Period: **Jan 2020 – Dec 2024**.
3. Output: `EURUSD_H1_TrainingData.csv` (~5,000+ labeled rows).

#### **Phase 2: Model Training (Python)**

1. Load CSV in Python (Pandas).
2. Pre-processing: Normalize/Scale features if necessary (though Trees handle raw data well).
3. **Training:** Train model on 2020–2023 data.
4. **Validation:** Test on 2024 data (Out-of-Sample).
5. **Export:** Save the trained model as `model_v1.joblib`.

#### **Phase 3: Live Execution (Production)**

1. Start `Server.py` (Loads `model_v1.joblib` and listens on ZMQ Port).
2. Start MQL5 EA on VPS.
3. **Loop:**
* EA finds Signal -> Sends Features to Python.
* Python predicts "72% Win Probability".
* EA checks: `if (Prob > 60%) { OpenTrade(); }`



---

### **5. Scientific & Rationality Checks (The "Why")**

* **Why Backtest for Data?**
* *Reason:* Ensures data integrity and perfect labeling. Real-time logging introduces lag and "unknown outcome" complexity.


* **Why Separate Python?**
* *Reason:* MT5's native math libraries are insufficient for modern ML. Python allows us to swap models (e.g., upgrade from XGBoost to a Transformer) without rewriting the EA.


* **Why H1?**
* *Reason:* High signal-to-noise ratio. M1/M5 is too random for a pilot project; D1 provides too few data points for training.


* **Why EURUSD?**
* *Reason:* Deepest liquidity ensures the "Mean Reversion" premise holds true (institutional correction). Lower liquidity pairs exhibit momentum drift that breaks this logic.



---

### **6. Future Scalability (The "Factory")**

* **Reusability:** The `DataCollector` and `ZmqBridge` are generic. For your next strategy (e.g., "Gold Trend Follower"), you simply:
1. Copy the Bridge/Collector files.
2. Change the input Features list.
3. Retrain the Python model.


* *Result:* **Zero infrastructure rebuilding required.**
