import pandas as pd
import xgboost as xgb
from strategies.mean_reversion_engine import MeanReversionEngine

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
            
            # 2. Predict
            df = pd.DataFrame([feat_dict])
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
    
    # PROFILE 6 BREAKOUT CONFIGURATION (EURUSD H1 TP=1ATR SL=0.75ATR)
    p6_1ATR_config = {
        "primary_tf": 16385,    # H1
        "secondary_tf": 16388,  # H4
        "atr_multiplier": 1.0,
        "time_limit": 12
    }
    
    # Register Profile 6
    engine.register_strategy(
        strategy_id="PROFILE_6_EURUSD_H1_1ATR_DEPTH6",
        strategy_class=MeanReversionEngine, #mean reversion engine but found breakout pattern
        model_path="models/Brain_Breakout_TP1ATR_SL075ATR_Feature6_Depth6.json",
        threshold=0.60,
        config=p6_1ATR_config
    )



    return engine