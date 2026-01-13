from strategies.breakout_engine import BreakoutEngine

class TrendFollowingEngine(BreakoutEngine):
    """
    Profile 5: Trend Following Engine.
    - Inherits all Feature Engineering v6.1 from BreakoutEngine.
    - Overrides Labeling for 'Runner Protocol'.
    """

    def load_model(self):
        # Override to log correct name
        import xgboost as xgb
        self.model = xgb.Booster()
        self.model.load_model(self.model_path)
        print(f"   [+] Loaded Trend Brain (Prof 5): {self.model_path}")

    def generate_label(self, trade_event, direction, entry_price, atr):
        """
        RUNNER PROTOCOL (Home Run).
        TP: 2.0 ATR (Big Move).
        SL: 1.5 ATR (Wide Breathing Room).
        Time Limit: 48 Bars (2 Days).
        """
        # 1. Config
        tp_mult = 1.5
        sl_mult = 1.0
        time_limit = 48
        primary_tf = self.config.get('primary_tf', 16385)

        futures_snap = self.get_snapshot(trade_event['futures'], primary_tf)
        if not futures_snap: return 0
        
        # 2. Targets
        tp = entry_price + (atr * tp_mult * direction)
        sl = entry_price - (atr * sl_mult * direction)
        
        future_candles = futures_snap.get('candles', [])
        limit = min(len(future_candles), time_limit)
        
        # 3. Simulation
        for i in range(limit):
            f_c = future_candles[i]
            if direction == 1: # Long
                if f_c['l'] <= sl: return 0 # Hit Wide Stop
                if f_c['h'] >= tp: return 1 # Hit Big Target
            else: # Short
                if f_c['h'] >= sl: return 0
                if f_c['l'] <= tp: return 1
        
        return 0 # Time Stop (Trend didn't materialize)