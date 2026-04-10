import json
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data_P5.jsonl'
TIME_LIMIT = 48         # Profile 5 defined time limit
PRIMARY_TF = 16385      # H1 Timeframe ID
BIN_SIZE = 0.5          
MAX_X_AXIS = 10.0       

# [NEW] RISK SETTING
SL_MULT = 1.5           # Profile 5 Standard Stop Loss (1.0 ATR)

def get_snapshot(context_list, tf_id):
    if not context_list: return None
    for snap in context_list:
        if snap.get('timeframe') == tf_id:
            return snap
    return None

def analyze_mfe_with_sl():
    mfe_ratios = []
    dead_trades = 0
    total_trades = 0
    
    print(f"Loading and analyzing MFE (With SL Check) from {FILE_PATH}...")
    
    try:
        with open(FILE_PATH, 'r') as f:
            for line in f:
                try:
                    event = json.loads(line)
                    raw_direction = event.get('signal_direction') 
                    entry_price = event.get('signal_price')
                    
                    if raw_direction is None or entry_price is None: continue
                    direction = 1 if raw_direction == 0 else -1
                    
                    # Context & ATR
                    h1_context = get_snapshot(event.get('contexts', []), PRIMARY_TF)
                    if not h1_context: continue
                    atr_list = h1_context.get('atr', [])
                    if not atr_list or len(atr_list) < 2: continue
                    atr = atr_list[-2] 
                    if atr <= 0: continue

                    # Futures
                    h1_futures = get_snapshot(event.get('futures', []), PRIMARY_TF)
                    if not h1_futures: continue
                    future_candles = h1_futures.get('candles', [])
                    if not future_candles: continue
                    
                    # --- [NEW] CHRONOLOGICAL SIMULATION ---
                    limit_candles = future_candles[:TIME_LIMIT]
                    
                    # Calculate Stop Loss Price
                    sl_dist = atr * SL_MULT
                    sl_price = entry_price - sl_dist if direction == 1 else entry_price + sl_dist
                    
                    current_max_profit = 0.0
                    is_dead = False
                    
                    for c in limit_candles:
                        # 1. DEATH CHECK: Did we hit SL in this bar?
                        if direction == 1: # Long
                            # If Low touched SL, we died.
                            if c['l'] <= sl_price:
                                is_dead = True
                                break # Stop counting immediately
                            
                            # If alive, check if this bar made a new High
                            profit = c['h'] - entry_price
                            if profit > current_max_profit:
                                current_max_profit = profit
                                
                        else: # Short
                            # If High touched SL, we died.
                            if c['h'] >= sl_price:
                                is_dead = True
                                break
                            
                            # If alive, check if this bar made a new Low
                            profit = entry_price - c['l']
                            if profit > current_max_profit:
                                current_max_profit = profit
                    
                    # Record the result
                    # Note: Even if it died, we record the max profit it reached BEFORE dying.
                    # This helps us see "Did it go up 0.5 ATR then die?" vs "Did it die immediately?"
                    mfe_atr = max(0.0, current_max_profit / atr)
                    mfe_ratios.append(mfe_atr)
                    
                    total_trades += 1
                    if is_dead: dead_trades += 1
                    
                except Exception:
                    continue
                    
    except FileNotFoundError:
        print(f"Error: File {FILE_PATH} not found.")
        return

    if not mfe_ratios: return

    df = pd.DataFrame(mfe_ratios, columns=['MFE_ATR'])
    
    # --- STATISTICS ---
    print("\n" + "="*40)
    print("MFE STATISTICS (Strict SL: "+str(SL_MULT)+" ATR)")
    print("="*40)
    print(f"Total Trades: {total_trades}")
    print(f"Stopped Out:  {dead_trades} ({dead_trades/total_trades*100:.1f}%)")
    print(f"Survived 48h: {total_trades - dead_trades} ({(total_trades-dead_trades)/total_trades*100:.1f}%)")
    print("-" * 40)
    print(f"Mean Max Profit:      {df['MFE_ATR'].mean():.2f} ATR")
    print(f"Median Max Profit:    {df['MFE_ATR'].median():.2f} ATR")
    print("-" * 40)
    print("Probability of reaching targets (Before Dying):")
    for target in [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]:
        prob = (df['MFE_ATR'] >= target).mean() * 100
        print(f"  Reach >= {target:.1f} ATR: {prob:.1f}%")
    print("="*40)

    # Plotting
    plt.figure(figsize=(12, 6))
    sns.set_style("whitegrid")
    bins = np.arange(0, MAX_X_AXIS + BIN_SIZE, BIN_SIZE)
    ax = sns.histplot(df['MFE_ATR'], bins=bins, kde=True, color='indianred', edgecolor='black')
    
    for p in ax.patches:
        height = p.get_height()
        if height > 0:
            ax.text(p.get_x() + p.get_width() / 2., height + 3, f'{int(height)}', ha="center", fontsize=9)

    plt.title(f'Realized Potential Profit (With '+str(SL_MULT)+' ATR Stop Loss)', fontsize=14)
    plt.xlabel('ATR Multiples Reached Before Stop/TimeLimit', fontsize=12)
    plt.ylabel('Frequency', fontsize=12)
    plt.xlim(0, MAX_X_AXIS)
    plt.tight_layout()
    plt.show()

if __name__ == "__main__":
    analyze_mfe_with_sl()