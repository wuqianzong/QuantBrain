import json
import pandas as pd
import numpy as np
import xgboost as xgb
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report, confusion_matrix
from strategies.breakout_engine import BreakoutEngine

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data.jsonl'
MODEL_OUTPUT = 'models/Train_Brain_Breakout_TP1ATR_SL075ATR_Feature_v6.json'

# MUST match the intended Live Config for consistency
TRAIN_CONFIG = {
    "primary_tf": 16385,    # H1
    "secondary_tf": 16388,  # H4
    "atr_multiplier": 1.0,
    "time_limit": 12
}

def optimize_thresholds(model, X_test, y_test):
    """
    Scans thresholds from 0.50 to 0.90 to find the 'Sweet Spot' for live trading.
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
        
        # Apply Threshold
        preds = (probs >= threshold).astype(int)
        
        # Calculate Metrics
        # True Positives (The AI said Yes, and it was a Win)
        tp = np.sum((preds == 1) & (y_test_array == 1))
        # False Positives (The AI said Yes, but it was a Loss)
        fp = np.sum((preds == 1) & (y_test_array == 0))
        # Total Trades Taken
        trades_taken = tp + fp
        # Total Winning Opportunities in dataset
        total_wins = np.sum(y_test_array == 1)
        
        if trades_taken > 0:
            precision = tp / trades_taken
            recall = tp / total_wins
            
            print(f"> {threshold:.2f}     | {precision*100:.2f}%           | {trades_taken:<15} | {recall*100:.2f}%")
            
            # Simple heuristic for "Best": Max Precision with at least 10 trades
            if precision > best_precision and trades_taken >= 10:
                best_precision = precision
                best_threshold = threshold
        else:
            print(f"> {threshold:.2f}     | N/A (No Trades)    | 0               | 0.00%")

    print("-" * 65)
    print(f"RECOMMENDATION: Set AI_Threshold to {best_threshold:.2f} in your Live Config.")
    return best_threshold

def load_and_engineer_data():
    """
    Loads raw JSONL data and uses the Universal Engine to create features.
    """
    # Instantiate engine in "Training Mode" (No model path needed yet)
    engine = MeanReversionEngine(config=TRAIN_CONFIG)
    data = []
    
    print(f"Loading data from {FILE_PATH}...")
    try:
        with open(FILE_PATH, 'r') as f:
            for line in f:
                try:
                    event = json.loads(line)
                    
                    # 1. Get Features (Using the Universal Logic)
                    result = engine.extract_features(event)
                    if not result: continue
                    
                    features, direction, entry_price, atr = result
                    
                    # 2. Get Label (Using the Universal Logic)
                    features['LABEL'] = engine.generate_label(event, direction, entry_price, atr)
                    
                    data.append(features)
                except json.JSONDecodeError:
                    continue
    except FileNotFoundError:
        print(f"Error: {FILE_PATH} not found.")
        return pd.DataFrame()

    df = pd.DataFrame(data)
    if not df.empty:
        df.dropna(inplace=True)
    return df

def main():
    # 1. Process Data
    df = load_and_engineer_data()
    
    if df.empty:
        print("No data loaded. Exiting.")
        return

    print(f"Dataset Shape: {df.shape}")
    print("Class Distribution:")
    print(df['LABEL'].value_counts())

    # 2. Prepare Splits
    X = df.drop(columns=['LABEL'])
    y = df['LABEL']
    
    # No Shuffle for Walk-Forward Validation (Respecting Time)
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, shuffle=False)

    # 3. Train XGBoost
    ratio = float(np.sum(y_train == 0)) / np.sum(y_train == 1)
    
    print("\nTraining Model...")
    model = xgb.XGBClassifier(
        objective='binary:logistic',
        n_estimators=500,
        learning_rate=0.01,
        max_depth=4,
        subsample=0.8,        # Added from module
        colsample_bytree=0.8, # Added from module
        scale_pos_weight=ratio,
        use_label_encoder=False,
        eval_metric='logloss'
    )
    
    model.fit(X_train, y_train)

    # 4. Basic Evaluation
    preds = model.predict(X_test)
    print("\n=== Model Performance (Default Threshold 0.5) ===")
    print(classification_report(y_test, preds))
    print("Confusion Matrix:")
    print(confusion_matrix(y_test, preds))

    # 5. Advanced Optimization
    optimize_thresholds(model, X_test, y_test)

    # 6. Feature Importance
    print("\n=== Feature Importance ===")
    importance = pd.DataFrame({
        'Feature': X.columns,
        'Score': model.feature_importances_
    }).sort_values(by='Score', ascending=False)
    print(importance)

    # 7. Save Model
    model.save_model(MODEL_OUTPUT)
    print(f"\nModel Saved to {MODEL_OUTPUT}")

if __name__ == "__main__":
    main()