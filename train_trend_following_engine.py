import json
import pandas as pd
import numpy as np
import xgboost as xgb
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report, confusion_matrix

# Import Trend Engine
from strategies.trend_following_engine import TrendFollowingEngine

# Configuration
FILE_PATH = 'AI_Training_Data.jsonl'
MODEL_OUTPUT = 'experiments/brain_trend_004.json'

TRAIN_CONFIG = {
    "primary_tf": 16385,
    "secondary_tf": 16388
}

def optimize_thresholds(model, X_test, y_test):
    """
    Scans thresholds from 0.50 to 0.90 to find the 'Sweet Spot'.
    """
    print("\n=== THRESHOLD OPTIMIZATION SCAN ===")
    print(f"{'Threshold':<10} | {'Precision (Win%)':<18} | {'Trades Taken':<15} | {'Recall':<10}")
    print("-" * 65)
    
    # Get raw probabilities for the Positive Class (1)
    probs = model.predict_proba(X_test)[:, 1]
    y_test_array = y_test.to_numpy()
    
    best_threshold = 0.50
    best_precision = 0.0
    
    for t in range(50, 95, 5):
        threshold = t / 100.0
        preds = (probs >= threshold).astype(int)
        
        tp = np.sum((preds == 1) & (y_test_array == 1))
        fp = np.sum((preds == 1) & (y_test_array == 0))
        trades_taken = tp + fp
        total_wins = np.sum(y_test_array == 1)
        
        if trades_taken > 0:
            precision = tp / trades_taken
            recall = tp / total_wins
            print(f"> {threshold:.2f}     | {precision*100:.2f}%           | {trades_taken:<15} | {recall*100:.2f}%")
            
            if precision > best_precision and trades_taken >= 10:
                best_precision = precision
                best_threshold = threshold
        else:
            print(f"> {threshold:.2f}     | N/A (No Trades)    | 0               | 0.00%")

    print("-" * 65)
    print(f"RECOMMENDATION: Set AI_Threshold to {best_threshold:.2f}")
    print(f"Expected Win Rate: {best_precision*100:.2f}%")

def main():
    print("Initializing Profile 5 (Trend) Engine...")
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
                    
                    feat, direction, entry_price, atr = result
                    
                    # LABELING: Uses 2.0 ATR Target / 1.5 ATR Stop
                    feat['LABEL'] = engine.generate_label(event, direction, entry_price, atr)
                    
                    data.append(feat)
                except: continue
    except FileNotFoundError:
        print("Data file not found.")
        return

    df = pd.DataFrame(data)
    if df.empty:
        print("No valid data found.")
        return
        
    df.dropna(inplace=True)
    
    print(f"Dataset Shape: {df.shape}")
    print("Class Distribution:")
    print(df['LABEL'].value_counts())

    X = df.drop(columns=['LABEL'])
    y = df['LABEL']
    
    # Walk-Forward Split
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, shuffle=False)

    ratio = float(np.sum(y_train == 0)) / np.sum(y_train == 1) if np.sum(y_train==1) > 0 else 1.0
    
    print("\nTraining Trend Model...")
    model = xgb.XGBClassifier(
        objective='binary:logistic',
        n_estimators=600,
        learning_rate=0.01,
        max_depth=5,
        subsample=0.8,
        colsample_bytree=0.8,
        scale_pos_weight=ratio,
        eval_metric='logloss'
    )
    
    model.fit(X_train, y_train)

    preds = model.predict(X_test)
    
    print("\n=== Profile 5 Trend Performance ===")
    print(classification_report(y_test, preds))
    print("Confusion Matrix:")
    print(confusion_matrix(y_test, preds))

    # --- ADDED: Feature Importance ---
    print("\n=== Feature Importance ===")
    importance = pd.DataFrame({
        'Feature': X.columns,
        'Score': model.feature_importances_
    }).sort_values(by='Score', ascending=False)
    print(importance)

    # --- ADDED: Threshold Optimization ---
    optimize_thresholds(model, X_test, y_test)
    
    # Save
    model.save_model(MODEL_OUTPUT)
    print(f"\nBrain saved to {MODEL_OUTPUT}")

if __name__ == "__main__":
    main()