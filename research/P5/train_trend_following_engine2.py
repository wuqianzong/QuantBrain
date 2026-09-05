import json
import pandas as pd
import numpy as np
import xgboost as xgb
from sklearn.model_selection import train_test_split
from strategies.trend_following_engine import TrendFollowingEngine

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data.jsonl'
MODEL_OUTPUT = 'models/Profile5_Trend_Brain_v3.json'

# MUST match the intended Live Config for consistency
TRAIN_CONFIG = {
    "primary_tf": 16385,    # H1
    "secondary_tf": 16388,  # H4
    "atr_multiplier": 2.0,  # Trend Target
    "time_limit": 48
}

def calculate_institutional_weights(dates, decay_rate=0.15):
    """
    Calculates sample weights using continuous exponential decay.
    Protocol v3.0 Requirement.
    """
    # 1. Find the "Present" (Max Date in this training fold)
    if not np.issubdtype(dates.dtype, np.datetime64):
        dates = pd.to_datetime(dates)
        
    max_date = dates.max()
    
    # 2. Calculate lag in fractional years (Days / 365.25)
    lag_years = (max_date - dates).dt.days / 365.25
    
    # 3. Apply Exponential Decay
    weights = np.exp(-decay_rate * lag_years)
    
    # 4. Apply Floor (Don't let history vanish)
    weights = np.maximum(weights, 0.3)
    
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
                    
                    # Capture Timestamp for Weighting (Protocol v3.0)
                    ts_str = event.get('timestamp')
                    if not ts_str:
                         # Fallback to candle time if root missing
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
        # Ensure raw_date is datetime
        df['raw_date'] = pd.to_datetime(df['raw_date'])
        df['Year'] = df['raw_date'].dt.year
    return df

def train_anchored_walk_forward(df):
    """
    Protocol v3.0: Anchored Walk-Forward Loop (Trend Profile)
    """
    years = sorted(df['Year'].unique())
    start_test_year = 2021 # Per Protocol
    
    # Check if we have enough data
    if max(years) < start_test_year:
        print("Error: Not enough data for Walk-Forward (Need 2021+)")
        return None

    print("\n=== ANCHORED WALK-FORWARD VALIDATION (Profile 5 - Trend) ===")
    print(f"{'Test Year':<10} | {'Trades':<8} | {'Win%':<8} | {'PF':<6} | {'Status':<10}")
    print("-" * 55)

    # Store models and metrics to select the winner later
    fold_models = {}
    fold_metrics = {}

    for test_year in range(start_test_year, max(years) + 1):
        # 1. Slice Data
        train_mask = df['Year'] < test_year
        test_mask = df['Year'] == test_year
        
        if not test_mask.any(): continue # Skip empty years

        X_train_full = df[train_mask].drop(columns=['LABEL', 'raw_date', 'Year'])
        y_train_full = df.loc[train_mask, 'LABEL']
        dates_train = df.loc[train_mask, 'raw_date']
        
        X_test = df[test_mask].drop(columns=['LABEL', 'raw_date', 'Year'])
        y_test = df.loc[test_mask, 'LABEL']

        # 2. Apply Institutional Weighting (Protocol v3.0)
        weights_train = calculate_institutional_weights(dates_train)

        # 3. Validation Split for Early Stopping (The Noise Gate)
        # Last 15% of the TRAINING set is used for validation
        X_t_sub, X_val, y_t_sub, y_val, w_t_sub, w_val = train_test_split(
            X_train_full, y_train_full, weights_train, test_size=0.15, shuffle=False
        )
        
        ratio = float(np.sum(y_t_sub == 0)) / np.sum(y_t_sub == 1) if np.sum(y_t_sub == 1) > 0 else 1.0

        # 4. Train XGBoost (Protocol v3.0 Arch - Robust Config)
        model = xgb.XGBClassifier(
            objective='binary:logistic',
            n_estimators=1200,          # High ceiling:1000
            learning_rate=0.015,         # Slow learning: 0.01
            max_depth=4,                # Rigid logic (Anti-Overfit): 3
            min_child_weight=3,         # 5+ trades per rule: 5
            gamma=0.03,                  # Noise Gate: 0.2=>0.05
            subsample=0.75,              #0.7
            colsample_bytree=0.75,       #0.7
            scale_pos_weight=ratio,
            early_stopping_rounds=50,   # Stop if not improving
            eval_metric='logloss'
        )

        model.fit(
            X_t_sub, y_t_sub,
            sample_weight=w_t_sub,
            eval_set=[(X_val, y_val)],
            sample_weight_eval_set=[w_val], # Weighted Validation
            verbose=False
        )
        
        # 5. Predict on Test Year
        # Trend Models often need lower thresholds due to Reward:Risk of 2:1
        preds_proba = model.predict_proba(X_test)[:, 1]
        preds = (preds_proba >= 0.50).astype(int) 
        
        # 6. Report Stats
        tp = np.sum((preds == 1) & (y_test == 1))
        fp = np.sum((preds == 1) & (y_test == 0))
        trades = tp + fp
        precision = tp / trades if trades > 0 else 0
        
        # PF for Trend (Reward 2.0 : Risk 1.0)
        gross_profit = tp * 2.0
        gross_loss = fp * 1.0
        pf = gross_profit / gross_loss if gross_loss > 0 else 99.9
        
        # Bankruptcy Check (Protocol v3.0 - Trend Adjusted)
        # For Trends (2:1 RR), 35% Win Rate is Break Even.
        # Pass Criteria: PF > 0.9 AND Win Rate >= 35%
        if pf > 0.9 and precision >= 0.35:
            status = "PASS"
        else:
            status = "FAIL"
        
        print(f"{test_year:<10} | {trades:<8} | {precision*100:.1f}%   | {pf:.2f}   | {status}")
        
        # Store for Winner Selection
        fold_models[test_year] = model
        fold_metrics[test_year] = pf

    # --- WINNER SELECTION ---
    candidates = [y for y in [2024, 2025] if y in fold_metrics]
    
    if not candidates:
        print("Warning: No 2024/2025 data available. Using latest fold.")
        final_year = max(fold_metrics.keys())
    else:
        final_year = max(candidates, key=lambda y: fold_metrics[y])
        print(f"\n[Winner Selection] Comparing candidates: {candidates}")
        for y in candidates:
            print(f"  Year {y}: PF {fold_metrics[y]:.2f}")
        print(f"  -> Selected Production Model from Fold: Test Year {final_year}")

    return fold_models[final_year]

def main():
    # 1. Load Data
    df = load_and_engineer_data()
    if df.empty: return

    print(f"\nTotal Dataset: {df.shape[0]} rows (2015-{df['Year'].max()})")
    print("-" * 30)

    # 2. Run Anchored Walk-Forward
    model = train_anchored_walk_forward(df)
    
    if model:
        # 3. Final Save
        model.save_model(MODEL_OUTPUT)
        print(f"\n[+] Production Model Saved to {MODEL_OUTPUT}")
        
        # 4. Feature Importance
        print("\n=== Feature Importance (Selected Winner) ===")
        feature_names = df.drop(columns=['LABEL', 'raw_date', 'Year']).columns
        importance = pd.DataFrame({
            'Feature': feature_names,
            'Score': model.feature_importances_
        }).sort_values(by='Score', ascending=False)
        print(importance.head(10))

if __name__ == "__main__":
    main()