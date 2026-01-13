import xgboost as xgb
import numpy as np
import pandas as pd
from strategies.base import BaseStrategy
from quant_lib import FeatureStore as fs

class BreakoutEngine(BaseStrategy):
    """
    A Universal Mean Reversion Logic Engine v6.1.
    - Gating: ADX < 30, Dynamic ATR Percentile.
    - Features: Smoothed Convexity, Clipped Z-Score.
    - Labeling: Sniper Protocol (Efficiency).
    """

    def load_model(self):
        self.model = xgb.Booster()
        self.model.load_model(self.model_path)
        print(f"   [+] Loaded Sniper Brain v6.1: {self.model_path}")

    def get_snapshot(self, context_list, tf_id):
        if not context_list: return None
        for snap in context_list:
            if snap.get('timeframe') == tf_id:
                return snap
        return None

    def extract_features(self, trade_event):
        # 1. READ CONFIGURATION
        primary_tf = self.config.get('primary_tf', 16385)
        secondary_tf = self.config.get('secondary_tf', 16388)
        
        h1_snap = self.get_snapshot(trade_event['contexts'], primary_tf)
        h4_snap = self.get_snapshot(trade_event['contexts'], secondary_tf)
        
        if not h1_snap: return None

        # 3. GET GROUND TRUTH
        raw_direction = trade_event.get('signal_direction') 
        signal_price = trade_event.get('signal_price')
        if raw_direction is None or signal_price is None: return None
        direction = 1 if raw_direction == 0 else -1
        #direction = -1 if raw_direction == 0 else 1 

        # 4. BASE DATA (Chronological: -1 is Newest)
        candles = h1_snap.get('candles', [])
        if len(candles) < 25: return None 

        try:
            # === INDEXING PROTOCOL ===
            # [-1] = Forming Bar
            # [-2] = Signal Bar (Closed) -> ANCHOR
            
            curr_candle = candles[-1]
            prev_candle = candles[-2] 
            prev2_candle = candles[-3]
            
            close_primary = prev_candle['c']
            
            # Safe Indicator Access
            atr_array = h1_snap.get('atr', [])
            if not atr_array or len(atr_array) < 2: return None
            atr_primary = atr_array[-2]
            
            # --- GATING REMOVED (Let the AI Learn) ---
            
            # 1. Volatility Gate: DISABLED
            # Let the AI learn that Low ATR = Spread Death
            # if len(atr_array) > 20:
            #    atr_threshold = np.percentile(atr_array, 10)
            #    if atr_primary < atr_threshold:
            #        return None 
            
            # 2. Regime Gate: DISABLED
            # Let the AI learn that High ADX = Trend Death
            # adx_array = h1_snap.get('adx_main', [])
            # if not adx_array or len(adx_array) < 2: return None
            # adx_val = adx_array[-2]
            # if adx_val > 30: 
            #    return None
                
            # 3. Spread Gate check
            spread = trade_event.get('spread_pips', 0)
            # Assuming spread_pips is in points, need to normalize if atr is price
            # Logic: If spread cost > 20% of expected volatility range
            # Note: Requires spread_pips to be passed correctly in event root
            # if spread * point_size > (atr_primary * 0.2): return None

            # Indicators
            bb_u = h1_snap.get('ibb_upper', [])
            bb_l = h1_snap.get('ibb_lower', [])
            sma  = h1_snap.get('ibb_middle', [])
            
            if len(bb_u) < 2: return None
            bb_u_sig = bb_u[-2]
            bb_l_sig = bb_l[-2]
            sma_sig  = sma[-2]
            
            # H1 Oscillators
            rsi_h1 = h1_snap.get('rsi', [])
            
            # H4 Context
            h4_trend_val = 0
            rsi_h4_val = 50.0 
            if h4_snap:
                try:
                    h4_c = h4_snap['candles'][-2]['c']
                    h4_e = h4_snap['ema_50'][-2]
                    h4_a = h4_snap['atr'][-2]
                    h4_trend_val = fs.calc_mtf_trend(h4_c, h4_e, h4_a)
                    if len(h4_snap.get('rsi', [])) > 1:
                        rsi_h4_val = h4_snap['rsi'][-2]
                except: pass

        except (IndexError, KeyError):
            return None

        # 5. FEATURE ENGINEERING v6.1
        feat = {}
        
        # --- Category A: Elasticity & Rarity ---
        feat['BB_Pos_Norm'] = fs.calc_bb_position(close_primary, bb_u_sig, bb_l_sig)
        
        # [UPDATED] Dist_MA_ZScore (Clipped)
        try:
            # Last 20 bars ending at -2
            hist_closes_20 = [c['c'] for c in candles[-22:-2]]
            feat['Dist_MA_ZScore'] = fs.calc_dist_ma_zscore(close_primary, hist_closes_20)
            
            # Rank
            start_idx = max(0, len(candles) - 52)
            hist_closes_50 = [c['c'] for c in candles[start_idx:-2]]
            feat['Price_Rank_Win'] = fs.calc_price_rank(close_primary, hist_closes_50)
        except: 
            feat['Dist_MA_ZScore'] = 0
            feat['Price_Rank_Win'] = 0.5

        # --- Category B: Arrival Dynamics ---
        feat['Price_Impulse'] = fs.calc_price_impulse(close_primary, prev2_candle['c'], atr_primary)
        
        # [UPDATED] Impulse Convexity (Smoothed)
        # Needs last 4 closes [C-4, C-3, C-2, C-1(Signal)]
        try:
            convexity_closes = [c['c'] for c in candles[-5:-1]] # -5, -4, -3, -2
            feat['Impulse_Convexity'] = fs.calc_impulse_convexity_smoothed(convexity_closes)
        except:
            feat['Impulse_Convexity'] = 0

        # Range Expansion
        try:
            curr_range = prev_candle['h'] - prev_candle['l']
            hist_ranges = [(c['h'] - c['l']) for c in candles[-12:-2]]
            avg_rng = sum(hist_ranges) / len(hist_ranges)
            feat['Range_Expansion_Idx'] = fs.calc_range_expansion_idx(curr_range, avg_rng)
        except:
            feat['Range_Expansion_Idx'] = 1.0

        if len(rsi_h1) > 5:
            feat['RSI_Velocity'] = fs.calc_rsi_velocity(rsi_h1[-2], rsi_h1[-5])
        else:
            feat['RSI_Velocity'] = 0

        # --- Category C: Regime Context ---
        try:
            # Bandwidth Ratio
            widths = []
            limit = min(len(bb_u), len(bb_l), 52)
            for i in range(2, limit):
                widths.append(bb_u[-i] - bb_l[-i])
            
            if widths:
                curr_w = bb_u[-2] - bb_l[-2]
                avg_w = sum(widths) / len(widths)
                feat['BB_Width_Ratio'] = fs.calc_bb_width_ratio(curr_w, avg_w)
            else:
                feat['BB_Width_Ratio'] = 1.0
        except:
            feat['BB_Width_Ratio'] = 1.0

        # ATR Shock
        if len(atr_array) > 12:
            feat['ATR_Shock'] = fs.calc_atr_shock(atr_primary, atr_array[-12])
        else:
            feat['ATR_Shock'] = 1.0
            
        try:
            volumes = [c['v'] for c in candles]
            if len(volumes) >= 22:
                vol_curr = volumes[-2]
                vol_avg = sum(volumes[-22:-2]) / 20.0 
                feat['Volume_Ratio'] = fs.calc_volume_ratio(vol_curr, vol_avg)
            else:
                feat['Volume_Ratio'] = 1.0
        except:
            feat['Volume_Ratio'] = 1.0

        # --- Category D: Macro Interaction ---
        feat['MTF_Trend_H4'] = h4_trend_val
        feat['Flow_Alignment'] = fs.calc_flow_alignment(direction, h4_trend_val)
        feat['RSI_H4_Raw'] = rsi_h4_val

        # --- Category E: Micro-Structure ---
        feat['Wick_Ratio'] = fs.calc_wick_ratio(prev_candle['o'], prev_candle['c'], prev_candle['h'], prev_candle['l'], direction)
        body_str = fs.calc_body_strength(prev_candle['o'], prev_candle['c'], prev_candle['h'], prev_candle['l'])
        feat['Body_Strength'] = body_str
        feat['Opening_Gap_ATR'] = (signal_price - close_primary) / atr_primary

        # --- Category F: Trend Fatigue ---
        streak = fs.calc_trend_fatigue(candles, -2, direction)
        feat['Trend_Fatigue'] = streak
        feat['Momentum_Decay'] = fs.calc_momentum_decay(abs(prev_candle['c'] - prev_candle['o']), streak, candles, -2)
        
        # --- Category G: Time ---
        ts = trade_event.get('timestamp', prev_candle['time']) 
        sin_h, cos_h = fs.calc_time_embeddings(ts)
        feat['Hour_Sin'] = sin_h
        feat['Hour_Cos'] = cos_h
        
        return feat, direction, signal_price, atr_primary

    def generate_label(self, trade_event, direction, entry_price, atr):
        """
        SNIPER LABELING v6.x (Same as v6.0)
        Win = Hit +1.0 ATR BEFORE hitting -0.5 ATR.
        Max Time = 12 Bars.
        """
        tp_mult = 1.0
        sl_mult = 0.75
        time_limit = 12
        primary_tf = self.config.get('primary_tf', 16385)

        futures_snap = self.get_snapshot(trade_event['futures'], primary_tf)
        if not futures_snap: return 0
        
        barrier = atr 
        tp = entry_price + barrier * tp_mult if direction == 1 else entry_price - barrier * tp_mult
        sl = entry_price - barrier * sl_mult if direction == 1 else entry_price + barrier * sl_mult
        
        future_candles = futures_snap.get('candles', [])
        limit = min(len(future_candles), time_limit)
        
        for i in range(limit):
            f_c = future_candles[i]
            if direction == -1: # Long, purposefully reversed direction to force mean reversion training data to be used to train breakout
                if f_c['l'] <= sl: return 0 
                if f_c['h'] >= tp: return 1
            else: # Short
                if f_c['h'] >= sl: return 0
                if f_c['l'] <= tp: return 1
        
        return 0