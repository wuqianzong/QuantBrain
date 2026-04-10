import json
import pandas as pd
import numpy as np

# --- CONFIGURATION ---
FILE_PATH = 'AI_Training_Data_P5.jsonl'
TIME_LIMIT = 48         # 48 Bars limit
PRIMARY_TF = 16385      # H1 Timeframe ID

# --- STRATEGY PARAMETERS (The 3-Stage Rocket) ---
SL_INITIAL = 1.0        # Initial Stop Loss (ATR)

# Stage 1: Breakeven
TRIGGER_1 = 1.3         # If profit hits 1.3 ATR...
MOVE_1_TO = 0.1         # ...move SL to Entry + 0.1 ATR

# Stage 2: Banker Lock
TRIGGER_2 = 2.5         # If profit hits 2.5 ATR...
MOVE_2_TO = 1.0         # ...move SL to Entry + 1.0 ATR

# Stage 3: Profit Run (Trailing)
TRIGGER_3 = 4.0         # If profit hits 4.0 ATR...
TRAILING_DIST = 1.5     # ...trail stop at MaxPrice - 1.5 ATR

def get_snapshot(context_list, tf_id):
    if not context_list: return None
    for snap in context_list:
        if snap.get('timeframe') == tf_id:
            return snap
    return None

def simulate_trade_logic(entry_price, direction, atr, candles, strategy_type="DYNAMIC"):
    """
    Simulates a single trade bar-by-bar.
    strategy_type: "DYNAMIC" (3-Stage) or "STATIC" (TP 2.0 / SL 1.0)
    Returns: Final PnL in ATR units
    """
    # 1. Initialize State
    current_sl = entry_price - (SL_INITIAL * atr * direction)
    current_tp = 0.0 # Only for Static
    
    if strategy_type == "STATIC":
        current_tp = entry_price + (2.0 * atr * direction)
    
    highest_price = entry_price # For trailing logic
    max_pnl_atr = 0.0
    
    exit_price = None
    exit_reason = None # "SL", "TP", "TIME", "TRAIL"

    # 2. Iterate Future Candles
    limit = min(len(candles), TIME_LIMIT)
    
    for i in range(limit):
        c = candles[i]
        bar_high = c['h']
        bar_low = c['l']
        bar_close = c['c']
        
        # --- A. CHECK EXIT (Did we die in this bar?) ---
        # Note: We check SL/TP against the High/Low of the bar
        
        if direction == 1: # LONG
            # 1. Check SL (Low hit SL?)
            if bar_low <= current_sl:
                exit_price = current_sl
                exit_reason = "SL"
                break
            
            # 2. Check Static TP
            if strategy_type == "STATIC":
                if bar_high >= current_tp:
                    exit_price = current_tp
                    exit_reason = "TP_STATIC"
                    break
            
            # Update High Water Mark (for dynamic logic)
            if bar_high > highest_price:
                highest_price = bar_high
                
        else: # SHORT
            # 1. Check SL (High hit SL?)
            if bar_high >= current_sl:
                exit_price = current_sl
                exit_reason = "SL"
                break
                
            # 2. Check Static TP
            if strategy_type == "STATIC":
                if bar_low <= current_tp:
                    exit_price = current_tp
                    exit_reason = "TP_STATIC"
                    break

            # Update Low Water Mark
            if bar_low < highest_price: # For short, "highest profit" means lowest price
                highest_price = bar_low

        # --- B. UPDATE DYNAMIC SL (Only for Dynamic Strategy) ---
        if strategy_type == "DYNAMIC":
            # Calculate current Max Floating Profit in ATR
            if direction == 1:
                current_max_profit = (highest_price - entry_price) / atr
            else:
                current_max_profit = (entry_price - highest_price) / atr
            
            new_sl = current_sl
            
            # RULE 3: Trailing (Priority High)
            if current_max_profit >= TRIGGER_3:
                # Trail at Highest - 1.5 ATR
                trail_price = highest_price - (TRAILING_DIST * atr * direction)
                
                # Ensure we only move SL in favorable direction
                if direction == 1:
                    new_sl = max(current_sl, trail_price)
                else:
                    new_sl = min(current_sl, trail_price)
                    
            # RULE 2: Banker Lock
            elif current_max_profit >= TRIGGER_2:
                lock_price = entry_price + (MOVE_2_TO * atr * direction)
                if direction == 1:
                    new_sl = max(current_sl, lock_price)
                else:
                    new_sl = min(current_sl, lock_price)
                    
            # RULE 1: Breakeven
            elif current_max_profit >= TRIGGER_1:
                be_price = entry_price + (MOVE_1_TO * atr * direction)
                if direction == 1:
                    new_sl = max(current_sl, be_price)
                else:
                    new_sl = min(current_sl, be_price)
            
            current_sl = new_sl

    # 3. Time Limit Exit
    if exit_price is None:
        exit_price = candles[limit-1]['c'] # Exit at close of last bar
        exit_reason = "TIME"

    # 4. Calculate Final PnL (ATR units)
    pnl_raw = (exit_price - entry_price) * direction
    pnl_atr = pnl_raw / atr
    
    return pnl_atr, exit_reason

