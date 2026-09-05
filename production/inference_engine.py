import pandas as pd
import xgboost as xgb

# IMPORT BOTH ENGINES
from strategies.breakout_engine import BreakoutEngine
from strategies.trend_following_engine import TrendFollowingEngine

class InferenceEngine:
    def __init__(self):
        self.registry = {}

    def register_strategy(self, strategy_id, strategy_class, model_path, threshold, config):
        print(f"Initializing Strategy: {strategy_id}...")
        try:
            # Inject Config into the Engine
            instance = strategy_class(model_path, threshold, config)
            self.registry[strategy_id] = instance
        except Exception as e:
            print(f"ERROR initializing {strategy_id}: {e}")

    def process_request(self, json_request):
        try:
            header = json_request.get('header', {})
            strat_id = header.get('strategy_id')

            if strat_id not in self.registry:
                return {"status": "ERROR", "error": f"Unknown Strategy ID: {strat_id}"}

            strategy = self.registry[strat_id]
            payload = json_request.get('payload', {})

            # 1. Extract Features
            result = strategy.extract_features(payload)
            if not result:
                 return {"status": "ERROR", "error": "Data Incomplete or History too short"}
            
            feat_dict, _, _, _ = result
            
            # 2. Predict (With Column Alignment)
            df = pd.DataFrame([feat_dict])
            
            # --- CRITICAL FIX: REORDER COLUMNS ---
            # XGBoost requires columns to be in the EXACT order as training.
            # We get the list of feature names directly from the loaded booster.
            if hasattr(strategy.model, 'feature_names') and strategy.model.feature_names:
                expected_cols = strategy.model.feature_names
                
                # Verify we have all required columns
                missing = [c for c in expected_cols if c not in df.columns]
                if missing:
                    return {"status": "ERROR", "error": f"Missing features for model: {missing}"}
                
                # Force the order
                df = df[expected_cols]
            
            dmatrix = xgb.DMatrix(df)
            prob = float(strategy.model.predict(dmatrix)[0])

            # 3. Return Verdict
            return {
                "status": "OK",
                "correlation_id": strat_id,
                "result": {
                    "probability": round(prob, 4),
                    "threshold": strategy.threshold,
                    "verdict": bool(prob >= strategy.threshold),
                    "alpha_signal": round(prob - strategy.threshold, 4)
                },
                "error": None
            }

        except Exception as e:
            return {"status": "ERROR", "error": str(e)}

# --- CONFIGURATION HUB ---
def get_configured_engine():
    engine = InferenceEngine()
    
    # ---------------------------------------------------------
    # PROFILE 6: VOLATILITY BREAKOUT
    # ---------------------------------------------------------
    p6_config = {
        "primary_tf": 16385,    # H1
        "secondary_tf": 16388,  # H4
        "atr_multiplier": 1.0,  
        "time_limit": 12
    }
    
    engine.register_strategy(
        strategy_id="prod_brain_breakout_001",
        strategy_class=BreakoutEngine, 
        model_path="experiments/Expr_Brain_Breakout_001.json",
        threshold=0.60, 
        config=p6_config
    )

    # ---------------------------------------------------------
    # PROFILE 5: TREND FOLLOWING
    # ---------------------------------------------------------
    p5_002_config = {
        "primary_tf": 16385,    # H1
        "secondary_tf": 16388,  # H4
        "atr_multiplier": 2.0,  
        "time_limit": 48
    }

    engine.register_strategy(
        strategy_id="prod_brain_trend_002",
        strategy_class=TrendFollowingEngine,
        model_path="models/research/test_brain_Profile5_Trend_Phase2_8Features_final.json",
        threshold=0.50, 
        config=p5_002_config
    )

    return engine
