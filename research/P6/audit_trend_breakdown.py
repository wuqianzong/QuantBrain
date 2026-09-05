import json
import pandas as pd
import numpy as np
import itertools
import time
from concurrent.futures import ProcessPoolExecutor

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data_P5.jsonl'
PRIMARY_TF = 16385      # H1 Timeframe ID
MAX_HOLD_BARS = 48      # Time limit

# === GRID SEARCH SPACE (炼丹配方) ===
# 1. 保本触发点：浮盈多少 ATR 时将止损移至保本？
BE_TRIGGERS = [1.2, 1.5, 1.8] 

# 2. 追踪间距：最高点回撤多少 ATR 离场？
TRAILING_GAPS = [1.2, 1.5, 2.0, 2.5, 3.0]

# 3. 分批止盈比例：在 BE_TRIGGER 处平仓多少？(0.0 = 不平仓)
PARTIAL_RATIOS = [0.0, 0.3, 0.5]

# 固定参数
INITIAL_SL = 1.0
BE_OFFSET = 0.1 # 保本微利

def get_snapshot(context_list, tf_id):
    if not context_list: return None
    for snap in context_list:
        if snap.get('timeframe') == tf_id: return snap
    return None

class BacktestEngine:
    def __init__(self):
        self.trades = [] # Cache data to memory

    def load_data(self):
        print(f"Loading data from {FILE_PATH}...")
        try:
            with open(FILE_PATH, 'r') as f:
                for line in f:
                    try:
                        event = json.loads(line)
                        raw_dir = event.get('signal_direction')
                        entry = event.get('signal_price')
                        if raw_dir is None or entry is None: continue
                        direction = 1 if raw_dir == 0 else -1
                        
                        h1_ctx = get_snapshot(event.get('contexts', []), PRIMARY_TF)
                        if not h1_ctx: continue
                        atr = h1_ctx.get('atr', [])[-2]
                        if atr <= 0: continue
                        
                        h1_fut = get_snapshot(event.get('futures', []), PRIMARY_TF)
                        if not h1_fut: continue
                        candles = h1_fut.get('candles', [])
                        if not candles: continue
                        
                        # Store only necessary data for speed
                        self.trades.append({
                            'entry': entry,
                            'dir': direction,
                            'atr': atr,
                            'candles': candles
                        })
                    except: continue
            print(f"Loaded {len(self.trades)} trades into memory.")
        except FileNotFoundError:
            print("File not found.")

    def simulate_single_pass(self, params):
        """
        Run one full backtest for a specific set of parameters
        """
        be_trigger = params['be_trigger']
        trail_gap = params['trail_gap']
        partial_ratio = params['partial_ratio']
        
        total_pnl = 0.0
        wins = 0
        losses = 0
        equity_curve = []
        
        for t in self.trades:
            entry = t['entry']
            direction = t['dir']
            atr = t['atr']
            candles = t['candles']
            
            # --- Trade Logic ---
            current_sl = entry - (INITIAL_SL * atr * direction)
            remaining_size = 1.0
            realized = 0.0
            
            highest_price = entry # For trailing
            partial_taken = False
            
            limit = min(len(candles), MAX_HOLD_BARS)
            exit_pnl = 0.0
            
            for i in range(limit):
                c = candles[i]
                
                # 1. Update High Water Mark
                if direction == 1:
                    if c['h'] > highest_price: highest_price = c['h']
                else:
                    if c['l'] < highest_price: highest_price = c['l']
                
                # Calculate Max Floating Profit (ATR)
                if direction == 1:
                    max_float = (highest_price - entry) / atr
                else:
                    max_float = (entry - highest_price) / atr

                # 2. Check SL (Priority)
                hit_sl = False
                if direction == 1:
                    if c['l'] <= current_sl: hit_sl = True
                else:
                    if c['h'] >= current_sl: hit_sl = True
                
                if hit_sl:
                    loss = (current_sl - entry) * direction / atr
                    realized += loss * remaining_size
                    remaining_size = 0
                    break # Trade Over

                # 3. Check Partial Exit (Using BE_TRIGGER as the level)
                if partial_ratio > 0 and not partial_taken:
                    # Check if bar high reached trigger
                    hit_tp = False
                    if direction == 1 and c['h'] >= (entry + be_trigger * atr): hit_tp = True
                    if direction == -1 and c['l'] <= (entry - be_trigger * atr): hit_tp = True
                    
                    if hit_tp:
                        # Bank profit
                        realized += be_trigger * partial_ratio
                        remaining_size -= partial_ratio
                        partial_taken = True
                        # Move SL to Breakeven immediately
                        be_price = entry + (BE_OFFSET * atr * direction)
                        if direction == 1: current_sl = max(current_sl, be_price)
                        else: current_sl = min(current_sl, be_price)

                # 4. Check Trailing Stop
                # Logic: If profit > trigger, start trailing
                # We use the same 'be_trigger' to activate trailing for simplicity, 
                # or we can say trailing is always active but far away.
                # Let's use the Logic: Trail starts applying once we are profitable
                
                if direction == 1:
                    trail_price = highest_price - (trail_gap * atr)
                    # Only move SL up
                    if trail_price > current_sl:
                        # Optional: Only verify trailing if we are past BE? 
                        # Let's apply standard trailing logic
                        current_sl = trail_price
                else:
                    trail_price = highest_price + (trail_gap * atr)
                    # Only move SL down
                    if trail_price < current_sl:
                        current_sl = trail_price

            # End of trade (Time Exit)
            if remaining_size > 0:
                final_price = candles[limit-1]['c']
                pnl = (final_price - entry) * direction / atr
                realized += pnl * remaining_size
            
            total_pnl += realized
            if realized > 0: wins += 1
            else: losses += 1
            
            equity_curve.append(realized)

        # --- Metrics ---
        n = len(self.trades)
        avg_pnl = total_pnl / n
        win_rate = (wins / n) * 100
        
        # Sharpe (Simplified)
        returns = np.array(equity_curve)
        std_dev = np.std(returns)
        sharpe = avg_pnl / std_dev if std_dev > 0 else 0
        
        # Max Drawdown
        cum_ret = np.cumsum(returns)
        peak = np.maximum.accumulate(cum_ret)
        dd = peak - cum_ret
        max_dd = np.max(dd)

        return {
            "params": params,
            "total_return": total_pnl,
            "win_rate": win_rate,
            "sharpe": sharpe,
            "max_dd": max_dd,
            "pf": abs(np.sum(returns[returns>0]) / np.sum(returns[returns<=0])) if np.sum(returns<=0) != 0 else 99
        }

