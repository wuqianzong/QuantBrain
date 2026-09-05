import json
import pandas as pd
import numpy as np
import xgboost as xgb
import hashlib
from strategies.breakout_engine import BreakoutEngine

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data.jsonl'
MODEL_OUTPUT_DIR = 'models/'
PROFILE_NAME = "Profile6_Breakout"

# MUST match the intended Live Config
TRAIN_CONFIG = {
    "primary_tf": 16385,    # H1
    "secondary_tf": 16388,  # H4
    "atr_multiplier": 1.0,
    "time_limit": 12
}

# Risk Settings for Metrics (Profile 6)
RISK_UNIT = 0.75  # SL
REWARD_UNIT = 1.0 # TP

# --- GOVERNANCE: FREEZE CLAUSE ---
# Hashed config to prevent p-hacking
HYPERPARAMS = {
    "n_estimators": 1000,
    "learning_rate": 0.01,
    "max_depth": 3,
    "min_child_weight": 5,
    "gamma": 0.2,
    "subsample": 0.7,
    "colsample_bytree": 0.7,
    "early_stopping_rounds": 50
}
config_str = json.dumps(HYPERPARAMS, sort_keys=True)
CONFIG_HASH = hashlib.sha256(config_str.encode()).hexdigest()[:8]

def calculate_institutional_weights(dates, decay_rate=0.15):
    """
    Calculates sample weights using continuous exponential decay.
    Protocol v3.5 Requirement: Normalized to mean=1.0.
    """
    if not np.issubdtype(dates.dtype, np.datetime64):
        dates = pd.to_datetime(dates)
        
    max_date = dates.max()
    lag_years = (max_date - dates).dt.days / 365.25
    weights = np.exp(-decay_rate * lag_years)
    weights = np.maximum(weights, 0.3)
    weights = weights / np.mean(weights)
    
    return weights

def load_and_engineer_data():
    engine = BreakoutEngine(config=TRAIN_CONFIG)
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
        df.sort_values('raw_date', ascending=True, inplace=True)
    return df