def run_simulation():
    results_static = []
    results_dynamic = []
    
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
                    
                    # Context
                    h1_ctx = get_snapshot(event.get('contexts', []), PRIMARY_TF)
                    if not h1_ctx: continue
                    atr = h1_ctx.get('atr', [])[-2]
                    if atr <= 0: continue
                    
                    # Futures
                    h1_fut = get_snapshot(event.get('futures', []), PRIMARY_TF)
                    if not h1_fut: continue
                    candles = h1_fut.get('candles', [])
                    if not candles: continue
                    
                    # --- SIMULATE BOTH STRATEGIES ON SAME DATA ---
                    
                    # 1. Static (TP 2.0 / SL 1.0)
                    pnl_s, reason_s = simulate_trade_logic(entry, direction, atr, candles, "STATIC")
                    results_static.append({'pnl': pnl_s, 'reason': reason_s})
                    
                    # 2. Dynamic (3-Stage Rocket)
                    pnl_d, reason_d = simulate_trade_logic(entry, direction, atr, candles, "DYNAMIC")
                    results_dynamic.append({'pnl': pnl_d, 'reason': reason_d})
                    
                except Exception:
                    continue
                    
    except FileNotFoundError:
        print("File not found.")
        return

    # --- REPORTING ---
    if not results_static: return
    
    df_s = pd.DataFrame(results_static)
    df_d = pd.DataFrame(results_dynamic)
    
    print("\n" + "="*60)
    print(f"{'STRATEGY SHOWDOWN (N=' + str(len(df_s)) + ')':^60}")
    print("="*60)
    
    # 1. Profit Factor Calculation
    def calc_stats(df, name):
        wins = df[df['pnl'] > 0]
        losses = df[df['pnl'] <= 0]
        
        gross_profit = wins['pnl'].sum()
        gross_loss = abs(losses['pnl'].sum())
        pf = gross_profit / gross_loss if gross_loss > 0 else 0
        
        win_rate = len(wins) / len(df) * 100
        avg_trade = df['pnl'].mean()
        
        print(f"--- {name} ---")
        print(f"Profit Factor:    {pf:.2f}")
        print(f"Win Rate:         {win_rate:.1f}%")
        print(f"Avg PnL per Trade:{avg_trade:.2f} ATR")
        print(f"Total Return:     {df['pnl'].sum():.1f} ATR")
        print("-" * 30)
        return pf

    calc_stats(df_s, "BASELINE (Static TP 2.0 / SL 1.0)")
    calc_stats(df_d, "CHALLENGER (3-Stage Dynamic)")
    
    # 2. Outcome Distribution (Dynamic)
    print("\n[Dynamic Strategy] Outcome Breakdown:")
    reasons = df_d['reason'].value_counts()
    for reason, count in reasons.items():
        pct = count / len(df_d) * 100
        avg_pnl = df_d[df_d['reason'] == reason]['pnl'].mean()
        print(f"  {reason:<10} | {pct:>4.1f}% | Avg PnL: {avg_pnl:.2f} ATR")

    # 3. The "Saver" Analysis
    # How many trades lost in Static but saved in Dynamic?
    saved = df_d[(df_d['pnl'] > 0) & (df_s['pnl'] < 0)]
    print("\n[The Saver Effect]")
    print(f"Trades saved from loss: {len(saved)} ({len(saved)/len(df_d)*100:.1f}%)")
    print(f"Avg Profit of saved trades: {saved['pnl'].mean():.2f} ATR")
    
    # 4. The "Runner" Analysis
    # How many trades beat the 2.0 Cap?
    runners = df_d[df_d['pnl'] > 2.0]
    print("\n[The Runner Effect]")
    print(f"Trades > 2.0 ATR: {len(runners)} ({len(runners)/len(df_d)*100:.1f}%)")
    print(f"Avg Profit of runners: {runners['pnl'].mean():.2f} ATR")
    
    print("="*60)

if __name__ == "__main__":
    run_simulation()