def run_grid_search():
    engine = BacktestEngine()
    engine.load_data()
    
    if not engine.trades: return

    # Generate Combinations
    combinations = list(itertools.product(BE_TRIGGERS, TRAILING_GAPS, PARTIAL_RATIOS))
    print(f"\n🚀 Starting Grid Search on {len(combinations)} combinations...")
    print(f"Goal: Find the best Exit Strategy parameters.\n")
    
    start_time = time.time()
    results = []
    
    # Run Loop
    for i, (be, trail, part) in enumerate(combinations):
        params = {
            'be_trigger': be, 
            'trail_gap': trail, 
            'partial_ratio': part
        }
        
        res = engine.simulate_single_pass(params)
        results.append(res)
        
        if (i+1) % 10 == 0:
            print(f"   Processed {i+1}/{len(combinations)}...")

    elapsed = time.time() - start_time
    print(f"\n✅ Grid Search Complete in {elapsed:.2f}s.")
    
    # --- REPORTING ---
    df = pd.DataFrame(results)
    
    # 1. Unpack Params for sorting
    df['BE_Trig'] = df['params'].apply(lambda x: x['be_trigger'])
    df['Trail'] = df['params'].apply(lambda x: x['trail_gap'])
    df['Part_Ratio'] = df['params'].apply(lambda x: x['partial_ratio'])
    
    # 2. Sort by Total Return
    top_return = df.sort_values(by='total_return', ascending=False).head(10)
    
    print("\n" + "="*80)
    print("🏆 TOP 10 STRATEGIES BY TOTAL RETURN")
    print("="*80)
    print(f"{'Rank':<4} | {'BE Trig':<7} | {'Trail':<6} | {'Partial%':<8} | {'Return':<8} | {'Win%':<6} | {'Sharpe':<6} | {'MaxDD':<6}")
    print("-" * 80)
    
    for idx, row in enumerate(top_return.itertuples(), 1):
        print(f"{idx:<4} | {row.BE_Trig:<7.1f} | {row.Trail:<6.1f} | {row.Part_Ratio:<8.1f} | {row.total_return:>8.1f} | {row.win_rate:>5.1f}% | {row.sharpe:>6.3f} | {row.max_dd:>6.1f}")

    # 3. Sort by Sharpe (Stability)
    top_sharpe = df.sort_values(by='sharpe', ascending=False).head(5)
    print("\n" + "="*80)
    print("🛡️ TOP 5 STRATEGIES BY STABILITY (SHARPE)")
    print("="*80)
    print(f"{'Rank':<4} | {'BE Trig':<7} | {'Trail':<6} | {'Partial%':<8} | {'Return':<8} | {'Win%':<6} | {'Sharpe':<6} | {'MaxDD':<6}")
    print("-" * 80)
    for idx, row in enumerate(top_sharpe.itertuples(), 1):
        print(f"{idx:<4} | {row.BE_Trig:<7.1f} | {row.Trail:<6.1f} | {row.Part_Ratio:<8.1f} | {row.total_return:>8.1f} | {row.win_rate:>5.1f}% | {row.sharpe:>6.3f} | {row.max_dd:>6.1f}")

    # 4. Baseline Reference
    baseline = df[
        (df['BE_Trig'] == 100) | # No BE
        (df['Trail'] == 100)     # No Trail
    ] 
    # (Since we didn't explicitly simulate pure baseline in loop, user can infer from Partial=0 and wide trail)
    
    print("\n" + "="*80)
    print("💡 KEY INSIGHTS:")
    best_row = top_return.iloc[0]
    print(f"1. Best Configuration: Move to BE at {best_row.BE_Trig} ATR, Trail by {best_row.Trail} ATR, Close {best_row.Part_Ratio*100}% early.")
    
    if best_row.Part_Ratio == 0.0:
        print("2. Conclusion: HOLDING FULL POSITION (No Partial) seems better.")
    else:
        print("2. Conclusion: SCALING OUT (Partial Exit) seems better.")
        
    if best_row.Trail >= 2.0:
        print("3. Breathing Room: Wide trailing stop (>2.0) is preferred.")
    else:
        print("3. Breathing Room: Tight trailing stop is preferred (Surprising!).")
    print("="*80)

if __name__ == "__main__":
    run_grid_search()