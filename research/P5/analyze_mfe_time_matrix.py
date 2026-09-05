import json
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data_P5.jsonl'
TIME_LIMIT = 48         
PRIMARY_TF = 16385 
SL_MULT = 1.5  # Strict 1.0 ATR Stop

def get_snapshot(context_list, tf_id):
    if not context_list: return None
    for snap in context_list:
        if snap.get('timeframe') == tf_id:
            return snap
    return None

def analyze_mfe_time_with_sl():
    data_points = []
    
    print(f"Loading Time-to-Peak (With SL Check) from {FILE_PATH}...")
    
    try:
        with open(FILE_PATH, 'r') as f:
            for line in f:
                try:
                    event = json.loads(line)
                    raw_direction = event.get('signal_direction')
                    entry_price = event.get('signal_price')
                    if raw_direction is None or entry_price is None: continue
                    direction = 1 if raw_direction == 0 else -1
                    
                    h1_context = get_snapshot(event.get('contexts', []), PRIMARY_TF)
                    if not h1_context: continue
                    atr_list = h1_context.get('atr', [])
                    if not atr_list or len(atr_list) < 2: continue
                    atr = atr_list[-2]
                    if atr <= 0: continue

                    h1_futures = get_snapshot(event.get('futures', []), PRIMARY_TF)
                    if not h1_futures: continue
                    future_candles = h1_futures.get('candles', [])
                    if not future_candles: continue
                    
                    # --- SIMULATION ---
                    limit_candles = future_candles[:TIME_LIMIT]
                    sl_dist = atr * SL_MULT
                    sl_price = entry_price - sl_dist if direction == 1 else entry_price + sl_dist
                    
                    peak_profit = 0.0 # Start at 0, not negative
                    peak_time_idx = 0
                    
                    for i, c in enumerate(limit_candles):
                        # 1. Check SL First
                        if direction == 1:
                            if c['l'] <= sl_price: break # Died
                            current_profit = c['h'] - entry_price
                        else:
                            if c['h'] >= sl_price: break # Died
                            current_profit = entry_price - c['l']
                        
                        # 2. Update Peak if Alive
                        if current_profit > peak_profit:
                            peak_profit = current_profit
                            peak_time_idx = i + 1 # 1-based index
                    
                    mfe_atr = max(0.0, peak_profit / atr)
                    
                    data_points.append({
                        'MFE_ATR': mfe_atr,
                        'Time_Bars': peak_time_idx
                    })
                    
                except Exception:
                    continue
                    
    except FileNotFoundError:
        return

    if not data_points: return

    df = pd.DataFrame(data_points)
    
    # --- STATISTICS ---
    print("\n" + "="*50)
    print("TIME-TO-PEAK EFFICIENCY (Alive Trades Only)")
    print("="*50)
    
    targets = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    for t in targets:
        winners = df[df['MFE_ATR'] >= t]
        if len(winners) > 0:
            avg_time = winners['Time_Bars'].mean()
            median_time = winners['Time_Bars'].median()
            print(f"  Moves >= {t:.1f} ATR | Count: {len(winners):<4} | Avg Time: {avg_time:.1f} bars | Median: {median_time:.1f} bars")
        else:
            print(f"  Moves >= {t:.1f} ATR | Count: 0")

    print("="*50)

    # --- VISUALIZATION ---
    sns.set_style("whitegrid")
    
    # Filter for meaningful trades to plot
    plot_df = df[df['MFE_ATR'] > 0.1].copy()
    
    g = sns.jointplot(
        data=plot_df,
        x="Time_Bars",
        y="MFE_ATR",
        kind="hex",
        color="#E74C3C", # Reddish to signify Risk Aware
        height=10,
        xlim=(0, TIME_LIMIT),
        ylim=(0, 8.0)
    )
    
    g.fig.suptitle(f'REALISTIC Profit Matrix (Stopping at 1.0 ATR Loss)', y=1.02, fontsize=16)
    g.set_axis_labels('Time to Peak (Hours)', 'Max Profit (ATR)', fontsize=12)
    
    g.ax_joint.axhline(2.0, color='r', linestyle='--', linewidth=1, label='Target 2.0')
    g.ax_joint.legend(loc='upper right')
    
    plt.show()

if __name__ == "__main__":
    analyze_mfe_time_with_sl()