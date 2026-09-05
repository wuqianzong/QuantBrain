import json
import pandas as pd
import numpy as np
import xgboost as xgb
import hashlib
import os
from datetime import datetime
from strategies.trend_following_engine import TrendFollowingEngine

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data_P5.jsonl'
MODEL_OUTPUT_DIR = 'models/'
PROFILE_NAME = "Profile5_Trend"
GOVERNANCE_FILE = 'governance_log.json'

# MUST match the intended Live Config
TRAIN_CONFIG = {
    "primary_tf": 16385,    # H1
    "secondary_tf": 16388,  # H4
    "atr_multiplier": 2.0,  # Trend Target
    "time_limit": 48
}

# Risk Settings for Metrics (Profile 5 - Trend)
# Protocol v3.5: Metrics must reflect the specific profile's R:R
RISK_UNIT = 1.0   # SL
REWARD_UNIT = 2.0 # TP

# --- GOVERNANCE: FREEZE CLAUSE ---
# Protocol v3.5: Fixed Hyperparameters to prevent overfitting
HYPERPARAMS = {
    "n_estimators": 1200,
    "learning_rate": 0.015,      # Slow learning
    "max_depth": 4,             # Rigid logic (Anti-Overfit)
    "min_child_weight": 3,      # 5+ trades per rule
    "gamma": 0.03,               # Noise Gate
    "subsample": 0.75,
    "colsample_bytree": 0.75,
    "early_stopping_rounds": 50
}


# Deterministic Hash for Governance
config_str = json.dumps(HYPERPARAMS, sort_keys=True)
CONFIG_HASH = hashlib.sha256(config_str.encode()).hexdigest()[:8]

class GovernanceLock:
    """
    Protocol v3.5: Prevents 'p-hacking' by logging every run.
    If a Config Hash fails, it is permanently burned.
    """
    def __init__(self, log_file):
        self.log_file = log_file
        self.history = self._load_history()

    def _load_history(self):
        if not os.path.exists(self.log_file):
            return {}
        try:
            with open(self.log_file, 'r') as f:
                return json.load(f)
        except:
            return {}

    def check_lock(self, config_hash):
        if config_hash in self.history:
            record = self.history[config_hash]
            if record['status'] == 'FAIL':
                print(f"\n⛔ GOVERNANCE BLOCK: Config {config_hash} previously FAILED.")
                print("   Protocol v3.5 prohibits retrying failed configurations on the same data.")
                print(f"   Run Date: {record['date']}")
                return False
            if record['status'] == 'PASS':
                print(f"\nℹ️ NOTE: Config {config_hash} already PASSED on {record['date']}.")
                return True
        return True

    def log_run(self, config_hash, status, metrics=None):
        self.history[config_hash] = {
            'date': datetime.now().isoformat(),
            'status': status,
            'metrics': metrics or {}
        }
        with open(self.log_file, 'w') as f:
            json.dump(self.history, f, indent=4)

def calculate_institutional_weights(dates, decay_rate=0.15):
    """
    Calculates sample weights using continuous exponential decay.
    Protocol v3.5 Requirement: Normalized to mean=1.0.
    """
    if not np.issubdtype(dates.dtype, np.datetime64):
        dates = pd.to_datetime(dates)
        
    # 1. Find the "Present"
    max_date = dates.max()
    
    # 2. Calculate lag in fractional years
    lag_years = (max_date - dates).dt.days / 365.25
    
    # 3. Apply Exponential Decay
    weights = np.exp(-decay_rate * lag_years)
    
    # 4. Apply Floor
    weights = np.maximum(weights, 0.3)
    
    # 5. Normalize (Protocol v3.5 Audit Requirement)
    weights = weights / np.mean(weights)
    
    return weights

def load_and_engineer_data():
    engine = TrendFollowingEngine(config=TRAIN_CONFIG)
    data = []
    
    print(f"Loading data from {FILE_PATH}...")
    try:
        with open(FILE_PATH, 'r') as f:
            for line in f:
                try:
                    event = json.loads(line)
                    result = engine.extract_features(event)
                    if not result: continue
                    
                    features, direction, entry_price, atr = result
                    features['LABEL'] = engine.generate_label(event, direction, entry_price, atr)
                    
                    # Capture Timestamp
                    ts_str = event.get('timestamp')
                    if not ts_str:
                         ts_str = event['contexts'][0]['candles'][-2]['time']
                    
                    features['raw_date'] = ts_str
                    data.append(features)
                except (json.JSONDecodeError, IndexError, KeyError):
                    continue
    except FileNotFoundError:
        print(f"Error: {FILE_PATH} not found.")
        return pd.DataFrame()

    df = pd.DataFrame(data)
    if not df.empty:
        df.dropna(inplace=True)
        df['raw_date'] = pd.to_datetime(df['raw_date'])
        df['Year'] = df['raw_date'].dt.year
        # Initial sort (WFA will enforce strict sort per fold)
        df.sort_values('raw_date', ascending=True, inplace=True)
    return df

