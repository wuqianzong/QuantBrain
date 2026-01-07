import json
import pandas as pd
import numpy as np
import xgboost as xgb
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report, confusion_matrix

# NEW: Import Trend Engine
from strategies.trend_following_engine import TrendFollowingEngine

# Use same data, but train for Trends
FILE_PATH = 'AI_Training_Data.jsonl'
MODEL_OUTPUT = 'models/Profile5_Trend_Brain.json'

TRAIN_CONFIG = {
    "primary_tf": 16385,
    "secondary_tf": 16388
}

def main():
    print("Initializing Profile 5 (Trend) Engine...")
    # This engine uses the "Runner Protocol" for labeling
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
    print("Class Distribution (Should be lower win rate due to harder target):")
    print(df['LABEL'].value_counts())

    X = df.drop(columns=['LABEL'])
    y = df['LABEL']
    
    # Walk-Forward Split
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, shuffle=False)

    ratio = float(np.sum(y_train == 0)) / np.sum(y_train == 1) if np.sum(y_train==1) > 0 else 1.0
    
    print("\nTraining Trend Model...")
    model = xgb.XGBClassifier(
        objective='binary:logistic',
        n_estimators=600,       # Slightly more trees for complex patterns
        learning_rate=0.01,
        max_depth=5,            # Deeper trees to find specific trend conditions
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
    
    # Save
    model.save_model(MODEL_OUTPUT)
    print(f"Brain saved to {MODEL_OUTPUT}")

if __name__ == "__main__":
    main()