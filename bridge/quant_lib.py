import math
import pandas as pd
import numpy as np

class FeatureStore:
    """
    A collection of pure feature calculation functions.
    100% Logic-Free. Reusable by ANY strategy.
    Updated for v6.1 Specifications.
    """
    
    # --- Category A: Elasticity & Rarity ---
    @staticmethod
    def calc_bb_position(close, upper, lower):
        rng = upper - lower
        return (close - lower) / rng if rng != 0 else 0

    @staticmethod
    def calc_dist_ma_zscore(close, history_closes):
        """
        [UPDATED v6.1] 
        Calculates Z-Score with ddof=1 and Clips to +/- 4.
        """
        if len(history_closes) < 2: return 0
        
        mean = np.mean(history_closes)
        std = np.std(history_closes, ddof=1) # Sample Std Dev
        
        if std > 1e-9:
            z_score = (close - mean) / std
            return np.clip(z_score, -4.0, 4.0) # Clipping outliers
        return 0

    @staticmethod
    def calc_price_rank(close, history_closes):
        if not history_closes: return 0.5
        lower_count = sum(1 for x in history_closes if x < close)
        return lower_count / len(history_closes)

    @staticmethod
    def calc_dist_ma_atr(close, ma, atr):
        return (close - ma) / atr if atr != 0 else 0

    # --- Category B: Arrival Dynamics ---
    @staticmethod
    def calc_range_expansion_idx(current_range, avg_range):
        return current_range / avg_range if avg_range > 0 else 1.0

    @staticmethod
    def calc_impulse_convexity_smoothed(closes):
        """
        [UPDATED v6.1] Smoothed Convexity (2-bar Average).
        Requires list of 4 closes: [C-4, C-3, C-2, C-1] (Oldest to Newest)
        Returns the average deceleration.
        """
        if len(closes) < 4: return 0.0
        
        # Latest prices (Index -1 is newest)
        c0 = closes[-1]
        c1 = closes[-2]
        c2 = closes[-3]
        c3 = closes[-4]
        
        # 1st Derivs (Velocity)
        v1 = c0 - c1
        v2 = c1 - c2
        v3 = c2 - c3
        
        # 2nd Derivs (Convexity)
        acc1 = v1 - v2 # Current acceleration
        acc2 = v2 - v3 # Previous acceleration
        
        # Smooth
        return (acc1 + acc2) / 2.0

    @staticmethod
    def calc_price_impulse(close_current, close_lagged, atr):
        return (close_current - close_lagged) / atr if atr != 0 else 0

    @staticmethod
    def calc_rsi_velocity(rsi_current, rsi_lagged):
        return rsi_current - rsi_lagged

    # --- Category C: Regime Context ---
    @staticmethod
    def calc_bb_width_ratio(current_width, avg_width):
        return current_width / avg_width if avg_width > 0 else 1.0

    @staticmethod
    def calc_atr_shock(atr_current, atr_baseline):
        return atr_current / atr_baseline if atr_baseline > 0 else 1.0

    @staticmethod
    def calc_volume_ratio(current_vol, avg_vol):
        return current_vol / avg_vol if avg_vol > 0 else 1.0

    # --- Category D: Macro Interaction ---
    @staticmethod
    def calc_mtf_trend(close_mtf, ema_mtf, atr_mtf):
        return (close_mtf - ema_mtf) / atr_mtf if atr_mtf > 0 else 0

    @staticmethod
    def calc_flow_alignment(direction, mtf_trend_val):
        """
        [UPDATED v6.1] Uses np.sign for robustness.
        """
        trend_sign = np.sign(mtf_trend_val)
        if trend_sign == 0: trend_sign = 1 # Default to trend-following if neutral
        return direction * trend_sign

    # --- Category E: Micro-Structure ---
    @staticmethod
    def calc_wick_ratio(open_p, close_p, high, low, direction):
        rng = high - low
        if rng == 0: return 0
        if direction == 1: 
            min_body = min(open_p, close_p)
            return (min_body - low) / rng
        else: 
            max_body = max(open_p, close_p)
            return (high - max_body) / rng

    @staticmethod
    def calc_body_strength(open_p, close_p, high, low):
        rng = high - low
        return abs(open_p - close_p) / rng if rng != 0 else 0

    @staticmethod
    def calc_opening_gap_atr(open_curr, close_prev, atr_prev):
        return (open_curr - close_prev) / atr_prev if atr_prev != 0 else 0

# --- Category F: Trend Fatigue (FIXED) ---
    @staticmethod
    def calc_trend_fatigue(candles_array, start_index, direction):
        """
        Counts consecutive candles of same color BACKWARDS from start_index.
        start_index should be the Signal Candle (e.g., -2).
        Checking indices: -3, -4, -5...
        """
        consecutive = 0
        # If Signal is Long (1), we check if PREVIOUS candles were Bearish (Red).
        # We fade the move.
        check_bullish = False if direction == 1 else True 
        
        # We look backwards starting from the candle BEFORE start_index
        # e.g., if start_index is -2, we start checking at -3.
        lookback_start = start_index - 1 
        
        # Stop if we run out of data (e.g. -50)
        limit = max(-len(candles_array), lookback_start - 10)
        
        # Iterating with step -1 (Backwards)
        for i in range(lookback_start, limit, -1): 
            try:
                c = candles_array[i]
                is_bull = c['c'] > c['o']
                if is_bull == check_bullish:
                    consecutive += 1
                else:
                    break
            except IndexError:
                break
        return consecutive

    @staticmethod
    def calc_momentum_decay(curr_body, streak_count, candles_array, start_index):
        if streak_count < 1: return 1.0
        
        avg_body = 0.0
        count = 0
        
        # Backwards loop matching the Fatigue logic
        lookback_start = start_index - 1
        limit = lookback_start - streak_count
        
        for i in range(lookback_start, limit, -1):
            try:
                c = candles_array[i]
                body = abs(c['c'] - c['o'])
                avg_body += body
                count += 1
            except IndexError:
                break
        
        if count > 0:
            avg_body /= count
            return curr_body / avg_body if avg_body > 0 else 1.0
        return 1.0

    @staticmethod
    def calc_time_embeddings(timestamp_str):
        try:
            dt = pd.to_datetime(timestamp_str)
            hour = dt.hour
            sin_h = math.sin(2 * math.pi * hour / 24)
            cos_h = math.cos(2 * math.pi * hour / 24)
            return sin_h, cos_h
        except:
            return 0, 0