def calculate_year_metrics(preds, actuals):
    """
    Calculates PF, Win%, and MAR for a specific year.
    CRITICAL: Inputs must be chronologically ordered for MAR to be valid.
    Uses Trend-Specific R:R (2.0 : 1.0).
    """
    tp = np.sum((preds == 1) & (actuals == 1))
    fp = np.sum((preds == 1) & (actuals == 0))
    trades = tp + fp
    
    if trades == 0:
        return {'trades': 0, 'precision': 0, 'pf': 0, 'mar': 0, 'net_profit': 0, 'pnl_stream': []}

    precision = tp / trades
    
    gross_profit = tp * REWARD_UNIT
    gross_loss = fp * RISK_UNIT
    net_profit = gross_profit - gross_loss
    pf = gross_profit / gross_loss if gross_loss > 0 else 99.9

    # MAR Calculation (Chronological Equity Curve)
    # Protocol v3.5: Must use chronological PnL stream
    pnl_stream = []
    for p, a in zip(preds, actuals):
        if p == 1:
            if a == 1: pnl_stream.append(REWARD_UNIT)
            else: pnl_stream.append(-RISK_UNIT)
    
    equity = np.cumsum(pnl_stream)
    peak = np.maximum.accumulate(equity)
    drawdown = peak - equity
    max_dd = np.max(drawdown) if len(drawdown) > 0 else 0
    
    # Avoid division by zero
    mar = (net_profit / max_dd) if max_dd > 0 else (99.9 if net_profit > 0 else 0)

    return {
        'trades': trades,
        'precision': precision,
        'pf': pf,
        'mar': mar,
        'net_profit': net_profit,
        'pnl_stream': pnl_stream
    }

def train_anchored_walk_forward(df):
    """
    Protocol v3.5: Anchored WFA with Strict Rubric & MAR Chronology
    """
    years = sorted(df['Year'].unique())
    start_test_year = 2021
    
    if max(years) < start_test_year:
        print("Error: Not enough data for Walk-Forward.")
        return False, 0

    print(f"\n=== ANCHORED WFA (Profile 5 - Trend) | ConfigID: {CONFIG_HASH} ===")
    print(f"{'Year':<6} | {'Trds':<5} | {'Win%':<6} | {'PF':<5} | {'MAR':<5} | {'Verdict':<10}")
    print("-" * 60)

    history = []
    cumulative_pnl_stream = []

    for test_year in range(start_test_year, max(years) + 1):
        # 1. Slice Data
        train_mask = df['Year'] < test_year
        test_mask = df['Year'] == test_year
        
        if not test_mask.any(): continue

        # --- AUDIT FIX: STRICT SORTING ---
        # Explicitly sort Test Data by Date to ensure MAR is valid
        df_test_sorted = df[test_mask].sort_values('raw_date', ascending=True)
        
        X_train_full = df[train_mask].drop(columns=['LABEL', 'raw_date', 'Year'])
        y_train_full = df.loc[train_mask, 'LABEL']
        dates_train = df.loc[train_mask, 'raw_date']
        
        X_test = df_test_sorted.drop(columns=['LABEL', 'raw_date', 'Year'])
        y_test = df_test_sorted['LABEL'] # Guaranteed chronological
        
        # 2. Institutional Weighting (Normalized) - TRAIN ONLY
        weights_train = calculate_institutional_weights(dates_train)

        # 3. Manual Validation Slice (Last 15% of Train)
        val_size = int(len(X_train_full) * 0.15)
        train_size = len(X_train_full) - val_size
        
        X_t_sub = X_train_full.iloc[:train_size]
        X_val   = X_train_full.iloc[train_size:]
        y_t_sub = y_train_full.iloc[:train_size]
        y_val   = y_train_full.iloc[train_size:]
        w_t_sub = weights_train.iloc[:train_size]
        w_val   = weights_train.iloc[train_size:]

        # Check Balance
        ratio = float(np.sum(y_t_sub == 0)) / np.sum(y_t_sub == 1) if np.sum(y_t_sub == 1) > 0 else 1.0

        # 4. Train XGBoost (Weighted Noise Gate)
        model = xgb.XGBClassifier(
            eval_metric='logloss',
            scale_pos_weight=ratio,
            **HYPERPARAMS
        )

        model.fit(
            X_t_sub, y_t_sub,
            sample_weight=w_t_sub,
            eval_set=[(X_val, y_val)],
            sample_weight_eval_set=[w_val], # Audit Req: Weighted Eval
            verbose=False
        )
        
        # 5. Predict on Test Year (UNWEIGHTED)
        # Audit Assertion: No weights passed to predict. Raw outcome only.
        preds_proba = model.predict_proba(X_test)[:, 1]
        
        # Neutral threshold; let scale_pos_weight handle bias
        preds = (preds_proba >= 0.50).astype(int) 
        
        # 6. Calc Metrics
        m = calculate_year_metrics(preds, y_test)
        
        # Rubric Checks
        passed_year = True
        if m['pf'] < 0.8: passed_year = False # Catastrophe
        if m['mar'] < 0.5: passed_year = False # Tail Risk
        
        verdict = "PASS" if passed_year else "FAIL"
        print(f"{test_year:<6} | {m['trades']:<5} | {m['precision']*100:.1f}%  | {m['pf']:.2f}  | {m['mar']:.2f}  | {verdict}")
        
        history.append({'year': test_year, 'pf': m['pf'], 'mar': m['mar']})
        cumulative_pnl_stream.extend(m['pnl_stream'])

    # --- FINAL AUTHORIZATION RUBRIC ---
    print("-" * 60)
    
    catastrophes = [h['year'] for h in history if h['pf'] < 0.8]
    if catastrophes:
        print(f"❌ FAIL: Catastrophe in {catastrophes}")
        return False, 0.0

    consecutive_bad = 0
    for h in history:
        if h['pf'] < 1.0: consecutive_bad += 1
        else: consecutive_bad = 0
        if consecutive_bad >= 3:
            print("❌ FAIL: Stagnation (3+ years < 1.0 PF)")
            return False, 0.0

    low_mar = [h['year'] for h in history if h['mar'] < 0.5]
    if low_mar:
        print(f"❌ FAIL: Tail Risk (MAR < 0.5) in {low_mar}")
        return False, 0.0

    total_gross_profit = sum([x for x in cumulative_pnl_stream if x > 0])
    total_gross_loss = abs(sum([x for x in cumulative_pnl_stream if x < 0]))
    cum_pf = total_gross_profit / total_gross_loss if total_gross_loss > 0 else 99.9
    
    print(f"Cumulative PF: {cum_pf:.2f}")
    
    if cum_pf < 1.15:
        print("❌ FAIL: Cumulative PF < 1.15")
        return False, cum_pf
    elif cum_pf < 1.25:
        print("⚠️ WARNING: Marginal Pass (PF < 1.25)")
        return True, cum_pf
    
    print("✅ PASS: Strategy Authorized for Production Build.")
    return True, cum_pf

