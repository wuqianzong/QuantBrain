import pandas as pd
import xgboost as xgb

# IMPORT BOTH ENGINES
try:
    from production.strategies.breakout_engine import BreakoutEngine
    from production.strategies.trend_following_engine import TrendFollowingEngine
except ModuleNotFoundError:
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
            # The strategy instance handles its own specific feature logic (Trend vs Breakout)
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
    
    # ---------------------------------------------------------
    # PROFILE 6: VOLATILITY BREAKOUT (Legacy Mean Reversion Logic)
    # ---------------------------------------------------------
    p6_config = {
        "primary_tf": 16385,    # H1
        "secondary_tf": 16388,  # H4
        # Note: Multipliers here are for labeling during re-training
        # For inference, they just confirm config alignment
        "atr_multiplier": 1.0,  
        "time_limit": 12
    }
    
    engine.register_strategy(
        strategy_id="prod_brain_breakout_001",
        strategy_class=BreakoutEngine, 
        model_path="experiments/Expr_Brain_Breakout_001.json",
        threshold=0.60, # Optimized Threshold for Breakout
        config=p6_config
    )

    # ---------------------------------------------------------
    # PROFILE 5: TREND FOLLOWING (Runner Protocol)
    # ---------------------------------------------------------
    p5_001_config = {
        "primary_tf": 16385,    # H1
        "secondary_tf": 16388,  # H4
        "atr_multiplier": 2.0,  # Trend Target (Not strictly used in inference but good for metadata)
        "time_limit": 48
    }

    engine.register_strategy(
        strategy_id="exp_brain_trend_001",
        strategy_class=TrendFollowingEngine,
        model_path="experiments/brain_trend_001.json",
        threshold=0.55, # Optimized Threshold for Trend (Example, update based on your scan)
        config=p5_001_config
    )

    p5_002_config = {
        "primary_tf": 16385,    # H1
        "secondary_tf": 16388,  # H4
        "atr_multiplier": 2.0,  # Trend Target (Not strictly used in inference but good for metadata)
        "time_limit": 48
    }

    engine.register_strategy(
        strategy_id="prod_brain_trend_002",
        strategy_class=TrendFollowingEngine,
        model_path="models/prod_brain_Profile5_Trend_final.json",
        threshold=0.60, # Optimized Threshold for Trend (Example, update based on your scan)
        config=p5_002_config
    )

    p5_003_config = {
        "primary_tf": 16385,    # H1
        "secondary_tf": 16388,  # H4
        "atr_multiplier": 1.5,  # Trend Target (Not strictly used in inference but good for metadata)
        "time_limit": 36
    }

    engine.register_strategy(
        strategy_id="exp_brain_trend_003",
        strategy_class=TrendFollowingEngine,
        model_path="experiments/brain_trend_003.json",
        threshold=0.55, # Optimized Threshold for Trend (Example, update based on your scan)
        config=p5_003_config
    )    


    return engine
