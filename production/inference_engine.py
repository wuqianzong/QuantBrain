from pathlib import Path
import logging
import time

import pandas as pd
import xgboost as xgb
from quantbrain.observability import log_event

# Keep compatibility with the old MetaTrader launcher, which adds the
# ``production`` directory itself to PYTHONPATH.
try:
    from production.strategies.breakout_engine import BreakoutEngine
    from production.strategies.trend_following_engine import TrendFollowingEngine
except ModuleNotFoundError:
    from strategies.breakout_engine import BreakoutEngine
    from strategies.trend_following_engine import TrendFollowingEngine

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("quantbrain.inference")

class InferenceEngine:
    def __init__(self):
        self.registry = {}

    def register_strategy(self, strategy_id, strategy_class, model_path, threshold, config):
        log_event(LOGGER, logging.INFO, "model.registration.started", strategy_id=strategy_id, model_path=model_path, threshold=threshold)
        try:
            # Inject Config into the Engine
            instance = strategy_class(model_path, threshold, config)
            self.registry[strategy_id] = instance
            log_event(LOGGER, logging.INFO, "model.registration.completed", strategy_id=strategy_id, model_path=model_path, threshold=threshold, feature_count=len(instance.model.feature_names or []))
        except Exception as e:
            log_event(LOGGER, logging.ERROR, "model.registration.failed", strategy_id=strategy_id, model_path=model_path, error_type=type(e).__name__, error=str(e))

    def process_request(self, json_request):
        started = time.perf_counter()
        header = json_request.get('header', {})
        strat_id = header.get('strategy_id')
        correlation_id = header.get("request_id", strat_id)
        broker = header.get("broker", "metatrader")
        log_event(LOGGER, logging.INFO, "inference.started", correlation_id=correlation_id, broker=broker, strategy_id=strat_id)
        try:
            if strat_id not in self.registry:
                log_event(LOGGER, logging.WARNING, "inference.rejected", correlation_id=correlation_id, broker=broker, strategy_id=strat_id, reason="unknown_strategy")
                return {"status": "ERROR", "error": f"Unknown Strategy ID: {strat_id}"}

            strategy = self.registry[strat_id]
            payload = json_request.get('payload', {})

            # 1. Extract Features
            result = strategy.extract_features(payload)
            if not result:
                 log_event(LOGGER, logging.WARNING, "inference.rejected", correlation_id=correlation_id, broker=broker, strategy_id=strat_id, reason="incomplete_data")
                 return {"status": "ERROR", "error": "Data Incomplete or History too short"}
            
            feat_dict, _, _, _ = result
            log_event(LOGGER, logging.INFO, "inference.features", correlation_id=correlation_id, broker=broker, strategy_id=strat_id, features=feat_dict, feature_count=len(feat_dict))
            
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
                    log_event(LOGGER, logging.ERROR, "inference.rejected", correlation_id=correlation_id, broker=broker, strategy_id=strat_id, reason="missing_features", missing_features=missing)
                    return {"status": "ERROR", "error": f"Missing features for model: {missing}"}
                
                # Force the order
                df = df[expected_cols]
            
            dmatrix = xgb.DMatrix(df)
            prob = float(strategy.model.predict(dmatrix)[0])
            verdict = bool(prob >= strategy.threshold)
            log_event(LOGGER, logging.INFO, "inference.completed", correlation_id=correlation_id, broker=broker, strategy_id=strat_id, probability=round(prob, 4), threshold=strategy.threshold, verdict=verdict, duration_ms=round((time.perf_counter() - started) * 1000, 3))

            # 3. Return Verdict
            return {
                "status": "OK",
                "correlation_id": correlation_id,
                "result": {
                    "probability": round(prob, 4),
                    "threshold": strategy.threshold,
                    "verdict": verdict,
                    "alpha_signal": round(prob - strategy.threshold, 4)
                },
                "error": None
            }

        except Exception as e:
            log_event(LOGGER, logging.ERROR, "inference.failed", exc_info=True, correlation_id=correlation_id, broker=broker, strategy_id=strat_id, duration_ms=round((time.perf_counter() - started) * 1000, 3), error_type=type(e).__name__, error=str(e))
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
        model_path=str(REPOSITORY_ROOT / "research/experiments/Expr_Brain_Breakout_001.json"),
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
        model_path=str(REPOSITORY_ROOT / "models/research/test_brain_Profile5_Trend_Phase2_8Features_final.json"),
        threshold=0.50, 
        config=p5_002_config
    )

    return engine