def train_master_brain(df):
    """ Protocol v3.5: Master Brain Build """
    print(f"\n=== MASTER BRAIN BUILD | ConfigID: {CONFIG_HASH} ===")
    
    X_full = df.drop(columns=['LABEL', 'raw_date', 'Year'])
    y_full = df['LABEL']
    dates_full = df['raw_date']
    
    weights_full = calculate_institutional_weights(dates_full)
    
    # 85/15 Split on Full History
    val_size = int(len(X_full) * 0.15)
    train_size = len(X_full) - val_size
    
    X_t = X_full.iloc[:train_size]
    X_v = X_full.iloc[train_size:]
    y_t = y_full.iloc[:train_size]
    y_v = y_full.iloc[train_size:]
    w_t = weights_full.iloc[:train_size]
    w_v = weights_full.iloc[train_size:]
    
    ratio = float(np.sum(y_t == 0)) / np.sum(y_t == 1) if np.sum(y_t == 1) > 0 else 1.0
    
    print(f"Training on {len(X_t)} samples, Validating on {len(X_v)}...")
    
    model = xgb.XGBClassifier(
        eval_metric='logloss',
        scale_pos_weight=ratio,
        **HYPERPARAMS
    )
    
    model.fit(
        X_t, y_t,
        sample_weight=w_t,
        eval_set=[(X_v, y_v)],
        sample_weight_eval_set=[w_v],
        verbose=False
    )
    
    filename = f"{MODEL_OUTPUT_DIR}prod_brain_{PROFILE_NAME}_final.json"
    model.save_model(filename)
    print(f"[+] Master Brain Saved: {filename}")
    
    print("\nMaster Feature Importance:")
    feature_names = X_full.columns
    importance = pd.DataFrame({
        'Feature': feature_names,
        'Score': model.feature_importances_
    }).sort_values(by='Score', ascending=False)
    print(importance.head(10))

def main():
    print(f"Initializing {PROFILE_NAME} Training (Governance Hash: {CONFIG_HASH})...")
    
    # 1. Governance Check
    gov = GovernanceLock(GOVERNANCE_FILE)
    if not gov.check_lock(CONFIG_HASH):
        return

    # 2. Load Data
    df = load_and_engineer_data()
    if df.empty: return

    print(f"Dataset: {df.shape[0]} rows (2015-{df['Year'].max()})")
    
    # 3. Anchored WFA
    passed, cum_pf = train_anchored_walk_forward(df)
    
    # 4. Log Governance Result
    status = "PASS" if passed else "FAIL"
    gov.log_run(CONFIG_HASH, status, metrics={'cumulative_pf': cum_pf})
    
    # 5. Production Build (Conditional)
    if passed:
        train_master_brain(df)
    else:
        print("\n⛔ STOP: Strategy failed WFA Audit. No Production Build created.")

if __name__ == "__main__":
    main()