def calculate_year_metrics(preds, actuals):
    """
    Calculates PF, Win%, and MAR for a specific year.
    CRITICAL: Inputs must be chronologically ordered.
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
        'trades': trades,
        'precision': precision,
        'pf': pf,
        'mar': mar,
        'net_profit': net_profit,
        'pnl_stream': pnl_stream
    }

def train_anchored_walk_forward(df):
    """
    Protocol v3.5: Anchored WFA
    """
    years = sorted(df['Year'].unique())
    start_test_year = 2021 
    
    if max(years) < start_test_year:
        print("Error: Not enough data for Walk-Forward.")
        return False

    print(f"\n=== ANCHORED WFA (Protocol v3.5) | ConfigID: {CONFIG_HASH} ===")
    print(f"{'Year':<6} | {'Trds':<5} | {'Win%':<6} | {'PF':<5} | {'MAR':<5} | {'Verdict':<10}")
    print("-" * 60)

    history = []
    cumulative_pnl_stream = []

    for test_year in range(start_test_year, max(years) + 1):
        # 1. Slice Data
        train_mask = df['Year'] < test_year
        test_mask = df['Year'] == test_year
        
        if not test_mask.any(): continue

        # STRICT SORTING for MAR integrity
        df_test_sorted = df[test_mask].sort_values('raw_date', ascending=True)
        
        X_train_full = df[train_mask].drop(columns=['LABEL', 'raw_date', 'Year'])
        y_train_full = df.loc[train_mask, 'LABEL']
        dates_train = df.loc[train_mask, 'raw_date']
        
        X_test = df_test_sorted.drop(columns=['LABEL', 'raw_date', 'Year'])
        y_test = df_test_sorted['LABEL'] 
        
        # 2. Institutional Weighting
        weights_train = calculate_institutional_weights(dates_train)

        # 3. Validation Slice
        val_size = int(len(X_train_full) * 0.15)
        train_size = len(X_train_full) - val_size
        
        X_t_sub = X_train_full.iloc[:train_size]
        X_val   = X_train_full.iloc[train_size:]
        y_t_sub = y_train_full.iloc[:train_size]
        y_val   = y_train_full.iloc[train_size:]
        w_t_sub = weights_train.iloc[:train_size]
        w_val   = weights_train.iloc[train_size:]

        # DEBUG: Check Class Balance
        ratio = float(np.sum(y_t_sub == 0)) / np.sum(y_t_sub == 1) if np.sum(y_t_sub == 1) > 0 else 1.0
        # print(f"DEBUG {test_year}: Train Size={len(X_t_sub)}, Ratio={ratio:.2f}")

        # 4. Train
        model = xgb.XGBClassifier(
            eval_metric='logloss',
            scale_pos_weight=ratio, # Ensure this is passed
            **HYPERPARAMS
        )

        model.fit(
            X_t_sub, y_t_sub,
            sample_weight=w_t_sub,
            eval_set=[(X_val, y_val)],
            sample_weight_eval_set=[w_val],
            verbose=False
        )
        
        # 5. Predict (Unweighted)
        preds_proba = model.predict_proba(X_test)[:, 1]
        
        # --- FIX: Threshold Correction ---
        # With scale_pos_weight active, 0.50 is the Neutral Line.
        # 0.55 was too aggressive for a regularized model.
        preds = (preds_proba >= 0.50).astype(int)
        
        # DEBUG: Print Stats to monitor confidence
        # print(f"DEBUG {test_year}: Avg Prob={np.mean(preds_proba):.3f}, Max Prob={np.max(preds_proba):.3f}")
        
        # 6. Metrics
        m = calculate_year_metrics(preds, y_test)
        
        passed_year = True
        if m['pf'] < 0.8: passed_year = False
        if m['mar'] < 0.5: passed_year = False
        
        verdict = "PASS" if passed_year else "FAIL"
        print(f"{test_year:<6} | {m['trades']:<5} | {m['precision']*100:.1f}%  | {m['pf']:.2f}  | {m['mar']:.2f}  | {verdict}")
        
        history.append({'year': test_year, 'pf': m['pf'], 'mar': m['mar']})
        cumulative_pnl_stream.extend(m['pnl_stream'])

    print("-" * 60)
    
    # Final Rubric
    catastrophes = [h['year'] for h in history if h['pf'] < 0.8]
    if catastrophes:
        print(f"❌ FAIL: Catastrophe in {catastrophes}")
        return False

    consecutive_bad = 0
    for h in history:
        if h['pf'] < 1.0: consecutive_bad += 1
        else: consecutive_bad = 0
        if consecutive_bad >= 3:
            print("❌ FAIL: Stagnation (3+ years < 1.0 PF)")
            return False

    low_mar = [h['year'] for h in history if h['mar'] < 0.5]
    if low_mar:
        print(f"❌ FAIL: Tail Risk (MAR < 0.5) in {low_mar}")
        return False

    total_gross_profit = sum([x for x in cumulative_pnl_stream if x > 0])
    total_gross_loss = abs(sum([x for x in cumulative_pnl_stream if x < 0]))
    cum_pf = total_gross_profit / total_gross_loss if total_gross_loss > 0 else 99.9
    
    print(f"Cumulative PF: {cum_pf:.2f}")
    
    if cum_pf < 1.15:
        print("❌ FAIL: Cumulative PF < 1.15")
        return False
    elif cum_pf < 1.25:
        print("⚠️ WARNING: Marginal Pass")
        return True
    
    print("✅ PASS: Strategy Authorized for Production Build.")
    return True

def train_master_brain(df):
    """ Protocol v3.5: Production Build """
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
    
    # Recalculate Ratio for Master Build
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
    df = load_and_engineer_data()
    if df.empty: return

    print(f"Dataset: {df.shape[0]} rows (2015-{df['Year'].max()})")
    
    passed = train_anchored_walk_forward(df)
    
    if passed:
        train_master_brain(df)
    else:
        print("\n⛔ STOP: Strategy failed WFA Audit. No Production Build created.")

if __name__ == "__main__":
    main()