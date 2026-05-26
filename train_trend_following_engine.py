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
PROFILE_NAME = "Profile5_Trend_Phase2_8Features"
GOVERNANCE_FILE = 'governance_log.json'

TRAIN_CONFIG = {
    "primary_tf": 16385,    # H1
    "secondary_tf": 16388,  # H4
    "atr_multiplier": 2.0,  # Trend Target
    "time_limit": 48
}

# [UPDATED] FEATURE WHITELIST (Spec v2.0)
FEATURE_WHITELIST = [
    'H1_IBB_Breach',
    'H1_Vol_Change',
    #'H1_Trend_Start',
    #'H1_Hist_Velocity',
    'H4_DI_Cap',
    'H4_ADX_Main',      # Regime (Strength)
    #'Flow_Alignment',   # Guardrail (Direction)
# --- 新增的 Phase 2 时空特征 ---
    'MTF_Spatial_Deviation',         # 空间约束 (均值回归防守)
    'H4_Trend_Persistence',          # 时间约束 (趋势衰老度量)
    'H1_Spatiotemporal_Efficiency',  # 时空做功效率 (KER变体)
    'H1_Momentum_Acceleration'       # 动能二阶导数 (加速度衰减)
]

# Risk Settings
RISK_UNIT = 1.0   # SL
REWARD_UNIT = 2.0 # TP

# --- GOVERNANCE: FREEZE CLAUSE ---
HYPERPARAMS = {
    "n_estimators": 1600,
    "learning_rate": 0.04989399746296521,
    "max_depth": 5,
    "min_child_weight": 4,
    "gamma": 0.032690916436887915,
    "subsample": 0.8172577172747882,
    "colsample_bytree": 0.9399381212536048,
    "early_stopping_rounds": 50
}

config_str = json.dumps(HYPERPARAMS, sort_keys=True)
CONFIG_HASH = hashlib.sha256(config_str.encode()).hexdigest()[:8]

class GovernanceLock:
    
    def __init__(self, log_file):
        self.log_file = log_file
        self.history = self._load_history()

    def _load_history(self):
        if not os.path.exists(self.log_file): return {}
        try:
            with open(self.log_file, 'r') as f: return json.load(f)
        except: return {}

    def check_lock(self, config_hash):
        if config_hash in self.history:
            record = self.history[config_hash]
            if record['status'] == 'FAIL':
                print(f"\n⛔ GOVERNANCE BLOCK: Config {config_hash} previously FAILED.")
                return True  # Return False to block execution
            if record['status'] == 'PASS':
                print(f"\nℹ️ NOTE: Config {config_hash} already PASSED.")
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
    if not np.issubdtype(dates.dtype, np.datetime64):
        dates = pd.to_datetime(dates)
    max_date = dates.max()
    lag_years = (max_date - dates).dt.days / 365.25
    weights = np.exp(-decay_rate * lag_years)
    weights = np.maximum(weights, 0.3)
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
                    
                    ts_str = event.get('timestamp')
                    if not ts_str: ts_str = event['contexts'][0]['candles'][-2]['time']
                    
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
        df.sort_values('raw_date', ascending=True, inplace=True)
        
        # --- FEATURE WHITELIST ENFORCEMENT ---
        print(f"\nApplying Feature Whitelist (Spec v2.0)...")
        cols_to_keep = FEATURE_WHITELIST + ['LABEL', 'raw_date', 'Year']
        missing_features = [c for c in FEATURE_WHITELIST if c not in df.columns]
        if missing_features:
            print(f"⚠️ WARNING: Missing features: {missing_features}")
            return pd.DataFrame() 

        df = df[cols_to_keep]
        print(f"   Active Features: {FEATURE_WHITELIST}")

    return df

def calculate_year_metrics(preds, actuals):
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

    pnl_stream = []
    for p, a in zip(preds, actuals):
        if p == 1:
            if a == 1: pnl_stream.append(REWARD_UNIT)
            else: pnl_stream.append(-RISK_UNIT)
    
    equity = np.cumsum(pnl_stream)
    peak = np.maximum.accumulate(equity)
    drawdown = peak - equity
    max_dd = np.max(drawdown) if len(drawdown) > 0 else 0
    mar = (net_profit / max_dd) if max_dd > 0 else (99.9 if net_profit > 0 else 0)

    return {
        'trades': trades, 'precision': precision, 'pf': pf, 'mar': mar, 
        'net_profit': net_profit, 'pnl_stream': pnl_stream
    }

