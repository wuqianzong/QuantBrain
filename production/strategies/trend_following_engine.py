import numpy as np
import pandas as pd
try:
    from production.strategies.base import BaseStrategy
    from bridge.quant_lib import FeatureStore as fs
except ModuleNotFoundError:
    from strategies.base import BaseStrategy
    from quant_lib import FeatureStore as fs

class TrendFollowingEngine(BaseStrategy):
    """
    Profile 5: Trend Hunter (Spec v2.1).
    Philosophy: Macro Flow + Momentum Physics + Liquidity Vacuum + Spatiotemporal Constraints.
    Features: 
      - H4 MACD Physics (Velocity/Acceleration)
      - H4 DMI Vacuum
      - H1 Breakout Ignition
      - Phase 2: Spatiotemporal Constraints (Deviation, Persistence, KER, Acceleration)
    """

    def load_model(self):
        import xgboost as xgb

        self.model = xgb.Booster()
        self.model.load_model(self.model_path)

    def get_snapshot(self, context_list, tf_id):
        if not context_list: return None
        for snap in context_list:
            if snap.get('timeframe') == tf_id:
                return snap
        return None

    def extract_features(self, trade_event):
        """
        EXTRACTOR v2.1: Trend + Momentum Physics + Spatiotemporal.
        """
        # 1. Config & Data Retrieval
        primary_tf = self.config.get('primary_tf', 16385)   # H1
        secondary_tf = self.config.get('secondary_tf', 16388) # H4
        
        h1_snap = self.get_snapshot(trade_event['contexts'], primary_tf)
        h4_snap = self.get_snapshot(trade_event['contexts'], secondary_tf)
        
        if not h1_snap: return None

        # 2. Ground Truth
        raw_direction = trade_event.get('signal_direction') 
        signal_price = trade_event.get('signal_price')
        if raw_direction is None or signal_price is None: return None
        
        # 0=Buy(1), 1=Sell(-1)
        direction = 1 if raw_direction == 0 else -1

        # 3. Base Data Check
        candles_h1 = h1_snap.get('candles', [])
        if len(candles_h1) < 50: return None

        feat = {}

        # =========================================================
        # GROUP A: MACD PHYSICS (H4) - "The Engine"
        # =========================================================
        if h4_snap:
            try:
                # We need historical depth for acceleration (Current, Prev, Pre-Prev)
                # Using [-2] as "Current" to ensure Closed Bar safety
                hist_arr = h4_snap.get('macd_histogram', [])
                macd_arr = h4_snap.get('macd', [])
                atr_arr  = h4_snap.get('atr', [])
                H1_hist_arr=h1_snap.get('macd_histogram',[])
                
                if len(hist_arr) > 5 and len(atr_arr) > 2:
                    idx = -2 # Closed Signal Bar
                    
                    hist_0 = hist_arr[idx]
                    hist_1 = hist_arr[idx-1]
                    hist_2 = hist_arr[idx-2]

                    
                    macd_val = macd_arr[idx]
                    atr_h4 = atr_arr[idx]
                    if atr_h4 == 0: atr_h4 = 1e-9 # Safety
                    
                    # 1. Significance
                    feat['H4_MACD_Norm'] = macd_val / atr_h4
                    feat['H4_Hist_Norm'] = hist_0 / atr_h4
                    
                    # 2. Velocity (Slope)
                    feat['H4_Hist_Velocity'] = (hist_0 / (hist_1+ 1e-9)) 
                    feat['H1_Hist_Velocity'] = (H1_hist_arr[idx] / (H1_hist_arr[idx-3]+ 1e-9)) 
                    
                else:
                    # Fallback defaults
                    feat['H4_MACD_Norm'] = 0.0
                    feat['H4_Hist_Norm'] = 0.0
                    feat['H4_Hist_Velocity'] = 0.0

                # =========================================================
                # GROUP B: MACRO FLOW (H4 Price) - "The Tide"
                # =========================================================
                h4_close = h4_snap['candles'][-2]['c']
                h4_sma25 = h4_snap['sma_25'][-2]
                h4_ema50 = h4_snap['ema_50'][-2]
                h4_ema100 = h4_snap['ema_100'][-2]
                h4_atr   = h4_snap['atr'][-2]
                h1_atr=h1_snap['atr']
                h4_rsi   = h4_snap['rsi']
                h1_rsi   = h1_snap['rsi']
                h1_candles =h1_snap['candles']
                h4_candles =h4_snap['candles']
                
                trend_val = (h4_close - h4_sma25) / (h4_atr + 1e-9)
                feat['MTF_Trend_H4'] = (h4_close - h4_ema50) / (h4_atr + 1e-9)
                feat['H1_Vol_Change']=h1_candles[-2]['v']/h1_candles[-4]['v']
                
                # Flow Alignment: Are we swimming with the river?
                feat['Flow_Alignment'] = direction * np.sign(trend_val)

                #RSI
                h1_ma5=h1_snap['ma_5']

                feat['H4_Price_Change']=(h4_snap['candles'][-2]['c']-h4_snap['candles'][-5]['c'])/h4_atr
                feat['H1_Candle_Change']=((h1_candles[-2]['h']-h1_candles[-2]['l'])/(h4_candles[-2]['h']-h4_candles[-2]['l']))
                feat['H1_ATR']=h1_atr[-4]
                feat['H4_ATR']=h4_atr

                # =========================================================
                # GROUP C: STRUCTURAL EXHAUSTION (H4 DMI) - "The Fuel"
                # =========================================================
                di_plus = h4_snap.get('di_plus', [])
                di_minus = h4_snap.get('di_minus', [])
                adx_arr = h4_snap.get('adx_main', [])
                h1_adx=h1_snap.get('adx_main',[])
                h1_ibb_lower=h1_snap.get('ibb_lower',[])
                h1_ibb_upper=h1_snap.get('ibb_upper',[])

                if direction==-1:
                    feat['H1_IBB_Breach']=(h1_candles[-2]['h']-h1_ibb_upper[-2])
                    feat['H1_IBB_Breach2']=(h1_candles[-3]['h']-h1_ibb_upper[-3])
                else:
                    feat['H1_IBB_Breach']=(h1_ibb_lower[-2]-h1_candles[-2]['l'])
                    feat['H1_IBB_Breach2']=(h1_ibb_lower[-3]-h1_candles[-3]['l'])
                
                feat['H1_RSI_Raw']=h1_rsi[-2]/100
                
                feat['H1_Trend_Start']=(h1_atr[-2]+h1_atr[-3]+h1_atr[-4])/3*(h1_candles[-2]['v']+h1_candles[-3]['v']+h1_candles[-4]['v'])/3
                feat['H1_Trend_Brake']=(h1_atr[-2]*(adx_arr[-2]))

                if len(di_plus) > 1 and len(di_minus) > 1:
                    dp = di_plus
                    dm = di_minus
                    
                    feat['H4_DI_Floor'] = min(dp[-2],dm[-2])/adx_arr[-2]
                    feat['H4_DI_Cap'] = max(dp[-2],dm[-2])/adx_arr[-2]
                    feat['H4_DI_Diff']=((dp[-2]-dm[-2])/adx_arr[-2])
                else:
                    feat['H4_DI_Floor'] = 0.0
                    feat['H4_DI_Diff'] = 0.0
                    
                if len(adx_arr) > 1:
                    feat['H4_ADX_Main'] = adx_arr[-2]/h4_rsi[-2]
                else:
                    feat['H4_ADX_Main'] = 0.0

            except (IndexError, KeyError):
                return None
        else:
            return None 

        # =========================================================
        # NEW FEATURE: MTF_Elasticity (The Slingshot)
        # =========================================================
        try:
            # 获取基础数据
            adx_val = feat.get('H4_ADX_Main', 20.0)
            rsi_val = feat.get('H1_RSI_Raw', 50.0)
            
            # 弹性计算 (越高越好)
            if direction == 1: # Buy Signal
                feat['MTF_Elasticity'] = adx_val / (rsi_val + 1.0)
            else: # Sell Signal
                feat['MTF_Elasticity'] = adx_val / ((100.0 - rsi_val) + 1.0)
                
        except Exception:
            feat['MTF_Elasticity'] = 0.0

        # =========================================================
        # GROUP D: BREAKOUT IGNITION (H1) - "The Spark"
        # =========================================================
        try:
            close_h1 = candles_h1[-2]['c']
            
            # Z-Score (Unclipped per Spec v2.0)
            hist_closes = [c['c'] for c in candles_h1[-22:-2]]
            if len(hist_closes) >= 20:
                mean_20 = np.mean(hist_closes)
                std_20 = np.std(hist_closes, ddof=1)
                if std_20 > 1e-9:
                    feat['Dist_MA_ZScore'] = (close_h1 - mean_20) / std_20
                else:
                    feat['Dist_MA_ZScore'] = 0.0
            else:
                feat['Dist_MA_ZScore'] = 0.0
                
        except (IndexError, KeyError):
            return None

        # =========================================================
        # PHASE 2: SPATIOTEMPORAL CONSTRAINTS
        # =========================================================
        try:
            # Feature 1: MTF_Spatial_Deviation
            # 使用前面 Group B 已提取的 H4_EMA100 (h4_ema100)
            dev = ((close_h1 - h4_ema100) / (h4_ema100 + 1e-9)) * 10000
            feat['MTF_Spatial_Deviation'] = np.clip(dev, -200.0, 200.0)

            # Feature 2: H4_Trend_Persistence
            # 使用 H4 周期历史数组遍历状态
            counter = 0
            limit_h4 = min(90, len(adx_arr) - 1)
            for i in range(2, limit_h4 + 1):
                idx = -i
                adx_i = adx_arr[idx]
                dp_i = di_plus[idx]
                dm_i = di_minus[idx]
                
                is_bull = (adx_i > 25) and (dp_i > dm_i)
                is_bear = (adx_i > 25) and (dm_i > dp_i)
                
                if direction == 1 and is_bull:
                    counter += 1
                elif direction == -1 and is_bear:
                    counter += 1
                else:
                    break # 趋势状态中断，停止计数
            feat['H4_Trend_Persistence'] = np.log(counter + 1.0)

            # Feature 3: H1_Spatiotemporal_Efficiency (KER)
            N = 10
            if len(candles_h1) >= N + 2:
                close_t = candles_h1[-2]['c']
                close_t_n = candles_h1[-2 - N]['c']
                displacement = abs(close_t - close_t_n)
                
                path = 0.0
                for i in range(1, N + 1):
                    idx1 = -2 - i + 1
                    idx2 = -2 - i
                    path += abs(candles_h1[idx1]['c'] - candles_h1[idx2]['c'])
                    
                feat['H1_Spatiotemporal_Efficiency'] = displacement / (path + 1e-6)
            else:
                feat['H1_Spatiotemporal_Efficiency'] = 0.0

            # Feature 4: H1_Momentum_Acceleration (Optimized with 3-bar step)
            # RSI 已经通过除以 100 被处理过，这里直接用 raw rsi 数组里的真实值计算
            if len(h1_rsi) >= 8:
                rsi_t = h1_rsi[-2]
                rsi_t3 = h1_rsi[-5]
                rsi_t6 = h1_rsi[-8]
                
                accel = (rsi_t - rsi_t3) - (rsi_t3 - rsi_t6)
                
                # Directional Alignment 
                if direction == -1:
                    accel = -accel
                    
                feat['H1_Momentum_Acceleration'] = accel
            else:
                feat['H1_Momentum_Acceleration'] = 0.0

        except Exception as e:
            # 安全熔断，防止某一维度缺失导致整行数据被丢弃
            feat['MTF_Spatial_Deviation'] = 0.0
            feat['H4_Trend_Persistence'] = 0.0
            feat['H1_Spatiotemporal_Efficiency'] = 0.0
            feat['H1_Momentum_Acceleration'] = 0.0

        return feat, direction, signal_price, h1_snap['atr'][-2]

    def generate_label(self, trade_event, direction, entry_price, atr):
        """
        RUNNER PROTOCOL (TP 2.0 / SL 1.0)
        """
        tp_mult = 2.0
        sl_mult = 1.5
        time_limit = 48
        primary_tf = self.config.get('primary_tf', 16385)

        futures_snap = self.get_snapshot(trade_event['futures'], primary_tf)
        if not futures_snap: return 0
        
        barrier = atr
        tp = entry_price + (barrier * tp_mult * direction)
        sl = entry_price - (barrier * sl_mult * direction)
        
        future_candles = futures_snap.get('candles', [])
        limit = min(len(future_candles), time_limit)
        
        for i in range(limit):
            f_c = future_candles[i]
            if direction == 1:
                if f_c['l'] <= sl: return 0
                if f_c['h'] >= tp: return 1
            else:
                if f_c['h'] >= sl: return 0
                if f_c['l'] <= tp: return 1
        return 0