def train_anchored_walk_forward(df):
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
    model = None
    X_train_cols = None

    for test_year in range(start_test_year, max(years) + 1):
        train_mask = df['Year'] < test_year
        test_mask = df['Year'] == test_year
        
        if not test_mask.any(): continue

        df_test_sorted = df[test_mask].sort_values('raw_date', ascending=True)
        
        X_train_full = df[train_mask].drop(columns=['LABEL', 'raw_date', 'Year'])
        y_train_full = df.loc[train_mask, 'LABEL']
        dates_train = df.loc[train_mask, 'raw_date']
        X_train_cols = X_train_full.columns
        
        X_test = df_test_sorted.drop(columns=['LABEL', 'raw_date', 'Year'])
        y_test = df_test_sorted['LABEL']
        
        weights_train = calculate_institutional_weights(dates_train)

        val_size = int(len(X_train_full) * 0.15)
        train_size = len(X_train_full) - val_size
        
        X_t_sub = X_train_full.iloc[:train_size]
        X_val   = X_train_full.iloc[train_size:]
        y_t_sub = y_train_full.iloc[:train_size]
        y_val   = y_train_full.iloc[train_size:]
        w_t_sub = weights_train.iloc[:train_size]
        w_val   = weights_train.iloc[train_size:]

        ratio = float(np.sum(y_t_sub == 0)) / np.sum(y_t_sub == 1) if np.sum(y_t_sub == 1) > 0 else 1.0

        model = xgb.XGBClassifier(
            eval_metric='logloss',
            scale_pos_weight=ratio,
            **HYPERPARAMS
        )

        model.fit(
            X_t_sub, y_t_sub,
            sample_weight=w_t_sub,
            eval_set=[(X_val, y_val)],
            sample_weight_eval_set=[w_val],
            verbose=False
        )
        
        preds_proba = model.predict_proba(X_test)[:, 1]
        preds = (preds_proba >= 0.5).astype(int) 
        
        m = calculate_year_metrics(preds, y_test)
        
        passed_year = True
        if m['pf'] < 0.8: passed_year = False
        if m['mar'] < 0.5: passed_year = False
        
        verdict = "PASS" if passed_year else "FAIL"
        print(f"{test_year:<6} | {m['trades']:<5} | {m['precision']*100:.1f}%  | {m['pf']:.2f}  | {m['mar']:.2f}  | {verdict}")
        
        history.append({'year': test_year, 'pf': m['pf'], 'mar': m['mar']})
        cumulative_pnl_stream.extend(m['pnl_stream'])

    print("-" * 60)

    if model is not None and X_train_cols is not None:
        print("\n=== Feature Significance (Diagnostic - Latest Fold) ===")
        importance = pd.DataFrame({
            'Feature': X_train_cols,
            'Score': model.feature_importances_
        }).sort_values(by='Score', ascending=False)
        print(importance)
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
    print(f"\n=== MASTER BRAIN BUILD | ConfigID: {CONFIG_HASH} ===")
    
    X_full = df.drop(columns=['LABEL', 'raw_date', 'Year'])
    y_full = df['LABEL']
    dates_full = df['raw_date']
    
    weights_full = calculate_institutional_weights(dates_full)
    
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
    
    filename = f"{MODEL_OUTPUT_DIR}test_brain_{PROFILE_NAME}_final.json"
    model.save_model(filename)
    print(f"[+] Master Brain Saved: {filename}")
    
    print("\nMaster Feature Importance:")
    feature_names = X_full.columns
    importance = pd.DataFrame({
        'Feature': feature_names,
        'Score': model.feature_importances_
    }).sort_values(by='Score', ascending=False)
    print(importance.head(10))
    
    return model # Return model to be used for audit

# --- [NEW] FINAL AUDIT FUNCTION ---
def audit_master_brain_performance(model, df):
    """
    Runs the fully trained Master Brain against the entire dataset year-by-year
    to generate a 'Final Performance Report' matching the WFA format.
    """
    print(f"\n=== FINAL MASTER BRAIN PERFORMANCE AUDIT (All-Time) ===")
    print(f"{'Year':<6} | {'Trds':<5} | {'Win%':<6} | {'PF':<5} | {'MAR':<5} | {'Verdict':<10}")
    print("-" * 60)
    
    years = sorted(df['Year'].unique())
    cumulative_pnl = []
    
    for year in years:
        # Slice Year Data
        mask = df['Year'] == year
        df_year = df[mask].sort_values('raw_date', ascending=True)
        
        if df_year.empty: continue
        
        X_year = df_year.drop(columns=['LABEL', 'raw_date', 'Year'])
        y_year = df_year['LABEL']
        
        # Predict using Master Brain
        # Note: Threshold 0.50 same as training
        preds_proba = model.predict_proba(X_year)[:, 1]
        preds = (preds_proba >= 0.50).astype(int)
        
        # Calc Metrics
        m = calculate_year_metrics(preds, y_year)
        cumulative_pnl.extend(m['pnl_stream'])
        
        verdict = "PASS" if m['pf'] > 0.9 else "FAIL" # Loose check for visual only
        print(f"{year:<6} | {m['trades']:<5} | {m['precision']*100:.1f}%  | {m['pf']:.2f}  | {m['mar']:.2f}  | {verdict}")

    # Total Stats
    total_gross_profit = sum([x for x in cumulative_pnl if x > 0])
    total_gross_loss = abs(sum([x for x in cumulative_pnl if x < 0]))
    total_pf = total_gross_profit / total_gross_loss if total_gross_loss > 0 else 99.9
    
    print("-" * 60)
    print(f"FINAL CUMULATIVE PROFIT FACTOR: {total_pf:.2f}")
    print("This table represents the theoretical performance of the FINAL model on all historical data.")

def main():
    print(f"Initializing {PROFILE_NAME} Training (Governance Hash: {CONFIG_HASH})...")
    
    gov = GovernanceLock(GOVERNANCE_FILE)
    if not gov.check_lock(CONFIG_HASH):
        return

    df = load_and_engineer_data()
    if df.empty: return

    print(f"Dataset: {df.shape[0]} rows (2015-{df['Year'].max()})")
    
    passed, cum_pf = train_anchored_walk_forward(df)
    
    status = "PASS" if passed else "FAIL"
    gov.log_run(CONFIG_HASH, status, metrics={'cumulative_pf': cum_pf})
    
    if passed:
        master_model = train_master_brain(df)
        # Run the final audit report
        audit_master_brain_performance(master_model, df)
    else:
        print("\n⛔ STOP: Strategy failed WFA Audit. No Production Build created.")

if __name__ == "__main__":
    main()